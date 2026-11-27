import os
import sys
import time
import json
import uuid
import datetime
import subprocess
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from flask import Blueprint, request, jsonify

# Đường dẫn gốc
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_parent_cand = os.path.dirname(BASE_DIR.rstrip("/\\"))
if os.path.exists(os.path.join(_parent_cand, "Affiliate")):
    AFFILIATE_ROOT = os.path.join(_parent_cand, "Affiliate")
elif os.path.exists(r"C:\Affiliate"):
    AFFILIATE_ROOT = r"C:\Affiliate"
else:
    AFFILIATE_ROOT = _parent_cand

PYTHON_EXE = os.path.join(AFFILIATE_ROOT, "python311", "python.exe")
if not os.path.exists(PYTHON_EXE):
    PYTHON_EXE = sys.executable or "python3"

if AFFILIATE_ROOT not in sys.path:
    sys.path.insert(0, AFFILIATE_ROOT)

FARM_DIR = os.path.join(BASE_DIR, "farm_automation")
if os.path.exists(FARM_DIR) and FARM_DIR not in sys.path:
    sys.path.insert(0, FARM_DIR)

import requests
from open_all_adspower_profiles import INSTANCES, load_custom_keys, get_actual_port, ensure_instance_running

automation_bp = Blueprint("automation", __name__)

# Quản lý các background job
JOBS = {}
JOBS_LOCK = threading.Lock()

def kill_all_farming_processes(platform="all"):
    """Dừng tất cả tiến trình python chạy nuôi Facebook, YouTube, Threads, TikTok trên hệ thống."""
    killed = 0
    farming_scripts = (
        "farm_facebook_newsfeed_all_profiles",
        "farm_facebook_reels_timed",
        "farm_youtube_shorts_timed",
        "farm_youtube_long_videos_timed",
        "farm_threads_timed",
        "farm_tiktok_timed",
        "farm_instagram_reels_timed",
        "like_and_follow_facebook_reels",
        "threads_farmer"
    )
    try:
        import psutil
        current_pid = os.getpid()
        for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
            try:
                if proc.info['pid'] == current_pid:
                    continue
                cmdline = " ".join(proc.info['cmdline'] or []).lower()
                should_kill = False
                for script in farming_scripts:
                    if script in cmdline:
                        if platform == "all":
                            should_kill = True
                            break
                        elif platform == "facebook" and ("facebook" in script or "fb" in script):
                            should_kill = True
                            break
                        elif platform == "youtube" and ("youtube" in script or "yt" in script):
                            should_kill = True
                            break
                        elif platform == "threads" and "threads" in script:
                            should_kill = True
                            break
                        elif platform == "tiktok" and "tiktok" in script:
                            should_kill = True
                            break

                if should_kill:
                    proc.kill()
                    killed += 1
            except Exception:
                pass
    except Exception:
        pass
    return killed

def get_profile_live_info(inst, pid, custom_keys):
    """Lấy thông tin trực tiếp của 1 profile qua AdsPower LocalAPI và CDP port"""
    port = get_actual_port(inst)
    headers = {}
    if inst.get("token"):
        headers["login-token"] = inst["token"]
    if inst["key"] in custom_keys:
        headers["api-key"] = custom_keys[inst["key"]]

    info = {
        "nick": inst["name"],
        "nick_key": inst["key"],
        "local_port": port,
        "pid": pid,
        "status": "Inactive",
        "debug_port": None,
        "url": "",
        "title": ""
    }

    try:
        r = requests.get(
            f"http://127.0.0.1:{port}/api/v1/browser/active?user_id={pid}",
            headers=headers,
            timeout=1.5
        ).json()
        status = r.get("data", {}).get("status", "Inactive")
        dport = r.get("data", {}).get("debug_port")
        info["status"] = status
        info["debug_port"] = dport

        if status == "Active" and dport:
            try:
                url_tabs = f"http://127.0.0.1:{dport}/json"
                req = urllib.request.Request(url_tabs, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=1.0) as resp:
                    tabs = json.loads(resp.read().decode('utf-8'))
                    pages = [t for t in tabs if t.get('type') == 'page']
                    if pages:
                        info["url"] = pages[0].get("url", "")
                        info["title"] = pages[0].get("title", "")
            except Exception:
                pass
    except Exception as e:
        info["error"] = str(e)

    return info

@automation_bp.route("/api/automation/status", methods=["GET"])
def get_automation_status():
    """Lấy trạng thái trực tiếp của 10 Nick và 20 Profile AdsPower"""
    try:
        custom_keys = load_custom_keys()
        tasks = []
        for inst in INSTANCES:
            for pid in inst["profiles"]:
                tasks.append((inst, pid))

        with ThreadPoolExecutor(max_workers=20) as executor:
            profiles = list(executor.map(lambda p: get_profile_live_info(p[0], p[1], custom_keys), tasks))

        active_count = sum(1 for p in profiles if p.get("status") == "Active")
        total_profiles = len(profiles)

        return jsonify({
            "success": True,
            "total_profiles": total_profiles,
            "active_profiles": active_count,
            "instances_count": len(INSTANCES),
            "profiles": profiles
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

def _run_job_worker(job_id, cmd, cwd=None):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if not job:
        return

    job["status"] = "RUNNING"
    job["started_at"] = datetime.datetime.now().strftime("%H:%M:%S")
    job["logs"].append(f"[{job['started_at']}] 🚀 Bắt đầu thực thi: {' '.join(cmd)}")

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd or AFFILIATE_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1
        )
        job["proc"] = proc

        for line in iter(proc.stdout.readline, ''):
            clean_line = line.rstrip('\r\n')
            if clean_line:
                with JOBS_LOCK:
                    job["logs"].append(clean_line)

        proc.stdout.close()
        return_code = proc.wait()

        with JOBS_LOCK:
            job["ended_at"] = datetime.datetime.now().strftime("%H:%M:%S")
            if return_code == 0:
                job["status"] = "COMPLETED"
                job["logs"].append(f"[{job['ended_at']}] ✅ Đã hoàn tất thành công (Exit code: 0).")
            elif job.get("status") == "STOPPED":
                job["logs"].append(f"[{job['ended_at']}] ⏹️ Tiến trình đã được dừng bởi người dùng.")
            else:
                job["status"] = "FAILED"
                job["logs"].append(f"[{job['ended_at']}] ❌ Tiến trình kết thúc với mã lỗi: {return_code}.")
    except Exception as e:
        with JOBS_LOCK:
            job["status"] = "FAILED"
            job["ended_at"] = datetime.datetime.now().strftime("%H:%M:%S")
            job["logs"].append(f"[{job['ended_at']}] 💥 Ngoại lệ khi thực thi: {str(e)}")

@automation_bp.route("/api/automation/run_action", methods=["POST"])
def run_automation_action():
    """
    Chạy các chức năng từ file .bat:
    - launch_10_nicks: Mở 10 App AdsPower
    - grid_4k_youtube: Mở 20 Profile Lưới 4K YouTube
    - grid_4k_facebook: Mở 20 Profile Lưới 4K Facebook
    - navigate_youtube: Mở tất cả YouTube
    - navigate_facebook: Mở tất cả Facebook
    - navigate_custom: Mở URL tùy chọn
    - like_and_sub: Like & Đăng ký kênh YouTube
    - random_suggested: Xem video gợi ý bất kỳ
    - farm_youtube, farm_facebook, farm_instagram, farm_threads, farm_all: Nuôi tự động
    - auto_render_capcut, merge_shopee, flop_rescue: Công cụ video & affiliate
    - close_all_profiles: Đóng 20 Profile
    """
    data = request.json or {}
    action = data.get("action", "").strip()
    custom_url = data.get("url", "").strip()
    video_count = data.get("count") or data.get("video_count") or 1
    try:
        video_count = int(video_count)
        if video_count < 1:
            video_count = 1
    except Exception:
        video_count = 1

    selected_profiles = data.get("profiles") or []
    if isinstance(selected_profiles, list):
        profiles_str = ",".join(str(p).strip() for p in selected_profiles if str(p).strip())
    else:
        profiles_str = str(selected_profiles).strip()

    cmd_open_studio = [PYTHON_EXE, "-u", os.path.join(AFFILIATE_ROOT, "open_studio_shorts_edit_and_suggest.py"), "--count", str(video_count)]
    if profiles_str:
        cmd_open_studio.extend(["--profiles", profiles_str])

    job_id = f"job_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    cmd = []
    cwd = AFFILIATE_ROOT

    # Tự động dừng các tiến trình nuôi cũ khi bấm chuyển nền tảng hoặc chạy chức năng mới
    if action.startswith("navigate_") or action.startswith("grid_") or action.startswith("farm_") or action in ("open_blank_tab", "close_all_profiles", "open_studio_shorts", "like_and_sub", "random_suggested", "browse_and_watch_long_video", "random_yt_quality_volume"):
        try:
            kill_all_farming_processes("all")
        except Exception:
            pass
        with JOBS_LOCK:
            for jid, j in JOBS.items():
                if j.get("status") == "RUNNING" and (j.get("action", "").startswith("farm_") or j.get("action") == action):
                    j["status"] = "STOPPED"
                    j["ended_at"] = datetime.datetime.now().strftime("%H:%M:%S")

    # 1. Xử lý đóng 20 profile bằng API trực tiếp
    if action == "close_all_profiles":
        def _close_all_task():
            with JOBS_LOCK:
                job = JOBS[job_id]
                job["status"] = "RUNNING"
                job["started_at"] = datetime.datetime.now().strftime("%H:%M:%S")
                job["logs"].append(f"[{job['started_at']}] 🛑 Đang đóng toàn bộ 20 profile AdsPower...")

            custom_keys = load_custom_keys()
            closed_cnt = 0
            for inst in INSTANCES:
                port = get_actual_port(inst)
                headers = {}
                if inst.get("token"): headers["login-token"] = inst["token"]
                if inst["key"] in custom_keys: headers["api-key"] = custom_keys[inst["key"]]
                for pid in inst["profiles"]:
                    try:
                        r = requests.get(f"http://127.0.0.1:{port}/api/v1/browser/stop?user_id={pid}", headers=headers, timeout=5).json()
                        if r.get("code") == 0:
                            closed_cnt += 1
                            with JOBS_LOCK:
                                job["logs"].append(f"  - [{inst['name']}] Đã đóng profile {pid}")
                    except Exception:
                        pass
            with JOBS_LOCK:
                job["ended_at"] = datetime.datetime.now().strftime("%H:%M:%S")
                job["status"] = "COMPLETED"
                job["logs"].append(f"[{job['ended_at']}] ✅ Đã đóng thành công {closed_cnt}/20 profile.")

        with JOBS_LOCK:
            JOBS[job_id] = {
                "id": job_id,
                "action": action,
                "status": "QUEUED",
                "logs": [],
                "created_at": datetime.datetime.now().strftime("%H:%M:%S")
            }
        t = threading.Thread(target=_close_all_task, daemon=True)
        t.start()
        return jsonify({"success": True, "job_id": job_id, "message": "Đã bắt đầu đóng toàn bộ 20 profile!"})

    # Hàm trợ giúp tìm script tại farm_automation hoặc thư mục gốc AFFILIATE_ROOT
    def _get_script(s_name):
        local_farm = os.path.join(os.path.dirname(__file__), "farm_automation", s_name)
        if os.path.exists(local_farm):
            return local_farm
        root_farm = os.path.join(AFFILIATE_ROOT, s_name)
        if os.path.exists(root_farm):
            return root_farm
        return local_farm

    # 2. Xử lý các action chạy Python Script
    action_map = {
        "open_10_shortcuts": [PYTHON_EXE, "-u", _get_script("open_10_adspower_shortcuts.py")],
        "close_all_adspower": [PYTHON_EXE, "-u", _get_script("close_all_adspower_apps.py")],
        "open_all_profiles": [PYTHON_EXE, "-u", _get_script("open_all_adspower_profiles.py")],
        "launch_10_nicks": [PYTHON_EXE, "-u", _get_script("open_10_adspower_shortcuts.py")],
        "grid_4k_youtube": [PYTHON_EXE, "-u", _get_script("arrange_20_profiles_grid.py"), "--url", "https://www.youtube.com/", "--cols", "5", "--rows", "4"],
        "grid_4k_facebook": [PYTHON_EXE, "-u", _get_script("arrange_20_profiles_grid.py"), "--url", "https://web.facebook.com/", "--cols", "5", "--rows", "4"],
        "navigate_youtube": [PYTHON_EXE, "-u", _get_script("navigate_all_profiles.py"), "--url", "https://www.youtube.com/"],
        "navigate_facebook": [PYTHON_EXE, "-u", _get_script("navigate_all_profiles.py"), "--url", "https://web.facebook.com/"],
        "navigate_tiktok": [PYTHON_EXE, "-u", _get_script("navigate_all_profiles.py"), "--url", "https://www.tiktok.com/", "--nicks", "nick1", "nick2", "nick3", "nick4", "nick5"],
        "navigate_custom": [PYTHON_EXE, "-u", _get_script("navigate_all_profiles.py"), "--url", custom_url or "https://www.youtube.com/"],
        "open_blank_tab": [PYTHON_EXE, "-u", _get_script("open_blank_tab_all_profiles.py")],
        "open_studio_shorts": cmd_open_studio,
        "open_new_tab_studio": cmd_open_studio,
        "like_and_sub": [PYTHON_EXE, "-u", _get_script("like_and_subscribe_all_profiles.py")],
        "like_and_follow_fb_reels": [PYTHON_EXE, "-u", _get_script("like_and_follow_facebook_reels_all_profiles.py")],
        "random_suggested": [PYTHON_EXE, "-u", _get_script("click_random_suggested_video.py")],
        "browse_and_watch_long_video": [PYTHON_EXE, "-u", _get_script("browse_and_watch_long_video.py")],
        "random_yt_quality_volume": [PYTHON_EXE, "-u", _get_script("random_yt_quality_and_volume_all_profiles.py")],
        "set_zoom_67": [PYTHON_EXE, "-u", _get_script("set_all_profiles_zoom_67.py")],
        "farm_fb_reels_timed": [PYTHON_EXE, "-u", _get_script("farm_facebook_reels_timed.py"), "--min-minutes", "60", "--max-minutes", "90"],
        "farm_facebook_newsfeed": [PYTHON_EXE, "-u", _get_script("farm_facebook_newsfeed_all_profiles.py")],
        "farm_yt_shorts_timed": [PYTHON_EXE, "-u", _get_script("farm_youtube_shorts_timed.py"), "--min-minutes", "60", "--max-minutes", "90"],
        "farm_yt_long_timed": [PYTHON_EXE, "-u", _get_script("farm_youtube_long_videos_timed.py"), "--min-minutes", "110", "--max-minutes", "130"],
        "farm_threads_timed": [PYTHON_EXE, "-u", _get_script("farm_threads_timed.py"), "--min-minutes", "60", "--max-minutes", "90"],
        "farm_tiktok_timed": [PYTHON_EXE, "-u", _get_script("farm_tiktok_timed.py"), "--min-minutes", "60", "--max-minutes", "90"],
        "farm_instagram_reels_timed": [PYTHON_EXE, "-u", _get_script("farm_instagram_reels_timed.py"), "--min-minutes", "60", "--max-minutes", "90"],
        "farm_youtube": [PYTHON_EXE, "-u", "main.py", "--platform", "youtube", "--close-other-tabs"],
        "farm_facebook": [PYTHON_EXE, "-u", "main.py", "--platform", "facebook", "--close-other-tabs"],
        "farm_instagram": [PYTHON_EXE, "-u", "main.py", "--platform", "instagram", "--close-other-tabs"],
        "farm_threads": [PYTHON_EXE, "-u", "main.py", "--platform", "threads", "--close-other-tabs"],
        "farm_all": [PYTHON_EXE, "-u", "main.py", "--platform", "all", "--close-other-tabs"],
        "auto_render_capcut": (
            [r"C:\Users\ADMIN\.local\bin\uv.exe", "run", "--with", "faster-whisper", "--with", "requests", "--with", "pillow", "python", "-u", os.path.join(AFFILIATE_ROOT, "CapCut_Auto_Batch", "auto_batch_capcut.py")]
            if os.path.exists(r"C:\Users\ADMIN\.local\bin\uv.exe")
            else [PYTHON_EXE, "-u", os.path.join(AFFILIATE_ROOT, "CapCut_Auto_Batch", "auto_batch_capcut.py")]
        ),
        "merge_shopee": [PYTHON_EXE, "-u", os.path.join(BASE_DIR, "auto_batch_master_shopee.py") if os.path.exists(os.path.join(BASE_DIR, "auto_batch_master_shopee.py")) else os.path.join(AFFILIATE_ROOT, "auto_batch_master_shopee.py")],
        "flop_rescue": [PYTHON_EXE, "-u", os.path.join(BASE_DIR, "auto_rescue_flop.py") if os.path.exists(os.path.join(BASE_DIR, "auto_rescue_flop.py")) else os.path.join(AFFILIATE_ROOT, "auto_rescue_flop.py"), "--force"]
    }

    if action not in action_map:
        return jsonify({"success": False, "message": f"Action không hợp lệ: {action}"}), 400

    cmd = action_map[action]
    if action.startswith("farm_") and action not in ("farm_fb_reels_timed", "farm_facebook_newsfeed", "farm_yt_shorts_timed", "farm_yt_long_timed", "farm_threads_timed", "farm_tiktok_timed", "farm_instagram_reels_timed"):
        cwd = os.path.join(AFFILIATE_ROOT, "threads_farmer")

    with JOBS_LOCK:
        JOBS[job_id] = {
            "id": job_id,
            "action": action,
            "status": "QUEUED",
            "logs": [],
            "created_at": datetime.datetime.now().strftime("%H:%M:%S")
        }

    t = threading.Thread(target=_run_job_worker, args=(job_id, cmd, cwd), daemon=True)
    t.start()

    return jsonify({
        "success": True,
        "job_id": job_id,
        "message": f"Đã khởi động tiến trình {action} thành công!"
    })

@automation_bp.route("/api/automation/job_logs/<job_id>", methods=["GET"])
def get_job_logs(job_id):
    """Lấy danh sách log của job theo thời gian thực (hỗ trợ phân trang offset)"""
    try:
        offset = int(request.args.get("offset", 0))
    except Exception:
        offset = 0

    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return jsonify({"success": False, "message": "Job không tồn tại"}), 404

        all_logs = job.get("logs", [])
        new_logs = all_logs[offset:]
        return jsonify({
            "success": True,
            "job_id": job_id,
            "action": job.get("action"),
            "status": job.get("status"),
            "logs": new_logs,
            "next_offset": len(all_logs),
            "started_at": job.get("started_at"),
            "ended_at": job.get("ended_at")
        })

@automation_bp.route("/api/automation/stop_job/<job_id>", methods=["POST"])
def stop_job(job_id):
    """Dừng một background job đang chạy"""
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return jsonify({"success": False, "message": "Job không tồn tại"}), 404

        proc = job.get("proc")
        if proc and proc.poll() is None:
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
                else:
                    proc.kill()
                job["status"] = "STOPPED"
                job["ended_at"] = datetime.datetime.now().strftime("%H:%M:%S")
                return jsonify({"success": True, "message": "Đã dừng tiến trình thành công!"})
            except Exception as e:
                try: proc.terminate()
                except Exception: pass
                job["status"] = "STOPPED"
                return jsonify({"success": True, "message": "Đã gửi tín hiệu dừng!"})
        else:
            return jsonify({"success": True, "message": "Tiến trình đã kết thúc từ trước."})

@automation_bp.route("/api/automation/cancel_farming", methods=["POST"])
def cancel_farming():
    """Hủy phiên nuôi và lập tức chuyển 20 Profile về Trang Chủ tương ứng"""
    data = request.json or {}
    platform = data.get("platform", "youtube").lower() # 'facebook' or 'youtube'

    # 1. Quét và dừng triệt để tất cả tiến trình nuôi trên toàn hệ thống
    killed_procs = kill_all_farming_processes(platform)

    # 2. Cập nhật trạng thái các background JOBS trong Flask
    stopped_count = 0
    with JOBS_LOCK:
        for jid, job in JOBS.items():
            act = job.get("action", "")
            is_match = False
            if platform == "facebook" and ("fb" in act or "facebook" in act):
                is_match = True
            elif platform in ("youtube", "youtube_long") and ("yt" in act or "youtube" in act):
                is_match = True
            elif platform == "threads" and ("threads" in act):
                is_match = True
            elif platform == "tiktok" and ("tiktok" in act):
                is_match = True
            elif platform in ("instagram", "ig") and ("instagram" in act or "insta" in act or "ig" in act):
                is_match = True
            elif "all" in act or "farm" in act:
                is_match = True

            if is_match and job.get("status") in ("RUNNING", "QUEUED"):
                proc = job.get("proc")
                if proc and proc.poll() is None:
                    try:
                        if os.name == "nt":
                            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
                        else:
                            proc.kill()
                    except Exception:
                        try: proc.kill()
                        except Exception: pass
                job["status"] = "STOPPED"
                job["ended_at"] = datetime.datetime.now().strftime("%H:%M:%S")
                job["logs"].append(f"[{job['ended_at']}] 🛑 [HỦY NUÔI] Đã dừng tiến trình và chuyển 20 Profile về Trang Chủ!")
                stopped_count += 1

    # Cho các socket trình duyệt giải phóng 0.3s
    time.sleep(0.3)

    # 3. Điều hướng ngay lập tức các profile về lại Trang Chủ tương ứng và đóng các tab thừa
    if platform == "facebook":
        target_url = "https://web.facebook.com/"
        nav_cmd = [PYTHON_EXE, "-u", os.path.join(AFFILIATE_ROOT, "navigate_all_profiles.py"), "--url", target_url, "--close-other-tabs"]
    elif platform == "threads":
        target_url = "https://www.threads.net/"
        nav_cmd = [PYTHON_EXE, "-u", os.path.join(AFFILIATE_ROOT, "navigate_all_profiles.py"), "--url", target_url, "--close-other-tabs"]
    elif platform == "tiktok":
        target_url = "https://www.tiktok.com/"
        # TikTok chỉ chạy cho 10 profile ở 5 AdsPower Nick 1 - 5!
        nav_cmd = [PYTHON_EXE, "-u", os.path.join(AFFILIATE_ROOT, "navigate_all_profiles.py"), "--url", target_url, "--close-other-tabs", "--nicks", "nick1", "nick2", "nick3", "nick4", "nick5"]
    elif platform in ("instagram", "ig"):
        target_url = "https://www.instagram.com/"
        nav_cmd = [PYTHON_EXE, "-u", os.path.join(AFFILIATE_ROOT, "navigate_all_profiles.py"), "--url", target_url, "--close-other-tabs"]
    else:
        target_url = "https://www.youtube.com/"
        nav_cmd = [PYTHON_EXE, "-u", os.path.join(AFFILIATE_ROOT, "navigate_all_profiles.py"), "--url", target_url, "--close-other-tabs"]
    subprocess.Popen(nav_cmd, cwd=AFFILIATE_ROOT)

    profile_label = "10 profile (Nick 1-5)" if platform == "tiktok" else "20 profile"
    return jsonify({
        "success": True,
        "stopped_count": max(stopped_count, killed_procs),
        "platform": platform,
        "target_url": target_url,
        "message": f"Đã dừng nuôi {platform.capitalize()} và chuyển {profile_label} về Trang Chủ!"
    })

@automation_bp.route("/api/automation/toggle_profile", methods=["POST"])
def toggle_profile():
    """Mở hoặc Đóng 1 profile riêng lẻ"""
    data = request.json or {}
    nick_key = data.get("nick_key")
    pid = data.get("pid")
    action = data.get("action", "start") # 'start' or 'stop'

    if not pid:
        return jsonify({"success": False, "message": "Thiếu pid"}), 400

    target_inst = None
    for inst in INSTANCES:
        if inst["key"] == nick_key or pid in inst["profiles"]:
            target_inst = inst
            break

    if not target_inst:
        return jsonify({"success": False, "message": "Không tìm thấy thông tin profile trong cấu hình"}), 404

    port = get_actual_port(target_inst)
    custom_keys = load_custom_keys()
    headers = {}
    if target_inst.get("token"): headers["login-token"] = target_inst["token"]
    if target_inst["key"] in custom_keys: headers["api-key"] = custom_keys[target_inst["key"]]

    endpoint = "start" if action == "start" else "stop"
    params = {"user_id": pid}
    if action == "start":
        params["open_tabs"] = 1

    try:
        r = requests.get(f"http://127.0.0.1:{port}/api/v1/browser/{endpoint}", params=params, headers=headers, timeout=25).json()
        if r.get("code") == 0:
            return jsonify({"success": True, "message": f"Đã {action} profile {pid} thành công!"})
        else:
            return jsonify({"success": False, "message": r.get("msg", "Lỗi AdsPower")}), 400
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

def register_automation_routes(app):
    """Đăng ký Blueprint vào ứng dụng Flask"""
    app.register_blueprint(automation_bp)
