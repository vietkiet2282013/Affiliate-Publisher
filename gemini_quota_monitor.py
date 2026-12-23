# -*- coding: utf-8 -*-
"""
gemini_quota_monitor.py
Quản lý KHO GEMINI API KEY (tự động lưu & xoay vòng luân phiên khi hết hạn mức / hồi quota)
và theo dõi hạn mức dùng chung giữa TẤT CẢ các tiến trình:
(Dashboard Đăng bài app.py, Edit video ngắn/dài auto_batch_capcut.py, Cứu Flop, Tải Douyin...).

Tính năng chính:
1. Lưu trữ nhiều Gemini API Key trong post1/data/gemini_api_keys.json.
2. Khi key hiện tại gặp 429 RESOURCE_EXHAUSTED hoặc dùng hết hạn mức ngày:
   - Tự động đặt thời gian hồi (cooldown) theo đúng retryDelay của Google hoặc mốc 00:00 Pacific Time (15:00 giờ VN).
   - Tự động xoay sang key tiếp theo còn hạn mức và đồng bộ vào os.environ + .env.
   - Khi key cũ hồi lại (hết cooldown / sang ngày mới), tự động tái sử dụng luân phiên!
3. Gửi 3 mức thông báo macOS native (50% / 15% / 0% hết hạn mức) theo từng key và tổng kho.
"""

import os
import re
import sys
import json
import time
import threading
try:
    import fcntl
except ImportError:
    fcntl = None
try:
    import msvcrt
except ImportError:
    msvcrt = None

_CROSS_PLATFORM_LOCK = threading.RLock()


def _acquire_file_lock(fh):
    _CROSS_PLATFORM_LOCK.acquire()
    try:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        elif msvcrt is not None:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
    except Exception:
        pass


def _release_file_lock(fh):
    try:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        elif msvcrt is not None:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except Exception:
        pass
    finally:
        try:
            _CROSS_PLATFORM_LOCK.release()
        except Exception:
            pass
import hashlib
import subprocess
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
AFFILIATE_ROOT = os.path.dirname(BASE_DIR)
DATA_DIR = os.path.join(BASE_DIR, "data")
STATE_PATH = os.path.join(DATA_DIR, "gemini_quota_state.json")
LOCK_PATH = os.path.join(DATA_DIR, "gemini_quota_state.lock")
KEYS_PATH = os.path.join(DATA_DIR, "gemini_api_keys.json")
KEYS_LOCK_PATH = os.path.join(DATA_DIR, "gemini_api_keys.lock")

# Hạn mức ngày mặc định Free Tier theo dòng model (sẽ tự cập nhật nếu Google trả quotaValue khác)
DEFAULT_DAILY_LIMIT_FLASH_LITE = 500
DEFAULT_DAILY_LIMIT_FLASH = 20


def _current_pst_day() -> str:
    """Google AI Studio reset quota ngày lúc 00:00 Pacific Time (tương đương 15:00 giờ VN)."""
    pst = timezone(timedelta(hours=-8))
    return datetime.now(pst).strftime("%Y-%m-%d")


def _next_pst_reset_ts() -> float:
    """Trả về Unix timestamp của mốc 00:00 Pacific Time tiếp theo (reset quota ngày)."""
    pst = timezone(timedelta(hours=-8))
    now_pst = datetime.now(pst)
    next_day = (now_pst + timedelta(days=1)).replace(hour=0, minute=1, second=0, microsecond=0)
    return next_day.timestamp()


def _format_duration_vi(sec: float) -> str:
    sec = max(0, int(sec))
    if sec < 60:
        return f"{sec} giây"
    mins = sec // 60
    if mins < 60:
        return f"{mins} phút"
    hrs = mins // 60
    rem_m = mins % 60
    return f"{hrs}g {rem_m}p" if rem_m else f"{hrs} giờ"


def _key_hash(api_key: str) -> str:
    k = str(api_key or "").strip()
    if not k:
        return "no_key"
    return hashlib.sha256(k.encode("utf-8")).hexdigest()[:12]


def _mask_key(api_key: str) -> str:
    k = str(api_key or "").strip()
    if len(k) <= 14:
        return k[:4] + "..." if k else "(trống)"
    return f"{k[:8]}...{k[-6:]}"


def _model_pool_and_limit(model_name: str) -> tuple:
    m = str(model_name or "").lower().strip()
    if "lite" in m:
        return "flash_lite", DEFAULT_DAILY_LIMIT_FLASH_LITE
    return "flash_std", DEFAULT_DAILY_LIMIT_FLASH


def send_mac_notification(title: str, body: str, sound: str = "Purr"):
    """Gửi thông báo macOS native không chặn luồng chính và lưu lịch sử noti."""
    try:
        from notification_history import record_notification
        record_notification(title, body, source="gemini_quota", sound=sound)
    except Exception:
        pass
    try:
        if sys.platform != "darwin":
            return
        as_code = 'on run argv\ndisplay notification (item 1 of argv) with title (item 2 of argv) sound name (item 3 of argv)\nend run'
        subprocess.Popen(
            ["osascript", "-e", as_code, str(body or "")[:240], str(title or "")[:120], str(sound or "Purr")],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def _extract_quota_value_from_error(err_str: str) -> Optional[int]:
    if not err_str:
        return None
    m = re.search(r"limit:\s*(\d+)", err_str)
    if m:
        val = int(m.group(1))
        if val > 0:
            return val
    m2 = re.search(r"quotaValue['\"]?\s*[:=]\s*['\"]?(\d+)", err_str)
    if m2:
        val = int(m2.group(1))
        if val > 0:
            return val
    return None


def _parse_retry_delay_seconds(err_str: str) -> Optional[int]:
    """Đọc thời gian chờ hồi quota từ lỗi 429 của Google (retryDelay hoặc Please retry in ...)."""
    if not err_str:
        return None
    m1 = re.search(r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", err_str)
    if m1:
        val = int(float(m1.group(1)))
        if val > 0:
            return val
    m2 = re.search(r"Please retry in\s+(?:(\d+)h)?(?:(\d+)m)?(\d+(?:\.\d+)?)s", err_str, re.IGNORECASE)
    if m2:
        h = int(m2.group(1) or 0)
        mn = int(m2.group(2) or 0)
        sc = int(float(m2.group(3) or 0))
        total = h * 3600 + mn * 60 + sc
        if total > 0:
            return total
    return None


def _with_state_lock(fn):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(LOCK_PATH, "a+", encoding="utf-8") as lf:
        _acquire_file_lock(lf)
        try:
            state = {}
            if os.path.exists(STATE_PATH):
                try:
                    with open(STATE_PATH, "r", encoding="utf-8") as rf:
                        state = json.load(rf) or {}
                except Exception:
                    state = {}
            result, modified = fn(state)
            if modified:
                tmp_p = STATE_PATH + ".tmp"
                with open(tmp_p, "w", encoding="utf-8") as wf:
                    json.dump(state, wf, ensure_ascii=False, indent=2)
                os.replace(tmp_p, STATE_PATH)
            return result
        finally:
            _release_file_lock(lf)


def _with_keys_lock(fn):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(KEYS_LOCK_PATH, "a+", encoding="utf-8") as lf:
        _acquire_file_lock(lf)
        try:
            data = {"keys": [], "active_hash": ""}
            if os.path.exists(KEYS_PATH):
                try:
                    with open(KEYS_PATH, "r", encoding="utf-8") as rf:
                        loaded = json.load(rf)
                        if isinstance(loaded, dict) and isinstance(loaded.get("keys"), list):
                            data = loaded
                except Exception:
                    pass
            result, modified = fn(data)
            if modified:
                tmp_p = KEYS_PATH + ".tmp"
                with open(tmp_p, "w", encoding="utf-8") as wf:
                    json.dump(data, wf, ensure_ascii=False, indent=2)
                os.replace(tmp_p, KEYS_PATH)
            return result
        finally:
            _release_file_lock(lf)


def _read_env_gemini_keys() -> List[str]:
    found = []
    seen = set()
    env_k = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if env_k and env_k not in seen:
        found.append(env_k)
        seen.add(env_k)
    for env_p in (os.path.join(BASE_DIR, ".env"), os.path.join(AFFILIATE_ROOT, ".env")):
        if not os.path.exists(env_p):
            continue
        try:
            with open(env_p, "r", encoding="utf-8") as f:
                for line in f:
                    s = line.strip()
                    if s.startswith("GEMINI_API_KEY=") or s.startswith("GOOGLE_API_KEY="):
                        val = s.split("=", 1)[1].strip().strip('"').strip("'")
                        if val and val not in seen:
                            found.append(val)
                            seen.add(val)
        except Exception:
            pass
    return found


def _sync_key_to_env_files(api_key: str):
    """Đồng bộ API key đang active sang os.environ, post1/.env và Affiliate/.env."""
    k = str(api_key or "").strip()
    if not k:
        return
    os.environ["GEMINI_API_KEY"] = k
    for env_p in (os.path.join(BASE_DIR, ".env"), os.path.join(AFFILIATE_ROOT, ".env")):
        try:
            lines = []
            replaced = False
            if os.path.exists(env_p):
                with open(env_p, "r", encoding="utf-8") as rf:
                    for ln in rf:
                        if ln.strip().startswith("GEMINI_API_KEY="):
                            lines.append(f"GEMINI_API_KEY={k}\n")
                            replaced = True
                        else:
                            lines.append(ln)
            if not replaced:
                lines.append(f"GEMINI_API_KEY={k}\n")
            with open(env_p, "w", encoding="utf-8") as wf:
                wf.writelines(lines)
        except Exception:
            pass


def _ensure_env_keys_in_pool_unlocked(data: dict) -> bool:
    """Đảm bảo key đang có trong .env / os.environ luôn được đăng ký vào kho key."""
    modified = False
    keys = data.setdefault("keys", [])
    existing_hashes = {item.get("key_hash") for item in keys}
    env_keys = _read_env_gemini_keys()
    for ek in env_keys:
        kh = _key_hash(ek)
        if kh not in existing_hashes:
            keys.append({
                "key": ek,
                "key_hash": kh,
                "masked": _mask_key(ek),
                "label": f"Key #{len(keys) + 1}",
                "added_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "cooldown_until": 0.0,
                "cooldown_pools": {},
                "last_error": "",
            })
            existing_hashes.add(kh)
            modified = True
    if keys and (not data.get("active_hash") or data.get("active_hash") not in existing_hashes):
        data["active_hash"] = keys[0]["key_hash"]
        modified = True
    return modified


def add_gemini_key(api_key: str, label: str = "", activate: bool = False) -> Dict[str, Any]:
    """Thêm 1 Gemini API Key vào kho lưu trữ để tái sử dụng & luân phiên."""
    k = str(api_key or "").strip()
    if not k or len(k) < 16:
        return {"success": False, "message": "API Key không hợp lệ (quá ngắn)."}
    kh = _key_hash(k)

    def _op(data: dict):
        _ensure_env_keys_in_pool_unlocked(data)
        keys = data.setdefault("keys", [])
        for it in keys:
            if it.get("key_hash") == kh:
                if label.strip():
                    it["label"] = label.strip()[:40]
                it["cooldown_until"] = 0.0
                it["cooldown_pools"] = {}
                it["last_error"] = ""
                if activate:
                    data["active_hash"] = kh
                return {"success": True, "already_exists": True, "key_hash": kh, "masked": it["masked"], "label": it["label"]}, True
        lbl = label.strip()[:40] if label.strip() else f"Key #{len(keys) + 1}"
        entry = {
            "key": k,
            "key_hash": kh,
            "masked": _mask_key(k),
            "label": lbl,
            "added_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "cooldown_until": 0.0,
            "cooldown_pools": {},
            "last_error": "",
        }
        keys.append(entry)
        if activate or not data.get("active_hash"):
            data["active_hash"] = kh
        return {"success": True, "already_exists": False, "key_hash": kh, "masked": entry["masked"], "label": lbl}, True

    res = _with_keys_lock(_op)
    if res.get("success") and activate:
        _sync_key_to_env_files(k)
    return res


def remove_gemini_key(key_hash: str) -> Dict[str, Any]:
    kh = str(key_hash or "").strip()

    def _op(data: dict):
        keys = data.setdefault("keys", [])
        new_keys = [it for it in keys if it.get("key_hash") != kh]
        if len(new_keys) == len(keys):
            return {"success": False, "message": "Không tìm thấy API key cần xóa."}, False
        data["keys"] = new_keys
        new_active_key = ""
        if data.get("active_hash") == kh:
            if new_keys:
                data["active_hash"] = new_keys[0]["key_hash"]
                new_active_key = new_keys[0]["key"]
            else:
                data["active_hash"] = ""
        return {"success": True, "new_active_key": new_active_key, "remaining_keys": len(new_keys)}, True

    res = _with_keys_lock(_op)
    if res.get("new_active_key"):
        _sync_key_to_env_files(res["new_active_key"])
    return res


def activate_gemini_key(key_hash: str) -> Dict[str, Any]:
    kh = str(key_hash or "").strip()

    def _op(data: dict):
        _ensure_env_keys_in_pool_unlocked(data)
        for it in data.get("keys", []):
            if it.get("key_hash") == kh:
                data["active_hash"] = kh
                return {"success": True, "key": it["key"], "masked": it["masked"], "label": it["label"]}, True
        return {"success": False, "message": "Không tìm thấy key trong kho."}, False

    res = _with_keys_lock(_op)
    if res.get("success") and res.get("key"):
        _sync_key_to_env_files(res["key"])
        return {"success": True, "message": f"Đã chuyển sang {res['label']} ({res['masked']})!"}
    return res


def _get_or_init_bucket(state: dict, api_key: str, model_name: str, custom_limit: Optional[int] = None) -> dict:
    day = _current_pst_day()
    kh = _key_hash(api_key)
    pool, default_lim = _model_pool_and_limit(model_name)
    bucket_id = f"{day}:{kh}:{pool}"

    old_keys = [k for k in list(state.keys()) if not k.startswith(f"{day}:")]
    for ok in old_keys:
        state.pop(ok, None)

    if bucket_id not in state or not isinstance(state[bucket_id], dict):
        state[bucket_id] = {
            "day": day,
            "key_hash": kh,
            "pool": pool,
            "limit": int(custom_limit or default_lim),
            "used": 0,
            "notified_50": False,
            "notified_15": False,
            "notified_0": False,
            "last_task": "",
            "last_model": model_name,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    elif custom_limit and custom_limit > 0:
        state[bucket_id]["limit"] = int(custom_limit)
    return state[bucket_id]


def _read_quota_state_snapshot() -> dict:
    def _op(state: dict):
        return dict(state), False
    return _with_state_lock(_op)


def _key_pool_remaining(state: dict, key_hash: str, pool: str) -> tuple:
    day = _current_pst_day()
    default_lim = DEFAULT_DAILY_LIMIT_FLASH_LITE if pool == "flash_lite" else DEFAULT_DAILY_LIMIT_FLASH
    b = state.get(f"{day}:{key_hash}:{pool}")
    if isinstance(b, dict):
        lim = max(1, int(b.get("limit", default_lim)))
        used = int(b.get("used", 0))
        return used, lim, max(0, lim - used)
    return 0, default_lim, default_lim


def _is_key_ready_for_pool(item: dict, state: dict, pool: str, now_ts: float) -> tuple:
    """Trả về (is_ready: bool, remaining: int, cooldown_left: float)."""
    kh = item.get("key_hash") or ""
    cd_global = float(item.get("cooldown_until") or 0.0)
    cd_pools = item.get("cooldown_pools") or {}
    cd_pool = float(cd_pools.get(pool) or 0.0)
    cd_eff = max(cd_global, cd_pool)
    if cd_eff > now_ts:
        return False, 0, cd_eff - now_ts
    _, _, rem = _key_pool_remaining(state, kh, pool)
    return (rem > 0), rem, 0.0


def get_active_gemini_key(model_name: str = "gemini-flash-lite-latest", fallback_env_key: str = "") -> str:
    """
    Lấy Gemini API Key sẵn sàng dùng ngay từ kho luân phiên:
    - Nếu key hiện tại còn hạn mức & không bị cooldown -> trả về ngay.
    - Nếu key hiện tại đang cooldown/hết hạn mức -> tự động xoay sang key khác còn nhiều hạn mức nhất,
      đồng bộ .env và thông báo nhẹ về máy Mac!
    - Tự động xóa cooldown của các key đã hết thời gian chờ để tái sử dụng luân phiên.
    """
    pool, _ = _model_pool_and_limit(model_name)
    state = _read_quota_state_snapshot()
    now_ts = time.time()
    rotated_notice = None

    def _op(data: dict):
        nonlocal rotated_notice
        modified = _ensure_env_keys_in_pool_unlocked(data)
        keys = data.get("keys") or []
        if not keys:
            return (fallback_env_key or ""), modified

        # Xóa cooldown đã hết hạn để tự động hồi key
        for it in keys:
            if float(it.get("cooldown_until") or 0.0) > 0 and float(it.get("cooldown_until") or 0.0) <= now_ts:
                it["cooldown_until"] = 0.0
                it["last_error"] = ""
                modified = True
            cp = it.get("cooldown_pools") or {}
            expired_ps = [pk for pk, ts in cp.items() if float(ts or 0.0) <= now_ts]
            if expired_ps:
                for pk in expired_ps:
                    cp.pop(pk, None)
                it["cooldown_pools"] = cp
                modified = True

        active_hash = data.get("active_hash") or keys[0]["key_hash"]
        active_item = next((it for it in keys if it.get("key_hash") == active_hash), keys[0])
        is_ready, _, _ = _is_key_ready_for_pool(active_item, state, pool, now_ts)
        if is_ready:
            return active_item["key"], modified

        # Tìm key khác sẵn sàng có nhiều hạn mức còn lại nhất
        best_item = None
        best_rem = -1
        for it in keys:
            if it.get("key_hash") == active_item.get("key_hash"):
                continue
            ok_r, rem_r, _ = _is_key_ready_for_pool(it, state, pool, now_ts)
            if ok_r and rem_r > best_rem:
                best_rem = rem_r
                best_item = it

        if best_item:
            data["active_hash"] = best_item["key_hash"]
            modified = True
            rotated_notice = (best_item["label"], best_item["masked"], best_rem, best_item["key"])
            return best_item["key"], modified

        return active_item["key"], modified

    chosen = _with_keys_lock(_op)
    if rotated_notice:
        lbl, masked, rem_cnt, new_k = rotated_notice
        _sync_key_to_env_files(new_k)
        print(f"🔄 [Gemini Key Pool] Tự động xoay sang {lbl} ({masked}) — còn ~{rem_cnt} lượt ({pool})!", flush=True)
        send_mac_notification(
            "🔄 Đã xoay Gemini API Key tự động",
            f"Chuyển sang {lbl} ({masked}) — còn ~{rem_cnt} lượt sẵn sàng!",
            sound="Purr",
        )
    return chosen or fallback_env_key or ""


def rotate_gemini_key_on_429(
    failed_key: str,
    model_name: str = "gemini-flash-lite-latest",
    err_str: str = "",
    task_label: str = "Gemini AI",
) -> Optional[str]:
    """
    Đánh dấu key vừa gặp 429 vào trạng thái chờ hồi (cooldown theo đúng retryDelay hoặc 00:00 PST),
    đồng thời tự động xoay sang key tiếp theo còn hạn mức trong kho.
    Trả về API key mới nếu có, hoặc None nếu TOÀN BỘ kho key đều đã hết hạn mức.
    """
    kh_fail = _key_hash(failed_key)
    pool, _ = _model_pool_and_limit(model_name)
    now_ts = time.time()
    is_daily = ("GenerateRequestsPerDay" in str(err_str)) or ("per day limit exceeded" in str(err_str).lower())
    delay_s = _parse_retry_delay_seconds(err_str)
    if delay_s and delay_s > 0:
        cd_until = now_ts + delay_s
    elif is_daily:
        cd_until = _next_pst_reset_ts()
    else:
        cd_until = now_ts + 90.0

    state = _read_quota_state_snapshot()
    rotated_info = None

    def _op(data: dict):
        nonlocal rotated_info
        _ensure_env_keys_in_pool_unlocked(data)
        keys = data.get("keys") or []
        for it in keys:
            if it.get("key_hash") == kh_fail:
                cp = it.get("cooldown_pools") or {}
                cp[pool] = max(float(cp.get(pool) or 0.0), cd_until)
                it["cooldown_pools"] = cp
                # Nếu flash_lite hết quota ngày thì khóa luôn key tới lúc hồi
                if pool == "flash_lite" and (is_daily or (delay_s and delay_s >= 600)):
                    it["cooldown_until"] = max(float(it.get("cooldown_until") or 0.0), cd_until)
                wait_lbl = _format_duration_vi(cd_until - now_ts)
                it["last_error"] = f"Hết hạn mức {pool} — hồi sau {wait_lbl}"
                break

        # Tìm key khác còn hạn mức
        best_item = None
        best_rem = -1
        for it in keys:
            if it.get("key_hash") == kh_fail:
                continue
            ok_r, rem_r, _ = _is_key_ready_for_pool(it, state, pool, now_ts)
            if ok_r and rem_r > best_rem:
                best_rem = rem_r
                best_item = it

        if best_item:
            data["active_hash"] = best_item["key_hash"]
            rotated_info = (best_item["label"], best_item["masked"], best_rem, best_item["key"])
            return best_item["key"], True
        return None, True

    new_key = _with_keys_lock(_op)
    if rotated_info:
        lbl, masked, rem_cnt, nk = rotated_info
        _sync_key_to_env_files(nk)
        print(f"🔄 [Gemini 429 Rotate] Key cũ hết quota ({task_label}) → Tự đổi sang {lbl} ({masked}, còn ~{rem_cnt} lượt)!", flush=True)
        send_mac_notification(
            "🔄 Tự động đổi Gemini API Key",
            f"Key cũ hết hạn mức ở '{task_label}' → đã chuyển sang {lbl} ({masked}) và giữ key cũ chờ hồi!",
            sound="Purr",
        )
    return new_key


def record_gemini_usage(api_key: str, model_name: str, task_label: str = "Gemini AI", notify: bool = True) -> Dict[str, Any]:
    """Ghi nhận 1 lần gọi Gemini API thành công và bắn thông báo macOS ở mốc 50% / 15% / 0%."""
    noti_to_send = []

    def _op(state: dict):
        b = _get_or_init_bucket(state, api_key, model_name)
        b["used"] = int(b.get("used", 0)) + 1
        b["last_task"] = str(task_label or "")
        b["last_model"] = str(model_name or "")
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        limit = max(1, int(b.get("limit", DEFAULT_DAILY_LIMIT_FLASH_LITE)))
        used = int(b["used"])
        remaining = max(0, limit - used)
        rem_pct = round((remaining / limit) * 100.0, 1)

        if remaining <= 0 and not b.get("notified_0"):
            b["notified_0"] = True
            b["notified_15"] = True
            b["notified_50"] = True
            noti_to_send.append((
                "🛑 HẾT HẠN MỨC GEMINI KEY (0%)!",
                f"Key {_mask_key(api_key)} đã dùng {used}/{limit} lượt ({model_name}) ở '{task_label}'. Hệ thống sẽ tự xoay sang key dự phòng nếu có!",
                "Basso",
            ))
        elif rem_pct <= 15.0 and not b.get("notified_15"):
            b["notified_15"] = True
            b["notified_50"] = True
            noti_to_send.append((
                "🟠 CẢNH BÁO: Gemini Key còn 15%!",
                f"Key {_mask_key(api_key)} còn ~{remaining}/{limit} lượt ({rem_pct}%) trên {model_name} · {task_label}.",
                "Sosumi",
            ))
        elif rem_pct <= 50.0 and not b.get("notified_50"):
            b["notified_50"] = True
            noti_to_send.append((
                "⚠️ Gemini Key còn 50% (1 nửa)",
                f"Key {_mask_key(api_key)} đã dùng {used}/{limit} lượt (còn {rem_pct}%) trên {model_name} · {task_label}.",
                "Purr",
            ))

        return {
            "used": used,
            "limit": limit,
            "remaining": remaining,
            "remaining_pct": rem_pct,
            "pool": b["pool"],
            "notified": [t[0] for t in noti_to_send],
        }, True

    res = _with_state_lock(_op)
    if notify:
        for title, body, sound in noti_to_send:
            print(f"🔔 [Gemini Quota] {title} — {body}", flush=True)
            send_mac_notification(title, body, sound=sound)
    return res


def record_gemini_429(
    api_key: str,
    model_name: str,
    task_label: str = "Gemini AI",
    err_str: str = "",
    notify: bool = True,
) -> Dict[str, Any]:
    """
    Ghi nhận lỗi 429 RESOURCE_EXHAUSTED, đánh dấu cooldown key cũ và tự động xoay sang key còn hạn mức.
    Chỉ báo lỗi dừng khi TOÀN BỘ key trong kho đều đã hết hạn mức.
    """
    noti_to_send = []
    parsed_lim = _extract_quota_value_from_error(err_str)
    is_daily = ("GenerateRequestsPerDay" in str(err_str)) or ("per day limit exceeded" in str(err_str).lower())

    def _op(state: dict):
        b = _get_or_init_bucket(state, api_key, model_name, custom_limit=parsed_lim)
        limit = max(1, int(b.get("limit", DEFAULT_DAILY_LIMIT_FLASH_LITE)))
        if is_daily or not err_str:
            b["used"] = max(int(b.get("used", 0)), limit)
        b["last_task"] = str(task_label or "")
        b["last_model"] = str(model_name or "")
        b["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return {"pool": b["pool"], "limit": limit, "used": b["used"]}, True

    res = _with_state_lock(_op)
    rotated_key = rotate_gemini_key_on_429(api_key, model_name=model_name, err_str=err_str, task_label=task_label)
    res["rotated_key"] = rotated_key
    res["rotated"] = bool(rotated_key)

    if not rotated_key and notify:
        def _mark_noti(state: dict):
            b = _get_or_init_bucket(state, api_key, model_name, custom_limit=parsed_lim)
            if not b.get("notified_0"):
                b["notified_0"] = True
                b["notified_15"] = True
                b["notified_50"] = True
                noti_to_send.append((
                    "🛑 HẾT HẠN MỨC TẤT CẢ GEMINI KEY (429)!",
                    f"Toàn bộ key trong kho đều hết quota ở '{task_label}' ({model_name}). Vui lòng thêm API Key mới hoặc đợi key cũ hồi!",
                    "Basso",
                ))
            return True, True

        _with_state_lock(_mark_noti)
        for title, body, sound in noti_to_send:
            print(f"🔔 [Gemini Quota 429] {title} — {body}", flush=True)
            send_mac_notification(title, body, sound=sound)
    return res


def get_gemini_quota_summary(api_key: str) -> Dict[str, Any]:
    """Đọc nhanh trạng thái quota trong ngày hiện tại cho 1 API key."""
    state = _read_quota_state_snapshot()
    kh = _key_hash(api_key)
    out = {}
    for pool in ("flash_lite", "flash_std"):
        u, l, r = _key_pool_remaining(state, kh, pool)
        out[pool] = {
            "used": u,
            "limit": l,
            "remaining": r,
            "remaining_pct": round((r / max(1, l)) * 100.0, 1),
        }
    return out


def get_pool_quota_status() -> Dict[str, Any]:
    """Trả về toàn bộ trạng thái kho Gemini API Key + tổng hạn mức còn lại để hiển thị trên thanh tiêu đề Dashboard."""
    state = _read_quota_state_snapshot()
    now_ts = time.time()
    reset_sec = max(0, int(_next_pst_reset_ts() - now_ts))

    def _op(data: dict):
        modified = _ensure_env_keys_in_pool_unlocked(data)
        keys = data.get("keys") or []
        for it in keys:
            if float(it.get("cooldown_until") or 0.0) > 0 and float(it.get("cooldown_until") or 0.0) <= now_ts:
                it["cooldown_until"] = 0.0
                it["last_error"] = ""
                modified = True
            cp = it.get("cooldown_pools") or {}
            expired = [pk for pk, ts in cp.items() if float(ts or 0.0) <= now_ts]
            if expired:
                for pk in expired:
                    cp.pop(pk, None)
                it["cooldown_pools"] = cp
                modified = True
        return json.loads(json.dumps(data, ensure_ascii=False)), modified

    pool_data = _with_keys_lock(_op)
    keys = pool_data.get("keys") or []
    active_hash = pool_data.get("active_hash") or (keys[0]["key_hash"] if keys else "")

    tot_lite_used = tot_lite_lim = tot_lite_rem = 0
    tot_std_used = tot_std_lim = tot_std_rem = 0
    ready_keys = 0
    cooldown_keys = 0
    key_rows = []
    active_row = None

    for it in keys:
        kh = it.get("key_hash") or ""
        lu, ll, lr = _key_pool_remaining(state, kh, "flash_lite")
        su, sl, sr = _key_pool_remaining(state, kh, "flash_std")
        ok_lite, _, cd_lite = _is_key_ready_for_pool(it, state, "flash_lite", now_ts)
        ok_std, _, cd_std = _is_key_ready_for_pool(it, state, "flash_std", now_ts)

        if cd_lite > 0:
            lr = 0
        if cd_std > 0:
            sr = 0

        tot_lite_used += lu
        tot_lite_lim += ll
        tot_lite_rem += lr
        tot_std_used += su
        tot_std_lim += sl
        tot_std_rem += sr

        if ok_lite or ok_std:
            st_str = "ready"
            ready_keys += 1
            cd_left = 0
        elif max(cd_lite, cd_std) > 0:
            st_str = "cooldown"
            cooldown_keys += 1
            cd_left = int(cd_lite if cd_lite > 0 else cd_std)
        else:
            st_str = "exhausted"
            cooldown_keys += 1
            cd_left = reset_sec

        row = {
            "key_hash": kh,
            "masked": it.get("masked") or _mask_key(it.get("key") or ""),
            "label": it.get("label") or "Key",
            "active": (kh == active_hash),
            "status": st_str,
            "cooldown_left_sec": cd_left,
            "cooldown_left_label": _format_duration_vi(cd_left) if cd_left > 0 else "",
            "last_error": it.get("last_error") or "",
            "added_at": it.get("added_at") or "",
            "flash_lite": {"used": lu, "limit": ll, "remaining": lr, "remaining_pct": round((lr / max(1, ll)) * 100.0, 1)},
            "flash_std": {"used": su, "limit": sl, "remaining": sr, "remaining_pct": round((sr / max(1, sl)) * 100.0, 1)},
        }
        key_rows.append(row)
        if row["active"]:
            active_row = row

    return {
        "pst_day": _current_pst_day(),
        "reset_in_sec": reset_sec,
        "reset_in_label": f"{_format_duration_vi(reset_sec)} (15:00 VN)",
        "total_keys": len(key_rows),
        "ready_keys": ready_keys,
        "cooldown_keys": cooldown_keys,
        "active_key_hash": active_hash,
        "active_key_masked": active_row["masked"] if active_row else "(chưa có)",
        "active_key_label": active_row["label"] if active_row else "",
        "flash_lite": {
            "used": tot_lite_used,
            "limit": tot_lite_lim,
            "remaining": tot_lite_rem,
            "remaining_pct": round((tot_lite_rem / max(1, tot_lite_lim)) * 100.0, 1) if tot_lite_lim else 0.0,
        },
        "flash_std": {
            "used": tot_std_used,
            "limit": tot_std_lim,
            "remaining": tot_std_rem,
            "remaining_pct": round((tot_std_rem / max(1, tot_std_lim)) * 100.0, 1) if tot_std_lim else 0.0,
        },
        "keys": key_rows,
    }


def test_gemini_key_by_hash(key_hash: str) -> Dict[str, Any]:
    """Kiểm tra sống 1 key trong kho bằng 1 request siêu nhẹ tới Gemini API; tự gỡ cooldown nếu key đã hồi."""
    kh = str(key_hash or "").strip()

    def _get(data: dict):
        for it in data.get("keys", []):
            if it.get("key_hash") == kh:
                return dict(it), False
        return None, False

    item = _with_keys_lock(_get)
    if not item or not item.get("key"):
        return {"success": False, "ok": False, "message": "Không tìm thấy API Key trong kho."}

    api_key = item["key"]
    try:
        import requests as _req
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-lite-latest:generateContent?key={api_key}"
        r = _req.post(
            url,
            json={"contents": [{"parts": [{"text": "ok"}]}], "generationConfig": {"maxOutputTokens": 4}},
            timeout=15,
        )
        if r.status_code == 200:
            def _clear(data: dict):
                for it in data.get("keys", []):
                    if it.get("key_hash") == kh:
                        it["cooldown_until"] = 0.0
                        it["cooldown_pools"] = {}
                        it["last_error"] = ""
                        break
                return True, True
            _with_keys_lock(_clear)
            return {"success": True, "ok": True, "message": f"✅ {item['label']} ({item['masked']}) hoạt động tốt, sẵn sàng sử dụng!"}
        err_txt = r.text[:350]
        if r.status_code == 429 or "RESOURCE_EXHAUSTED" in err_txt:
            delay_s = _parse_retry_delay_seconds(err_txt) or int(_next_pst_reset_ts() - time.time())
            cd_until = time.time() + max(60, delay_s)
            def _mark_cd(data: dict):
                for it in data.get("keys", []):
                    if it.get("key_hash") == kh:
                        it["cooldown_until"] = cd_until
                        it.setdefault("cooldown_pools", {})["flash_lite"] = cd_until
                        it["last_error"] = f"Hết hạn mức — hồi sau {_format_duration_vi(delay_s)}"
                        break
                return True, True
            _with_keys_lock(_mark_cd)
            return {"success": True, "ok": False, "message": f"⏳ {item['label']} đang hết hạn mức (hồi sau {_format_duration_vi(delay_s)})."}
        return {"success": True, "ok": False, "message": f"❌ HTTP {r.status_code}: {err_txt[:140]}"}
    except Exception as e:
        return {"success": False, "ok": False, "message": f"❌ Lỗi kết nối: {e}"}
