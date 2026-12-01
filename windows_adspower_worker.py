# -*- coding: utf-8 -*-
"""
windows_adspower_worker.py
Dich vu nen sieu nhe tren Windows (~25MB RAM, KHONG Web UI / Dashboard / Analytics).
Nhiem vu duy nhat:
1. Nhan file video + lenh dang tu may Mac qua mang LAN.
2. Tu dong mo dung AdsPower shortcut / profile tren Windows (Nick 1 -> Nick 10).
3. Thuc hien dang bai (Instagram, Threads, TikTok Studio Draft, Zalo...) qua CDP tren AdsPower Windows.
4. Tra log & trang thai thoi gian thuc ve may Mac va tu dong don file tam.
"""

import os
import sys
import re
import time
import json
import uuid
import shutil
import base64
import argparse
import threading
import subprocess
from collections import OrderedDict
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
AFFILIATE_ROOT = os.path.dirname(BASE_DIR) if os.path.basename(BASE_DIR).lower() == "post1" else BASE_DIR
if sys.platform == "win32" and os.path.exists(r"C:\Affiliate"):
    AFFILIATE_ROOT = r"C:\Affiliate"

for p in (BASE_DIR, AFFILIATE_ROOT, os.path.join(BASE_DIR, "farm_automation")):
    if os.path.exists(p) and p not in sys.path:
        sys.path.insert(0, p)

REMOTE_UPLOADS_ROOT = os.path.join(AFFILIATE_ROOT, "remote_uploads")
os.makedirs(REMOTE_UPLOADS_ROOT, exist_ok=True)

MAX_TASKS = 100
WORKER_TASKS = OrderedDict()
TASKS_LOCK = threading.Lock()
WORKER_CANCELLED = set()
MAX_CONCURRENT_ADSPOWER = max(1, int(os.environ.get("MAX_CONCURRENT_ADSPOWER", "20")))
ADSPOWER_SEMAPHORE = threading.Semaphore(MAX_CONCURRENT_ADSPOWER)
_PROFILE_LOCKS = {}
_PROFILE_LOCKS_GUARD = threading.Lock()


def _get_profile_lock(adspower_id: str) -> threading.Lock:
    key = (adspower_id or "__default__").strip() or "__default__"
    with _PROFILE_LOCKS_GUARD:
        if key not in _PROFILE_LOCKS:
            _PROFILE_LOCKS[key] = threading.Lock()
        return _PROFILE_LOCKS[key]


def _fast_listening_adspower_ports():
    """Quet nhanh cac cong LocalAPI AdsPower (50320..50350) dang mo trong <50ms."""
    ports = []
    try:
        cmd = "netstat -ano -p tcp" if sys.platform == "win32" else "lsof -iTCP -sTCP:LISTEN -P -n"
        res = subprocess.run(cmd, shell=True, capture_output=True, text=True, errors="ignore", timeout=3)
        seen = set()
        for line in res.stdout.splitlines():
            if "LISTEN" in line.upper():
                m = re.search(r":(\d+)\s+", line)
                if m:
                    p = int(m.group(1))
                    if 50320 <= p <= 50350 and p not in seen:
                        seen.add(p)
                        ports.append(p)
    except Exception:
        pass
    return sorted(ports)


def _check_profile_already_active(adspower_id: str) -> bool:
    """Kiem tra xem profile AdsPower co dang duoc user mo san tren Windows hay khong."""
    if not adspower_id:
        return False
    try:
        import requests
        from open_all_adspower_profiles import INSTANCES, extract_dynamic_token, load_custom_keys, get_actual_port
        target_inst = next((inst for inst in INSTANCES if adspower_id in inst.get("profiles", [])), None)
        if not target_inst:
            return False
        port = get_actual_port(target_inst)
        if not port:
            return False
        custom_keys = load_custom_keys()
        tok = extract_dynamic_token(target_inst) or target_inst.get("token", "")
        ak = custom_keys.get(target_inst.get("key", ""), "")
        hd = {}
        if tok:
            hd["login-token"] = tok
        if ak:
            hd["api-key"] = ak
        r = requests.get(f"http://127.0.0.1:{port}/api/v1/browser/active", params={"user_id": adspower_id}, headers=hd, timeout=2.5).json()
        return r.get("code") == 0 and r.get("data", {}).get("status") == "Active"
    except Exception:
        return False


def _cleanup_old_temp_uploads(max_age_sec: int = 86400):
    """Don dep cac thu muc video tam cu hon 24h trong remote_uploads."""
    try:
        now = time.time()
        if not os.path.exists(REMOTE_UPLOADS_ROOT):
            return
        for name in os.listdir(REMOTE_UPLOADS_ROOT):
            full_p = os.path.join(REMOTE_UPLOADS_ROOT, name)
            try:
                if os.path.isdir(full_p) and (now - os.path.getmtime(full_p) > max_age_sec):
                    shutil.rmtree(full_p, ignore_errors=True)
            except Exception:
                pass
    except Exception:
        pass


def _cleanup_task_dir(remote_task_dir: str):
    if not remote_task_dir:
        return
    tmp_dir = os.path.abspath(os.path.join(REMOTE_UPLOADS_ROOT, os.path.basename(remote_task_dir)))
    if tmp_dir.startswith(os.path.abspath(REMOTE_UPLOADS_ROOT)) and os.path.exists(tmp_dir):
        try:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass


def _run_worker_task(task_id: str, payload: dict):
    with TASKS_LOCK:
        task = WORKER_TASKS.get(task_id)
    if not task:
        return

    def log(msg: str):
        with TASKS_LOCK:
            task["logs"].append(str(msg))
        print(f"[{task_id}] {msg}", flush=True)

    brand_key = payload.get("brand_key") or ""
    brand_name = payload.get("brand_name") or brand_key
    adspower_id = payload.get("adspower_id") or ""
    video_path = (payload.get("video_path") or "").strip()
    title = payload.get("title") or ""
    caption = payload.get("caption") or ""
    platforms = list(payload.get("platforms") or [])
    youtube_tags = list(payload.get("youtube_tags") or [])
    comments_map = dict(payload.get("comments_map") or {})
    expected_usernames = dict(payload.get("expected_usernames") or {})
    privacy = payload.get("privacy") or "public"
    is_manual = bool(payload.get("is_manual", False))
    tiktok_as_draft = bool(payload.get("tiktok_as_draft", False))
    schedule_time = payload.get("schedule_time")
    remote_task_dir = (payload.get("remote_task_dir") or "").strip()

    if not adspower_id:
        try:
            brands_p = os.path.join(BASE_DIR, "POST", "config", "brands.json")
            if os.path.exists(brands_p):
                with open(brands_p, "r", encoding="utf-8") as f:
                    b_cfg = json.load(f).get(brand_key, {})
                adspower_id = b_cfg.get("adspower_id") or b_cfg.get("adspower_profile_id") or ""
        except Exception:
            pass

    if task_id in WORKER_CANCELLED:
        _cleanup_task_dir(remote_task_dir)
        with TASKS_LOCK:
            task["status"] = "CANCELLED"
            task["progress_detail"] = "Đã hủy bởi người dùng"
        log("🛑 Tác vụ đã bị hủy trước khi chạy.")
        return

    with TASKS_LOCK:
        task["status"] = "RUNNING"
        task["progress"] = 18
        task["progress_detail"] = "Đang khởi chạy AdsPower song song trên Windows..."

    log(f"🚀 [Windows Worker] Bắt đầu chạy song song AdsPower cho '{brand_name}' (Profile: {adspower_id or 'mặc định'})...")

    results = {}
    successful_platforms = []
    failed_platforms = []
    was_already_active = False
    keep_browser_open = False

    with ADSPOWER_SEMAPHORE, _get_profile_lock(adspower_id):
        if task_id in WORKER_CANCELLED:
            _cleanup_task_dir(remote_task_dir)
            with TASKS_LOCK:
                task["status"] = "CANCELLED"
                task["progress_detail"] = "Đã hủy bởi người dùng"
            log("🛑 Tác vụ đã bị hủy trong hàng đợi.")
            return

        try:
            if not video_path or not os.path.exists(video_path):
                raise FileNotFoundError(f"Không tìm thấy file video trên Windows: {video_path}")

            was_already_active = _check_profile_already_active(adspower_id)
            log(
                f"🪟 [Windows AdsPower] Profile '{adspower_id}' "
                f"({'đã mở sẵn — giữ nguyên tab nuôi acc' if was_already_active else 'đang tắt — sẽ tự bật shortcut AdsPower'})"
            )

            if is_manual:
                with TASKS_LOCK:
                    task["current_platform"] = "manual"
                    task["progress"] = 25
                    task["progress_detail"] = "Đang chạy AdsPower thủ công trên Windows..."
                from adspower_manual_poster import AdsPowerManualPoster
                poster = AdsPowerManualPoster()

                def _manual_cb(pct, msg):
                    with TASKS_LOCK:
                        if pct is not None:
                            task["progress"] = max(20, min(95, int(pct)))
                        if msg:
                            task["progress_detail"] = str(msg)
                    if msg:
                        log(str(msg))

                res_m = poster.post_all(
                    profile_id=adspower_id,
                    video_path=video_path,
                    title=title,
                    caption=caption,
                    platforms=platforms,
                    comments_map=comments_map,
                    privacy=privacy,
                    expected_username=expected_usernames.get("instagram"),
                    schedule_time=schedule_time,
                    progress_cb=_manual_cb,
                    auto_close=False
                )
                if isinstance(res_m, dict):
                    for sp in (res_m.get("platforms") or []):
                        if sp not in successful_platforms:
                            successful_platforms.append(sp)
                        results[sp.capitalize()] = (res_m.get("urls") or {}).get(sp) or f"Đã đăng qua AdsPower Windows ({sp})"
                    for fp, ferr in (res_m.get("failed_errors") or {}).items():
                        if fp not in failed_platforms:
                            failed_platforms.append(fp)
                        results[fp.capitalize()] = f"Thất bại: {ferr}"
                for p in platforms:
                    if p not in successful_platforms and p not in failed_platforms:
                        failed_platforms.append(p)
            else:
                total_p = max(1, len(platforms))
                done_p = 0
                res_lock = threading.Lock()
                launch_lock = threading.Lock()

                with TASKS_LOCK:
                    task["current_platform"] = "+".join(platforms)
                    task["progress"] = 22
                    task["progress_detail"] = f"Windows AdsPower song song: {', '.join(p.upper() for p in platforms)}"

                def _run_single_platform(plat_idx, plat):
                    nonlocal done_p, keep_browser_open
                    if task_id in WORKER_CANCELLED:
                        return

                    # Giãn nhẹ 1.5s giữa các nền tảng cùng 1 profile để mở tab sạch không tranh Browser.start
                    if plat_idx > 0:
                        time.sleep(plat_idx * 1.5)
                    if task_id in WORKER_CANCELLED:
                        return

                    if plat == "tiktok":
                        log("▶️ [Windows TikTok] Đang mở TikTok Studio qua AdsPower Windows...")
                        try:
                            from tiktok_adspower_uploader import upload_tiktok_info_adspower
                            res_tt = upload_tiktok_info_adspower(
                                video_path=video_path,
                                title=title,
                                caption=caption,
                                tags=youtube_tags,
                                adspower_id=adspower_id,
                                brand_key=brand_key,
                                log_cb=log,
                                as_draft=tiktok_as_draft
                            )
                            with res_lock:
                                if res_tt and res_tt.get("success"):
                                    successful_platforms.append("tiktok")
                                    mode_txt = "Đã lưu bản nháp TikTok Studio (Draft)" if tiktok_as_draft else "Đã điền tiêu đề (Chờ đăng tay)"
                                    results["TikTok"] = f"{mode_txt} [Windows]"
                                    log(f"  ✅ TikTok Studio (Windows): {mode_txt}")
                                    if not tiktok_as_draft:
                                        keep_browser_open = True
                                else:
                                    err_m = (res_tt or {}).get("error") or "Lỗi TikTok Studio"
                                    failed_platforms.append("tiktok")
                                    results["TikTok"] = f"Thất bại: {err_m}"
                                    log(f"  ❌ TikTok Studio thất bại: {err_m}")
                        except Exception as e_tt:
                            with res_lock:
                                failed_platforms.append("tiktok")
                                results["TikTok"] = f"Lỗi: {e_tt}"
                            log(f"  ❌ Ngoại lệ TikTok Studio: {e_tt}")

                    elif plat in ("zalo", "zalovideo"):
                        log("▶️ [Windows Zalo] Đang mở Zalo Creator qua AdsPower Windows...")
                        try:
                            from zalo_adspower_uploader import upload_zalo_info_adspower
                            res_z = upload_zalo_info_adspower(
                                video_path=video_path,
                                title=title,
                                caption=caption,
                                tags=youtube_tags,
                                adspower_id=adspower_id,
                                brand_key=brand_key,
                                log_cb=log
                            )
                            with res_lock:
                                if res_z and res_z.get("success"):
                                    successful_platforms.append("zalo")
                                    results["Zalo Video"] = res_z.get("message") or "Đã đăng Zalo Creator [Windows]"
                                    log(f"  ✅ Zalo Video (Windows): {results['Zalo Video']}")
                                else:
                                    err_m = (res_z or {}).get("error") or "Lỗi Zalo Video"
                                    failed_platforms.append("zalo")
                                    results["Zalo Video"] = f"Thất bại: {err_m}"
                                    log(f"  ❌ Zalo Video thất bại: {err_m}")
                        except Exception as e_z:
                            with res_lock:
                                failed_platforms.append("zalo")
                                results["Zalo Video"] = f"Lỗi: {e_z}"
                            log(f"  ❌ Ngoại lệ Zalo Video: {e_z}")

                    elif plat == "threads":
                        log("▶️ [Windows Threads] Đang đăng Threads Video qua AdsPower Windows (song song)...")
                        try:
                            from threads_adspower_uploader import upload_threads_info_adspower
                            res_th = upload_threads_info_adspower(
                                video_path=video_path,
                                caption=caption,
                                comments=comments_map.get("threads", []),
                                adspower_id=adspower_id,
                                brand_key=brand_key,
                                expected_username=expected_usernames.get("threads"),
                                brand_name=brand_name,
                                schedule_time=schedule_time,
                                log_cb=log,
                                tags=youtube_tags
                            )
                            with res_lock:
                                if res_th and res_th.get("success"):
                                    permalink = res_th.get("permalink") or "https://www.threads.com/"
                                    successful_platforms.append("threads")
                                    results["Threads"] = permalink
                                    log(f"  ✅ Threads (Windows AdsPower) thành công: {permalink}")
                                else:
                                    err_m = (res_th or {}).get("error") or "Lỗi Threads AdsPower"
                                    failed_platforms.append("threads")
                                    results["Threads"] = f"Thất bại: {err_m}"
                                    log(f"  ❌ Threads thất bại: {err_m}")
                        except Exception as e_th:
                            with res_lock:
                                failed_platforms.append("threads")
                                results["Threads"] = f"Lỗi: {e_th}"
                            log(f"  ❌ Ngoại lệ Threads: {e_th}")

                    elif plat in ("instagram", "facebook", "youtube"):
                        log(f"▶️ [Windows {plat.upper()}] Đang đăng qua AdsPower Windows (song song)...")
                        try:
                            from adspower_manual_poster import AdsPowerManualPoster
                            poster = AdsPowerManualPoster()

                            def _plat_cb(pct, msg, p_tag=plat.upper()[:2]):
                                if msg:
                                    log(f"  [Win AdsPower {p_tag} {pct}%] {msg}")

                            plat_caption = (payload.get("caption_map") or {}).get(plat)
                            if plat_caption is None:
                                plat_caption = caption
                            res_p = poster.post_all(
                                profile_id=adspower_id,
                                video_path=video_path,
                                title=title,
                                caption=plat_caption,
                                platforms=[plat],
                                comments_map={plat: comments_map.get(plat, [])},
                                privacy=privacy if plat == "youtube" else "public",
                                expected_username=expected_usernames.get(plat) if plat == "instagram" else None,
                                schedule_time=schedule_time if plat == "instagram" else None,
                                progress_cb=_plat_cb,
                                auto_close=False
                            )
                            with res_lock:
                                if res_p and res_p.get("success"):
                                    successful_platforms.append(plat)
                                    p_url = (res_p.get("urls") or {}).get(plat) or f"Đã đăng qua AdsPower Windows ({plat})"
                                    results[plat.capitalize()] = p_url
                                    log(f"  ✅ {plat.capitalize()} (Windows AdsPower) thành công!")
                                else:
                                    err_m = (res_p or {}).get("message") or f"Lỗi {plat} AdsPower"
                                    failed_platforms.append(plat)
                                    results[plat.capitalize()] = f"Thất bại: {err_m}"
                                    log(f"  ❌ {plat.capitalize()} thất bại: {err_m}")
                        except Exception as e_p:
                            with res_lock:
                                failed_platforms.append(plat)
                                results[plat.capitalize()] = f"Lỗi: {e_p}"
                            log(f"  ❌ Ngoại lệ {plat} AdsPower: {e_p}")

                    with res_lock:
                        done_p += 1
                        with TASKS_LOCK:
                            task["progress"] = min(96, 22 + int((done_p / total_p) * 74))

                if len(platforms) == 1:
                    _run_single_platform(0, platforms[0])
                else:
                    # Khởi chạy tất cả nền tảng AdsPower của kênh song song cùng lúc
                    plat_threads = []
                    for idx, p in enumerate(platforms):
                        th = threading.Thread(target=_run_single_platform, args=(idx, p), daemon=True)
                        th.start()
                        plat_threads.append(th)
                    for th in plat_threads:
                        th.join()

                if task_id in WORKER_CANCELLED:
                    with TASKS_LOCK:
                        task["status"] = "CANCELLED"
                        task["progress_detail"] = "Đã hủy bởi người dùng"
                    log("🛑 Đã hủy giữa chừng theo yêu cầu.")
                    return

        except Exception as e_main:
            import traceback
            traceback.print_exc()
            log(f"💥 [Windows Worker] Lỗi ngoại lệ: {e_main}")
            for p in platforms:
                if p not in successful_platforms and p not in failed_platforms:
                    failed_platforms.append(p)
        finally:
            # Chi dong browser profile neu Worker tu khoi chay moi tu trang thai dong va khong can giu tab thu cong
            if adspower_id and not was_already_active and not keep_browser_open:
                try:
                    from tiktok_adspower_uploader import stop_adspower_browser
                    stop_adspower_browser(adspower_id, log_cb=log)
                except Exception:
                    pass

            # Don dep thu muc video tam sau khi hoan tat
            _cleanup_task_dir(remote_task_dir)

    succ_clean = list(OrderedDict.fromkeys(successful_platforms))
    fail_clean = [p for p in OrderedDict.fromkeys(failed_platforms) if p not in succ_clean]

    with TASKS_LOCK:
        task["current_platform"] = None
        task["progress"] = 100
        task["results"] = results
        task["successful_platforms"] = succ_clean
        task["failed_platforms"] = fail_clean
        if fail_clean:
            task["status"] = "FAILED"
            task["progress_detail"] = f"Windows AdsPower lỗi: {', '.join(fail_clean)}"
        else:
            task["status"] = "COMPLETED"
            task["progress_detail"] = "Hoàn tất trên AdsPower Windows"


class WindowsWorkerHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        # Giam nhieu log HTTP GET polling
        if args and "/api/task_status/" in str(args[0]):
            return
        super().log_message(format, *args)

    def _send_json(self, status_code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/api/ping_windows":
            active_ports = _fast_listening_adspower_ports()
            self._send_json(200, {
                "success": True,
                "service": "windows_adspower_worker",
                "mode": "lightweight_worker",
                "machine": "windows",
                "os": sys.platform,
                "status": "online",
                "adspower_ports_online": active_ports,
                "time": time.time(),
                "note": "Lightweight Windows AdsPower Worker (No Web Dashboard)"
            })
            return

        if path.startswith("/api/task_status/") or path.startswith("/api/worker_task_status/"):
            prefix = "/api/worker_task_status/" if path.startswith("/api/worker_task_status/") else "/api/task_status/"
            tid = path.split(prefix, 1)[1].strip("/")
            with TASKS_LOCK:
                t = WORKER_TASKS.get(tid)
                t_copy = json.loads(json.dumps(t, ensure_ascii=False)) if t else None
            if not t_copy:
                self._send_json(404, {"success": False, "message": "Không tìm thấy task trên Windows"})
                return
            self._send_json(200, {"success": True, "task": t_copy})
            return

        self._send_json(404, {"success": False, "message": f"Endpoint không tồn tại: {path}"})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/remote_receive_file":
            self._handle_receive_file()
            return

        if path == "/api/worker_start_adspower_upload":
            self._handle_start_upload()
            return

        if path.startswith("/api/cancel_task/") or path.startswith("/api/worker_cancel_task/"):
            prefix = "/api/worker_cancel_task/" if path.startswith("/api/worker_cancel_task/") else "/api/cancel_task/"
            tid = path.split(prefix, 1)[1].strip("/")
            WORKER_CANCELLED.add(tid)
            self._send_json(200, {"success": True, "message": f"Đã gửi yêu cầu hủy task {tid}"})
            return

        if path == "/api/worker_open_adspower_urls":
            try:
                payload = self._read_json_body()
                from remote_bridge import open_adspower_urls_by_profile
                res = open_adspower_urls_by_profile(payload.get("items") or [])
                self._send_json(200, res)
            except Exception as e:
                self._send_json(500, {"success": False, "message": str(e)})
            return

        self._send_json(404, {"success": False, "message": f"Endpoint không tồn tại: {path}"})

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _handle_receive_file(self):
        try:
            _cleanup_old_temp_uploads()
            content_type = (self.headers.get("Content-Type") or "").lower()
            content_length = int(self.headers.get("Content-Length", "0") or "0")

            # Che do 1: Streaming binary thuan (nhanh nhat, ton <64KB RAM cho video lon)
            if "application/octet-stream" in content_type or self.headers.get("X-Filename-B64"):
                fn_b64 = self.headers.get("X-Filename-B64", "")
                if fn_b64:
                    raw_fn = base64.b64decode(fn_b64).decode("utf-8", errors="replace")
                else:
                    raw_fn = self.headers.get("X-Filename") or "video.mp4"
                safe_fn = os.path.basename(raw_fn.replace("\\", "/")) or "video.mp4"

                subdir_raw = (self.headers.get("X-Task-Subdir") or f"tmp_{int(time.time())}").strip()
                safe_subdir = re.sub(r"[^a-zA-Z0-9._-]", "_", subdir_raw) or "default"
                target_dir = os.path.join(REMOTE_UPLOADS_ROOT, safe_subdir)
                os.makedirs(target_dir, exist_ok=True)
                dest_path = os.path.join(target_dir, safe_fn)

                remaining = content_length
                with open(dest_path, "wb") as out_f:
                    while remaining > 0:
                        chunk = self.rfile.read(min(65536, remaining))
                        if not chunk:
                            break
                        out_f.write(chunk)
                        remaining -= len(chunk)

                sz = os.path.getsize(dest_path)
                self._send_json(200, {
                    "success": True,
                    "saved_path": dest_path,
                    "filename": safe_fn,
                    "size": sz,
                    "message": f"Đã nhận file '{safe_fn}' ({sz / (1024*1024):.2f} MB)"
                })
                return

            # Che do 2: Multipart fallback
            if "multipart/form-data" in content_type:
                import cgi
                env = {
                    "REQUEST_METHOD": "POST",
                    "CONTENT_TYPE": self.headers.get("Content-Type"),
                    "CONTENT_LENGTH": str(content_length),
                }
                form = cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ=env)
                if "file" not in form:
                    self._send_json(400, {"success": False, "message": "Không thấy file trong multipart"})
                    return
                file_item = form["file"]
                raw_rel = form.getvalue("rel_path") or file_item.filename or "video.mp4"
                safe_fn = os.path.basename(str(raw_rel).replace("\\", "/")) or "video.mp4"
                subdir_raw = str(form.getvalue("task_subdir") or f"tmp_{int(time.time())}")
                safe_subdir = re.sub(r"[^a-zA-Z0-9._-]", "_", subdir_raw) or "default"
                target_dir = os.path.join(REMOTE_UPLOADS_ROOT, safe_subdir)
                os.makedirs(target_dir, exist_ok=True)
                dest_path = os.path.join(target_dir, safe_fn)
                with open(dest_path, "wb") as out_f:
                    shutil.copyfileobj(file_item.file, out_f, length=65536)
                sz = os.path.getsize(dest_path)
                self._send_json(200, {
                    "success": True,
                    "saved_path": dest_path,
                    "filename": safe_fn,
                    "size": sz
                })
                return

            self._send_json(400, {"success": False, "message": "Unsupported Content-Type"})
        except Exception as e:
            self._send_json(500, {"success": False, "message": str(e)})

    def _handle_start_upload(self):
        try:
            payload = self._read_json_body()
            video_path = (payload.get("video_path") or "").strip()
            platforms = list(payload.get("platforms") or [])
            if not video_path or not os.path.exists(video_path):
                self._send_json(400, {"success": False, "message": f"Không thấy file video trên Windows: {video_path}"})
                return
            if not platforms:
                self._send_json(400, {"success": False, "message": "Chưa chọn nền tảng AdsPower để chạy!"})
                return

            tid = str(uuid.uuid4())[:8]
            with TASKS_LOCK:
                WORKER_TASKS[tid] = {
                    "id": tid,
                    "brand_key": payload.get("brand_key"),
                    "brand_name": payload.get("brand_name"),
                    "status": "QUEUED",
                    "progress": 15,
                    "progress_detail": "Đang khởi tạo trên Windows AdsPower...",
                    "current_platform": None,
                    "logs": [],
                    "results": {},
                    "successful_platforms": [],
                    "failed_platforms": []
                }
                while len(WORKER_TASKS) > MAX_TASKS:
                    WORKER_TASKS.popitem(last=False)

            t = threading.Thread(target=_run_worker_task, args=(tid, payload), daemon=True)
            t.start()
            self._send_json(200, {"success": True, "task_id": tid})
        except Exception as e:
            self._send_json(500, {"success": False, "message": str(e)})


def main():
    parser = argparse.ArgumentParser(description="Lightweight Windows AdsPower Worker (No Web UI)")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()

    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer((args.host, args.port), WindowsWorkerHandler)
    print("=" * 65, flush=True)
    print(f"  WINDOWS ADSPOWER WORKER (LIGHTWEIGHT - NO WEB UI)", flush=True)
    print(f"  Listening: http://{args.host}:{args.port}", flush=True)
    print(f"  Temp Uploads Dir: {REMOTE_UPLOADS_ROOT}", flush=True)
    print("=" * 65, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped Windows AdsPower Worker.", flush=True)


def register_worker_routes(app):
    """Nhung cac API nhan video & dang AdsPower vao Flask app.py tren Windows (khong anh huong Web UI)."""
    from flask import request, jsonify

    @app.route("/api/ping_windows", methods=["GET"])
    def worker_ping_windows():
        return jsonify({
            "success": True,
            "service": "windows_adspower_worker",
            "mode": "embedded_in_win_app",
            "machine": "windows" if sys.platform == "win32" else sys.platform,
            "os": sys.platform,
            "status": "online",
            "adspower_ports_online": _fast_listening_adspower_ports(),
            "time": time.time(),
            "note": "Windows AdsPower Worker (Embedded in port 5000 Dashboard)"
        })

    @app.route("/api/remote_receive_file", methods=["POST"])
    def worker_remote_receive_file():
        try:
            _cleanup_old_temp_uploads()
            content_type = (request.headers.get("Content-Type") or "").lower()
            if "multipart/form-data" in content_type and "file" in request.files:
                file_item = request.files["file"]
                raw_rel = request.form.get("rel_path") or file_item.filename or "video.mp4"
                safe_fn = os.path.basename(str(raw_rel).replace("\\", "/")) or "video.mp4"
                subdir_raw = str(request.form.get("task_subdir") or f"tmp_{int(time.time())}")
                safe_subdir = re.sub(r"[^a-zA-Z0-9._-]", "_", subdir_raw) or "default"
                target_dir = os.path.join(REMOTE_UPLOADS_ROOT, safe_subdir)
                os.makedirs(target_dir, exist_ok=True)
                dest_path = os.path.join(target_dir, safe_fn)
                file_item.save(dest_path)
                sz = os.path.getsize(dest_path)
                return jsonify({"success": True, "saved_path": dest_path, "filename": safe_fn, "size": sz})

            fn_b64 = request.headers.get("X-Filename-B64", "")
            if fn_b64:
                raw_fn = base64.b64decode(fn_b64).decode("utf-8", errors="replace")
            else:
                raw_fn = request.headers.get("X-Filename") or "video.mp4"
            safe_fn = os.path.basename(raw_fn.replace("\\", "/")) or "video.mp4"
            subdir_raw = (request.headers.get("X-Task-Subdir") or f"tmp_{int(time.time())}").strip()
            safe_subdir = re.sub(r"[^a-zA-Z0-9._-]", "_", subdir_raw) or "default"
            target_dir = os.path.join(REMOTE_UPLOADS_ROOT, safe_subdir)
            os.makedirs(target_dir, exist_ok=True)
            dest_path = os.path.join(target_dir, safe_fn)

            with open(dest_path, "wb") as out_f:
                while True:
                    chunk = request.stream.read(65536)
                    if not chunk:
                        break
                    out_f.write(chunk)
            sz = os.path.getsize(dest_path)
            return jsonify({
                "success": True,
                "saved_path": dest_path,
                "filename": safe_fn,
                "size": sz,
                "message": f"Đã nhận file '{safe_fn}' ({sz / (1024*1024):.2f} MB)"
            })
        except Exception as e:
            return jsonify({"success": False, "message": str(e)}), 500

    @app.route("/api/worker_start_adspower_upload", methods=["POST"])
    def worker_start_adspower_upload():
        try:
            payload = request.get_json(silent=True) or request.json or {}
            video_path = (payload.get("video_path") or "").strip()
            platforms = list(payload.get("platforms") or [])
            if not video_path or not os.path.exists(video_path):
                return jsonify({"success": False, "message": f"Không thấy file video trên Windows: {video_path}"}), 400
            if not platforms:
                return jsonify({"success": False, "message": "Chưa chọn nền tảng AdsPower để chạy!"}), 400

            tid = str(uuid.uuid4())[:8]
            with TASKS_LOCK:
                WORKER_TASKS[tid] = {
                    "id": tid,
                    "brand_key": payload.get("brand_key"),
                    "brand_name": payload.get("brand_name"),
                    "status": "QUEUED",
                    "progress": 15,
                    "progress_detail": "Đang khởi tạo trên Windows AdsPower...",
                    "current_platform": None,
                    "logs": [],
                    "results": {},
                    "successful_platforms": [],
                    "failed_platforms": []
                }
                while len(WORKER_TASKS) > MAX_TASKS:
                    WORKER_TASKS.popitem(last=False)

            t = threading.Thread(target=_run_worker_task, args=(tid, payload), daemon=True)
            t.start()
            return jsonify({"success": True, "task_id": tid})
        except Exception as e:
            return jsonify({"success": False, "message": str(e)}), 500

    @app.route("/api/worker_task_status/<tid>", methods=["GET"])
    def worker_get_task_status(tid):
        with TASKS_LOCK:
            t = WORKER_TASKS.get(tid)
            t_copy = json.loads(json.dumps(t, ensure_ascii=False)) if t else None
        if not t_copy:
            return jsonify({"success": False, "message": "Không tìm thấy task trên Windows"}), 404
        return jsonify({"success": True, "task": t_copy})

    @app.route("/api/worker_cancel_task/<tid>", methods=["POST"])
    def worker_cancel_task(tid):
        WORKER_CANCELLED.add(tid)
        return jsonify({"success": True, "message": f"Đã gửi yêu cầu hủy task {tid}"})

    @app.route("/api/worker_open_adspower_urls", methods=["POST"])
    def worker_open_adspower_urls():
        try:
            payload = request.get_json(silent=True) or request.json or {}
            from remote_bridge import open_adspower_urls_by_profile
            res = open_adspower_urls_by_profile(payload.get("items") or [])
            return jsonify(res)
        except Exception as e:
            return jsonify({"success": False, "message": str(e)}), 500


if __name__ == "__main__":
    main()
