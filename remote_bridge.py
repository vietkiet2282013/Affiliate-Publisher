# -*- coding: utf-8 -*-
"""
remote_bridge.py
Cau noi giua may Mac (Dashboard chính) va Windows AdsPower Worker (192.168.1.3:5000).

Nguyen tac hoat dong:
- API platforms (Facebook API, YouTube API, Instagram API, Threads API) va Zalo Native (Mac Safari/Chrome/Firefox/Edge):
  Chay truc tiep tren Mac (giu nguyen token OAuth, refresh token, analytics_cache, YouTube quota).
- AdsPower platforms (Threads AdsPower, Instagram AdsPower, TikTok Studio Draft, Facebook/YouTube AdsPower, Zalo AdsPower, hoac Dang thu cong AdsPower):
  Khi nut gat UI chon Windows -> Truyen video sang Windows AdsPower Worker -> Worker mo dung AdsPower shortcut/profile ben Windows de dang -> Stream log thoi gian thuc ve Mac.
"""

import os
import re
import sys
import time
import json
import uuid
import socket
import base64
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import OrderedDict
from typing import Dict, Any, Optional, List, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_parent_cand = os.path.dirname(BASE_DIR.rstrip("/\\"))
if os.path.exists(os.path.join(_parent_cand, "Affiliate")):
    AFFILIATE_ROOT = os.path.join(_parent_cand, "Affiliate")
elif os.path.exists(r"C:\Affiliate"):
    AFFILIATE_ROOT = r"C:\Affiliate"
else:
    AFFILIATE_ROOT = _parent_cand

WINDOWS_BRIDGE_CFG_PATH = os.path.join(BASE_DIR, "POST", "config", "windows_bridge_config.json")


def _load_saved_windows_endpoint() -> Tuple[str, int]:
    default_ip = os.environ.get("WINDOWS_BRIDGE_IP", "192.168.1.3")
    default_port = int(os.environ.get("WINDOWS_BRIDGE_PORT", "5000"))
    try:
        if os.path.exists(WINDOWS_BRIDGE_CFG_PATH):
            with open(WINDOWS_BRIDGE_CFG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            if isinstance(cfg, dict):
                ip = str(cfg.get("windows_ip") or "").strip()
                port = int(cfg.get("windows_port") or default_port)
                if ip:
                    return ip, port
    except Exception:
        pass
    return default_ip, default_port


WINDOWS_IP, WINDOWS_PORT = _load_saved_windows_endpoint()
WINDOWS_BASE_URL = f"http://{WINDOWS_IP}:{WINDOWS_PORT}"
_LAST_AUTO_DISCOVER_TS = 0.0
_AUTO_DISCOVER_COOLDOWN_SEC = 15.0

# 3 kenh nay dung Trinh duyet Native tren Mac cho Zalo (Chrome/Firefox/Edge via osascript), KHONG dung AdsPower
ZALO_MAC_NATIVE_CHANNELS = {"review_that_viec_that", "noi_that_dung_that", "dung_roi_moi_noi"}


def set_windows_ip(new_ip: str, new_port: Optional[int] = None) -> Tuple[str, int]:
    """Cap nhat va luu IP/Port may Windows xuong file config de giu ben vung qua cac lan khoi dong."""
    global WINDOWS_IP, WINDOWS_PORT, WINDOWS_BASE_URL
    clean_ip = str(new_ip or "").strip().replace("http://", "").replace("https://", "").split("/")[0].split(":")[0].strip()
    if not clean_ip:
        return WINDOWS_IP, WINDOWS_PORT
    WINDOWS_IP = clean_ip
    if new_port is not None:
        WINDOWS_PORT = int(new_port)
    WINDOWS_BASE_URL = f"http://{WINDOWS_IP}:{WINDOWS_PORT}"
    try:
        os.makedirs(os.path.dirname(WINDOWS_BRIDGE_CFG_PATH), exist_ok=True)
        with open(WINDOWS_BRIDGE_CFG_PATH, "w", encoding="utf-8") as f:
            json.dump({"windows_ip": WINDOWS_IP, "windows_port": WINDOWS_PORT, "updated_at": int(time.time())}, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return WINDOWS_IP, WINDOWS_PORT


def _get_local_lan_prefixes() -> List[str]:
    prefixes = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.3)
        s.connect(("8.8.8.8", 80))
        local_ip = s.getsockname()[0]
        s.close()
        parts = local_ip.split(".")
        if len(parts) == 4:
            prefixes.append(".".join(parts[:3]) + ".")
    except Exception:
        pass
    for pfx in ("192.168.1.", "192.168.0."):
        if pfx not in prefixes:
            prefixes.append(pfx)
    return prefixes[:2]


def discover_windows_ip_in_lan(port: Optional[int] = None, timeout: float = 0.45) -> Optional[Dict[str, Any]]:
    """Quet nhanh mang LAN (~1-2s) tim may Windows dang chay cong 5000."""
    target_port = int(port or WINDOWS_PORT)
    prefixes = _get_local_lan_prefixes()
    candidates = []
    for pfx in prefixes:
        for i in range(1, 255):
            candidates.append(f"{pfx}{i}")

    def _probe(ip: str):
        try:
            r = requests.get(f"http://{ip}:{target_port}/api/ping_windows", timeout=timeout)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, dict) and (data.get("machine") == "windows" or data.get("os") == "win32"):
                    return {
                        "online": True,
                        "ip": ip,
                        "port": target_port,
                        "mode": data.get("mode", "worker"),
                        "adspower_ports_online": data.get("adspower_ports_online", []),
                        "data": data,
                    }
        except Exception:
            pass
        return None

    with ThreadPoolExecutor(max_workers=64) as pool:
        futures = [pool.submit(_probe, ip) for ip in candidates]
        for fut in as_completed(futures):
            res = fut.result()
            if res and res.get("online"):
                set_windows_ip(res["ip"], target_port)
                return res
    return None


def check_windows_connection(timeout: float = 1.5, auto_discover: bool = False) -> Dict[str, Any]:
    """Kiem tra Windows AdsPower Worker co online va san sang nhan task hay khong."""
    global _LAST_AUTO_DISCOVER_TS
    try:
        r = requests.get(f"{WINDOWS_BASE_URL}/api/ping_windows", timeout=timeout)
        if r.status_code == 200:
            data = r.json()
            return {
                "online": True,
                "ip": WINDOWS_IP,
                "port": WINDOWS_PORT,
                "mode": data.get("mode", "worker"),
                "adspower_ports_online": data.get("adspower_ports_online", []),
                "data": data
            }
    except Exception as e:
        if auto_discover and sys.platform != "win32":
            now = time.time()
            if now - _LAST_AUTO_DISCOVER_TS >= _AUTO_DISCOVER_COOLDOWN_SEC:
                _LAST_AUTO_DISCOVER_TS = now
                found = discover_windows_ip_in_lan(WINDOWS_PORT, timeout=0.45)
                if found:
                    found["auto_discovered"] = True
                    return found
        return {"online": False, "ip": WINDOWS_IP, "port": WINDOWS_PORT, "error": str(e)}
    return {"online": False, "ip": WINDOWS_IP, "port": WINDOWS_PORT}


def split_platforms_by_execution_host(
    brand_key: str,
    platforms: List[str],
    upload_modes: Dict[str, str],
    threads_mode: str,
    ig_threads_deferred: bool = False,
    is_manual: bool = False
) -> Tuple[List[str], List[str]]:
    """
    Phan loai danh sach nen tang thanh:
    - mac_local_platforms: Chay tren Mac (API platforms, Mac Native Zalo, hoac luu queue hen gio).
    - win_adspower_platforms: Chay tren AdsPower Windows.
    """
    if is_manual:
        return [], list(platforms or [])

    mac_plats = []
    win_plats = []
    bk_norm = str(brand_key or "").lower().strip()

    for p in (platforms or []):
        if p == "tiktok":
            tk_mode = str((upload_modes or {}).get("tiktok") or "adspower").lower().strip()
            if tk_mode in ("native", "local", "mac", "default"):
                mac_plats.append(p)
            else:
                win_plats.append(p)
        elif p in ("zalo", "zalovideo"):
            default_z = "native" if bk_norm in ZALO_MAC_NATIVE_CHANNELS else "adspower"
            z_mode = str((upload_modes or {}).get("zalo") or default_z).lower().strip()
            if z_mode == "adspower":
                win_plats.append(p)
            else:
                mac_plats.append(p)
        elif p == "threads":
            if ig_threads_deferred:
                mac_plats.append(p)
            elif (threads_mode or "adspower") == "adspower":
                win_plats.append(p)
            else:
                mac_plats.append(p)
        elif p == "instagram":
            if ig_threads_deferred:
                mac_plats.append(p)
            elif upload_modes.get("instagram") == "adspower":
                win_plats.append(p)
            else:
                mac_plats.append(p)
        elif p in ("facebook", "youtube"):
            if upload_modes.get(p) == "adspower":
                win_plats.append(p)
            else:
                mac_plats.append(p)
        else:
            mac_plats.append(p)

    return mac_plats, win_plats


def transfer_file_fast(local_filepath: str, task_subdir: str, log_cb=None) -> Optional[str]:
    """
    Truyen file sang Windows AdsPower Worker bang binary stream (64KB chunk, nhanh va it ton RAM).
    """
    if not local_filepath or not os.path.exists(local_filepath):
        if log_cb:
            log_cb(f"⚠️ [Transfer] Không tìm thấy file nguồn: {local_filepath}")
        return None

    filename = os.path.basename(local_filepath)
    file_size = os.path.getsize(local_filepath)
    file_size_mb = file_size / (1024 * 1024)

    if log_cb:
        log_cb(f"  📤 Đang chuyển '{filename}' ({file_size_mb:.2f} MB) sang Windows ({WINDOWS_IP})...")

    t_start = time.time()
    fn_b64 = base64.b64encode(filename.encode("utf-8")).decode("ascii")
    headers = {
        "Content-Type": "application/octet-stream",
        "Content-Length": str(file_size),
        "X-Filename-B64": fn_b64,
        "X-Task-Subdir": task_subdir,
    }

    try:
        with open(local_filepath, "rb") as f_stream:
            r = requests.post(
                f"{WINDOWS_BASE_URL}/api/remote_receive_file",
                data=f_stream,
                headers=headers,
                timeout=180
            )
        if r.status_code == 200 and r.json().get("success"):
            saved_path = r.json().get("saved_path")
            elapsed = max(0.01, time.time() - t_start)
            speed = file_size_mb / elapsed
            if log_cb:
                log_cb(f"  ✅ Đã chuyển xong '{filename}' trong {elapsed:.1f}s ({speed:.1f} MB/s)")
            return saved_path
        msg = r.json().get("message") if r.headers.get("Content-Type", "").startswith("application/json") else r.text[:200]
        if log_cb:
            log_cb(f"  ❌ [Transfer] Windows báo lỗi: {msg}")
        return None
    except Exception as e:
        if log_cb:
            log_cb(f"  💥 [Transfer] Lỗi gửi file sang Windows: {e}")
        return None


def execute_adspower_platforms_on_windows(
    task_id: str,
    task: Dict[str, Any],
    cancelled_tasks: set,
    brand_key: str,
    brand_name: str,
    adspower_id: str,
    mac_video_path: str,
    title: str,
    caption: str,
    win_platforms: List[str],
    comments_map: Dict[str, List[str]],
    expected_usernames: Dict[str, Optional[str]],
    youtube_tags: List[str],
    privacy: str = "public",
    is_manual: bool = False,
    tiktok_as_draft: bool = False,
    schedule_time: Optional[str] = None,
    caption_map: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """
    Gui cac nen tang dung AdsPower sang Windows AdsPower Worker de chay,
    dong bo log thoi gian thuc ve Mac va tra ve {results, successful_platforms, failed_platforms}.
    """
    def log(msg: str):
        task["logs"].append(str(msg))

    if not win_platforms:
        return {"results": {}, "successful_platforms": [], "failed_platforms": []}

    log(f"🪟 [AdsPower Windows] Đang kết nối máy Windows ({WINDOWS_IP}:{WINDOWS_PORT}) cho: {', '.join(win_platforms).upper()}...")

    # 1. Ping kiem tra Windows Worker
    win_status = check_windows_connection(timeout=2.5)
    if not win_status.get("online"):
        err = f"Không thể kết nối tới Windows AdsPower Worker ({WINDOWS_IP}:{WINDOWS_PORT}). Hãy bật CHAY_ADSPOWER_WORKER_WIN.bat trên máy Windows!"
        log(f"❌ {err}")
        return {
            "results": {p.capitalize(): f"Thất bại: {err}" for p in win_platforms},
            "successful_platforms": [],
            "failed_platforms": list(win_platforms),
        }

    # 2. Tao thu muc tam tren Windows & truyen file
    remote_task_dir = f"task_{task_id}_{uuid.uuid4().hex[:6]}"
    task["progress_detail"] = "Đang chuyển video sang AdsPower Windows..."

    win_video_path = transfer_file_fast(mac_video_path, remote_task_dir, log_cb=log)
    if not win_video_path:
        err = "Không thể chuyển file video sang máy Windows!"
        return {
            "results": {p.capitalize(): f"Thất bại: {err}" for p in win_platforms},
            "successful_platforms": [],
            "failed_platforms": list(win_platforms),
        }

    # Neu co Zalo (cho kenh khong dung native Mac), chuyen them file CSV & product_*.jpg
    if any(p in ("zalo", "zalovideo") for p in win_platforms) and os.path.exists(mac_video_path):
        v_dir = os.path.dirname(os.path.abspath(mac_video_path))
        for fn in os.listdir(v_dir):
            fl = fn.lower()
            if fl.endswith(".csv") or (fl.startswith("product_") and fl.endswith((".jpg", ".jpeg", ".png", ".webp"))):
                transfer_file_fast(os.path.join(v_dir, fn), remote_task_dir, log_cb=None)

    # 3. Kich hoat worker tren Windows
    worker_payload = {
        "remote_task_dir": remote_task_dir,
        "video_path": win_video_path,
        "brand_key": brand_key,
        "brand_name": brand_name,
        "adspower_id": adspower_id,
        "title": title,
        "caption": caption,
        "caption_map": caption_map or {},
        "platforms": win_platforms,
        "youtube_tags": youtube_tags,
        "comments_map": comments_map,
        "expected_usernames": expected_usernames,
        "privacy": privacy,
        "is_manual": is_manual,
        "tiktok_as_draft": tiktok_as_draft,
        "schedule_time": schedule_time,
    }

    try:
        r_start = requests.post(f"{WINDOWS_BASE_URL}/api/worker_start_adspower_upload", json=worker_payload, timeout=15)
        if r_start.status_code != 200 or not r_start.json().get("success"):
            err = f"Windows Worker từ chối khởi động: {r_start.text[:250]}"
            log(f"❌ {err}")
            return {
                "results": {p.capitalize(): f"Thất bại: {err}" for p in win_platforms},
                "successful_platforms": [],
                "failed_platforms": list(win_platforms),
            }
        remote_task_id = r_start.json()["task_id"]
        log(f"🔗 [AdsPower Windows] Đã tạo tác vụ #{remote_task_id} trên Windows. Đang nhận tiến trình trực tiếp...")
    except Exception as e:
        err = f"Lỗi gọi Windows Worker API: {e}"
        log(f"💥 {err}")
        return {
            "results": {p.capitalize(): f"Thất bại: {err}" for p in win_platforms},
            "successful_platforms": [],
            "failed_platforms": list(win_platforms),
        }

    # 4. Polling log & tien trinh tu Windows Worker ve Mac
    seen_log_count = 0
    consecutive_errors = 0
    final_results = {}
    final_succ = []
    final_fail = []

    while True:
        if task_id in cancelled_tasks:
            try:
                requests.post(f"{WINDOWS_BASE_URL}/api/worker_cancel_task/{remote_task_id}", timeout=3)
            except Exception:
                pass
            log("🛑 Đã gửi lệnh hủy tới AdsPower Windows!")
            break

        try:
            r_st = requests.get(f"{WINDOWS_BASE_URL}/api/worker_task_status/{remote_task_id}", timeout=6)
            if r_st.status_code == 200:
                consecutive_errors = 0
                t_obj = (r_st.json().get("task") or {})
                r_logs = t_obj.get("logs", [])
                if len(r_logs) > seen_log_count:
                    for nl in r_logs[seen_log_count:]:
                        task["logs"].append(nl)
                    seen_log_count = len(r_logs)

                if t_obj.get("progress") is not None:
                    task["progress"] = max(task.get("progress", 0), int(t_obj["progress"]))
                if t_obj.get("progress_detail"):
                    task["progress_detail"] = t_obj["progress_detail"]
                if t_obj.get("current_platform"):
                    task["current_platform"] = t_obj["current_platform"]

                r_status_str = t_obj.get("status", "RUNNING")
                if r_status_str in ("COMPLETED", "FAILED", "CANCELLED"):
                    final_results = dict(t_obj.get("results") or {})
                    final_succ = list(OrderedDict.fromkeys(t_obj.get("successful_platforms") or []))
                    final_fail = [p for p in OrderedDict.fromkeys(t_obj.get("failed_platforms") or []) if p not in final_succ]
                    for p in win_platforms:
                        if p not in final_succ and p not in final_fail and r_status_str != "COMPLETED":
                            final_fail.append(p)
                    break
            else:
                consecutive_errors += 1
        except Exception as _poll_e:
            consecutive_errors += 1
            if consecutive_errors > 45:
                err = f"Mất kết nối tới Windows AdsPower Worker khi đang đăng: {_poll_e}"
                log(f"⚠️ {err}")
                final_fail = list(win_platforms)
                final_results = {p.capitalize(): f"Thất bại: {err}" for p in win_platforms}
                break

        time.sleep(1.2)

    return {
        "results": final_results,
        "successful_platforms": final_succ,
        "failed_platforms": final_fail,
    }


def register_remote_bridge_routes(app):
    """Dang ky route /api/windows_bridge_status va fallback receiver cho Mac Flask."""
    from flask import request, jsonify

    existing_rules = {r.rule for r in app.url_map.iter_rules()}
    if "/api/ping_windows" not in existing_rules:
        @app.route("/api/ping_windows", methods=["GET"])
        def ping_windows():
            return jsonify({
                "success": True,
                "machine": "windows" if sys.platform == "win32" else "mac",
                "os": sys.platform,
                "status": "online",
                "time": time.time()
            })

    if "/api/windows_bridge_status" not in existing_rules:
        @app.route("/api/windows_bridge_status", methods=["GET"])
        def windows_bridge_status():
            auto_disc = request.args.get("auto_discover", "1") != "0"
            status = check_windows_connection(timeout=1.5, auto_discover=auto_disc)
            return jsonify(status)

    if "/api/windows_bridge_ip" not in existing_rules:
        @app.route("/api/windows_bridge_ip", methods=["POST"])
        def windows_bridge_ip():
            payload = request.get_json(silent=True) or request.json or {}
            new_ip = str(payload.get("ip") or "").strip()
            new_port = payload.get("port")
            if not new_ip:
                return jsonify({"success": False, "message": "Vui lòng nhập địa chỉ IP máy Windows!"}), 400
            clean_ip, clean_port = set_windows_ip(new_ip, int(new_port) if new_port else None)
            status = check_windows_connection(timeout=2.0, auto_discover=False)
            status["success"] = True
            status["ip"] = clean_ip
            status["port"] = clean_port
            return jsonify(status)

    if "/api/windows_bridge_discover" not in existing_rules:
        @app.route("/api/windows_bridge_discover", methods=["POST"])
        def windows_bridge_discover():
            found = discover_windows_ip_in_lan(WINDOWS_PORT, timeout=0.5)
            if found:
                found["success"] = True
                found["found"] = True
                return jsonify(found)
            return jsonify({
                "success": True,
                "found": False,
                "online": False,
                "ip": WINDOWS_IP,
                "port": WINDOWS_PORT,
                "message": f"Không tìm thấy máy Windows nào đang bật cổng {WINDOWS_PORT} trong mạng LAN!"
            })


def _load_brands_map_for_open() -> Dict[str, Any]:
    for cand in (
        os.path.join(BASE_DIR, "POST", "config", "brands.json"),
        os.path.join(BASE_DIR, "config", "brands.json"),
        os.path.join(AFFILIATE_ROOT, "post1", "POST", "config", "brands.json"),
    ):
        if os.path.exists(cand):
            try:
                with open(cand, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
    return {}


def _open_tab_via_cdp(debug_port: int, url: str) -> bool:
    """Mở tab mới trong trình duyệt Chromium đang chạy qua CDP HTTP (mã hóa full URL để giữ nguyên tham số &lc=)."""
    import urllib.parse
    encoded_url = urllib.parse.quote(url, safe="")
    endpoint = f"http://127.0.0.1:{debug_port}/json/new?{encoded_url}"
    for method in ("PUT", "GET"):
        try:
            r = requests.request(method, endpoint, timeout=6)
            if r.status_code == 200:
                return True
        except Exception:
            pass
    # Fallback Playwright CDP nếu /json/new bị chặn
    try:
        from playwright.sync_api import sync_playwright
        p = sync_playwright().start()
        try:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{debug_port}")
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            pg = ctx.new_page()
            try:
                pg.goto(url, wait_until="domcontentloaded", timeout=15000)
            except Exception:
                pass
            browser.close()
            return True
        finally:
            p.stop()
    except Exception:
        return False


def open_adspower_urls_by_profile(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Mở toàn bộ danh sách URL video cần rep comment vào ĐÚNG profile AdsPower của từng kênh (hiển thị trực tiếp, không headless).
    """
    import threading
    from concurrent.futures import ThreadPoolExecutor

    farm_dir = os.path.join(BASE_DIR, "farm_automation")
    for p in (BASE_DIR, farm_dir):
        if os.path.exists(p) and p not in sys.path:
            sys.path.insert(0, p)

    from open_all_adspower_profiles import (
        INSTANCES,
        load_custom_keys,
        extract_dynamic_token,
        is_instance_running,
        ensure_instance_running,
    )

    brands = _load_brands_map_for_open()
    grouped: Dict[str, Dict[str, Any]] = {}
    unmapped = []

    for it in (items or []):
        b_key = str(it.get("brand_key") or "").strip()
        url = str(it.get("url") or it.get("video_url") or "").strip()
        if not url:
            continue
        b_cfg = brands.get(b_key, {})
        adspower_id = str(it.get("adspower_id") or b_cfg.get("adspower_id") or b_cfg.get("adspower_profile_id") or "").strip()
        b_name = str(it.get("brand_name") or b_cfg.get("name") or b_key or "YouTube").strip()
        if not adspower_id:
            unmapped.append({"brand_key": b_key, "brand_name": b_name, "url": url})
            continue
        grp = grouped.setdefault(adspower_id, {
            "adspower_id": adspower_id,
            "brand_names": [],
            "urls": [],
            "seen_urls": set(),
        })
        if b_name and b_name not in grp["brand_names"]:
            grp["brand_names"].append(b_name)
        if url not in grp["seen_urls"]:
            grp["seen_urls"].add(url)
            grp["urls"].append({
                "url": url,
                "comment_id": str(it.get("comment_id") or "").strip(),
                "video_id": str(it.get("video_id") or "").strip(),
                "brand_name": b_name,
            })

    if not grouped:
        return {
            "success": False,
            "message": "Không tìm thấy kênh nào có cấu hình adspower_id hợp lệ để mở.",
            "opened_tabs": 0,
            "skipped_existing": 0,
            "total_profiles": 0,
            "details": [],
            "unmapped": unmapped,
        }

    custom_keys = load_custom_keys()
    inst_locks: Dict[str, threading.Lock] = {}
    inst_locks_guard = threading.Lock()

    def _get_inst_lock(key_name: str) -> threading.Lock:
        with inst_locks_guard:
            if key_name not in inst_locks:
                inst_locks[key_name] = threading.Lock()
            return inst_locks[key_name]

    def _open_for_profile(grp: Dict[str, Any]) -> Dict[str, Any]:
        pid = grp["adspower_id"]
        brand_label = ", ".join(grp["brand_names"]) or pid
        url_items = grp["urls"]

        target_inst = next((inst for inst in INSTANCES if pid in inst.get("profiles", [])), None)
        if not target_inst:
            return {
                "adspower_id": pid,
                "brand_names": grp["brand_names"],
                "instance": None,
                "opened": 0,
                "skipped": 0,
                "total": len(url_items),
                "error": f"Không tìm thấy profile {pid} trong danh sách Nick AdsPower",
            }

        inst_key = str(target_inst.get("key") or target_inst.get("name") or pid)
        with _get_inst_lock(inst_key):
            alive, port = is_instance_running(target_inst)
            if not alive:
                ok, port = ensure_instance_running(target_inst)
                if not ok or not port:
                    return {
                        "adspower_id": pid,
                        "brand_names": grp["brand_names"],
                        "instance": target_inst.get("name"),
                        "opened": 0,
                        "skipped": 0,
                        "total": len(url_items),
                        "error": f"Không thể khởi chạy App AdsPower {target_inst.get('name')}",
                    }

            tok = extract_dynamic_token(target_inst) or target_inst.get("token", "")
            ak = custom_keys.get(target_inst.get("key", ""), "")
            headers = {}
            if tok:
                headers["login-token"] = tok
            if ak:
                headers["api-key"] = ak
            base_url = f"http://127.0.0.1:{port}"

            debug_port = None
            try:
                r_act = requests.get(f"{base_url}/api/v1/browser/active", params={"user_id": pid}, headers=headers, timeout=4).json()
                if r_act.get("code") == 0 and r_act.get("data", {}).get("status") == "Active":
                    debug_port = r_act["data"].get("debug_port")
            except Exception:
                pass

            if not debug_port:
                start_res = None
                for _attempt in range(3):
                    try:
                        # Mở hiển thị bình thường (không headless) để user trực tiếp rep comment
                        r_st = requests.get(
                            f"{base_url}/api/v1/browser/start",
                            params={"user_id": pid, "open_tabs": 1},
                            headers=headers,
                            timeout=30,
                        ).json()
                        start_res = r_st
                        if r_st.get("code") == 0:
                            d = r_st.get("data") or {}
                            debug_port = d.get("debug_port")
                            if not debug_port:
                                ws_str = str((d.get("ws") or {}).get("selenium") or (d.get("ws") or {}).get("puppeteer") or "")
                                m_p = re.search(r":(\d+)", ws_str)
                                if m_p:
                                    debug_port = int(m_p.group(1))
                            break
                        if "too many request" in str(r_st.get("msg") or "").lower():
                            time.sleep(1.5)
                            continue
                        break
                    except Exception:
                        time.sleep(1.2)

                if not debug_port:
                    err_msg = (start_res or {}).get("msg") if isinstance(start_res, dict) else "Không lấy được debug_port"
                    return {
                        "adspower_id": pid,
                        "brand_names": grp["brand_names"],
                        "instance": target_inst.get("name"),
                        "opened": 0,
                        "skipped": 0,
                        "total": len(url_items),
                        "error": f"Không mở được profile {pid} ({brand_label}): {err_msg}",
                    }

                # Chờ CDP sẵn sàng
                for _ in range(16):
                    try:
                        if requests.get(f"http://127.0.0.1:{debug_port}/json/version", timeout=1).status_code == 200:
                            break
                    except Exception:
                        pass
                    time.sleep(0.5)

        debug_port = int(debug_port)
        existing_tabs = []
        try:
            existing_tabs = requests.get(f"http://127.0.0.1:{debug_port}/json/list", timeout=4).json()
            if not isinstance(existing_tabs, list):
                existing_tabs = []
        except Exception:
            existing_tabs = []

        opened = 0
        skipped = 0
        failed_urls = 0
        for u_obj in url_items:
            u = u_obj["url"]
            cid = u_obj["comment_id"]
            u_norm = u.rstrip("/")
            vid_id = u_obj["video_id"]
            matched_tab = None
            for tb in existing_tabs:
                tb_url = str(tb.get("url") or "")
                tb_norm = tb_url.rstrip("/")
                if (cid and cid in tb_url) or (tb_norm == u_norm) or ("instagram.com" in u_norm and vid_id and vid_id in tb_url):
                    matched_tab = tb
                    break
            if matched_tab:
                skipped += 1
                try:
                    tid = matched_tab.get("id")
                    if tid:
                        requests.get(f"http://127.0.0.1:{debug_port}/json/activate/{tid}", timeout=2)
                except Exception:
                    pass
                continue
            if _open_tab_via_cdp(debug_port, u):
                opened += 1
                time.sleep(0.15)
            else:
                failed_urls += 1

        return {
            "adspower_id": pid,
            "brand_names": grp["brand_names"],
            "instance": target_inst.get("name"),
            "opened": opened,
            "skipped": skipped,
            "failed": failed_urls,
            "total": len(url_items),
            "error": f"Không mở được {failed_urls} tab" if failed_urls else None,
        }

    details = []
    with ThreadPoolExecutor(max_workers=min(6, max(1, len(grouped)))) as pool:
        futs = [pool.submit(_open_for_profile, g) for g in grouped.values()]
        for fut in futs:
            details.append(fut.result())

    total_opened = sum(d.get("opened", 0) for d in details)
    total_skipped = sum(d.get("skipped", 0) for d in details)
    errors = [d for d in details if d.get("error")]
    machine_label = "Windows (192.168.1.3)" if sys.platform == "win32" else "Mac (Cục bộ)"
    return {
        "success": len(errors) < len(details),
        "machine": machine_label,
        "opened_tabs": total_opened,
        "skipped_existing": total_skipped,
        "total_profiles": len(details),
        "details": details,
        "unmapped": unmapped,
        "message": (
            f"Đã mở {total_opened} tab mới"
            + (f" (giữ {total_skipped} tab đã mở sẵn)" if total_skipped else "")
            + f" trên {len(details)} profile AdsPower [{machine_label}]."
        ),
    }


def open_adspower_urls_on_windows(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Chuyển tiếp lệnh mở toàn bộ tab video rep sang máy Windows (192.168.1.3:5000)."""
    win_status = check_windows_connection(timeout=2.5)
    if not win_status.get("online"):
        return {
            "success": False,
            "message": f"Không thể kết nối máy Windows AdsPower Worker ({WINDOWS_IP}:{WINDOWS_PORT}). Hãy kiểm tra máy Windows đang bật và chạy cổng {WINDOWS_PORT}!",
        }
    try:
        r = requests.post(
            f"{WINDOWS_BASE_URL}/api/worker_open_adspower_urls",
            json={"items": items},
            timeout=120,
        )
        if r.status_code == 404:
            return {
                "success": False,
                "message": "Máy Windows (192.168.1.3:5000) chưa cập nhật API /api/worker_open_adspower_urls. Hãy copy remote_bridge.py & windows_adspower_worker.py sang Windows rồi khởi động lại Worker cổng 5000!",
            }
        return r.json()
    except Exception as e:
        return {"success": False, "message": f"Lỗi gọi Windows Worker để mở AdsPower: {e}"}
