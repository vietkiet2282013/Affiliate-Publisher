import os















import sys















import time















import json















import uuid















import csv















import re















import random















import threading















import requests















import openpyxl















from datetime import datetime, timezone, timedelta















from google.oauth2.credentials import Credentials















from google.auth.transport.requests import Request















from flask import Flask, render_template, request, jsonify, send_file















from collections import OrderedDict































sys.stdout.reconfigure(encoding="utf-8", errors="replace")































BASE_DIR = os.path.dirname(os.path.abspath(__file__))















_parent_cand = os.path.dirname(BASE_DIR.rstrip("/\\"))







if os.path.exists(os.path.join(_parent_cand, "Affiliate")):







    AFFILIATE_ROOT = os.path.join(_parent_cand, "Affiliate")







else:







    AFFILIATE_ROOT = _parent_cand















POST_DIR = os.path.join(BASE_DIR, "POST")















sys.path.insert(0, POST_DIR)































from uploaders.facebook_uploader import FacebookReelsUploader















from uploaders.threads_uploader import ThreadsAPIUploader















from uploaders.youtube_uploader import YouTubeShortsUploader















from fetch_analytics import (















    record_video_optimization,















    get_video_optimization_info,















    _load_optimized_videos,















    fetch_all_channels_data,















    update_youtube_video,















    update_facebook_video,















    update_instagram_post,















    record_api_published_video,















    load_cached_analytics,















    save_cached_analytics,















    refresh_analytics_cache_job,















    sync_youtube_thumbnail_to_facebook,















    get_best_youtube_thumbnail_bytes















)































from advanced_analytics import (















    enrich_video_metrics, calculate_ad_score, analyze_intent_comments,















    get_publish_source_comparison, get_channel_audience_analytics















)















































app = Flask(__name__)















app.config['MAX_CONTENT_LENGTH'] = 500 * 1024 * 1024  # 500MB max upload


@app.after_request
def compress_large_json_html(response):
    """Nén gzip tự động các response JSON/HTML lớn (>8KB) để tăng tốc tải tab Thống kê & Dashboard."""
    try:
        if (
            response.direct_passthrough
            or response.status_code < 200
            or response.status_code >= 300
            or "Content-Encoding" in response.headers
            or "gzip" not in (request.headers.get("Accept-Encoding") or "").lower()
        ):
            return response
        ctype = (response.content_type or "").lower()
        if "application/json" not in ctype and "text/html" not in ctype:
            return response
        data = response.get_data()
        if not data or len(data) < 8192:
            return response
        import gzip
        gz_data = gzip.compress(data, compresslevel=5)
        if len(gz_data) < len(data):
            response.set_data(gz_data)
            response.headers["Content-Encoding"] = "gzip"
            response.headers["Content-Length"] = str(len(gz_data))
            response.headers.add("Vary", "Accept-Encoding")
    except Exception:
        pass
    return response















app.config['TEMPLATES_AUTO_RELOAD'] = True















try:







    from automation_manager import register_automation_routes







    register_automation_routes(app)
    if sys.platform == "win32":
        try:
            from windows_adspower_worker import register_worker_routes
            register_worker_routes(app)
        except Exception as _e_ww:
            print(f"⚠️ Không thể đăng ký worker_routes trên Windows: {_e_ww}")
    try:
        from remote_bridge import register_remote_bridge_routes
        register_remote_bridge_routes(app)
    except Exception as _e_rb:
        print(f"⚠️ Không thể đăng ký remote_bridge_routes: {_e_rb}")
    try:
        from shopee_automation import register_shopee_routes
        register_shopee_routes(app)
    except Exception as _e_sp:
        print(f"⚠️ Không thể đăng ký shopee_routes: {_e_sp}")







except Exception as _e_auto:







    print(f"[WARN] Failed to register automation routes: {_e_auto}")































# Lưu tiến trình tất cả tác vụ (hỗ trợ nhiều task song song & lưu bền vững ra đĩa)















tasks = OrderedDict()















cancelled_tasks = set()















MAX_TASKS_HISTORY = 1000  # Giữ lại tối đa 1000 task gần nhất















TASKS_STORAGE_PATH = os.path.join(POST_DIR, "config", "upload_tasks_history.json")































def _infer_successful_platforms_from_task(task_obj):
    """Suy ra các nền tảng đã đăng thành công từ successful_platforms, results và logs."""
    if not isinstance(task_obj, dict):
        return set()
    succ = set(str(p).strip().lower() for p in (task_obj.get("successful_platforms") or []) if p)
    res = task_obj.get("results") or {}
    if isinstance(res, dict):
        for k, val in res.items():
            kl = str(k).strip().lower()
            plat_norm = (
                "shopee_video" if kl in ("shopee_video", "shopee video")
                else ("zalo" if kl in ("zalo", "zalo video")
                else ("pinterest" if kl in ("pinterest", "pin") else kl))
            )
            if plat_norm in ("facebook", "youtube", "threads", "instagram", "tiktok", "zalo", "shopee_video", "pinterest"):
                sval = str(val or "").lower()
                if sval and not any(bad in sval for bad in ("lỗi", "thất bại", "❌", "hủy", "chưa đăng", "chưa xong", "cancelled", "canceled", "timeout", "bỏ qua")):
                    succ.add(plat_norm)
    logs_blob = "\n".join(str(x) for x in (task_obj.get("logs") or []))
    succ_markers = {
        "facebook": (
            "✅ Facebook Reels thành công",
            "✅ Facebook Reels (AdsPower) thành công",
            "✅ ĐÃ ĐĂNG FACEBOOK REEL THÀNH CÔNG",
            "✅ [Facebook AdsPower]",
        ),
        "youtube": (
            "✅ YouTube Shorts thành công",
            "✅ YouTube Shorts (AdsPower) thành công",
            "✅ ĐÃ ĐĂNG YOUTUBE SHORTS THÀNH CÔNG",
            "✅ ĐÃ TẢI LÊN & LÊN LỊCH YOUTUBE THÀNH CÔNG",
            "✅ [YouTube AdsPower]",
        ),
        "threads": (
            "✅ Threads Video thành công",
            "✅ Threads Video (AdsPower) thành công",
            "✅ ĐÃ ĐĂNG THREADS THÀNH CÔNG",
            "✅ [Threads AdsPower]",
        ),
        "instagram": (
            "✅ Instagram Reels thành công",
            "✅ Instagram Reel thành công",
            "✅ Instagram Reels (AdsPower) thành công",
            "✅ Instagram Reels (AdsPower Windows) thành công",
            "✅ ĐÃ ĐĂNG INSTAGRAM REEL THÀNH CÔNG",
            "✅ [Instagram AdsPower]",
        ),
        "tiktok": (
            "✅ TikTok Studio:",
            "✅ Đã lưu bản nháp thành công trên TikTok Studio",
            "✅ TikTok thành công",
            "✅ ĐÃ GỬI YÊU CẦU ĐĂNG VIDEO LÊN TIKTOK THÀNH CÔNG",
        ),
        "zalo": (
            "✅ Zalo Creator:",
            "✅ [Zalo Video Native]",
        ),
        "shopee_video": (
            "✅ Shopee Video:",
            "✅ Đã đăng video lên Shopee Video",
        ),
        "pinterest": (
            "✅ Pinterest:",
            "✅ Đã đăng Pin Video lên Pinterest",
            "✅ [Pinterest AdsPower]",
        ),
    }
    for pname, markers in succ_markers.items():
        if any(m in logs_blob for m in markers):
            succ.add(pname)
    return succ


def load_persisted_tasks():















    global tasks















    if os.path.exists(TASKS_STORAGE_PATH):















        try:















            with open(TASKS_STORAGE_PATH, "r", encoding="utf-8") as f:















                data = json.load(f)















                for k, v in data.items():















                    # Tự động chuẩn hóa link Instagram nếu còn ở dạng "Media ID: ..."















                    res = v.get("results")















                    if isinstance(res, dict) and "Instagram" in res:















                        ig_val = str(res.get("Instagram") or "").strip()















                        if "Media ID:" in ig_val or (ig_val.isdigit() and len(ig_val) >= 10):















                            m = re.search(r'(\d{10,})', ig_val)















                            if m:















                                res["Instagram"] = f"https://www.instagram.com/reel/{m.group(1)}/"















                    if v.get("status") in ("RUNNING", "QUEUED") or "server khởi động lại" in str(v.get("progress_detail") or ""):
                        _was_active = v.get("status") in ("RUNNING", "QUEUED")
                        v["status"] = "FAILED"
                        _all_p = v.get("platforms") or (v.get("params") or {}).get("platforms") or []
                        _succ_p = _infer_successful_platforms_from_task(v)
                        if _succ_p:
                            v["successful_platforms"] = [p for p in _all_p if p in _succ_p] or sorted(_succ_p)
                        _rem_fail = [p for p in _all_p if p not in _succ_p]
                        v["failed_platforms"] = _rem_fail or list(_all_p)
                        v["progress_detail"] = "Tiến trình bị ngắt do server khởi động lại (bấm Đăng lại lỗi để tiếp tục)"
                        if _was_active:
                            v.setdefault("logs", []).append("⚠️ Tiến trình bị ngắt do server khởi động lại — hãy bấm 'Đăng lại lỗi' để chạy tiếp!")
                    elif v.get("status") == "CANCELLED":
                        _all_p = v.get("platforms") or (v.get("params") or {}).get("platforms") or []
                        _succ_p = _infer_successful_platforms_from_task(v)
                        if _succ_p:
                            v["successful_platforms"] = [p for p in _all_p if p in _succ_p] or sorted(_succ_p)
                    tasks[k] = v















        except Exception as e:















            print(f"⚠️ Không thể đọc {TASKS_STORAGE_PATH}: {e}")































tasks_lock = threading.Lock()







brands_lock = threading.Lock()















def _push_macos_task_notification(task: dict):
    """Đẩy thông báo native lên macOS Notification Center khi 1 tác vụ kênh hoàn tất hoặc lỗi (chạy bất đồng bộ, không block)."""
    if sys.platform != "win32" and sys.platform == "darwin" and isinstance(task, dict):
        try:
            st = task.get("status")
            if st not in ("COMPLETED", "FAILED"):
                return
            brand = task.get("brand_name") or task.get("brand_key") or "Kênh Affiliate"
            vname = task.get("video_name") or ""
            target = ((task.get("params") or {}).get("adspower_target") or "mac").lower()
            host_tag = " [Windows]" if target == "windows" else ""
            succ = [str(p).upper() for p in (task.get("successful_platforms") or [])]
            fail = [str(p).upper() for p in (task.get("failed_platforms") or [])]
            is_retry = bool(task.get("retried_from"))
            prefix = "🔁 " if is_retry else ""
            if st == "COMPLETED":
                title = f"{prefix}✅ Đã đăng xong{host_tag}: {brand}"
                plats_txt = f"Nền tảng: {', '.join(succ)}" if succ else "Đã xuất bản thành công!"
                body = f"{vname}\n{plats_txt}".strip()
                sound = "Glass"
            else:
                title = f"{prefix}❌ Đăng lỗi{host_tag}: {brand}"
                parts = []
                if fail:
                    parts.append(f"Lỗi: {', '.join(fail)}")
                if succ:
                    parts.append(f"OK: {', '.join(succ)}")
                detail = " | ".join(parts) if parts else (task.get("progress_detail") or "Đăng thất bại")
                body = f"{vname}\n{detail}".strip()
                sound = "Basso"
            try:
                from notification_history import record_notification
                record_notification(
                    title=title,
                    body=body,
                    level="success" if st == "COMPLETED" else "error",
                    source=f"upload:{brand}",
                    sound=sound,
                )
            except Exception:
                pass
            as_code = 'on run argv\ndisplay notification (item 1 of argv) with title (item 2 of argv) sound name (item 3 of argv)\nend run'
            import subprocess
            subprocess.Popen(
                ["osascript", "-e", as_code, body[:240], title[:120], sound],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


_SAFE_JSON_WRITE_LOCK = threading.RLock()


def safe_json_write(file_path: str, data: dict, indent: int = 2):







    """Ghi file JSON an toàn qua file tạm kèm lock tránh corrupt / race condition."""







    tmp_path = f"{file_path}.tmp.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:6]}"







    with _SAFE_JSON_WRITE_LOCK:







        try:







            os.makedirs(os.path.dirname(file_path), exist_ok=True)







            with open(tmp_path, "w", encoding="utf-8") as f:







                json.dump(data, f, ensure_ascii=False, indent=indent)







                f.flush()







                os.fsync(f.fileno())







            os.replace(tmp_path, file_path)







        except Exception as e:







            if os.path.exists(tmp_path):







                try:







                    os.remove(tmp_path)







                except Exception:







                    pass







            raise e















def save_persisted_tasks():







    with tasks_lock:







        try:







            items = list(tasks.items())[-MAX_TASKS_HISTORY:]







            safe_json_write(TASKS_STORAGE_PATH, dict(items))







        except Exception as e:







            print(f"⚠️ Không thể lưu {TASKS_STORAGE_PATH}: {e}")































load_persisted_tasks()































def inject_task_into_analytics_cache(task):















    """















    Tự động đồng bộ ngay lập tức video vừa đăng thành công vào analytics_cache.json















    để người dùng mở tab Thống kê là thấy ngay lập tức mà không cần chờ quét ngầm.















    """















    if not task:















        return















    brand_key = task.get("brand_key")















    if not brand_key:















        return















    results = task.get("results", {})















    if not results:















        return































    try:















        from fetch_analytics import load_cached_analytics, save_cached_analytics, parse_video_sort_key















        cached_obj = load_cached_analytics()















        if not cached_obj or not isinstance(cached_obj, dict) or "data" not in cached_obj:















            return































        cache_data = cached_obj["data"]















        if brand_key not in cache_data:















            return































        brand_data = cache_data[brand_key]















        platforms = brand_data.setdefault("platforms", {})















        now_dt = datetime.now()















        now_str = now_dt.strftime("%H:%M %d/%m/%Y")















        now_iso = now_dt.isoformat()















        title = task.get("title") or task.get("params", {}).get("title") or task.get("video_name") or "Video mới đăng"















        caption = task.get("caption") or task.get("params", {}).get("caption") or ""































        # 1. YouTube















        yt_res = results.get("YouTube", "")















        if yt_res and ("youtube.com" in yt_res or "youtu.be" in yt_res or len(yt_res.strip()) == 11):















            m = re.search(r'(?:shorts/|v=|be/)?([a-zA-Z0-9_-]{11})', yt_res)















            yt_id = m.group(1) if m else yt_res.strip()















            yt_plat = platforms.setdefault("youtube", {"success": True, "videos": []})















            vids = yt_plat.setdefault("videos", [])















            if not any(v.get("id") == yt_id for v in vids):















                vids.insert(0, {















                    "id": yt_id,















                    "platform": "YouTube",















                    "title": title + (" #Shorts" if "#shorts" not in title.lower() else ""),















                    "description": caption,















                    "published_at": now_str,















                    "published_at_raw": now_iso,















                    "views": 0,















                    "likes": 0,















                    "comments": 0,















                    "other_comments_count": 0,















                    "intent_comments_count": 0,















                    "subscribers_gained": "Theo kênh",















                    "avg_watch_time": "-",















                    "duration_seconds": 0,















                    "duration_fmt": "-",















                    "url": f"https://youtube.com/shorts/{yt_id}",















                    "thumbnail": f"https://i.ytimg.com/vi/{yt_id}/hqdefault.jpg",















                    "publish_source": "API",















                    "upload_source": "api",















                    "upload_source_label": "API",















                    "upload_source_detail": "YouTube Data API (Tool)",















                    "upload_source_app": "Google YouTube API",















                    "privacy_status": "public",















                    "upload_status": "processed",















                    "is_short": True,















                    "status": "published"















                })































        # 2. Facebook















        fb_res = results.get("Facebook", "")















        if fb_res and ("facebook.com" in fb_res or fb_res.isdigit()):















            m = re.search(r'(\d+)', fb_res)















            fb_id = m.group(1) if m else fb_res.strip()















            fb_plat = platforms.setdefault("facebook", {"success": True, "videos": []})















            vids = fb_plat.setdefault("videos", [])















            if not any(v.get("id") == fb_id for v in vids):















                vids.insert(0, {















                    "id": fb_id,















                    "platform": "Facebook",















                    "title": title,















                    "description": caption,















                    "published_at": now_str,















                    "published_at_raw": now_iso,















                    "views": 0,















                    "likes": 0,















                    "comments": 0,















                    "other_comments_count": 0,















                    "intent_comments_count": 0,















                    "subscribers_gained": "-",















                    "avg_watch_time": "-",















                    "duration_seconds": 0,















                    "duration_fmt": "-",















                    "url": fb_res if fb_res.startswith("http") else f"https://www.facebook.com/reel/{fb_id}",















                    "thumbnail": "",















                    "publish_source": "API",















                    "upload_source": "api",















                    "upload_source_label": "API",















                    "upload_source_detail": "Facebook Graph API (Tool)",















                    "upload_source_app": "Facebook API",















                    "status": "published"















                })































        # 3. Instagram















        ig_res = results.get("Instagram", "")















        if ig_res and ("instagram.com" in ig_res or "Media ID:" in ig_res or ig_res.isdigit()):















            m = re.search(r'(\d+)', ig_res)















            ig_id = m.group(1) if m else ig_res.strip()















            ig_url = ig_res if ig_res.startswith("http") else f"https://www.instagram.com/reel/{ig_id}/"















            ig_plat = platforms.setdefault("instagram", {"success": True, "videos": []})















            vids = ig_plat.setdefault("videos", [])















            if not any(v.get("id") == ig_id or v.get("url") == ig_url for v in vids):















                vids.insert(0, {















                    "id": ig_id,















                    "platform": "Instagram",















                    "title": title,















                    "description": caption,















                    "published_at": now_str,















                    "published_at_raw": now_iso,















                    "views": 0,















                    "likes": 0,















                    "comments": 0,















                    "other_comments_count": 0,















                    "intent_comments_count": 0,















                    "subscribers_gained": "-",















                    "avg_watch_time": "-",















                    "duration_seconds": 0,















                    "duration_fmt": "-",















                    "url": f"https://www.instagram.com/reel/{ig_id}/",















                    "thumbnail": "",















                    "publish_source": "API",















                    "upload_source": "api",















                    "upload_source_label": "API",















                    "upload_source_detail": "Instagram Graph API (Tool)",















                    "upload_source_app": "Instagram API",















                    "status": "published"















                })































        # 4. Threads















        th_res = results.get("Threads", "")















        if th_res and ("threads" in th_res or th_res.isdigit()):















            m = re.search(r'post/([a-zA-Z0-9_-]+)', th_res)















            th_id = m.group(1) if m else th_res.strip()















            th_plat = platforms.setdefault("threads", {"success": True, "videos": []})















            vids = th_plat.setdefault("videos", [])















            if not any(v.get("id") == th_id or v.get("url") == th_res for v in vids):















                vids.insert(0, {















                    "id": th_id,















                    "platform": "Threads",















                    "title": title,















                    "description": caption,















                    "published_at": now_str,















                    "published_at_raw": now_iso,















                    "views": 0,















                    "likes": 0,















                    "comments": 0,















                    "other_comments_count": 0,















                    "intent_comments_count": 0,















                    "subscribers_gained": "-",















                    "avg_watch_time": "-",















                    "duration_seconds": 0,















                    "duration_fmt": "-",















                    "url": th_res if th_res.startswith("http") else f"https://www.threads.net/post/{th_id}",















                    "thumbnail": "",















                    "publish_source": "API",















                    "upload_source": "api",















                    "upload_source_label": "API",















                    "upload_source_detail": "Threads Publishing API",















                    "upload_source_app": "Threads API",















                    "status": "published"















                })































        # Sắp xếp lại các video theo thời gian xuất bản mới nhất lên đầu















        for p_name, p_obj in platforms.items():















            if isinstance(p_obj, dict) and "videos" in p_obj:















                p_obj["videos"].sort(key=parse_video_sort_key, reverse=True)































        save_cached_analytics(cache_data, duration_sec=cached_obj.get("refresh_duration_seconds", 0))















        print(f"⚡ [Analytics Cache] Đã đồng bộ video mới đăng của {brand_key} vào cache tức thì!")















    except Exception as e_inj:















        print(f"⚠️ Lỗi inject_task_into_analytics_cache: {e_inj}")































BRANDS_CONFIG_PATH = os.path.join(POST_DIR, "config", "brands.json")















COMMENT_TXT_PATH = os.path.join(BASE_DIR, "comment.txt")































# BẢNG HASHTAG MẶC ĐỊNH CHO TỪNG KÊNH THEO CHUẨN SEO















BRAND_DEFAULT_HASHTAGS = {















    "noi_that_dung_that": [















        "Nói Thật Dùng Thật", "Noi That Dung That", "review đồ gia dụng", "do gia dung thong minh",















        "đồ gia dụng thông minh", "gia dụng tiện ích", "do dung gia dinh", "test đồ gia dụng",















        "review chân thật", "có nên mua", "trải nghiệm thực tế", "mẹo vặt gia đình",















        "đồ gia dụng shopee", "Shorts", "review gia dụng shorts"















    ],















    "yeu_da_hon_bo": [















        "Yêu Da Hơn Bồ", "Yeu Da Hon Bo", "yeudahonbo", "skincare", "chăm sóc da",















        "cham soc da", "skincare routine", "góc làm đẹp", "da căng bóng", "phục hồi da",















        "chống lão hóa", "dưỡng ẩm", "review mỹ phẩm", "tips làm đẹp", "mỹ phẩm chính hãng",















        "Shorts", "vlog làm đẹp"















    ],















    "review_that_viec_that": [















        "Review Thật Việc Thật", "Review That Viec That", "review đồ gia dụng", "test đồ gia dụng",















        "đồ gia dụng thông minh", "gia dụng tiện ích", "trải nghiệm thực tế", "đánh giá thực tế",















        "đồ dùng gia đình", "shorts", "review", "affiliate", "trending"















    ],















    "dung_roi_moi_noi": [















        "Dùng Rồi Mới Nói", "Dung Roi Moi Noi", "review đồ gia dụng", "test đồ gia dụng",















        "đồ gia dụng thông minh", "gia dụng tiện ích", "đồ dùng thông minh", "trải nghiệm thực tế",















        "đánh giá chân thật", "shorts", "review", "affiliate", "trending"















    ],















    "setup_phong_xinh": [















        "Setup Phòng Xinh", "Setup Phong Xinh", "setup bàn làm việc", "decor phòng ngủ",















        "đồ setup thông minh", "nội thất thông minh", "decor phòng trọ", "góc làm việc đẹp",















        "review đồ decor", "bàn nâng hạ", "shorts", "review", "affiliate", "trending"















    ],















    "cham_da_tiet_kiem": [















        "Chăm Da Tiết Kiệm", "Cham Da Tiet Kiem", "skincare tiết kiệm", "chăm sóc da tiết kiệm",















        "skincare bình dân", "skincare học sinh sinh viên", "mỹ phẩm ngon bổ rẻ",















        "chăm sóc da tại nhà", "review mỹ phẩm", "shorts", "review", "affiliate", "trending"















    ],















    "goc_tap_luyen": [















        "Góc Tập Luyện", "Goc Tap Luyen", "dụng cụ tập gym", "đồ tập thể dục tại nhà",















        "review đồ tập", "giảm cân tại nhà", "dụng cụ đốt mỡ", "thiết bị tập luyện",















        "tập gym tại nhà", "shorts", "review", "affiliate", "trending"















    ],















    "tu_do_mua_moi": [















        "Tủ Đồ Mùa Mới", "Tu Do Mua Moi", "thời trang nữ", "phối đồ nữ", "review quần áo nữ",















        "gợi ý phối đồ", "outfit đẹp", "haul quần áo shopee", "style hàn quốc",















        "shorts", "review", "affiliate", "trending"















    ],















    "cham_cong_nghe": [















        "Trạm Công Nghệ", "Tram Cong Nghe", "đồ công nghệ hữu ích", "phụ kiện công nghệ",















        "review đồ công nghệ", "đồ chơi công nghệ", "thiết bị thông minh", "công nghệ tiện ích",















        "shorts", "review", "affiliate", "trending"















    ],















    "quan_ao_gia_hoi": [















        "Quần Áo Giá Hời", "Quan Ao Gia Hoi", "quần áo nữ giá rẻ", "thời trang nữ giá hời",















        "review quần áo nữ", "haul quần áo shopee", "săn sale quần áo", "phối đồ nữ giá rẻ",















        "shorts", "review", "affiliate", "trending"















    ]















}































def save_brands(brands_data: dict):







    with brands_lock:







        safe_json_write(BRANDS_CONFIG_PATH, brands_data)















def load_brands():
    with brands_lock:
        with open(BRANDS_CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)


def get_brand_adspower_platform_profiles(brand_cfg: dict) -> dict:
    """Trả về dict {platform: profile_id} đã chuẩn hóa chữ thường cho 1 kênh."""
    if not isinstance(brand_cfg, dict):
        return {}
    raw = brand_cfg.get("adspower_platform_profiles")
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in raw.items():
        ks = str(k or "").lower().strip()
        vs = str(v or "").strip()
        if ks and vs:
            out[ks] = vs
    return out


def resolve_brand_adspower_id(brand_cfg: dict, platform: str = "") -> str:
    """Ưu tiên adspower_platform_profiles[platform], sau đó fallback về adspower_id mặc định của kênh."""
    if not isinstance(brand_cfg, dict):
        return ""
    plat_map = get_brand_adspower_platform_profiles(brand_cfg)
    p = str(platform or "").lower().strip()
    if p:
        p_alias = "youtube" if p == "youtube_community" else p
        if p in plat_map:
            return plat_map[p]
        if p_alias in plat_map:
            return plat_map[p_alias]
    return str(brand_cfg.get("adspower_id") or brand_cfg.get("adspower_profile_id") or "").strip()


def _is_brand_skip_shopee(brand_key: str) -> bool:
    """Kiểm tra kênh có đang bật tùy chọn '🚫 Bỏ Shopee' (không tìm/không gắn link Shopee Affiliate) hay không."""
    if not brand_key:
        return False
    try:
        bcfg = (load_brands() or {}).get(brand_key)
        return bool(isinstance(bcfg, dict) and bcfg.get("skip_shopee_search"))
    except Exception:
        return False


def _copy_latest_published_csv_to_video_folder(brand_key: str, target_video_path: str) -> dict:
    """
    Khi video không nhận diện được sản phẩm (hoặc tìm Shopee ra 0 link), tự động tìm file CSV affiliate
    trong thư mục video ĐÃ ĐĂNG gần nhất của kênh và copy thẳng vào thư mục video hiện tại
    (kèm ảnh product_* nếu có) để dùng đăng ngay mà không cần tìm Shopee / tạo batch .xlsx.
    """
    if not brand_key or not target_video_path:
        return {"success": False, "message": "Thiếu brand_key hoặc đường dẫn video."}
    if _is_brand_skip_shopee(brand_key):
        return {"success": False, "skipped": True, "message": "Kênh đang bật 'Bỏ Shopee'."}

    raw_v = str(target_video_path).strip().strip('"').strip("'")
    target_dir = raw_v if os.path.isdir(raw_v) else os.path.dirname(raw_v)
    if not target_dir or not os.path.isdir(target_dir):
        return {"success": False, "message": f"Thư mục video không tồn tại: {target_dir}"}

    dest_csv = os.path.join(target_dir, "AffiliateBatchCustomLinks.csv")

    # Nếu thư mục video đích đã có sẵn file CSV hợp lệ -> dùng luôn, không cần copy đè
    existing_csvs = [
        os.path.join(target_dir, f)
        for f in os.listdir(target_dir)
        if f.lower().endswith(".csv") and os.path.isfile(os.path.join(target_dir, f))
    ]
    source_dir_used = target_dir
    reused_existing = False
    if existing_csvs:
        existing_csvs.sort(key=lambda p: (0 if "customlink" in os.path.basename(p).lower() else 1, -os.path.getmtime(p)))
        cand_prods = parse_link_file(existing_csvs[0]) or []
        if cand_prods:
            dest_csv = existing_csvs[0]
            reused_existing = True

    if not reused_existing:
        brands = load_brands() or {}
        bdata = brands.get(brand_key) or {}
        brand_folder = bdata.get("folder") or bdata.get("name") or brand_key
        ch_path = brand_folder if os.path.isabs(str(brand_folder)) else os.path.join(AFFILIATE_ROOT, str(brand_folder))
        if not os.path.isdir(ch_path):
            return {"success": False, "message": f"Không tìm thấy thư mục kênh: {ch_path}"}

        # Tìm thư mục 'video đã đăng' của kênh
        pub_dirs = []
        for root, dirs, _ in os.walk(ch_path):
            for d in dirs:
                dl = d.lower()
                if "đã đăng" in dl or "da dang" in dl:
                    pub_dirs.append(os.path.join(root, d))
        if not pub_dirs:
            return {"success": False, "message": f"Kênh '{bdata.get('name', brand_key)}' chưa có thư mục 'video đã đăng'."}

        # Quét toàn bộ file CSV trong 'video đã đăng', ưu tiên mới nhất (mtime giảm dần)
        csv_candidates = []
        for pdir in pub_dirs:
            for root, _, files in os.walk(pdir):
                if root == pdir:
                    continue
                if os.path.abspath(root) == os.path.abspath(target_dir):
                    continue
                for f in files:
                    fl = f.lower()
                    if not fl.endswith(".csv"):
                        continue
                    fp = os.path.join(root, f)
                    try:
                        mt = os.path.getmtime(fp)
                        prio = 0 if "customlink" in fl else 1
                        csv_candidates.append((mt, -prio, fp, root))
                    except Exception:
                        pass

        csv_candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
        chosen_csv = None
        chosen_root = None
        for _, _, fp, rdir in csv_candidates:
            try:
                p_list = parse_link_file(fp) or []
                if p_list:
                    chosen_csv = fp
                    chosen_root = rdir
                    break
            except Exception:
                continue

        if not chosen_csv:
            return {"success": False, "message": f"Chưa tìm thấy file CSV affiliate hợp lệ nào trong 'video đã đăng' của kênh '{bdata.get('name', brand_key)}'."}

        import shutil as _shutil
        _shutil.copyfile(chosen_csv, dest_csv)
        source_dir_used = chosen_root
        # Copy thêm ảnh product_* (nếu có) để Zalo Video gắn ảnh sản phẩm mượt mà
        try:
            for fn in os.listdir(chosen_root):
                fl = fn.lower()
                if fl.startswith("product_") and fl.endswith((".jpg", ".jpeg", ".png", ".webp")):
                    src_img = os.path.join(chosen_root, fn)
                    dst_img = os.path.join(target_dir, fn)
                    if os.path.isfile(src_img) and not os.path.exists(dst_img):
                        _shutil.copyfile(src_img, dst_img)
        except Exception:
            pass

    parsed_products = parse_link_file(dest_csv) or []
    tag_lines = []
    for p in parsed_products:
        plat = p.get("platform") or ""
        link = p.get("link") or ""
        if plat and link:
            tag_lines.append(f"{plat}: {link}")
        elif link:
            tag_lines.append(link)

    src_label = os.path.basename(source_dir_used)
    msg = (
        f"✅ Đã dùng sẵn file CSV có trong folder video ({len(parsed_products)} link)."
        if reused_existing
        else f"♻️ Không tìm thấy sản phẩm mới — đã tự copy file CSV từ video đã đăng gần nhất ({src_label}) vào folder video ({len(parsed_products)} link)!"
    )
    return {
        "success": True,
        "brand_key": brand_key,
        "csv_path": dest_csv,
        "file_path": dest_csv,
        "source_folder": source_dir_used,
        "source_video_name": src_label,
        "reused_existing": reused_existing,
        "count": len(parsed_products),
        "products": parsed_products,
        "custom_links": parsed_products,
        "tag_lines": tag_lines,
        "message": msg,
    }































def load_comment_templates():















    if os.path.exists(COMMENT_TXT_PATH):















        with open(COMMENT_TXT_PATH, "r", encoding="utf-8") as f:















            lines = [line.strip() for line in f if line.strip()]















            if lines:















                return lines















    return [















        "Link sản phẩm ở đây cho ai cần nha: ",















        "Link sp mình mua ở đây nhé, mọi người tham khảo nha: ",















        "Link săn deal/mua hàng chính hãng ở đây nha cả nhà: ",















        "Mình để sẵn link mua hàng ở đây cho mọi người nè: ",















        "Link sản phẩm ở đây: "















    ]































def format_affiliate_comments(products, brand_key, comment_templates=None):















    """















    Tạo nội dung bình luận affiliate theo đúng chuẩn 5 mẫu câu người dùng yêu cầu:















    1. Link sản phẩm ở đây cho ai cần nha: <link>















    2. Link sp mình mua ở đây nhé, mọi người tham khảo nha: <link>















    3. Link săn deal/mua hàng chính hãng ở đây nha cả nhà: <link>















    4. Mình để sẵn link mua hàng ở đây cho mọi người nè: <link>















    5. Link sản phẩm ở đây: <link>















    Nếu có nhiều hơn link sản phẩm thì lặp lại tuần tự theo vòng tròn (idx % len(templates)).















    """















    if not products:















        return []































    if not comment_templates:















        comment_templates = load_comment_templates()































    if not comment_templates:















        comment_templates = [















            "Link sản phẩm ở đây cho ai cần nha: ",















            "Link sp mình mua ở đây nhé, mọi người tham khảo nha: ",















            "Link săn deal/mua hàng chính hãng ở đây nha cả nhà: ",















            "Mình để sẵn link mua hàng ở đây cho mọi người nè: ",















            "Link sản phẩm ở đây: "















        ]































    # Deduplicate sản phẩm theo link để đảm bảo mỗi link affiliate chỉ xuất hiện đúng 1 lần duy nhất















    seen_links = set()















    unique_products = []















    for p in products:















        raw_lnk = (p.get("link") or "").strip()















        clean_lnk = raw_lnk.rstrip("/?#&").lower()















        if clean_lnk and clean_lnk not in seen_links:















            seen_links.add(clean_lnk)















            unique_products.append(p)

    # Giới hạn cứng tối đa 3 sản phẩm affiliate cho mỗi nền tảng
    products = unique_products[:3]

    if not products:















        return []































    # Định dạng từng comment riêng biệt tuần tự theo đúng 5 mẫu câu yêu cầu















    comments = []















    seen_cmts = set()















    for idx, p in enumerate(products):















        link = p.get("link", "").strip()















        if not link:















            continue















        prefix = comment_templates[idx % len(comment_templates)].strip()















        if not (prefix.endswith(":") or prefix.endswith(" ") or prefix.endswith("!") or prefix.endswith(".")):















            prefix += ":"















        c_str = f"{prefix} {link}".strip()















        if c_str not in seen_cmts:















            seen_cmts.add(c_str)















            comments.append(c_str)































    return comments































def get_existing_yt_comments(youtube_service, video_id):















    """Lấy danh sách các bình luận và link affiliate đã có trên video YouTube để chống trùng lặp."""















    existing_texts = set()















    existing_links = set()















    if not youtube_service or not video_id:















        return existing_texts, existing_links















    try:















        threads_res = youtube_service.commentThreads().list(















            part="snippet",















            videoId=video_id,















            maxResults=100















        ).execute()















        for item in threads_res.get("items", []):















            top_snippet = item.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})















            t_text = (top_snippet.get("textOriginal") or top_snippet.get("textDisplay") or "").strip()















            if t_text:















                existing_texts.add(t_text.lower())















                for u in re.findall(r'https?://[^\s<>"]+', t_text):















                    existing_links.add(u.rstrip("/?#&").lower())















    except Exception as _e_list:















        print(f"ℹ️ Không thể đọc comment hiện có trên video YouTube {video_id}: {_e_list}")















    return existing_texts, existing_links































def is_duplicate_yt_comment(comment_text, existing_texts, existing_links):















    """Kiểm tra xem nội dung comment hoặc link affiliate trong comment đã tồn tại trên video chưa."""















    if not comment_text:















        return False















    c_lower = comment_text.strip().lower()















    if c_lower in existing_texts:















        return True















    urls = [u.rstrip("/?#&").lower() for u in re.findall(r'https?://[^\s<>"]+', comment_text)]















    if urls and any(u in existing_links for u in urls):















        return True















    return False































# ──────── PROACTIVE TOKEN REFRESH ────────















YOUTUBE_SCOPES = [















    "https://www.googleapis.com/auth/youtube.upload",















    "https://www.googleapis.com/auth/youtube.force-ssl",















    "https://www.googleapis.com/auth/youtube.readonly"















]















FB_APP_ID = "2678374879231329"















FB_APP_SECRET = "975ca71ab78e1676c5dd4fc356ce337f"































def ensure_valid_tokens(brand_key, platform):















    """















    Proactive Token Refresh: Tự động kiểm tra và làm mới token trước khi upload:















    - YouTube: Kiểm tra expiry hoặc creds.expired. Nếu token hết hạn hoặc còn dưới 24h,















      tự động refresh qua Request() và ghi đè token mới vào file json của brand.















    - Meta (Facebook/Instagram): Kiểm tra token qua GET /debug_token hoặc GET /{id}.















      Nếu token còn dưới 24h hoặc bị invalid, tự động trigger script gia hạn token dài hạn (fb_exchange_token).















    """















    brands = load_brands()















    brand_cfg = brands.get(brand_key, {})















    if not brand_cfg:















        return {"success": False, "message": f"Không tìm thấy brand: {brand_key}"}































    plat = platform.lower().strip()































    # 1. YOUTUBE TOKEN REFRESH















    if plat == "youtube":















        yt_cfg = brand_cfg.get("youtube", {})















        tok_file = yt_cfg.get("token_file")















        if not tok_file:















            return {"success": False, "message": f"Chưa cấu hình YouTube token_file cho kênh {brand_key}"}































        tok_path = os.path.join(POST_DIR, tok_file) if not os.path.isabs(tok_file) else tok_file















        if not os.path.exists(tok_path):















            return {"success": False, "message": f"Không tìm thấy file token YouTube: {tok_path}"}































        try:















            creds = Credentials.from_authorized_user_file(tok_path)















            needs_refresh = False































            # Kiểm tra thời gian hết hạn (expiry)















            if creds.expiry:















                now_utc = datetime.now(timezone.utc)















                exp_dt = creds.expiry.replace(tzinfo=timezone.utc) if creds.expiry.tzinfo is None else creds.expiry















                # Nếu hết hạn hoặc còn hiệu lực dưới 24 giờ















                if exp_dt - now_utc < timedelta(hours=24):















                    needs_refresh = True















            elif creds.expired:















                needs_refresh = True































            if needs_refresh or (creds.expired and creds.refresh_token):















                print(f"🔄 [YouTube Token] Token kênh {brand_key} sắp/đã hết hạn (<24h). Đang tự động làm mới...")















                creds.refresh(Request())















                with open(tok_path, "w", encoding="utf-8") as tf:















                    tf.write(creds.to_json())















                print(f"  ✅ [YouTube Token] Đã làm mới token thành công và cập nhật vào {os.path.basename(tok_path)}!")















                return {"success": True, "refreshed": True, "message": "Token YouTube đã được làm mới thành công"}















            return {"success": True, "refreshed": False, "message": "Token YouTube còn hiệu lực"}















        except Exception as e:















            print(f"  ⚠️ [YouTube Token] Lỗi kiểm tra/refresh token cho {brand_key}: {e}")















            return {"success": False, "message": f"Lỗi refresh token YouTube: {e}"}































    # 2. META TOKEN (FACEBOOK / INSTAGRAM)















    elif plat in ["facebook", "instagram"]:















        target_cfg = brand_cfg.get(plat, {})















        cur_token = target_cfg.get("access_token")















        target_id = target_cfg.get("page_id") if plat == "facebook" else target_cfg.get("ig_user_id")































        if not cur_token or not target_id:















            return {"success": False, "message": f"Chưa cấu hình token hoặc ID cho {plat} kênh {brand_key}"}































        try:















            # Kiểm tra thời hạn token qua debug_token hoặc graph API















            debug_url = "https://graph.facebook.com/v19.0/debug_token"















            r_debug = requests.get(debug_url, params={"input_token": cur_token, "access_token": cur_token}, timeout=10)















            token_valid = True















            expires_at = None































            if r_debug.status_code == 200:















                dbg_data = r_debug.json().get("data", {})















                token_valid = dbg_data.get("is_valid", False)















                expires_at = dbg_data.get("expires_at", 0)  # 0 nghĩa là token không bao giờ hết hạn (vĩnh viễn)































            # Nếu token có hạn (expires_at > 0) và còn dưới 24h (hoặc không hợp lệ)















            now_ts = int(time.time())















            if not token_valid or (expires_at and expires_at > 0 and (expires_at - now_ts < 86400)):















                print(f"🔄 [Meta Token] Token {plat} kênh {brand_key} sắp hết hạn (<24h). Đang gia hạn fb_exchange_token...")















                















                # Gọi fb_exchange_token đổi token dài hạn















                resp_ex = requests.get(















                    "https://graph.facebook.com/v21.0/oauth/access_token",















                    params={















                        "grant_type": "fb_exchange_token",















                        "client_id": FB_APP_ID,















                        "client_secret": FB_APP_SECRET,















                        "fb_exchange_token": cur_token,















                    },















                    timeout=20















                )















                ex_data = resp_ex.json()















                new_tok = ex_data.get("access_token")































                if new_tok:















                    # Nếu là Facebook page token, lấy Page Access Token vĩnh viễn qua /me/accounts















                    page_id = brand_cfg.get("facebook", {}).get("page_id")















                    updated_token = new_tok















                    try:















                        r_acc = requests.get(















                            "https://graph.facebook.com/v21.0/me/accounts",















                            params={"access_token": new_tok, "fields": "id,name,access_token", "limit": 100},















                            timeout=20















                        )















                        if r_acc.status_code == 200:















                            for p_acc in r_acc.json().get("data", []):















                                if str(p_acc.get("id")) == str(page_id):















                                    updated_token = p_acc.get("access_token", new_tok)















                                    break















                    except Exception:















                        pass































                    # Cập nhật brands.json















                    brands[brand_key][plat]["access_token"] = updated_token















                    if plat == "facebook" and "instagram" in brands[brand_key]:















                        # Instagram thường dùng chung Page Access Token















                        brands[brand_key]["instagram"]["access_token"] = updated_token































                    with open(BRANDS_CONFIG_PATH, "w", encoding="utf-8") as f:















                        json.dump(brands, f, indent=4, ensure_ascii=False)































                    print(f"  ✅ [Meta Token] Đã gia hạn và cập nhật token cho kênh {brand_key}!")















                    return {"success": True, "refreshed": True, "message": "Token Meta đã được gia hạn"}















                else:















                    print(f"  ⚠️ [Meta Token] Không thể gia hạn token: {ex_data}")















            return {"success": True, "refreshed": False, "message": "Token Meta còn hiệu lực"}















        except Exception as e:















            print(f"  ⚠️ [Meta Token] Lỗi kiểm tra token {plat} cho {brand_key}: {e}")















            return {"success": False, "message": f"Lỗi Meta token check: {e}"}































    return {"success": True, "message": f"Nền tảng {plat} không cần refresh token đặc biệt"}































_SHORT_URL_NAME_CACHE = {}































def extract_product_name_from_url(url):















    """Trích xuất tên sản phẩm từ đường dẫn Shopee gốc nếu file không có cột tên, hỗ trợ tự động giải mã link rút gọn s.shopee.vn/shp.ee"""















    if not url:















        return ""















    if url in _SHORT_URL_NAME_CACHE:















        return _SHORT_URL_NAME_CACHE[url]















    try:















        import urllib.parse















        parsed = urllib.parse.urlparse(url)















        host = (parsed.netloc or "").lower()















        path = parsed.path















        parts = [p for p in path.split('/') if p]































        # 1. Nếu là link rút gọn Shopee (s.shopee.vn, shp.ee), giải mã redirect để lấy URL gốc















        if any(sh in host for sh in ["s.shopee.vn", "shp.ee"]):















            try:















                import urllib.request















                req = urllib.request.Request(















                    url,















                    headers={















                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"















                    }















                )















                with urllib.request.urlopen(req, timeout=3.5) as resp:















                    final_url = resp.geturl()















                    if final_url and "shopee.vn" in final_url and final_url != url:















                        parsed_final = urllib.parse.urlparse(final_url)















                        final_parts = [p for p in parsed_final.path.strip("/").split("/") if p]















                        if final_parts:















                            final_slug = final_parts[0]















                            if "-i." in final_slug:















                                final_slug = final_slug.split("-i.")[0]















                            decoded_name = urllib.parse.unquote(final_slug).replace("-", " ").strip()















                            if decoded_name and not decoded_name.startswith("http") and len(decoded_name) > 3:















                                _SHORT_URL_NAME_CACHE[url] = decoded_name















                                return decoded_name















            except Exception as _e_resolve:















                pass































        # 2. Xử lý URL Shopee gốc thông thường















        if parts:















            slug = parts[0]















            if '-i.' in slug:















                slug = slug.split('-i.')[0]















            decoded = urllib.parse.unquote(slug).replace('-', ' ').strip()















            if decoded and not decoded.startswith("http"):















                _SHORT_URL_NAME_CACHE[url] = decoded















                return decoded















    except Exception:















        pass















    return ""































# ─────────────────────────────────────────────────────────────────────────────















# CẤU HÌNH & HELPER SHOPEE BATCH CUSTOM LINKS & NỀN TẢNG















# ─────────────────────────────────────────────────────────────────────────────































# Bảng mapping chuẩn Sub_id3 theo từng kênh















CHANNEL_SUB_ID3 = {















    "noi_that_dung_that": "noithatdungthat",















    "dung_roi_moi_noi": "dungroimoinoi",















    "review_that_viec_that": "reviewthatt",















    "setup_phong_xinh": "setupphongxinh",















    "tu_do_mua_moi": "tudomuamoi",















    "cham_cong_nghe": "tramcongnghe",















    "goc_tap_luyen": "goctapluyen",















    "cham_da_tiet_kiem": "chamdatietkiem",















    "quan_ao_gia_hoi": "quanaogiahoi",















    "yeu_da_hon_bo": "yeudahonbo",
    "tram_sac_tam_hon": "tramsactamhon",
    "o_chuot_5_0": "ochuot50",
    "tu_do_khong_day": "tudokhongday",
    "luong_bay_theo_gio": "luongbaytheogio",
    "hoi_luoi_viec_nha": "hoiluoiviecnha",
    "sen_cay_thue": "sencaythue",
    "boc_phot_quang_cao": "bocphotquangcao"
}































# 7 Nền tảng chuẩn theo cấu trúc Batch Custom Links Shopee















BATCH_CUSTOM_PLATFORMS = [















    "facebook",















    "instagram",















    "threads",















    "shopeevideo",















    "zalovideo",















    "pinterest",















    "youtube"















]































def remove_accents_str(input_str: str) -> str:















    """Xóa dấu tiếng Việt, chuyển về ký tự ASCII không dấu"""















    if not input_str:















        return ""















    import unicodedata















    nfkd_form = unicodedata.normalize('NFKD', input_str)















    return "".join([c for c in nfkd_form if not unicodedata.combining(c)])































def normalize_platform_name(val: str) -> str:















    """Chuẩn hóa tên nền tảng từ Sub_id1 hoặc tên cột/folder sang mã chuẩn"""















    if not val:















        return ""















    v = str(val).strip().lower()















    if any(k in v for k in ["facebook", "fb", "reels"]):















        return "facebook"















    if any(k in v for k in ["youtube", "yt", "shorts"]):















        return "youtube"















    if any(k in v for k in ["instagram", "ig", "insta"]):















        return "instagram"















    if any(k in v for k in ["threads", "th"]):















        return "threads"















    if any(k in v for k in ["shopeevideo", "shopee video", "shopee_video"]):















        return "shopeevideo"















    if any(k in v for k in ["zalovideo", "zalo video", "zalo_video", "zalo"]):















        return "zalovideo"















    if any(k in v for k in ["pinterest", "pin"]):















        return "pinterest"















    return v































def detect_platform_from_path(file_path: str) -> str:















    """Tự động nhận diện nền tảng nếu file nằm trong folder mang tên nền tảng (Link customed\\Facebook, ...)"""















    if not file_path:















        return ""















    fp_lower = file_path.lower().replace("/", "\\")















    if "\\facebook\\" in fp_lower or "\\facebook " in fp_lower or fp_lower.endswith("\\facebook"):















        return "facebook"















    if "\\youtube\\" in fp_lower or "\\youtube " in fp_lower or fp_lower.endswith("\\youtube"):















        return "youtube"















    if "\\instagram\\" in fp_lower or "\\instagram " in fp_lower or fp_lower.endswith("\\instagram"):















        return "instagram"















    if "\\threads\\" in fp_lower or "\\threads " in fp_lower or fp_lower.endswith("\\threads"):















        return "threads"















    if "\\shopee video\\" in fp_lower or "\\shopeevideo\\" in fp_lower:















        return "shopeevideo"















    if "\\zalo video\\" in fp_lower or "\\zalovideo\\" in fp_lower:















        return "zalovideo"















    if "\\pinterest\\" in fp_lower:















        return "pinterest"















    return ""































def make_sub_id2(url: str, idx: int = 1, prefix: str = None, video_name: str = None) -> str:















    """















    Tạo mã Sub_id2 chuẩn Shopee Affiliate (chữ, số không dấu, tối đa 20 ký tự, e.g. okhoaso1, okhoaso2).















    Ưu tiên: prefix người dùng nhập > slug tên sản phẩm trích xuất từ link gốc > tên video > sp{idx}.















    """















    if prefix:















        p_clean = re.sub(r'[^a-zA-Z0-9]', '', remove_accents_str(prefix).lower())















        if p_clean:















            return f"{p_clean[:14]}{idx}"















    try:















        import urllib.parse















        parsed = urllib.parse.urlparse(url)















        path = parsed.path.strip('/')















        parts = [p for p in path.split('/') if p]















        if parts:















            slug = parts[0]















            if '-i.' in slug:















                slug = slug.split('-i.')[0]















            decoded_slug = urllib.parse.unquote(slug)















            words = decoded_slug.replace('-', ' ').split()[:3]















            short_str = ''.join(words)















            slug_clean = re.sub(r'[^a-zA-Z0-9]', '', remove_accents_str(short_str).lower())















            if slug_clean:















                return f"{slug_clean[:14]}{idx}"















    except Exception:















        pass















    if video_name:















        v_clean = re.sub(r'[^a-zA-Z0-9]', '', remove_accents_str(video_name).lower())















        if v_clean:















            return f"{v_clean[:14]}{idx}"















    return f"sp{idx}"































def get_brand_sub_id3(brand_key: str) -> str:















    """Lấy Sub_id3 theo cấu hình của kênh, fallback sang slug không dấu của brand_key"""















    if brand_key in CHANNEL_SUB_ID3:















        return CHANNEL_SUB_ID3[brand_key]















    return re.sub(r'[^a-zA-Z0-9]', '', remove_accents_str(brand_key).lower())































def get_brand_key_from_sub_id3(sub_id3: str) -> str:















    """Tìm brand_key từ Sub_id3 trong file Shopee Batch Custom Links"""















    if not sub_id3:















        return ""















    s_clean = re.sub(r'[^a-zA-Z0-9]', '', remove_accents_str(sub_id3).lower())















    for k, v in CHANNEL_SUB_ID3.items():















        if v.lower() == s_clean:















            return k















        if re.sub(r'[^a-zA-Z0-9]', '', k.lower()) == s_clean:















            return k















    return ""































# ─── BỘ CHỈ MỤC & TÌM KIẾM SẢN PHẨM AFFILIATE TỪ KHO LINK CŨ ───















_AFFILIATE_CATALOG_CACHE = {"timestamp": 0, "items": []}































def build_affiliate_catalog(force_refresh=False):















    """















    Quét và lập chỉ mục toàn bộ sản phẩm affiliate từ:















    1. C:\\Affiliate\\Tổng hợp Link Affiliate (tất cả các Batch 1, Batch 2,...)















    2. C:\\Affiliate\\<Brand>\\Link customed và các thư mục video có file AffiliateBatchCustomLinks*.csv















    3. upload_tasks_history.json















    Trả về danh sách các sản phẩm kèm tên, sub_id2, sub_id3, brand_key, và bảng link theo platform.















    """















    now = time.time()















    if not force_refresh and _AFFILIATE_CATALOG_CACHE["items"] and (now - _AFFILIATE_CATALOG_CACHE["timestamp"] < 30):















        return _AFFILIATE_CATALOG_CACHE["items"]































    import urllib.parse















    catalog = []















    seen_dict = {}































    def _extract_name_from_url(url, fallback=""):















        if not url:















            return fallback















        slug = url.split("?")[0].split("shopee.vn/")[-1]















        if "-i." in slug:















            slug = slug.split("-i.")[0]















        decoded = urllib.parse.unquote(slug).replace("-", " ").strip()















        return decoded if decoded and not decoded.startswith("http") and len(decoded) > 2 else fallback































    # 1. Quét C:\Affiliate\Tổng hợp Link Affiliate















    tong_hop = os.path.join(AFFILIATE_ROOT, "Tổng hợp Link Affiliate")















    if os.path.exists(tong_hop):















        for root, dirs, files in os.walk(tong_hop):















            for f in files:















                ext = os.path.splitext(f)[1].lower()















                if ext in [".csv", ".xlsx"] and ("affiliatebatchcustomlinks" in f.lower() or "master" in f.lower()):















                    fp = os.path.join(root, f)















                    try:















                        if ext == ".csv":















                            with open(fp, "r", encoding="utf-8-sig", errors="ignore") as cf:















                                reader = csv.DictReader(cf)















                                for row in reader:















                                    orig = (row.get("Liên kết gốc") or "").strip()















                                    conv = (row.get("Liên kết chuyển đổi") or "").strip()















                                    sub1 = (row.get("Sub_id1") or "").strip().lower()















                                    sub2 = (row.get("Sub_id2") or "").strip()















                                    sub3 = (row.get("Sub_id3") or "").strip().lower()















                                    if orig and conv:















                                        p_name = _extract_name_from_url(orig, sub2)















                                        bkey = get_brand_key_from_sub_id3(sub3)















                                        k = (orig, sub2, sub3)















                                        if k not in seen_dict:















                                            item = {















                                                "name": p_name,















                                                "orig": orig,















                                                "sub2": sub2,















                                                "sub3": sub3,















                                                "brand_key": bkey,















                                                "platforms": {}















                                            }















                                            if sub1:















                                                item["platforms"][sub1] = conv















                                            seen_dict[k] = item















                                            catalog.append(item)















                                        else:















                                            if sub1:















                                                seen_dict[k]["platforms"][sub1] = conv















                    except Exception:















                        pass































    # 2. Quét các kênh trong C:\Affiliate















    try:















        brands = load_brands()















        for bk, bcfg in brands.items():















            b_folder = bcfg.get("folder") or bk















            b_dir = os.path.join(AFFILIATE_ROOT, b_folder)















            if not os.path.exists(b_dir):















                continue















            for root, dirs, files in os.walk(b_dir):















                if "video_douyin" in root.lower():















                    continue















                for f in files:















                    if f.lower().endswith(".csv") and "affiliatebatchcustomlinks" in f.lower():















                        fp = os.path.join(root, f)















                        try:















                            with open(fp, "r", encoding="utf-8-sig", errors="ignore") as cf:















                                reader = csv.DictReader(cf)















                                for row in reader:















                                    orig = (row.get("Liên kết gốc") or row.get("Link Shopee") or "").strip()















                                    conv = (row.get("Liên kết chuyển đổi") or row.get("Link Shopee") or "").strip()















                                    sub1 = (row.get("Sub_id1") or "").strip().lower()















                                    sub2 = (row.get("Sub_id2") or "").strip()















                                    sub3 = (row.get("Sub_id3") or "").strip().lower() or get_brand_sub_id3(bk)















                                    name_col = (row.get("Tên sản phẩm") or "").strip()















                                    p_name = name_col or _extract_name_from_url(orig, sub2)















                                    if orig and conv:















                                        k = (orig, sub2, sub3)















                                        if k not in seen_dict:















                                            item = {















                                                "name": p_name,















                                                "orig": orig,















                                                "sub2": sub2,















                                                "sub3": sub3,















                                                "brand_key": bk,















                                                "platforms": {}















                                            }















                                            if sub1:















                                                item["platforms"][sub1] = conv















                                            seen_dict[k] = item















                                            catalog.append(item)















                                        else:















                                            if sub1:















                                                seen_dict[k]["platforms"][sub1] = conv















                        except Exception:















                            pass















    except Exception:















        pass































    # 3. Quét upload_tasks_history.json















    history_path = os.path.join(POST_DIR, "config", "upload_tasks_history.json")















    if os.path.exists(history_path):















        try:















            with open(history_path, "r", encoding="utf-8", errors="ignore") as hf:















                history = json.load(hf)















                for tid, t in history.items():















                    bk = (t.get("brand_key") or "").strip().lower()















                    params = t.get("params", {})















                    prods = params.get("products", [])















                    for p in prods:















                        name = p.get("name") or ""















                        link = p.get("link") or ""















                        link_goc = p.get("link_goc") or ""















                        plat = (p.get("platform") or "").strip().lower()















                        sub2 = p.get("sub_id2") or ""















                        p_name = _extract_name_from_url(link_goc, name or sub2)















                        if not p_name or len(p_name) < 3 or p_name.startswith("http"):















                            p_name = name or "Sản phẩm chính hãng"















                        if link:















                            k = (link_goc or link, sub2, bk)















                            if k not in seen_dict:















                                item = {















                                    "name": p_name,















                                    "orig": link_goc,















                                    "sub2": sub2,















                                    "sub3": bk,















                                    "brand_key": bk,















                                    "platforms": {}















                                }















                                if plat:















                                    item["platforms"][plat] = link















                                else:















                                    item["platforms"]["general"] = link















                                seen_dict[k] = item















                                catalog.append(item)















                            else:















                                if plat:















                                    seen_dict[k]["platforms"][plat] = link















        except Exception:















            pass































    _AFFILIATE_CATALOG_CACHE["timestamp"] = now















    _AFFILIATE_CATALOG_CACHE["items"] = catalog















    return catalog































def compute_product_similarity(query: str, target_name: str, sub2: str = "", query_brand: str = "", target_brand: str = "") -> int:















    """















    Tính điểm độ tương đồng giữa tên sản phẩm do AI nhận diện và sản phẩm trong kho (thang điểm 0 - 100).















    """















    if not query or not target_name:















        return 0































    q_norm = remove_accents_str(query).strip().lower()















    t_norm = remove_accents_str(target_name).strip().lower()















    s2_norm = remove_accents_str(sub2).strip().lower()































    if not q_norm or not t_norm:















        return 0































    # 1. Khớp chuỗi con trực tiếp (Exact substring containment)















    score = 0















    if q_norm == t_norm:















        score = 100















    elif q_norm in t_norm:















        # Nếu cụm từ nhận diện nằm trọn trong tên sản phẩm đầy đủ















        score = 95















    elif t_norm in q_norm:















        score = 90















    else:















        # 2. So khớp tập từ khóa (Token matching)















        q_tokens = set(re.findall(r'[a-z0-9]+', q_norm))















        t_tokens = set(re.findall(r'[a-z0-9]+', t_norm))































        stop_words = {















            'cho', 'va', 'cua', 'co', 'o', 'la', 'nhung', 'cac', 'thi', 'loai',















            'mau', 'chat', 'lieu', 'cao', 'cap', 'chinh', 'hang', 'tien', 'loi',















            'chong', 'giup', 'tot', 'rat', 'sieu', 'chuan', 'dep', 'hot'















        }















        q_sig = q_tokens - stop_words















        t_sig = t_tokens - stop_words































        if not q_sig:















            q_sig = q_tokens















        if not t_sig:















            t_sig = t_tokens































        common = q_sig & t_sig















        if not common:















            # Kiểm tra xem có từ nào trong q_tokens xuất hiện trong sub2 không















            sub2_hit = any(len(tok) >= 3 and tok in s2_norm for tok in q_sig)















            return 30 if sub2_hit else 0































        # Nếu toàn bộ từ quan trọng của query nằm trong target















        if q_sig.issubset(t_sig):















            score = 90















        else:















            ratio = len(common) / len(q_sig)















            score = int(ratio * 80)































        # Thưởng điểm nếu sub2 khớp















        for tok in q_sig:















            if len(tok) >= 3 and tok in s2_norm:















                score += 10















                break































    # 3. Ưu tiên kênh cùng thương hiệu (Brand bias bonus)















    if query_brand and target_brand:















        q_b_clean = re.sub(r'[^a-zA-Z0-9]', '', remove_accents_str(query_brand).lower())















        t_b_clean = re.sub(r'[^a-zA-Z0-9]', '', remove_accents_str(target_brand).lower())















        q_sub3 = CHANNEL_SUB_ID3.get(query_brand, "").lower()















        if q_b_clean == t_b_clean or (q_sub3 and q_sub3 == t_b_clean):















            score += 10































    return min(score, 100)































def find_best_matching_products(detected_product_names: list, brand_key: str = None, min_score: int = 45) -> list:















    """















    Tìm kiếm và đối soát các sản phẩm do Gemini phát hiện trực tiếp trong file















    DANH_SACH_LINK_GOC_VA_RUT_GON_<CHANNEL>.xlsx của kênh đó.















    Trả về cả Link Gốc Shopee và Link Rút Gọn tương ứng của sản phẩm.















    """















    if not detected_product_names:















        return []































    try:















        import sys















        if r"C:\Affiliate" not in sys.path:















            sys.path.append(r"C:\Affiliate")















        from link_tracker_sync import match_products_in_channel_file















        return match_products_in_channel_file(brand_key, detected_product_names, min_score=min_score)















    except Exception as _e_match:















        print(f"⚠️ Lỗi khi match_products_in_channel_file({brand_key}): {_e_match}")















        return []































def get_platform_comments(products, target_platform, brand_key, comment_templates=None):















    """















    Lấy danh sách bình luận affiliate theo đúng chuẩn 5 mẫu câu,















    nếu products có gắn platform (từ Sub_id1 hoặc thư mục customed) thì lọc CHÍNH XÁC link của nền tảng đó.















    Nếu không có sản phẩm nào cho nền tảng đó (ví dụ file chung không chia nền tảng), fallback về toàn bộ products.















    """















    if not products:















        return []















    















    norm_target = normalize_platform_name(target_platform)















    has_platform_info = any(bool(p.get("platform")) for p in products)















    















    if has_platform_info:















        matched_products = [















            p for p in products 















            if normalize_platform_name(p.get("platform")) == norm_target















        ]















        if matched_products:















            return format_affiliate_comments(matched_products, brand_key, comment_templates)















    















    # Fallback nếu không có platform tag hoặc không có link nào khớp: dùng toàn bộ products















    return format_affiliate_comments(products, brand_key, comment_templates)































def parse_link_file(file_path):















    """Hỗ trợ đọc cả file .xlsx và .csv linh hoạt, tự động nhận diện cấu trúc file Shopee Affiliate Batch Links (kèm Sub_id1 nền tảng)"""















    products = []















    if not os.path.exists(file_path):















        return products































    file_plat_fallback = detect_platform_from_path(file_path)































    if file_path.lower().endswith(".csv"):















        encodings = ["utf-8-sig", "utf-8", "cp1258", "latin1"]















        for enc in encodings:















            try:















                with open(file_path, "r", encoding=enc) as f:















                    reader = list(csv.reader(f))















                    if not reader:















                        continue















                    header = [str(c or "").strip().lower() for c in reader[0]]















                    name_col, link_col, goc_col = None, None, None















                    sub1_col, sub2_col, sub3_col = None, None, None































                    # 1. Quét tìm vị trí cột dựa trên tiêu đề















                    for idx, col_name in enumerate(header):















                        if any(k in col_name for k in ["chuyển đổi", "chuyen doi", "affiliate", "rút gọn", "rut gon", "short"]):















                            link_col = idx















                        elif any(k in col_name for k in ["liên kết gốc", "lien ket goc", "link gốc", "link goc", "shopee gốc"]):















                            goc_col = idx















                        elif any(k in col_name for k in ["tên", "ten", "title", "product"]):















                            name_col = idx















                        elif any(k in col_name for k in ["sub_id1", "sub1", "nền tảng", "nen tang", "platform"]):















                            sub1_col = idx















                        elif any(k in col_name for k in ["sub_id2", "sub2"]):















                            sub2_col = idx















                        elif any(k in col_name for k in ["sub_id3", "sub3"]):















                            sub3_col = idx































                    # 2. Xử lý từng dòng dữ liệu















                    for i, row in enumerate(reader[1:], 2):















                        if not any(row):















                            continue















                        















                        target_link = ""















                        target_name = ""















                        link_goc = ""















                        sub_id1_val = ""















                        sub_id2_val = ""































                        # Nếu đã xác định được cột qua header















                        if link_col is not None and len(row) > link_col and row[link_col].strip():















                            target_link = row[link_col].strip()















                        if goc_col is not None and len(row) > goc_col and row[goc_col].strip():















                            link_goc = row[goc_col].strip()















                        if name_col is not None and len(row) > name_col and row[name_col].strip():















                            target_name = row[name_col].strip()















                        if sub1_col is not None and len(row) > sub1_col and row[sub1_col].strip():















                            sub_id1_val = row[sub1_col].strip()















                        if sub2_col is not None and len(row) > sub2_col and row[sub2_col].strip():















                            sub_id2_val = row[sub2_col].strip()































                        # Nếu chưa tìm thấy cột từ header, tự động quét từng ô trong row để tìm link affiliate (s.shopee.vn)















                        if not target_link:















                            for c in row:















                                c_str = str(c or "").strip()















                                if "s.shopee.vn" in c_str or "shp.ee" in c_str:















                                    target_link = c_str















                                    break















                                elif "shopee.vn" in c_str and not target_link:















                                    target_link = c_str































                        # Tìm link gốc shopee nếu chưa có















                        if not link_goc:















                            for c in row:















                                c_str = str(c or "").strip()















                                if "shopee.vn/" in c_str and "s.shopee.vn" not in c_str:















                                    link_goc = c_str















                                    break































                        # Nếu không có cột tên, tự động trích xuất tên sản phẩm từ link gốc















                        if not target_name and link_goc:















                            target_name = extract_product_name_from_url(link_goc)































                        if not target_name and len(row) > 1 and row[1].strip() and not row[1].strip().startswith("http"):















                            target_name = row[1].strip()































                        # Xác định platform của dòng này















                        row_platform = normalize_platform_name(sub_id1_val) or file_plat_fallback































                        if target_link:















                            products.append({















                                "name": target_name or "Sản phẩm chính hãng",















                                "link": target_link,















                                "link_goc": link_goc,















                                "platform": row_platform,















                                "sub_id1": sub_id1_val,















                                "sub_id2": sub_id2_val















                            })































                if products:















                    break















            except Exception:















                continue















    else:















        try:















            wb = openpyxl.load_workbook(file_path, data_only=True)















            sheet = wb.active















            rows = list(sheet.iter_rows(values_only=True))















            if rows:















                header = [str(c or "").strip().lower() for c in rows[0]]















                name_col, link_col, goc_col = None, None, None















                sub1_col, sub2_col, sub3_col = None, None, None































                for idx, col_name in enumerate(header):















                    if any(k in col_name for k in ["chuyển đổi", "chuyen doi", "affiliate", "rút gọn", "rut gon", "short"]):















                        link_col = idx















                    elif any(k in col_name for k in ["liên kết gốc", "lien ket goc", "link gốc", "link goc", "shopee gốc"]):















                        goc_col = idx















                    elif any(k in col_name for k in ["tên", "ten", "title", "product"]):















                        name_col = idx















                    elif any(k in col_name for k in ["sub_id1", "sub1", "nền tảng", "nen tang", "platform"]):















                        sub1_col = idx















                    elif any(k in col_name for k in ["sub_id2", "sub2"]):















                        sub2_col = idx















                    elif any(k in col_name for k in ["sub_id3", "sub3"]):















                        sub3_col = idx































                for i, row in enumerate(rows[1:], 2):















                    if not any(row):















                        continue















                    















                    target_link = ""















                    target_name = ""















                    link_goc = ""















                    sub_id1_val = ""















                    sub_id2_val = ""































                    if link_col is not None and len(row) > link_col and row[link_col]:















                        target_link = str(row[link_col]).strip()















                    if goc_col is not None and len(row) > goc_col and row[goc_col]:















                        link_goc = str(row[goc_col]).strip()















                    if name_col is not None and len(row) > name_col and row[name_col]:















                        target_name = str(row[name_col]).strip()















                    if sub1_col is not None and len(row) > sub1_col and row[sub1_col]:















                        sub_id1_val = str(row[sub1_col]).strip()















                    if sub2_col is not None and len(row) > sub2_col and row[sub2_col]:















                        sub_id2_val = str(row[sub2_col]).strip()































                    # Quét tự động nếu không khớp header















                    if not target_link:















                        for c in row:















                            c_str = str(c or "").strip()















                            if "s.shopee.vn" in c_str or "shp.ee" in c_str:















                                target_link = c_str















                                break















                            elif "shopee.vn" in c_str and not target_link:















                                target_link = c_str































                    if not link_goc:















                        for c in row:















                            c_str = str(c or "").strip()















                            if "shopee.vn/" in c_str and "s.shopee.vn" not in c_str:















                                link_goc = c_str















                                break































                    if not target_name and link_goc:















                        target_name = extract_product_name_from_url(link_goc)































                    if not target_name and len(row) > 1 and row[1] and not str(row[1]).strip().startswith("http"):















                        target_name = str(row[1]).strip()































                    row_platform = normalize_platform_name(sub_id1_val) or file_plat_fallback































                    if target_link:















                        products.append({















                            "name": target_name or "Sản phẩm chính hãng",















                            "link": target_link,















                            "link_goc": link_goc,















                            "platform": row_platform,















                            "sub_id1": sub_id1_val,















                            "sub_id2": sub_id2_val















                        })















        except Exception as e:















            print(f"⚠️ Lỗi đọc file Excel {file_path}: {e}")































    return products































def _is_direct_url_input(text: str) -> bool:















    """Kiểm tra xem input có phải là URL trực tiếp (hoặc kèm prefix nền tảng) không."""















    t = text.strip()















    if t.startswith("http://") or t.startswith("https://"):















        return True















    if ":" in t and ("http://" in t or "https://" in t):















        prefix = t.split(":", 1)[0].strip().lower()















        if prefix in ["facebook", "fb", "youtube", "yt", "shorts", "instagram", "ig", "threads", "th", "shopeevideo", "zalovideo", "pinterest", "zalo", "pin"]:















            return True















    return False































def parse_direct_urls(raw_text: str) -> list:















    """















    Parse danh sách URL affiliate dán trực tiếp vào ô File Link Sản Phẩm.















    Hỗ trợ:















    - 1 URL duy nhất















    - Nhiều URL mỗi dòng 1 URL















    - Tiền tố nền tảng (ví dụ: facebook: https://... hoặc fb: https://...)















    - URL lẫn lộn với text (tự filter ra URL)















    Trả về list[{name, link, link_goc, platform}] tương thích với parse_link_file().















    """















    products = []















    lines = [l.strip() for l in raw_text.splitlines() if l.strip()]















    for line in lines:















        line_lower = line.lower()















        plat = ""















        if any(k in line_lower for k in ["facebook:", "fb:", "[fb]", "[facebook]"]):















            plat = "facebook"















        elif any(k in line_lower for k in ["youtube:", "yt:", "shorts:", "[yt]", "[youtube]"]):















            plat = "youtube"















        elif any(k in line_lower for k in ["instagram:", "ig:", "[ig]", "[instagram]"]):















            plat = "instagram"















        elif any(k in line_lower for k in ["threads:", "th:", "[th]", "[threads]"]):















            plat = "threads"















        elif any(k in line_lower for k in ["shopeevideo:", "shopee video:", "[shopeevideo]"]):















            plat = "shopeevideo"















        elif any(k in line_lower for k in ["zalovideo:", "zalo:", "[zalo]"]):















            plat = "zalovideo"















        elif any(k in line_lower for k in ["pinterest:", "pin:", "[pinterest]"]):















            plat = "pinterest"































        tokens = line.split()















        for token in tokens:















            if token.startswith("http://") or token.startswith("https://"):















                url = token.strip(".,;\"'()")















                if not url:















                    continue















                name = extract_product_name_from_url(url)















                if not name or name.startswith("http"):















                    name = "Sản phẩm chính hãng"















                products.append({















                    "name": name,















                    "link": url,















                    "link_goc": url,















                    "platform": plat















                })















                break















    return products































def extract_origin_links_from_file(fpath):







    links = []







    if not fpath or not os.path.exists(fpath):







        return links







    if fpath.lower().endswith(".xlsx"):







        try:







            wb = openpyxl.load_workbook(fpath, read_only=True, data_only=True)







            ws = wb.active







            col_idx = 0







            rows = list(ws.iter_rows(values_only=True))







            if rows:







                header = [str(c or "").lower() for c in rows[0]]







                for i, h in enumerate(header):







                    if "gốc" in h or "origin" in h or "liên kết" in h:







                        col_idx = i







                        break







                for r in rows[1:]:







                    if r and len(r) > col_idx:







                        val = str(r[col_idx] or "").strip()







                        if (val.startswith("http://") or val.startswith("https://")) and val not in links:







                            links.append(val)







            wb.close()







        except Exception:







            pass







    elif fpath.lower().endswith(".csv"):







        for enc in ["utf-8-sig", "utf-8", "cp1252", "latin-1"]:







            try:







                with open(fpath, "r", encoding=enc) as f:







                    reader = csv.reader(f)







                    rows = list(reader)







                    if not rows:







                        continue







                    col_idx = 0







                    header = [str(c or "").lower() for c in rows[0]]







                    for i, h in enumerate(header):







                        if "gốc" in h or "origin" in h or "liên kết" in h:







                            col_idx = i







                            break







                    for r in rows[1:]:







                        if len(r) > col_idx:







                            val = str(r[col_idx] or "").strip()







                            if (val.startswith("http://") or val.startswith("https://")) and val not in links:







                                links.append(val)







                    if links:







                        break







            except Exception:







                continue







    return links















def extract_origin_links_from_file_or_dir(path):







    if not path:







        return []







    path = str(path).strip().strip('"').strip("'")







    if not os.path.exists(path):







        return []







    if os.path.isdir(path):







        batch_f = os.path.join(path, "Batch Custom Links.xlsx")







        if os.path.exists(batch_f):







            return extract_origin_links_from_file(batch_f)







        for f in os.listdir(path):







            if f.endswith(".xlsx") or f.endswith(".csv"):







                res = extract_origin_links_from_file(os.path.join(path, f))







                if res:







                    return res







        return []







    return extract_origin_links_from_file(path)























def load_all_products_from_input(excel_input: str) -> list:















    """Đọc toàn bộ sản phẩm từ excel_input (hỗ trợ 1 file, nhiều file, URL đơn, nhiều URL, hoặc hỗn hợp nhiều dòng)"""















    if not excel_input:















        return []















    lines = [l.strip() for l in excel_input.splitlines() if l.strip()]















    if not lines:















        return []































    # 1. Nếu chỉ có 1 dòng và là file thực tế















    if len(lines) == 1 and os.path.exists(lines[0]):















        return parse_link_file(lines[0])































    # 2. Nếu tất cả các dòng đều là link trực tiếp















    if all(_is_direct_url_input(l) for l in lines):















        return parse_direct_urls(excel_input)































    # 3. Nhiều dòng hỗn hợp (vừa file vừa link trực tiếp)















    all_products = []















    for l in lines:















        if os.path.exists(l):















            try:















                all_products.extend(parse_link_file(l))















            except Exception as e:















                print(f"⚠️ Lỗi đọc file {l}: {e}")















        elif _is_direct_url_input(l):















            all_products.extend(parse_direct_urls(l))































    return all_products















































def generate_seo_tags(product_names):















    """Tự động sinh 4 hashtag SEO mạnh từ tên sản phẩm"""















    # Từ phổ biến cần loại bỏ















    stop_words = {"sản", "phẩm", "cái", "chiếc", "bộ", "hộp", "gói", "chai",















                  "túi", "miếng", "viên", "cây", "và", "cho", "với", "của",















                  "từ", "đến", "trong", "ngoài", "tại", "bằng", "về",















                  "the", "a", "an", "of", "for", "with", "and", "in", "on"}































    # Gom tất cả từ khóa từ danh sách sản phẩm















    all_words = []















    for name in product_names:















        name_clean = re.sub(r'[^\w\sÀ-ỹ]', '', name, flags=re.UNICODE)















        words = [w.strip() for w in name_clean.split() if len(w.strip()) > 1















                 and w.strip().lower() not in stop_words]















        all_words.extend(words)































    # Đếm tần suất và lấy top từ khóa















    word_freq = {}















    for w in all_words:















        key = w.lower()















        word_freq[key] = word_freq.get(key, 0) + 1































    # Sắp xếp theo tần suất















    sorted_words = sorted(word_freq.items(), key=lambda x: -x[1])































    tags = []















    # Tag 1: Tên sản phẩm đầu tiên (nguyên cụm)















    if product_names:















        clean_pname = re.sub(r'[^\w\sÀ-ỹ]', '', product_names[0], flags=re.UNICODE).strip()
        p_words = [w for w in clean_pname.split() if w.lower() not in stop_words and len(w) > 1]
        if len(p_words) >= 2:
            tags.append(f"{p_words[0]} {p_words[1]}")
        elif p_words:
            tags.append(p_words[0])































    # Tag 2-4: Top từ khóa phổ biến















    for word, freq in sorted_words:















        if len(tags) >= 4:















            break















        # Tránh trùng















        if not any(word in t.lower() for t in tags):















            tags.append(word.title())































    # Bổ sung tag mặc định nếu chưa đủ 4















    defaults = ["Review", "Affiliate", "Shorts", "Trending"]















    for d in defaults:















        if len(tags) >= 4:















            break















        if d.lower() not in [t.lower() for t in tags]:















            tags.append(d)































    return tags[:4]































@app.route("/")















def index():















    brands = load_brands()







    saved_platforms = load_channel_platforms()















    brand_list = []















    for k, v in brands.items():







        if v.get("disabled", False):







            continue















        cur_plats = saved_platforms.get(k)







        if cur_plats is None:







            cur_plats = v.get("platforms", ["youtube", "facebook", "threads", "instagram"])

        if k == "khua_nay_hay_an":
            cur_plats = [p for p in cur_plats if p not in ["zalo", "zalovideo"]]















        brand_list.append({















            "key": k,















            "name": v.get("name", k),















            "folder": v.get("folder", ""),















            "platforms": cur_plats,
            "adspower_id": v.get("adspower_id", ""),
            "adspower_platform_profiles": get_brand_adspower_platform_profiles(v),
            "skip_shopee_search": bool(v.get("skip_shopee_search", False)),
            "default_tags": BRAND_DEFAULT_HASHTAGS.get(k, [])















        })















    return render_template("index.html", brands=brand_list)































@app.route("/api/preview_excel", methods=["POST"])















def preview_excel():















    data = request.json or {}















    excel_path = (data.get("excel_path") or "").strip()















    if not excel_path:















        return jsonify({"success": False, "message": "Chưa có đường dẫn"}), 400































    try:















        products = load_all_products_from_input(excel_path)















        if products:















            product_names = [p["name"] for p in products]















            auto_tags = generate_seo_tags(product_names)















            origin_links = extract_origin_links_from_file_or_dir(excel_path)







            if not origin_links:







                for p in products:







                    lg = (p.get("link_goc") or p.get("link") or "").strip()







                    if (lg.startswith("http://") or lg.startswith("https://")) and lg not in origin_links:







                        origin_links.append(lg)















            return jsonify({















                "success": True,















                "count": len(products),















                "products": products,















                "origin_links": origin_links,















                "auto_tags": auto_tags,















                "source": "direct_url" if _is_direct_url_input(excel_path) else "file"















            })















        return jsonify({"success": False, "message": "Không tìm thấy sản phẩm trong file hoặc link đã nhập"}), 400















    except Exception as e:















        return jsonify({"success": False, "message": str(e)}), 500































# Quản lý chia luồng — mỗi kênh chạy thread riêng, đăng ngay không chờ















brand_locks = {}















brand_locks_mutex = threading.Lock()































# Khóa hàng đợi điều tiết riêng cho Instagram (chống nghẽn binary container & rate limit)















# Đảm bảo mỗi thời điểm chỉ có DUY NHẤT 1 video Instagram được upload lên Meta















# và tự động giãn cách an toàn 60 giây giữa các kênh.















instagram_upload_lock = threading.Lock()
last_instagram_finish_time = 0.0
redirect_adspower_tasks = set()
active_task_threads = set()


def _run_instagram_adspower_upload(
    task_id, task, brand_key, brand_name, b_data, video_path, title, caption,
    comments_list_ig, comments_list, adspower_target, results, successful_platforms, failed_platforms, task_log
):
    """Chạy đăng Instagram Reels qua AdsPower (Mac cục bộ hoặc Windows Worker tùy adspower_target).
    Riêng kênh Yêu Da Hơn Bồ (yeu_da_hon_bo) luôn chạy trên Google Chrome cục bộ của máy Mac.
    """
    if str(brand_key or "").lower().strip() == "yeu_da_hon_bo":
        try:
            from chrome_mac_poster import post_instagram_chrome
            ig_caption, ig_cmts_to_post = apply_ig_reels_link_mode(caption, comments_list_ig, comments_list)
            expected_ig_user = (b_data.get("instagram", {}) or {}).get("username") or "yeudahonbo"
            task["logs"].append("🌐 [Chrome Mac] Kênh Yêu Da Hơn Bồ: tự động chuyển Instagram Reels sang Google Chrome trên máy Mac (bỏ qua AdsPower)...")
            res_cm = post_instagram_chrome(
                video_path=video_path,
                title=title,
                caption=ig_caption,
                comments=ig_cmts_to_post,
                expected_username=expected_ig_user,
                log_cb=lambda msg: task["logs"].append(f"  {msg}"),
            )
            if res_cm and res_cm.get("success"):
                ig_url = res_cm.get("url") or f"https://www.instagram.com/{expected_ig_user}/"
                results["Instagram"] = f"Đã đăng qua Chrome Mac ({ig_url})"
                successful_platforms.append("instagram")
                task["logs"].append(f"  ✅ Instagram Reels (Chrome Mac) thành công: {ig_url}")
            else:
                err_m = (res_cm or {}).get("error") or "Lỗi đăng Instagram qua Chrome Mac"
                results["Instagram"] = f"Thất bại (Chrome Mac): {err_m}"
                failed_platforms.append("instagram")
                task["logs"].append(f"  ❌ Instagram Reels (Chrome Mac) thất bại: {err_m}")
            return
        except Exception as _ecm:
            results["Instagram"] = f"Lỗi Chrome Mac Instagram: {_ecm}"
            failed_platforms.append("instagram")
            task["logs"].append(f"  ❌ Ngoại lệ Instagram Chrome Mac: {_ecm}")
            return

    adspower_id = resolve_brand_adspower_id(b_data, "instagram")
    if not adspower_id:
        results["Instagram"] = "Thất bại: Kênh chưa cấu hình adspower_id"
        failed_platforms.append("instagram")
        task["logs"].append("  ❌ Instagram: Kênh chưa cấu hình AdsPower Profile ID!")
        return

    ig_caption, ig_cmts_to_post = apply_ig_reels_link_mode(caption, comments_list_ig, comments_list)
    target_host = str(adspower_target or (task.get("params") or {}).get("adspower_target") or "mac").lower().strip()
    if target_host == "windows":
        try:
            from remote_bridge import execute_adspower_platforms_on_windows
            res_win = execute_adspower_platforms_on_windows(
                task_id=task_id,
                task=task,
                cancelled_tasks=cancelled_tasks,
                brand_key=brand_key,
                brand_name=brand_name,
                adspower_id=adspower_id,
                mac_video_path=video_path,
                title=title,
                caption=ig_caption,
                win_platforms=["instagram"],
                comments_map={"instagram": ig_cmts_to_post},
                expected_usernames={"instagram": b_data.get("instagram", {}).get("username")},
                youtube_tags=[],
                privacy="public",
                is_manual=False,
                tiktok_as_draft=False,
                schedule_time=None,
                platform_adspower_ids=get_brand_adspower_platform_profiles(b_data),
            )
            if "instagram" in (res_win.get("successful_platforms") or []):
                results["Instagram"] = (res_win.get("results") or {}).get("Instagram") or "Đã đăng qua AdsPower Windows (Instagram Reels)"
                successful_platforms.append("instagram")
                task["logs"].append("  ✅ Instagram Reels (AdsPower Windows) thành công!")
            else:
                err_m = (res_win.get("results") or {}).get("Instagram") or "Lỗi AdsPower Windows"
                results["Instagram"] = err_m
                failed_platforms.append("instagram")
                task["logs"].append(f"  ❌ Instagram Reels (AdsPower Windows) thất bại: {err_m}")
            return
        except Exception as _ew:
            results["Instagram"] = f"Lỗi AdsPower Windows: {_ew}"
            failed_platforms.append("instagram")
            task["logs"].append(f"  ❌ Ngoại lệ Instagram AdsPower Windows: {_ew}")
            return

    try:
        from adspower_manual_poster import AdsPowerManualPoster
        poster = AdsPowerManualPoster()
        ig_clicked_ev = threading.Event()
        poster_done_ev = threading.Event()
        poster_state = {"clicked": False, "res": None, "err": None}

        def _on_ig_clicked():
            poster_state["clicked"] = True
            ig_clicked_ev.set()

        def _bg_ig_post():
            try:
                poster_state["res"] = poster.post_all(
                    profile_id=adspower_id,
                    video_path=video_path,
                    title=title,
                    caption=ig_caption,
                    platforms=["instagram"],
                    comments_map={"instagram": ig_cmts_to_post},
                    privacy="public",
                    expected_username=b_data.get("instagram", {}).get("username"),
                    progress_cb=lambda pct, msg: task["logs"].append(f"  [AdsPower IG {pct}%] {msg}"),
                    on_instagram_clicked_cb=_on_ig_clicked,
                )
            except Exception as _bg_e:
                poster_state["err"] = str(_bg_e)
            finally:
                poster_done_ev.set()
                ig_clicked_ev.set()

        threading.Thread(target=_bg_ig_post, daemon=True).start()
        ig_clicked_ev.wait(timeout=360)

        if poster_state["clicked"]:
            results["Instagram"] = "Đã bấm đăng qua AdsPower (Instagram Reels) — đang đợi hoàn tất tải để tự đóng tab"
            successful_platforms.append("instagram")
            task["logs"].append("  ✅ Instagram Reels (AdsPower) thành công ngay khi bấm nút đăng!")
        else:
            poster_done_ev.wait(timeout=15)
            res_ig = poster_state["res"]
            if res_ig and res_ig.get("success"):
                results["Instagram"] = "Đã đăng qua AdsPower (Instagram Reels)"
                successful_platforms.append("instagram")
                task["logs"].append("  ✅ Instagram Reels (AdsPower) thành công!")
            else:
                err_m = poster_state["err"] or (res_ig.get("message") if isinstance(res_ig, dict) else None) or "Lỗi AdsPower"
                results["Instagram"] = f"Thất bại (AdsPower): {err_m}"
                failed_platforms.append("instagram")
                task["logs"].append(f"  ❌ Instagram Reels (AdsPower) thất bại: {err_m}")
    except Exception as _eig:
        results["Instagram"] = f"Lỗi AdsPower: {_eig}"
        failed_platforms.append("instagram")
        task["logs"].append(f"  ❌ Ngoại lệ Instagram AdsPower: {_eig}")















INSTAGRAM_DELAY_SECONDS = 60































def get_brand_lock(brand_key):















    with brand_locks_mutex:















        if brand_key not in brand_locks:















            brand_locks[brand_key] = threading.Lock()















        return brand_locks[brand_key]































def run_upload_task(task_id, params):















    task = tasks.get(task_id)















    if not task:
        return

    active_task_threads.add(task_id)
    task["params"] = params















    brand_key = params["brand_key"]















    brand_name = params.get("brand_name", brand_key)































    # Kiểm tra hủy ngay trước khi bắt đầu















    if task_id in cancelled_tasks:















        task["status"] = "CANCELLED"















        task["progress_detail"] = "Đã hủy bởi người dùng"















        task["logs"].append("🛑 Tác vụ đã được người dùng nhấn HỦY ĐĂNG!")















        return































    task["status"] = "RUNNING"















    task["progress_detail"] = "Khởi động..."































    try:















        _execute_upload_task(task_id, params)















    except Exception as e:















        import traceback















        traceback.print_exc()















        task["status"] = "FAILED"















        task["progress_detail"] = f"Lỗi: {e}"















        task["logs"].append(f"💥 Lỗi ngoại lệ trong quá trình đăng: {e}")















        if not task.get("failed_platforms"):















            succ = set(task.get("successful_platforms", []))















            all_p = task.get("platforms", [])















            task["failed_platforms"] = [p for p in all_p if p not in succ]























































def move_posted_video_folder_to_published(video_path: str, log_cb=None) -> str:







    """







    Tự động chuyển thư mục chứa video (hoặc file video) từ 'video chưa đăng' sang 'video đã đăng'.







    Hỗ trợ tự động tạo thư mục đợt (ví dụ 'đợt 8') nếu chưa tồn tại.







    Trả về new_video_path nếu chuyển thành công, ngược lại trả về video_path gốc.







    """







    if not video_path:







        return video_path







    







    norm_path = os.path.normpath(os.path.abspath(video_path))







    if not os.path.exists(norm_path):







        if log_cb:







            log_cb(f"⚠️ Không tìm thấy file video gốc: {norm_path}")







        return video_path







        







    parts = norm_path.split(os.sep)







    







    # Tìm vị trí của thư mục 'video chưa đăng' / 'video chua dang'







    idx = -1







    for i, p in enumerate(parts):







        if p.lower() in ["video chưa đăng", "video chua dang", "video_chua_dang", "chưa đăng", "chua dang"]:







            idx = i







            break







            







    if idx == -1:







        if log_cb:







            log_cb(f"ℹ️ Video không nằm trong thư mục 'video chưa đăng'")







        return video_path







        







    viet_hoa_dir = os.sep.join(parts[:idx])







    rel_parts = parts[idx+1:]







    







    # Tìm tên chính xác của thư mục 'video đã đăng' trong viet_hoa_dir







    da_dang_dirname = "video đã đăng"







    if os.path.exists(viet_hoa_dir):







        for d in os.listdir(viet_hoa_dir):







            if d.lower() in ["video đã đăng", "video da dang", "video_da_dang", "đã đăng", "da dang"]:







                da_dang_dirname = d







                break







                







    da_dang_dir = os.path.join(viet_hoa_dir, da_dang_dirname)







    os.makedirs(da_dang_dir, exist_ok=True)







    







    import shutil







    







    # Cấu trúc chuẩn: <viet_hoa_dir>\<video chưa đăng>\<đợt>\<folder_video>\<file.mp4>







    # rel_parts: ['đợt 7', '007_Hãy cùng tôi phát', '007_Hãy cùng tôi phát.mp4']







    if len(rel_parts) >= 3:







        dot_name = rel_parts[0]







        folder_video_name = rel_parts[1]







        file_name = rel_parts[-1]







        







        source_folder = os.path.join(os.sep.join(parts[:idx+1]), dot_name, folder_video_name)







        target_dot_dir = os.path.join(da_dang_dir, dot_name)







        







        # Nếu chưa có thư mục đợt ở 'video đã đăng', tự động tạo mới







        if not os.path.exists(target_dot_dir):







            os.makedirs(target_dot_dir, exist_ok=True)







            if log_cb:







                log_cb(f"📁 Thư mục '{dot_name}' chưa có trong '{da_dang_dirname}' -> Tự động tạo mới: {target_dot_dir}")







                







        target_video_folder = os.path.join(target_dot_dir, folder_video_name)







        







        if os.path.exists(source_folder) and os.path.isdir(source_folder):







            if os.path.exists(target_video_folder):







                for item in os.listdir(source_folder):







                    s_item = os.path.join(source_folder, item)







                    d_item = os.path.join(target_video_folder, item)







                    if os.path.exists(d_item):







                        if os.path.isdir(d_item):







                            shutil.rmtree(d_item, ignore_errors=True)







                        else:







                            try:







                                os.remove(d_item)







                            except Exception:







                                pass







                    shutil.move(s_item, d_item)







                try:







                    os.rmdir(source_folder)







                except Exception:







                    pass







            else:







                shutil.move(source_folder, target_video_folder)







                







            new_video_path = os.path.join(target_video_folder, file_name)







            if log_cb:







                log_cb(f"📦 ĐÃ TỰ ĐỘNG CHUYỂN FOLDER VIDEO SANG '{da_dang_dirname}':\n"







                       f"   📂 Folder: {folder_video_name}\n"







                       f"   ➡️ Đích: {target_video_folder}")







            return new_video_path















    elif len(rel_parts) == 2:







        # Cấu trúc: <viet_hoa_dir>\<video chưa đăng>\<đợt>\<file.mp4>







        dot_name = rel_parts[0]







        file_name = rel_parts[1]







        







        target_dot_dir = os.path.join(da_dang_dir, dot_name)







        if not os.path.exists(target_dot_dir):







            os.makedirs(target_dot_dir, exist_ok=True)







            if log_cb:







                log_cb(f"📁 Thư mục '{dot_name}' chưa có trong '{da_dang_dirname}' -> Tự động tạo mới: {target_dot_dir}")







                







        target_file = os.path.join(target_dot_dir, file_name)







        if os.path.exists(target_file):







            try:







                os.remove(target_file)







            except Exception:







                pass







        shutil.move(norm_path, target_file)







        







        if log_cb:







            log_cb(f"📦 ĐÃ TỰ ĐỘNG CHUYỂN FILE VIDEO SANG '{da_dang_dirname}':\n"







                   f"   🎥 File: {file_name}\n"







                   f"   ➡️ Đích: {target_file}")







        return target_file















    elif len(rel_parts) == 1:







        # Cấu trúc: <viet_hoa_dir>\<video chưa đăng>\<file.mp4>







        file_name = rel_parts[0]







        target_file = os.path.join(da_dang_dir, file_name)







        if os.path.exists(target_file):







            try:







                os.remove(target_file)







            except Exception:







                pass







        shutil.move(norm_path, target_file)







        







        if log_cb:







            log_cb(f"📦 ĐÃ TỰ ĐỘNG CHUYỂN FILE VIDEO SANG '{da_dang_dirname}':\n"







                   f"   🎥 File: {file_name}\n"







                   f"   ➡️ Đích: {target_file}")







        return target_file















    return video_path























def move_video_folder_back_to_unregistered(video_path: str, log_cb=None) -> str:



    """



    HOÀN TÁC: Tự động chuyển thư mục chứa video (hoặc file video) từ 'video đã đăng'



    về lại 'video chưa đăng'. Dùng khi người dùng bấm Hủy đăng hoặc dừng tác vụ.



    Trả về new_video_path nếu chuyển thành công, ngược lại trả về video_path gốc.



    """



    if not video_path:



        return video_path



    



    norm_path = os.path.normpath(os.path.abspath(video_path))



    parts = norm_path.split(os.sep)



    



    # Tìm vị trí của thư mục 'video đã đăng' / 'video da dang'



    idx = -1



    for i, p in enumerate(parts):



        if p.lower() in ["video đã đăng", "video da dang", "video_da_dang", "đã đăng", "da dang"]:



            idx = i



            break



            



    if idx == -1:



        if log_cb:



            log_cb(f"ℹ️ Video không nằm trong thư mục 'video đã đăng', giữ nguyên.")



        return video_path



        



    viet_hoa_dir = os.sep.join(parts[:idx])



    rel_parts = parts[idx+1:]



    



    # Tìm tên thư mục 'video chưa đăng' trong viet_hoa_dir



    chua_dang_dirname = "video chưa đăng"



    if os.path.exists(viet_hoa_dir):



        for d in os.listdir(viet_hoa_dir):



            if d.lower() in ["video chưa đăng", "video chua dang", "video_chua_dang", "chưa đăng", "chua dang"]:



                chua_dang_dirname = d



                break



                



    chua_dang_dir = os.path.join(viet_hoa_dir, chua_dang_dirname)



    os.makedirs(chua_dang_dir, exist_ok=True)



    



    import shutil



    



    # Cấu trúc: <viet_hoa_dir>\<video đã đăng>\<đợt>\<folder_video>\<file.mp4>



    if len(rel_parts) >= 3:



        dot_name = rel_parts[0]



        folder_video_name = rel_parts[1]



        file_name = rel_parts[-1]



        



        source_folder = os.path.join(os.sep.join(parts[:idx+1]), dot_name, folder_video_name)



        target_dot_dir = os.path.join(chua_dang_dir, dot_name)



        os.makedirs(target_dot_dir, exist_ok=True)



        



        target_video_folder = os.path.join(target_dot_dir, folder_video_name)



        



        if os.path.exists(source_folder) and os.path.isdir(source_folder):



            if os.path.exists(target_video_folder):



                for item in os.listdir(source_folder):



                    s_item = os.path.join(source_folder, item)



                    d_item = os.path.join(target_video_folder, item)



                    if os.path.exists(d_item):



                        if os.path.isdir(d_item):



                            shutil.rmtree(d_item, ignore_errors=True)



                        else:



                            try:



                                os.remove(d_item)



                            except Exception:



                                pass



                    shutil.move(s_item, d_item)



                try:



                    os.rmdir(source_folder)



                except Exception:



                    pass



            else:



                shutil.move(source_folder, target_video_folder)



                



            new_video_path = os.path.join(target_video_folder, file_name)



            if log_cb:



                log_cb(f"🔄 ĐÃ HOÀN TÁC THƯ MỤC SANG '{chua_dang_dirname}':\n"



                       f"   📂 Folder: {folder_video_name}\n"



                       f"   ➡️ Đích: {target_video_folder}")



            try:



                with _brand_files_cache_lock:



                    _brand_files_cache.clear()



            except Exception:



                pass



            return new_video_path







    elif len(rel_parts) == 2:



        # Cấu trúc: <viet_hoa_dir>\<video đã đăng>\<đợt>\<file.mp4>



        dot_name = rel_parts[0]



        file_name = rel_parts[1]



        target_dot_dir = os.path.join(chua_dang_dir, dot_name)



        os.makedirs(target_dot_dir, exist_ok=True)



        target_file = os.path.join(target_dot_dir, file_name)



        if os.path.exists(target_file):



            try:



                os.remove(target_file)



            except Exception:



                pass



        if os.path.exists(norm_path):



            shutil.move(norm_path, target_file)



        if log_cb:



            log_cb(f"🔄 ĐÃ HOÀN TÁC FILE VIDEO SANG '{chua_dang_dirname}':\n"



                   f"   🎥 File: {file_name}\n"



                   f"   ➡️ Đích: {target_file}")



        try:



            with _brand_files_cache_lock:



                _brand_files_cache.clear()



        except Exception:



            pass



        return target_file







    elif len(rel_parts) == 1:



        # Cấu trúc: <viet_hoa_dir>\<video đã đăng>\<file.mp4>



        file_name = rel_parts[0]



        target_file = os.path.join(chua_dang_dir, file_name)



        if os.path.exists(target_file):



            try:



                os.remove(target_file)



            except Exception:



                pass



        if os.path.exists(norm_path):



            shutil.move(norm_path, target_file)



        if log_cb:



            log_cb(f"🔄 ĐÃ HOÀN TÁC FILE VIDEO SANG '{chua_dang_dirname}':\n"



                   f"   🎥 File: {file_name}\n"



                   f"   ➡️ Đích: {target_file}")



        try:



            with _brand_files_cache_lock:



                _brand_files_cache.clear()



        except Exception:



            pass



        return target_file







    return video_path











def _build_yt_title(title: str, tags: list) -> str:















    """















    Chèn 1-2 hashtag vào cuối tiêu đề YouTube.















    Luôn có #Shorts. Thêm 1 hashtag ngành nếu còn chỗ (tổng <= 100 ký tự).















    """















    base = clean_yt_comment_ctas(title.strip()) if title else ""















    # Lấy tag đầu tiên không phải 'shorts'/'reels' để chèn thêm















    extra_tag = ""















    for t in tags:















        t_slug = re.sub(r'\s+', '', t).strip()















        if t_slug.lower() not in ("shorts", "reels", "affiliate", "review"):















            extra_tag = f"#{t_slug}"















            break































    candidate = f"{base} {extra_tag} #Shorts".strip() if extra_tag else f"{base} #Shorts"















    # Nếu quá 100 ký tự, bỏ extra_tag















    if len(candidate) > 100:















        candidate = f"{base} #Shorts"















    return candidate[:100]















































def _resolve_affiliate_links_for_video(brand_key: str, video_path: str = None, title: str = None) -> list:



    """



    Bộ giải mã & tự động tìm kiếm link Shopee Affiliate dự phòng:



    1. Kiểm tra folder chứa video (os.path.dirname(video_path)) tìm các file .csv, .xlsx chứa link affiliate.



    2. Kiểm tra upload_tasks_history.json tìm các task đã đăng trước đó của video này (khớp video_name, video_path, title).



    3. Kiểm tra Master_Batch_Custom_Links.xlsx hoặc file danh sách link gốc trong thư mục kênh.



    Trả về: danh sách sản phẩm dạng [{"name": ..., "link": ..., "platform": ...}]



    """



    if brand_key == "noi_that_dung_that":



        return []







    # 1. Thư mục chứa video (ưu tiên số 1)



    if video_path and os.path.exists(video_path):



        v_dir = os.path.dirname(video_path) if os.path.isfile(video_path) else video_path



        if os.path.exists(v_dir):



            candidates = []



            try:



                for fname in os.listdir(v_dir):



                    fl = fname.lower()



                    if fl.startswith("~$"): continue



                    if fl.endswith((".csv", ".xlsx", ".xls")):



                        fp = os.path.join(v_dir, fname)



                        prio = 3 if "affiliatebatchcustomlinks" in fl else (2 if "custom" in fl else 1)



                        candidates.append((prio, os.path.getmtime(fp), fp))



            except Exception:



                pass



            if candidates:



                candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)



                for _, _, c_file in candidates:



                    try:



                        prods = parse_link_file(c_file)



                        valid_prods = [p for p in prods if p.get("link") and any(k in p.get("link", "").lower() for k in ["shopee", "shorten.asia"])]



                        if valid_prods:



                            return valid_prods



                    except Exception:



                        pass







    # 2. upload_tasks_history.json (ưu tiên số 2)



    history_file = os.path.join(POST_DIR, "config", "upload_tasks_history.json")



    if os.path.exists(history_file):



        try:



            with open(history_file, "r", encoding="utf-8") as f:



                history = json.load(f)



            v_name = os.path.basename(video_path).lower() if video_path else ""



            clean_title = (title or "").strip().lower()



            for tid, t in history.items():



                if not isinstance(t, dict): continue



                t_vpath = (t.get("video_path") or t.get("params", {}).get("video_path") or "").lower()



                t_title = (t.get("title") or t.get("params", {}).get("title") or "").lower()







                is_match = False



                if v_name and v_name in t_vpath:



                    is_match = True



                elif clean_title and len(clean_title) > 10 and (clean_title in t_title or t_title in clean_title):



                    is_match = True







                if is_match:



                    prods = t.get("products") or t.get("params", {}).get("products") or []



                    valid_prods = [p for p in prods if isinstance(p, dict) and p.get("link") and any(k in p.get("link", "").lower() for k in ["shopee", "shorten.asia"])]



                    if valid_prods:



                        return valid_prods



                    # Thử lấy link từ logs nếu products rỗng



                    log_links = []



                    for l_msg in t.get("logs", []):



                        m = re.search(r"👉\s*Link Shopee:\s*(https?://\S+)", l_msg)



                        if m: log_links.append(m.group(1).strip())



                        m2 = re.findall(r"https?://s\.shopee\.vn/\S+", l_msg)



                        log_links.extend([x.strip() for x in m2])



                    if log_links:



                        return [{"name": "Sản phẩm chính hãng", "link": lk, "platform": "youtube"} for lk in list(dict.fromkeys(log_links))]



        except Exception:



            pass







    # 3. Master_Batch_Custom_Links.xlsx hoặc file danh sách link gốc trong thư mục brand (ưu tiên số 3)



    try:



        brands = load_brands()



        b_data = brands.get(brand_key, {})



        b_folder = resolve_brand_folder_path(b_data)



        if b_folder and os.path.exists(b_folder):



            for root, _, files in os.walk(b_folder):



                for f in files:



                    fl = f.lower()



                    if fl.startswith("~$"): continue



                    if ("affiliatebatch" in fl or "custom" in fl) and fl.endswith((".csv", ".xlsx")):



                        fp = os.path.join(root, f)



                        try:



                            prods = parse_link_file(fp)



                            valid_prods = [p for p in prods if p.get("link") and any(k in p.get("link", "").lower() for k in ["shopee", "shorten.asia"])]



                            if valid_prods:



                                return valid_prods



                        except Exception:



                            pass



    except Exception:



        pass







    return []











def clean_yt_comment_ctas(text: str) -> str:
    """
    Loại bỏ hoàn toàn các câu kêu gọi xem link ở phần bình luận / comment / cmt / bio cho YouTube.
    Bảo đảm 100% không còn bất kỳ đoạn text nào như 'link sản phẩm ở comment nhé',
    'xem link dưới bình luận nhé', 'mua hàng ở comment nha', v.v.
    NHƯNG TUYỆT ĐỐI BẢO VỆ VÀ GIỮ NGUYÊN 100% CÁC LINK SẢN PHẨM (Shopee / Affiliate URLs).
    """
    if not text:
        return ""

    comment_keywords = [
        "ở comment", "o comment", "dưới comment", "trong comment", "tại comment", "comment nhé", "comment nha", "comment nè",
        "ở bình luận", "dưới bình luận", "trong bình luận", "tại bình luận", "bình luận nhé", "bình luận nha", "bình luận nè",
        "phần bình luận", "mục bình luận", "phần comment", "mục comment",
        "ở cmt", "o cmt", "dưới cmt", "trong cmt", "tại cmt", "cmt nhé", "cmt nha", "cmt nè",
        "link ở cmt", "link ở comment", "link dưới comment", "link dưới cmt", "link dưới bình luận",
        "link sản phẩm ở comment", "link sản phẩm dưới comment", "link sản phẩm ở bình luận", "link sản phẩm dưới bình luận",
        "link sp ở comment", "link sp dưới comment", "link sp ở bình luận", "link sp dưới bình luận",
        "link mua ở comment", "link mua dưới comment", "link mua ở bình luận", "link mua dưới bình luận",
        "link mua sản phẩm ở comment", "link mua sản phẩm dưới bình luận",
        "xem chi tiết và link mua sản phẩm dưới bình luận", "xem chi tiết và link mua", "xem chi tiết và link",
        "dưới bio", "ở bio", "trong bio", "link ở bio", "link trên bio", "bình luận/bio", "comment/bio",
        "ghim dưới comment", "ghim ở comment", "ghim dưới bình luận", "ghim ở bình luận", "ghim đầu comment", "ghim đầu bình luận"
    ]

    # Bước 1: Bảo vệ toàn bộ URL bằng placeholder an toàn không chứa dấu chấm
    url_map = {}
    def mask_url(m):
        tok = f"__AFF_URL_TOKEN_{len(url_map)}__"
        url_map[tok] = m.group(0)
        return tok

    masked_text = re.sub(r'https?://[^\s<>"\']+', mask_url, text)

    lines = masked_text.splitlines()
    clean_lines = []

    for line in lines:
        line_strip = line.strip()
        if not line_strip:
            clean_lines.append("")
            continue

        lower_line = line_strip.lower()
        if any(kw in lower_line for kw in comment_keywords):
            # Tách thành các câu con bằng dấu ngắt câu [.!?\n]
            sub_sentences = re.split(r'([.!?\n])', line)
            preserved = []
            for idx in range(0, len(sub_sentences), 2):
                sent = sub_sentences[idx]
                punct = sub_sentences[idx+1] if idx+1 < len(sub_sentences) else ""
                sent_full = sent + punct
                sent_lower = sent_full.lower()

                # Nếu câu này chứa keyword comment
                if any(kw in sent_lower for kw in comment_keywords):
                    # Kiểm tra xem câu này có chứa URL token nào không
                    toks_in_sent = [tok for tok in url_map if tok in sent_full]
                    if toks_in_sent:
                        # Câu này có chứa URL! Ta giữ lại URL và chỉ xóa bỏ cụm từ comment
                        cleaned_sent = sent_full
                        for kw in sorted(comment_keywords, key=len, reverse=True):
                            cleaned_sent = re.sub(re.escape(kw), '', cleaned_sent, flags=re.IGNORECASE)
                        # Dọn dẹp các từ nối mồ côi
                        cleaned_sent = re.sub(r'\b(nhé|nha|nè|mng|ơi|bên dưới|phía dưới|bên trên|đây nè)\b', '', cleaned_sent, flags=re.IGNORECASE)
                        cleaned_sent = re.sub(r'^\s*[:\-\s👉👇🔗]+\s*', '', cleaned_sent)
                        cleaned_sent = re.sub(r'\s*[:\-\s👉👇🔗]+\s*$', '', cleaned_sent)
                        if cleaned_sent.strip():
                            preserved.append(cleaned_sent.strip())
                    else:
                        # Không chứa URL -> xóa hoàn toàn câu này
                        continue
                else:
                    preserved.append(sent_full)

            line_rebuilt = " ".join(p for p in preserved if p.strip()).strip()
            line_rebuilt = re.sub(r'^[👉👇🔗📌📍\-\*]+\s*', '', line_rebuilt).strip()
            line_rebuilt = re.sub(r'\s*[👉👇🔗]+$', '', line_rebuilt).strip()
            if line_rebuilt:
                clean_lines.append(line_rebuilt)
        else:
            clean_lines.append(line)

    result = "\n".join(clean_lines)
    # Bước 2: Khôi phục lại toàn bộ URL gốc
    for tok, orig_url in url_map.items():
        result = result.replace(tok, orig_url)

    result = re.sub(r'\n{3,}', '\n\n', result).strip()
    return result












def _build_yt_description(















    description: str,















    tags: list = None,















    comments_list_yt: list = None,















    products: list = None,















    brand_key: str = None,















    video_path: str = None,















    title: str = None















):















    """















    Chuẩn hóa mô tả cho YouTube Shorts:















    1. Kiểm tra xem mô tả (description) đã có link Shopee Affiliate hay chưa.















    2. Nếu CHƯA CÓ:















       - Tự động lấy link sản phẩm Shopee Affiliate (ưu tiên link gắn Sub_id1 YouTube nếu có).















       - Chèn khối link sản phẩm vào mô tả theo định dạng chuẩn, giãn cách dòng thoáng đãng:















         🛒 MUA SẢN PHẨM CHÍNH HÃNG TẠI ĐÂY:















         👉 [Tên SP]: [Link Shopee]















    3. Thêm 3-5 hashtag SEO (luôn có #Shorts) ở cuối cùng của mô tả.















    Trả về tuple: (final_description, was_injected, injected_urls)















    """















    desc_clean = clean_yt_comment_ctas(description or "")















    tags = tags or []































    # Bóc tách hashtag ở cuối description nếu có sẵn để chuyển xuống đáy cùng sau link affiliate















    hashtag_tail_match = re.search(r'(\n\s*#[^\n]+)+\s*$', desc_clean)















    existing_hashtags = []















    if hashtag_tail_match:















        tail_str = hashtag_tail_match.group(0).strip()















        desc_clean = desc_clean[:hashtag_tail_match.start()].strip()















        existing_hashtags = re.findall(r'#(\w+)', tail_str)































    # RIÊNG KÊNH NÓI THẬT DÙNG THẬT: KHÔNG để link sản phẩm Shopee trong mô tả YouTube







    if brand_key == "noi_that_dung_that":







        # Loại bỏ triệt để link affiliate nếu có sẵn trong description gốc để mô tả hoàn toàn sạch link







        aff_clean_pattern = r'(?:https?://)?(?:s\.shopee\.vn|shope\.ee|shopee\.vn|shorten\.asia|affiliate\.shopee\.vn)[^\s\'"<>]+'







        desc_clean = re.sub(aff_clean_pattern, '', desc_clean).strip()







        # Loại bỏ các dòng tiêu đề giới thiệu link mua nếu có







        desc_clean = re.sub(r'🛒\s*MUA SẢN PHẨM[^\n]*\n?', '', desc_clean, flags=re.IGNORECASE).strip()







        desc_clean = re.sub(r'👉\s*[^\n]*:\s*\n?', '', desc_clean).strip()







        body_text = desc_clean







        # Gom Hashtags chuẩn SEO







        selected_tags = []







        all_raw_tags = list(existing_hashtags) + list(tags)







        for t in all_raw_tags:







            t_slug = re.sub(r'[\s\W]+', '', t, flags=re.UNICODE).strip()







            if t_slug and t_slug.lower() != "shorts":







                tag_formatted = f"#{t_slug}"







                if tag_formatted.lower() not in [x.lower() for x in selected_tags] and len(selected_tags) < 4:







                    selected_tags.append(tag_formatted)







        selected_tags.append("#Shorts")







        hashtag_line = " ".join(selected_tags)







        final_desc = f"{body_text}\n\n{hashtag_line}".strip() if body_text else hashtag_line







        return clean_yt_comment_ctas(final_desc), False, []















    # 1. Kiểm tra xem trong mô tả đã có link Shopee Affiliate chưa















    aff_pattern = r'(?:https?://)?(?:s\.shopee\.vn|shope\.ee|shopee\.vn|shorten\.asia|affiliate\.shopee\.vn)[^\s\'"<>]+'















    has_aff_link = bool(re.search(aff_pattern, desc_clean, flags=re.IGNORECASE))































    if _is_brand_skip_shopee(brand_key):
        products = []
        comments_list_yt = []

    if not has_aff_link and products:















        for p in products:















            p_lnk = (p.get("link") or "").strip().rstrip("/?#&").lower()















            if p_lnk and p_lnk in desc_clean.lower():















                has_aff_link = True















                break















    if not has_aff_link and comments_list_yt:















        for c in comments_list_yt:















            u_matches = re.findall(r"https?://[^\s<>\"\']+", c)















            if u_matches:















                u_clean = u_matches[0].rstrip("/?#&").lower()















                if u_clean in desc_clean.lower():















                    has_aff_link = True















                    break































    was_injected = False















    injected_urls = []















    if has_aff_link:















        body_text = desc_clean















    else:















        yt_prods = []















        if products:















            has_plat_tag = any(bool(p.get("platform")) for p in products)















            if has_plat_tag:















                yt_prods = [p for p in products if normalize_platform_name(p.get("platform")) == "youtube"]















            if not yt_prods:















                yt_prods = products















        formatted_items = []















        seen_urls = set()















        if yt_prods:















            for p in yt_prods:















                raw_u = (p.get("link") or "").strip()















                if not raw_u:















                    continue















                u_key = raw_u.rstrip("/?#&").lower()















                if u_key in seen_urls:















                    continue















                seen_urls.add(u_key)

                # Giới hạn cứng tối đa 3 link sản phẩm trong mô tả YouTube
                if len(injected_urls) >= 3:
                    break

                injected_urls.append(raw_u)















                p_name = (p.get("name") or "").strip()















                if p_name and p_name.lower() not in ["sản phẩm chính hãng", "sản phẩm 1", "link sản phẩm", "sản phẩm"]:















                    formatted_items.append(f"👉 {p_name}:\n{raw_u}")















                else:















                    formatted_items.append(f"👉 Mua tại đây: {raw_u}")















        if not formatted_items and comments_list_yt:















            for c in comments_list_yt:















                c_clean = c.strip()















                if not c_clean:















                    continue















                urls = re.findall(r"https?://[^\s<>\"\']+", c_clean)















                if not urls:















                    continue















                u = urls[0]















                u_key = u.rstrip("/?#&").lower()















                if u_key in seen_urls:















                    continue















                seen_urls.add(u_key)















                injected_urls.append(u)















                prefix = c_clean.replace(u, "").strip().rstrip(":- ")
                prefix = re.sub(r"^[👉👇🔗\-*\s]+", "", prefix).strip()















                if prefix:















                    formatted_items.append(f"👉 {prefix}:\n{u}")















                else:















                    formatted_items.append(f"👉 Mua tại đây: {u}")















        if not formatted_items and brand_key != "noi_that_dung_that" and not _is_brand_skip_shopee(brand_key):



            # TỰ ĐỘNG TÌM LINK PHỤC HỒI DỰ PHÒNG TỪ THƯ MỤC VIDEO HOẶC MASTER



            resolved_prods = _resolve_affiliate_links_for_video(brand_key, video_path, title)



            if resolved_prods:



                has_plat = any(bool(p.get("platform")) for p in resolved_prods)



                yt_prods_res = [p for p in resolved_prods if normalize_platform_name(p.get("platform")) == "youtube"] if has_plat else []



                if not yt_prods_res:



                    yt_prods_res = resolved_prods



                for p in yt_prods_res:



                    raw_u = (p.get("link") or "").strip()



                    if not raw_u:



                        continue



                    u_key = raw_u.rstrip("/?#&").lower()



                    if u_key in seen_urls:



                        continue



                    seen_urls.add(u_key)



                    injected_urls.append(raw_u)



                    p_name = (p.get("name") or "").strip()



                    if p_name and p_name.lower() not in ["sản phẩm chính hãng", "sản phẩm 1", "link sản phẩm", "sản phẩm"]:



                        formatted_items.append(f"👉 {p_name}:\n{raw_u}")



                    else:



                        formatted_items.append(f"👉 Mua tại đây: {raw_u}")







        if formatted_items:
            formatted_items = formatted_items[:3]
            was_injected = True















            aff_block = "🛒 MUA SẢN PHẨM CHÍNH HÃNG TẠI ĐÂY:\n\n" + "\n\n".join(formatted_items)















            body_text = f"{desc_clean}\n\n{aff_block}" if desc_clean else aff_block















        else:















            body_text = desc_clean































    # 3. Gom toàn bộ Hashtags (tối đa 4 tag nội dung + #Shorts)















    selected_tags = []















    all_raw_tags = list(existing_hashtags) + list(tags)















    for t in all_raw_tags:















        t_slug = re.sub(r'[\s\W]+', '', t, flags=re.UNICODE).strip()















        if t_slug and t_slug.lower() != "shorts":















            tag_formatted = f"#{t_slug}"















            if tag_formatted.lower() not in [x.lower() for x in selected_tags] and len(selected_tags) < 4:















                selected_tags.append(tag_formatted)















    selected_tags.append("#Shorts")















    hashtag_line = " ".join(selected_tags)















    final_desc = f"{body_text}\n\n{hashtag_line}".strip() if body_text else hashtag_line















    return clean_yt_comment_ctas(final_desc), was_injected, injected_urls















































def _build_ig_caption(title: str, caption: str, tags: list) -> str:















    """















    Ghép caption Instagram: title + caption + 5-8 hashtag cuối.















    Instagram cho phép đến 30 hashtag, nhưng 5-8 là optimal.















    """















    parts = []















    if title and title.strip():















        parts.append(title.strip())















    if caption and caption.strip():















        parts.append(caption.strip())































    # Chọn tối đa 8 hashtag















    selected = []















    for t in tags:















        t_slug = re.sub(r'\s+', '', t).strip()















        if t_slug and len(selected) < 7:















            selected.append(f"#{t_slug}")















    selected.append("#Reels")    # Luôn có #Reels































    if selected:















        parts.append(" ".join(selected))































    return "\n\n".join(parts)















































def _save_links_as_csv(raw_url_text: str, video_path: str) -> str:















    """















    Lưu danh sách URL affiliate (dán trực tiếp) thành file CSV chuẩn















    vào cùng thư mục chứa video, tên file là AffiliateBatchCustomLinks{timestamp}.csv.















    Trả về đường dẫn file CSV vừa tạo, hoặc "" nếu lỗi.















    """















    try:















        import csv as _csv















        from datetime import datetime as _dt































        video_dir = os.path.dirname(os.path.abspath(video_path))















        timestamp  = _dt.now().strftime("%Y%m%d%H%M")















        csv_name   = f"AffiliateBatchCustomLinks{timestamp}.csv"















        csv_path   = os.path.join(video_dir, csv_name)































        # Parse URLs từ raw text















        urls = [u.strip() for u in raw_url_text.splitlines() if u.strip().startswith("http")]















        if not urls:















            return ""































        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:















            writer = _csv.writer(f)















            # Header tương thích với parse_link_file()















            writer.writerow(["Liên kết gốc", "Sub_id1", "Sub_id2", "Sub_id3", "Sub_id4", "Sub_id5",















                             "Liên kết chuyển đổi", "Lí do thất bại"])















            for url in urls:















                writer.writerow([url, "", "", "", "", "", url, ""])































        print(f"💾 Đã lưu {len(urls)} link affiliate → {csv_path}", flush=True)















        return csv_path















    except Exception as e:















        print(f"⚠️ Không thể lưu CSV link affiliate: {e}", flush=True)















        return ""















































def _execute_upload_task(task_id, params):















    task = tasks[task_id]















    def task_log(msg):















        task["logs"].append(msg)















    brand_key = params["brand_key"]

    def _resolve_moved_video_path_local(vp):
        if not vp or os.path.exists(vp):
            return vp
        try:
            import unicodedata as _ud
            norm_vp = _ud.normalize("NFC", vp)
            if os.path.exists(norm_vp):
                return norm_vp
            # Hoán đổi 'video chưa đăng' <-> 'video đã đăng' và 'video dài chưa đăng' <-> 'video dài đã đăng'
            swaps = [
                ("video chưa đăng", "video đã đăng"),
                ("Video chưa đăng", "video đã đăng"),
                ("Video chưa đăng", "Video đã đăng"),
                ("video chưa đăng", "Video đã đăng"),
                ("video dài chưa đăng", "video dài đã đăng"),
                ("Video dài chưa đăng", "video dài đã đăng"),
                ("Video dài chưa đăng", "Video dài đã đăng"),
                ("video dài chưa đăng", "Video dài đã đăng"),
                ("video đã đăng", "video chưa đăng"),
                ("Video đã đăng", "Video chưa đăng"),
                ("video dài đã đăng", "video dài chưa đăng"),
            ]
            for old_s, new_s in swaps:
                if old_s in norm_vp:
                    cand = norm_vp.replace(old_s, new_s, 1)
                    if os.path.exists(cand):
                        return cand
            # Fallback: tìm trong thư mục Video_việt_hóa của cùng kênh theo đúng <folder_clip>/<filename>
            target_file = _ud.normalize("NFC", os.path.basename(vp)).lower()
            target_parent = _ud.normalize("NFC", os.path.basename(os.path.dirname(vp))).lower()
            parts = norm_vp.split(os.sep)
            vh_idx = next((i for i, p in enumerate(parts) if _ud.normalize("NFC", p).lower() in ("video_việt_hóa", "video việt hóa")), -1)
            if vh_idx >= 0:
                vh_root = os.sep.join(parts[:vh_idx + 1])
                if os.path.isdir(vh_root):
                    fallback_hit = None
                    for r_dir, _, r_files in os.walk(vh_root):
                        for rf in r_files:
                            if _ud.normalize("NFC", rf).lower() == target_file:
                                full_c = os.path.join(r_dir, rf)
                                if _ud.normalize("NFC", os.path.basename(r_dir)).lower() == target_parent:
                                    return full_c
                                if not fallback_hit:
                                    fallback_hit = full_c
                    if fallback_hit:
                        return fallback_hit
        except Exception:
            pass
        return vp

    orig_video_path = params["video_path"]
    video_path = _resolve_moved_video_path_local(orig_video_path)
    if video_path != orig_video_path and video_path and os.path.exists(video_path):
        params["video_path"] = video_path
        task["video_path"] = video_path
        task_log(f"📂 Video đã được chuyển sang thư mục mới, tự động cập nhật đường dẫn: {video_path}")

    strict_mode = params.get("strict_mode", True)
    if strict_mode is False or str(strict_mode).strip().lower() in ("false", "0", "off", "no", "chopheptheu", "cho_phep_thieu", "chopheptheu..."):
        strict_mode = False
    elif strict_mode is True or str(strict_mode).strip().lower() in ("true", "1", "on", "yes"):
        strict_mode = True
    else:
        strict_mode = True

    # KIỂM TRA CHẶN LỖI: Thư mục chứa video bắt buộc phải có file CSV link sản phẩm (Chỉ chặn khi strict_mode = True)
    v_folder = os.path.dirname(os.path.abspath(video_path)) if video_path else ""
    csv_files_in_vfolder = [f for f in os.listdir(v_folder) if f.lower().endswith('.csv')] if (v_folder and os.path.exists(v_folder) and os.path.isdir(v_folder)) else []
    if csv_files_in_vfolder:
        cur_excel = (params.get("excel_path") or "").strip()
        if not cur_excel or not os.path.exists(cur_excel):
            params["excel_path"] = os.path.join(v_folder, csv_files_in_vfolder[0])
    if not csv_files_in_vfolder and params.get("platforms") != ["shopee_video"]:
        if strict_mode:
            err_msg = f"❌ DỪNG ĐĂNG: Thư mục video '{os.path.basename(v_folder)}' chưa có file CSV link sản phẩm! Không được phép đăng."
            task["status"] = "FAILED"
            task["progress_detail"] = err_msg
            task_log(err_msg)
            return
        else:
            task_log(f"ℹ️ Chế độ cho phép thiếu bật: Thư mục '{os.path.basename(v_folder)}' chưa có CSV link sản phẩm, tiếp tục đăng video không kèm affiliate.")

















    thumbnail_path = (params.get("thumbnail_path") or "").strip()



    if (not thumbnail_path or not os.path.exists(thumbnail_path)) and video_path and os.path.exists(video_path):



        v_folder = os.path.dirname(video_path)



        for t_name in ["thumb.jpg", "thumb.png", "thumb.jpeg", "thumb.webp", "thumbnail.jpg", "thumbnail.png"]:



            cand = os.path.join(v_folder, t_name)



            if os.path.exists(cand):



                thumbnail_path = cand



                break















    title = params["title"]
    upload_modes = get_effective_upload_modes_for_brand(brand_key, params.get("upload_modes"))















    caption = params["caption"]















    products = params["products"]















    platforms = params["platforms"]

    if brand_key == "khua_nay_hay_an":
        platforms = [p for p in platforms if p not in ["zalo", "zalovideo"]]















    youtube_tags = params.get("youtube_tags", ["shorts", "review", "affiliate"])















    schedule_time = params.get("schedule_time")  # ISO string hoặc None































    # Xử lý hẹn giờ:















    # - Facebook/YouTube: Sử dụng API native hẹn giờ (upload ngay, platform tự publish đúng giờ)















    # - Instagram/Threads: Lưu vào scheduler queue, worker sẽ upload đúng giờ















    is_scheduled = bool(schedule_time)















    ig_threads_deferred = False  # Đánh dấu nếu IG/Threads được chuyển sang queue































    if is_scheduled:















        try:















            sched_dt = datetime.fromisoformat(schedule_time.replace("Z", "+00:00"))















            vn_tz = timezone(timedelta(hours=7))















            sched_vn = sched_dt.astimezone(vn_tz).strftime("%H:%M %d/%m/%Y")















            task["status"] = "RUNNING"















            task["schedule_display"] = sched_vn































            # FB/YouTube: upload ngay với API hẹn giờ (không cần chờ)















            has_api_schedule = any(p in platforms for p in ["facebook", "youtube"])















            # IG/Threads: chuyển sang scheduler worker















            has_local_schedule = any(p in platforms for p in ["instagram", "threads"])































            if has_api_schedule:















                task["logs"].append(f"⏰ HẸN GIỜ: FB/YouTube sẽ dùng API native schedule vào {sched_vn}")















            if has_local_schedule:















                task["logs"].append(f"⏰ HẸN GIỜ: IG/Threads sẽ được scheduler worker đăng vào {sched_vn}")















                ig_threads_deferred = True































        except Exception as e:















            task["logs"].append(f"⚠️ Lỗi parse thời gian hẹn giờ: {e}. Đăng ngay.")















            is_scheduled = False















































    task["logs"].append(f"🚀 Bắt đầu đăng bài cho kênh: {params['brand_name']}")















    task["logs"].append(f"📁 Video: {video_path}")















    task["logs"].append(f"🔗 Số lượng link sản phẩm: {len(products)}")















    if youtube_tags:















        task["logs"].append(f"🏷️ YouTube Tags: {', '.join(youtube_tags)}")































    # Đọc comment templates và tạo comments_list thông minh (phân biệt 1 sp vs nhiều sp)















    templates = load_comment_templates()















    comments_list = format_affiliate_comments(products, brand_key, templates)































    # Bình luận tách biệt chuẩn theo từng nền tảng nếu file có gắn platform/Sub_id1















    skip_shopee_flag = _is_brand_skip_shopee(brand_key)
    if skip_shopee_flag:
        products = []
        comments_list = []
        comments_list_fb = []
        comments_list_yt = []
        comments_list_ig = []
        comments_list_th = []
        comments_list_pin = []
    else:
        if not products and video_path:
            try:
                _fb_csv = _copy_latest_published_csv_to_video_folder(brand_key, video_path)
                if _fb_csv.get("success") and _fb_csv.get("csv_path"):
                    products = load_all_products_from_input(_fb_csv["csv_path"]) or _fb_csv.get("products") or []
                    comments_list = format_affiliate_comments(products, brand_key, templates)
                    task["logs"].append(f"  {_fb_csv.get('message')}")
            except Exception as _e_fbcsv:
                task["logs"].append(f"  ⚠️ Không thể tự lấy CSV từ video đã đăng gần nhất: {_e_fbcsv}")
        comments_list_fb = get_platform_comments(products, "facebook", brand_key, templates)
        comments_list_yt = get_platform_comments(products, "youtube", brand_key, templates)
        comments_list_ig = get_platform_comments(products, "instagram", brand_key, templates)
        comments_list_th = get_platform_comments(products, "threads", brand_key, templates)
        comments_list_pin = get_platform_comments(products, "pinterest", brand_key, templates)































    # PROACTIVE TOKEN REFRESH: Kiểm tra và làm mới token trước khi upload















    for p_target in platforms:
        if p_target in ("shopee_video", "pinterest"):
            continue















        try:















            tok_check = ensure_valid_tokens(brand_key, p_target)















            if tok_check.get("refreshed"):















                task["logs"].append(f"🔄 Token {p_target.upper()} đã được tự động làm mới trước khi đăng!")















        except Exception as _e_tok:















            print(f"⚠️ Lỗi check token {p_target} cho {brand_key}: {_e_tok}")































    # Reload brands sau khi token refresh để lấy token mới nhất















    brands = load_brands()















    b_data = brands[brand_key]
    brand_name = b_data.get("name", brand_key)































    # Lấy danh sách hashtag mặc định của kênh (nếu có)















    default_tags = BRAND_DEFAULT_HASHTAGS.get(brand_key, [])















    # Ghép thêm các tag người dùng nhập từ giao diện (youtube_tags)















    combined_tags_list = []















    seen_tags = set()















    for t in (default_tags + (youtube_tags or [])):















        t_clean = t.strip()















        if t_clean and t_clean.lower() not in seen_tags:















            seen_tags.add(t_clean.lower())















            combined_tags_list.append(t_clean)































    # Chuẩn bị chuỗi hashtags Facebook — tối đa 5 tag (3 từ AI tags trước, rồi 2 default nếu còn thiếu)















    clean_fb_tags = []















    # Ưu tiên youtube_tags (từ AI) trước, tối đa 3 tag















    for t in (youtube_tags or []):















        if len(clean_fb_tags) >= 3:















            break















        clean_tag = re.sub(r'[\s\W]+', '', t, flags=re.UNICODE)















        if clean_tag:















            clean_fb_tags.append(f"#{clean_tag}")















    # Bổ sung tối đa 2 tag từ default nếu chưa đủ 5















    for t in (default_tags or []):















        if len(clean_fb_tags) >= 5:















            break















        clean_tag = re.sub(r'[\s\W]+', '', t, flags=re.UNICODE)















        slug_lower = clean_tag.lower()















        if clean_tag and not any(slug_lower in x.lower() for x in clean_fb_tags):















            clean_fb_tags.append(f"#{clean_tag}")















    fb_hashtags_str = " ".join(clean_fb_tags)































    # Xử lý Caption riêng cho Facebook Reels theo yêu cầu:
    # 1. Lấy TIÊU ĐỀ VIDEO làm nội dung caption chính (thay vì đoạn mô tả dài).
    # 2. Giãn khoảng cách bằng 2 dấu xuống dòng (\n\n) trước hashtags để thoáng mắt, không viết rít vào nhau.
    # 3. Tuyệt đối không chèn link hay câu CTA thừa vào caption Reels (link đã được ghim tự động dưới bình luận).
    reel_title = (title or "").strip()
    if not reel_title:
        # Fallback nếu video không có tiêu đề riêng: lấy dòng đầu tiên của caption mô tả (bỏ tag)
        c_first = caption.strip().split("\n")[0].strip() if caption else ""
        c_first_clean = re.sub(r'#[\w\u0080-\uffff]+', '', c_first).strip()
        reel_title = c_first_clean or "Video mới"

    # Lấy và lọc hashtags duy nhất (không trùng lặp)
    raw_fb_tags = []
    if fb_hashtags_str:
        raw_fb_tags.extend(re.findall(r'#[\w\u0080-\uffff]+', fb_hashtags_str))
    if caption:
        raw_fb_tags.extend(re.findall(r'#[\w\u0080-\uffff]+', caption))

    seen_fb_tags = set()
    unique_fb_tags = []
    for t in raw_fb_tags:
        tl = t.lower()
        if tl not in seen_fb_tags:
            seen_fb_tags.add(tl)
            unique_fb_tags.append(t)
    clean_fb_hashtags = " ".join(unique_fb_tags)

    if clean_fb_hashtags:
        caption_fb = f"{reel_title}\n\n{clean_fb_hashtags}"
    else:
        caption_fb = reel_title































    results = {}















    completed_count = 0















    total_platforms = len(platforms)















    failed_platforms = []















    successful_platforms = []































    # Tính scheduled_time dạng Unix timestamp cho Facebook & YouTube















    fb_scheduled_ts = None















    yt_publish_at = None















    if schedule_time:















        try:















            sched_dt = datetime.fromisoformat(schedule_time.replace("Z", "+00:00"))















            now_ts = int(time.time())















            diff_sec = int(sched_dt.timestamp()) - now_ts















            # Meta Graph API & YouTube yêu cầu thời gian hẹn phải cách hiện tại tối thiểu 10 phút















            if diff_sec < 600:















                adjusted_dt = datetime.now(timezone.utc) + timedelta(minutes=15)















                adj_vn = adjusted_dt.astimezone(timezone(timedelta(hours=7))).strftime("%H:%M %d/%m/%Y")















                task["logs"].append(f"⚠️ Thời gian hẹn quá sát ({max(0, diff_sec)//60} phút). Facebook & YouTube yêu cầu tối thiểu 10 phút. Hệ thống tự động đẩy sang: {adj_vn} để API không bị từ chối!")















                sched_dt = adjusted_dt































            fb_scheduled_ts = int(sched_dt.timestamp())















            yt_publish_at = sched_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")















        except Exception as e_ts:















            task["logs"].append(f"⚠️ Lỗi xử lý thời gian hẹn giờ: {e_ts}")































    adspower_target = (params.get("adspower_target") or "mac").lower().strip()
    threads_mode_cfg = (upload_modes.get("threads") if isinstance(upload_modes, dict) else None) or params.get("threads_upload_mode") or load_threads_upload_mode() or "adspower"
    tiktok_as_draft_flag = (brand_key in ("noi_that_dung_that", "dung_roi_moi_noi"))
    if adspower_target == "windows" and sys.platform != "win32":
        from remote_bridge import split_platforms_by_execution_host, execute_adspower_platforms_on_windows
        mac_local_plats, win_adspower_plats = split_platforms_by_execution_host(
            brand_key=brand_key,
            platforms=platforms,
            upload_modes=upload_modes,
            threads_mode=threads_mode_cfg,
            ig_threads_deferred=ig_threads_deferred,
            is_manual=False
        )
        if win_adspower_plats:
            ig_caption_win, ig_cmts_win = apply_ig_reels_link_mode(caption, comments_list_ig, comments_list)
            pin_link_win = _resolve_pinterest_task_link(
                products=products,
                comments_pin=comments_list_pin,
                comments_fallback=comments_list,
                video_path=video_path,
            )
            win_comments_map = {
                "instagram": ig_cmts_win,
                "threads": comments_list_th or comments_list or [],
                "facebook": comments_list_fb or comments_list or [],
                "youtube": (["__NO_YT_COMMENT__"] if skip_shopee_flag else (comments_list_yt or comments_list or [])),
                "pinterest": [pin_link_win] if pin_link_win else (comments_list_pin or comments_list or []),
            }
            win_yt_desc, _, _ = _build_yt_description(
                description=caption,
                tags=combined_tags_list,
                comments_list_yt=comments_list_yt,
                products=products,
                brand_key=brand_key,
                video_path=video_path,
                title=title,
            )
            win_yt_title = clean_yt_comment_ctas(_build_yt_title(title, combined_tags_list))
            win_caption_map = {
                "instagram": ig_caption_win,
                "youtube": clean_yt_comment_ctas(win_yt_desc),
            }
            win_expected_users = {
                "instagram": b_data.get("instagram", {}).get("username"),
                "threads": b_data.get("threads", {}).get("username"),
            }
            brand_display_win = b_data.get("name", brand_key)
            win_tags = []
            _seen_wt = set()
            for _wt in (list(youtube_tags or []) + list(combined_tags_list or []) + list(default_tags or []) + [brand_display_win]):
                _wt_c = str(_wt or "").strip()
                if _wt_c and _wt_c.lower() not in _seen_wt:
                    _seen_wt.add(_wt_c.lower())
                    win_tags.append(_wt_c)
            win_res = execute_adspower_platforms_on_windows(
                task_id=task_id,
                task=task,
                cancelled_tasks=cancelled_tasks,
                brand_key=brand_key,
                brand_name=brand_display_win,
                adspower_id=b_data.get("adspower_id") or "",
                mac_video_path=video_path,
                title=title,
                caption=ig_caption_win if win_adspower_plats == ["instagram"] else caption,
                win_platforms=win_adspower_plats,
                comments_map=win_comments_map,
                expected_usernames=win_expected_users,
                youtube_tags=win_tags,
                privacy="public",
                is_manual=False,
                tiktok_as_draft=tiktok_as_draft_flag,
                schedule_time=schedule_time if is_scheduled else None,
                caption_map=win_caption_map,
                title_map={"youtube": win_yt_title},
                platform_adspower_ids=get_brand_adspower_platform_profiles(b_data),
            )
            results.update(win_res.get("results") or {})
            for _sp in (win_res.get("successful_platforms") or []):
                if _sp not in successful_platforms:
                    successful_platforms.append(_sp)
                completed_count += 1
            for _fp in (win_res.get("failed_platforms") or []):
                if _fp not in failed_platforms and _fp not in successful_platforms:
                    failed_platforms.append(_fp)
                completed_count += 1
            task["progress"] = int(completed_count / max(1, total_platforms) * 100)
            platforms = mac_local_plats
    # ── 0. TIKTOK (AdsPower Studio Web - Điền thông tin & Lưu Bản Nháp DRAFT ĐẦU TIÊN) ──







    if "tiktok" in platforms:







        if task_id in cancelled_tasks:







            task["status"] = "CANCELLED"







            task["current_platform"] = None







            task["progress_detail"] = "Đã hủy bởi người dùng"







            task["logs"].append("🛑 Tác vụ đã được người dùng nhấn HỦY ĐĂNG!")







            return















        task["current_platform"] = "tiktok"







        task["progress_detail"] = "TikTok Studio (AdsPower) - Điền Tiêu Đề"







        task["logs"].append("▶️ [TikTok ĐẦU TIÊN] Đang mở tab mới, tải video & điền tiêu đề lên TikTok Studio qua AdsPower...")















        adspower_id = resolve_brand_adspower_id(brands.get(brand_key, {}), "tiktok")







        if not adspower_id:







            if brand_key == "noi_that_dung_that":







                adspower_id = "k1grxqdq"







            elif brand_key == "dung_roi_moi_noi":







                adspower_id = "k1gue5tx"















        try:







            from post1.tiktok_adspower_uploader import upload_tiktok_info_adspower







        except ImportError:







            try:







                from tiktok_adspower_uploader import upload_tiktok_info_adspower







            except Exception as _e_imp:







                upload_tiktok_info_adspower = None















        if not upload_tiktok_info_adspower:







            results["TikTok"] = "Lỗi: Không tìm thấy module tiktok_adspower_uploader"







            failed_platforms.append("tiktok")







            task["logs"].append("❌ Thiếu module tiktok_adspower_uploader!")







        else:







            try:







                brand_display = brands.get(brand_key, {}).get("name", brand_key)







                tt_candidate_tags = list(youtube_tags or []) + list(default_tags or []) + [brand_display]







                res_tt = upload_tiktok_info_adspower(







                    video_path=video_path,







                    title=title,







                    caption=caption,







                    tags=tt_candidate_tags,







                    adspower_id=adspower_id,







                    brand_key=brand_key,







                    log_cb=task_log,







                    as_draft=(brand_key in ("noi_that_dung_that", "dung_roi_moi_noi"))







                )







                if res_tt.get("success"):
                    successful_platforms.append("tiktok")
                    if res_tt.get("mode") == "draft":
                        results["TikTok"] = "Đã lưu bản nháp TikTok Studio (Draft)"
                        task["logs"].append("✅ TikTok Studio: Đã tải video, điền tiêu đề và LƯU BẢN NHÁP (Draft) thành công!")
                    else:
                        results["TikTok"] = "Đã điền tiêu đề (Sẵn sàng để đăng tay)"
                        task["logs"].append("✅ TikTok Studio: Đã tải video và điền TIÊU ĐỀ thành công! Tab mới mở sẵn để bạn tự làm tay nốt phần đăng/gắn giỏ hàng.")







                else:







                    err_msg = res_tt.get("error") or "Không thể điền thông tin lên TikTok Studio"







                    results["TikTok"] = f"Thất bại: {err_msg}"







                    failed_platforms.append("tiktok")







                    task["logs"].append(f"❌ TikTok Studio thất bại: {err_msg}")







            except Exception as e:







                results["TikTok"] = f"Lỗi: {e}"







                failed_platforms.append("tiktok")







                task["logs"].append(f"❌ Lỗi TikTok Studio qua AdsPower: {e}")















        completed_count += 1







        task["progress"] = int(completed_count / total_platforms * 100)















    # ── 0.1 ZALO VIDEO (AdsPower - Tạo sản phẩm, tải video, điền mô tả & gắn nhãn) ──







    if "zalo" in platforms or "zalovideo" in platforms:







        if task_id in cancelled_tasks:







            task["status"] = "CANCELLED"







            task["current_platform"] = None







            task["progress_detail"] = "Đã hủy bởi người dùng"







            task["logs"].append("🛑 Tác vụ đã được người dùng nhấn HỦY ĐĂNG!")







            return















        task["current_platform"] = "zalo"







        task["progress_detail"] = "Zalo Video (AdsPower) - Điền Thông Tin & Gắn Sản Phẩm"







        task["logs"].append("▶️ [Zalo Video] Đang kết nối AdsPower, kiểm tra sản phẩm & tải video lên Zalo Creator...")















        adspower_id = resolve_brand_adspower_id(brands.get(brand_key, {}), "zalo")







        if not adspower_id:







            if brand_key == "review_that_viec_that":
                adspower_id = "k1iha8q0"
            elif brand_key == "noi_that_dung_that":







                adspower_id = "k1grxqdq"







            elif brand_key == "dung_roi_moi_noi":







                adspower_id = "k1gue5tx"















        try:







            from post1.zalo_adspower_uploader import upload_zalo_info_adspower







        except ImportError:







            try:







                from zalo_adspower_uploader import upload_zalo_info_adspower







            except Exception as _e_imp:







                upload_zalo_info_adspower = None















        if not upload_zalo_info_adspower:







            results["Zalo Video"] = "Lỗi: Không tìm thấy module zalo_adspower_uploader"







            failed_platforms.append("zalo")







            task["logs"].append("❌ Thiếu module zalo_adspower_uploader!")







        else:







            try:







                brand_display = brands.get(brand_key, {}).get("name", brand_key)







                zalo_candidate_tags = (youtube_tags or []) + default_tags







                res_zalo = upload_zalo_info_adspower(







                    video_path=video_path,







                    title=title,







                    caption=caption,







                    tags=zalo_candidate_tags,







                    adspower_id=adspower_id,







                    brand_key=brand_key,







                    log_cb=task_log







                )







                if res_zalo.get("success"):

                    msg = res_zalo.get("message") or "Đã tải video, đồng bộ Zalo Shop, gắn nhãn sản phẩm và đăng video thành công!"

                    results["Zalo Video"] = msg

                    successful_platforms.append("zalo")

                    task["logs"].append(f"✅ Zalo Creator: {msg}")







                else:







                    err_msg = res_zalo.get("error") or "Không thể điền thông tin lên Zalo Video"







                    results["Zalo Video"] = f"Thất bại: {err_msg}"







                    failed_platforms.append("zalo")







                    task["logs"].append(f"❌ Zalo Creator thất bại: {err_msg}")







            except Exception as e:







                results["Zalo Video"] = f"Lỗi: {e}"







                failed_platforms.append("zalo")







                task["logs"].append(f"❌ Lỗi Zalo Video qua AdsPower: {e}")















        completed_count += 1







        task["progress"] = int(completed_count / total_platforms * 100)

    # 0.9. SHOPEE VIDEO (iPhone Mirroring + AirDrop ONLY)
    if "shopee_video" in platforms:
        if task_id in cancelled_tasks or task_id in SHOPEE_IOS_CANCELLED:
            task["status"] = "CANCELLED"
            task["current_platform"] = None
            task["progress_detail"] = "Đã hủy bởi người dùng"
            task["logs"].append("🛑 Tác vụ đã được người dùng nhấn HỦY ĐĂNG!")
            save_persisted_tasks()
            return
        task["current_platform"] = "shopee_video"
        task["progress"] = max(task.get("progress", 0), 15)
        task["progress_detail"] = "Shopee Video (AirDrop ➔ Phản chiếu iPhone)..."
        task_log("▶️ [Shopee Video] Đang kiểm tra Phản chiếu iPhone & gửi video qua AirDrop...")
        try:
            try:
                from post1.shopee_video_ios_uploader import upload_shopee_video_ios
            except ImportError:
                from shopee_video_ios_uploader import upload_shopee_video_ios

            def _sp_log(m):
                task_log(str(m))
                task["progress_detail"] = str(m)
                with SHOPEE_IOS_LOCK:
                    if task_id in SHOPEE_IOS_TASKS:
                        SHOPEE_IOS_TASKS[task_id]["logs"].append(str(m))
                        SHOPEE_IOS_TASKS[task_id]["message"] = str(m)

            res_sp = upload_shopee_video_ios(
                video_path=video_path,
                title=title,
                caption=caption,
                tags=(youtube_tags or []) + default_tags,
                brand_key=brand_key,
                auto_publish=bool(params.get("auto_publish", True)),
                import_to_photos=True,
                cancel_check=lambda: (task_id in cancelled_tasks) or (task_id in SHOPEE_IOS_CANCELLED),
                log_cb=_sp_log,
            )
            if res_sp.get("cancelled") or task_id in cancelled_tasks or task_id in SHOPEE_IOS_CANCELLED:
                err_c = res_sp.get("error") or "Đã hủy đăng Shopee Video!"
                task["status"] = "CANCELLED"
                task["current_platform"] = None
                task["progress_detail"] = err_c
                if "Đã hủy" not in "\n".join(task["logs"][-2:]):
                    task_log(f"🛑 {err_c}")
                active_task_threads.discard(task_id)
                save_persisted_tasks()
                return
            if res_sp.get("success"):
                msg_sp = res_sp.get("message") or "Đã đăng video lên Shopee Video qua Phản chiếu iPhone!"
                results["Shopee Video"] = msg_sp
                successful_platforms.append("shopee_video")
                task_log(f"✅ Shopee Video: {msg_sp}")
            else:
                err_sp = res_sp.get("error") or "Đăng Shopee Video thất bại!"
                results["Shopee Video"] = f"Thất bại: {err_sp}"
                failed_platforms.append("shopee_video")
                task_log(f"❌ Shopee Video thất bại: {err_sp}")
        except Exception as _esp:
            results["Shopee Video"] = f"Lỗi: {_esp}"
            failed_platforms.append("shopee_video")
            task_log(f"❌ Lỗi Shopee Video: {_esp}")
        completed_count += 1
        task["progress"] = int(completed_count / total_platforms * 100)


    # 0.10. PINTEREST (ADSPOWER LOCAL - NẾU KHÔNG CHẠY QUA REMOTE WORKER)
    if "pinterest" in platforms:
        if task_id in cancelled_tasks:
            task_log("🛑 Tác vụ đã bị hủy trước khi đăng Pinterest.")
            active_task_threads.discard(task_id)
            save_persisted_tasks()
            return
        task["current_platform"] = "pinterest"
        task["progress_detail"] = "📌 Đang đăng video & gắn liên kết lên Pinterest..."
        task_log("📌 [Pinterest] Đang kết nối AdsPower, tải video & gắn link ở ô Liên kết...")
        pin_ads_id = resolve_brand_adspower_id(brands.get(brand_key, {}), "pinterest")
        pin_brand_name = brands.get(brand_key, {}).get("name", brand_key)
        pin_link = _resolve_pinterest_task_link(
            products=products,
            comments_pin=comments_list_pin,
            comments_fallback=comments_list,
            video_path=video_path,
        )
        try:
            try:
                from post1.pinterest_adspower_uploader import upload_pinterest_info_adspower
            except ImportError:
                from pinterest_adspower_uploader import upload_pinterest_info_adspower
            res_pin = upload_pinterest_info_adspower(
                video_path=video_path,
                title=title,
                caption=caption,
                affiliate_link=pin_link,
                comments=comments_list_pin or comments_list,
                products=products,
                tags=(youtube_tags or []) + default_tags,
                adspower_id=pin_ads_id,
                brand_key=brand_key,
                brand_name=pin_brand_name,
                log_cb=task_log,
            )
            if res_pin.get("success"):
                msg_pin = res_pin.get("message") or "Đã đăng Pin Video lên Pinterest!"
                results["Pinterest"] = msg_pin
                successful_platforms.append("pinterest")
                task_log(f"✅ Pinterest: {msg_pin}")
            else:
                err_pin = res_pin.get("error") or "Đăng Pinterest thất bại!"
                results["Pinterest"] = f"Thất bại: {err_pin}"
                failed_platforms.append("pinterest")
                task_log(f"❌ Pinterest thất bại: {err_pin}")
        except Exception as _epin:
            results["Pinterest"] = f"Lỗi: {_epin}"
            failed_platforms.append("pinterest")
            task_log(f"❌ Lỗi Pinterest: {_epin}")
        completed_count += 1
        task["progress"] = int(completed_count / total_platforms * 100)




    # 1. FACEBOOK















    if "facebook" in platforms:















        if task_id in cancelled_tasks:















            task["status"] = "CANCELLED"















            task["current_platform"] = None















            task["progress_detail"] = "Đã hủy bởi người dùng"















            task["logs"].append("🛑 Tác vụ đã được người dùng nhấn HỦY ĐĂNG!")















            return































        task["current_platform"] = "facebook"















        task["logs"].append("▶️ Đang đăng lên Facebook Reels...")















        task["progress_detail"] = "Facebook Reels"
















        fb_mode = (upload_modes.get("facebook") if isinstance(upload_modes, dict) else None) or load_platform_upload_mode("facebook")
        if fb_mode == "adspower":
            task["logs"].append("🚀 [Facebook] Đang đăng video qua trình duyệt AdsPower...")
            task["progress_detail"] = "Facebook Reels (AdsPower)"
            adspower_id = resolve_brand_adspower_id(b_data, "facebook")
            if not adspower_id:
                results["Facebook"] = "Thất bại: Kênh chưa cấu hình adspower_id"
                failed_platforms.append("facebook")
                task["logs"].append("  ❌ Facebook: Kênh chưa cấu hình AdsPower Profile ID!")
            else:
                try:
                    from adspower_manual_poster import AdsPowerManualPoster
                    poster = AdsPowerManualPoster()
                    fb_cmts = comments_list_fb if "comments_list_fb" in locals() else (comments_list or [])
                    res_fb = poster.post_all(
                        profile_id=adspower_id,
                        video_path=video_path,
                        title=title,
                        caption=caption_fb if "caption_fb" in locals() else caption,
                        platforms=["facebook"],
                        comments_map={"facebook": fb_cmts},
                        privacy="public",
                        progress_cb=lambda pct, msg: task["logs"].append(f"  [AdsPower FB {pct}%] {msg}")
                    )
                    if res_fb and res_fb.get("success"):
                        results["Facebook"] = "Đã đăng qua AdsPower (Facebook Reels)"
                        successful_platforms.append("facebook")
                        task["logs"].append("  ✅ Facebook Reels (AdsPower) thành công!")
                    else:
                        err_m = (res_fb.get("message") if isinstance(res_fb, dict) else None) or "Lỗi AdsPower"
                        results["Facebook"] = f"Thất bại (AdsPower): {err_m}"
                        failed_platforms.append("facebook")
                        task["logs"].append(f"  ❌ Facebook Reels (AdsPower) thất bại: {err_m}")
                except Exception as _efb:
                    results["Facebook"] = f"Lỗi AdsPower: {_efb}"
                    failed_platforms.append("facebook")
                    task["logs"].append(f"  ❌ Ngoại lệ Facebook AdsPower: {_efb}")
        else:
            try:















                fb_cfg = b_data.get("facebook", {})















                fb_uploader = FacebookReelsUploader(page_id=fb_cfg["page_id"], access_token=fb_cfg["access_token"])















                res_fb = fb_uploader.upload_reel(















                    video_path=video_path,















                    title=title,















                    caption=caption_fb,















                    comment_text=comments_list_fb,















                    scheduled_time=fb_scheduled_ts,















                    log_cb=task_log















                )















                if res_fb and res_fb.get("reel_url"):















                    results["Facebook"] = res_fb.get("reel_url")















                    successful_platforms.append("facebook")















                    status_msg = "(hẹn giờ)" if fb_scheduled_ts else ""















                    task["logs"].append(f"✅ Facebook Reels thành công {status_msg}: {res_fb.get('reel_url')}")















                    has_fb_cust = any(p.get("platform") == "facebook" for p in products)















                    fb_cust_txt = " (dùng link custom Facebook)" if has_fb_cust else ""















                    task["logs"].append(f"💬 Đã gán {len(comments_list_fb)} bình luận affiliate{fb_cust_txt} xuống Bình Luận (Caption giữ sạch 100% để tối ưu tương tác Facebook Reels)!")































                    # Tự động share lên Facebook Story (chỉ khi đăng ngay, không hẹn giờ)















                    if not fb_scheduled_ts:















                        try:















                            fb_vid_id_story = res_fb.get("video_id")















                            if fb_vid_id_story:















                                story_res = fb_uploader.share_to_story(fb_vid_id_story)















                                if story_res and story_res.get("success"):















                                    task["logs"].append("📖 Đã tự động share lên Facebook Story!")















                                else:















                                    task["logs"].append("⚠️ Share Facebook Story không thành công (Reel vẫn đăng bình thường).")















                        except Exception as _e_story:















                            task["logs"].append(f"⚠️ Lỗi share Facebook Story: {_e_story}")































                    try:















                        record_api_published_video(















                            video_id=res_fb.get("video_id") or res_fb.get("post_id"),















                            platform="facebook",















                            brand_key=brand_key,















                            title=title,















                            app_name="Facebook Graph API (My_Post)",















                            url=res_fb.get("reel_url")















                        )















                    except Exception as _e_reg:















                        print(f"⚠️ Không thể lưu registry FB: {_e_reg}")































                    # Cập nhật Thumbnail tùy chỉnh cho Facebook Video nếu có















                    if thumbnail_path and os.path.exists(thumbnail_path):















                        try:















                            fb_vid_id = res_fb.get("video_id") or res_fb.get("post_id")















                            if fb_vid_id:















                                with open(thumbnail_path, "rb") as thumb_f:















                                    r_th = requests.post(















                                        f"https://graph.facebook.com/v19.0/{fb_vid_id}/thumbnails",















                                        data={"access_token": fb_cfg["access_token"], "is_preferred": "true"},















                                        files={"source": thumb_f},















                                        timeout=20















                                    )















                                    if r_th.status_code == 200:















                                        task["logs"].append("🖼️ Đã cập nhật ảnh bìa Thumbnail cho Facebook Reel thành công!")















                                    else:















                                        print(f"⚠️ Lỗi update thumbnail FB: {r_th.text}")















                        except Exception as _e_th:















                            print(f"⚠️ Không thể cập nhật thumbnail FB: {_e_th}")















                else:















                    err_msg = (res_fb.get("error") if isinstance(res_fb, dict) else None) or getattr(fb_uploader, "last_error", None) or "Lỗi không xác định từ Meta API"















                    results["Facebook"] = f"Thất bại: {err_msg}"















                    failed_platforms.append("facebook")















                    task["logs"].append(f"❌ Facebook Reels thất bại! Lý do: {err_msg}")















            except Exception as e:















                results["Facebook"] = f"Lỗi: {e}"















                failed_platforms.append("facebook")















                task["logs"].append(f"❌ Lỗi Facebook: {e}")















        completed_count += 1















        task["progress"] = int(completed_count / total_platforms * 100)































    # 2. YOUTUBE SHORTS















    if "youtube" in platforms:















        if task_id in cancelled_tasks:















            task["status"] = "CANCELLED"















            task["current_platform"] = None















            task["progress_detail"] = "Đã hủy bởi người dùng"















            task["logs"].append("🛑 Tác vụ đã được người dùng nhấn HỦY ĐĂNG!")















            return































        task["current_platform"] = "youtube"















        schedule_label = " (hẹn giờ)" if yt_publish_at else ""















        task["logs"].append(f"▶️ Đang đăng lên YouTube Shorts{schedule_label} & Bình luận...")















        task["progress_detail"] = "YouTube Shorts"
















        yt_mode = (upload_modes.get("youtube") if isinstance(upload_modes, dict) else None) or load_platform_upload_mode("youtube")
        if yt_mode == "adspower":
            task["logs"].append("🚀 [YouTube] Đang đăng video qua trình duyệt AdsPower...")
            task["progress_detail"] = "YouTube Shorts (AdsPower)"
            adspower_id = resolve_brand_adspower_id(b_data, "youtube")
            if not adspower_id:
                results["YouTube"] = "Thất bại: Kênh chưa cấu hình adspower_id"
                failed_platforms.append("youtube")
                task["logs"].append("  ❌ YouTube: Kênh chưa cấu hình AdsPower Profile ID!")
            else:
                try:
                    from adspower_manual_poster import AdsPowerManualPoster
                    poster = AdsPowerManualPoster()
                    yt_cmts = comments_list_yt or comments_list or []
                    yt_desc_mac, _, _ = _build_yt_description(
                        description=caption,
                        tags=combined_tags_list,
                        comments_list_yt=yt_cmts,
                        products=products,
                        brand_key=brand_key,
                        video_path=video_path,
                        title=title,
                    )
                    yt_title_mac = clean_yt_comment_ctas(_build_yt_title(title, combined_tags_list))
                    res_yt = poster.post_all(
                        profile_id=adspower_id,
                        video_path=video_path,
                        title=yt_title_mac,
                        caption=clean_yt_comment_ctas(yt_desc_mac),
                        platforms=["youtube"],
                        comments_map={"youtube": yt_cmts},
                        privacy="public",
                        tags=combined_tags_list if combined_tags_list else ["shorts", "review", "affiliate"],
                        progress_cb=lambda pct, msg: task["logs"].append(f"  [AdsPower YT {pct}%] {msg}")
                    )
                    if res_yt and res_yt.get("success"):
                        results["YouTube"] = "Đã đăng qua AdsPower (YouTube Shorts)"
                        successful_platforms.append("youtube")
                        task["logs"].append("  ✅ YouTube Shorts (AdsPower) thành công!")
                    else:
                        err_m = (res_yt.get("message") if isinstance(res_yt, dict) else None) or "Lỗi AdsPower"
                        results["YouTube"] = f"Thất bại (AdsPower): {err_m}"
                        failed_platforms.append("youtube")
                        task["logs"].append(f"  ❌ YouTube Shorts (AdsPower) thất bại: {err_m}")
                except Exception as _eyt:
                    results["YouTube"] = f"Lỗi AdsPower: {_eyt}"
                    failed_platforms.append("youtube")
                    task["logs"].append(f"  ❌ Ngoại lệ YouTube AdsPower: {_eyt}")
        else:
            try:















                yt_cfg = b_data.get("youtube", {})















                token_file = os.path.join(POST_DIR, yt_cfg["token_file"])















                yt_uploader = YouTubeShortsUploader(token_file=token_file)















                if yt_uploader.authenticate():















                    # KIỂM TRA VÀ TỰ ĐỘNG CHÈN LINK AFFILIATE VÀO MÔ TẢ YOUTUBE SHORTS



                    if brand_key != "noi_that_dung_that" and not products:



                        auto_prods = _resolve_affiliate_links_for_video(brand_key, video_path, title)



                        if auto_prods:



                            products = auto_prods



                            comments_list_yt = get_platform_comments(products, "youtube", brand_key, templates)



                            task["logs"].append(f"🛡️ [Phục hồi Link Shopee] Đã tự động nạp {len(products)} link Affiliate từ thư mục video để chèn vào YouTube Shorts!")















                    yt_desc, yt_injected, yt_urls = _build_yt_description(















                        description=caption,















                        tags=combined_tags_list,















                        comments_list_yt=comments_list_yt,















                        products=products,















                        brand_key=brand_key,















                        video_path=video_path,















                        title=title















                    )















                    if brand_key == "noi_that_dung_that":















                        task["logs"].append("🛡️ [Quy tắc riêng - Nói Thật Dùng Thật]: Không chèn link sản phẩm vào Mô tả YouTube (giữ mô tả sạch 100%).")















                    elif yt_injected and yt_urls:















                        task["logs"].append(f"🔍 Kiểm tra mô tả YouTube: Chưa có link Shopee -> Tự động chèn {len(yt_urls)} link Affiliate vào Mô tả video:")















                        for u in yt_urls[:3]:















                            task["logs"].append(f"   👉 Link Shopee: {u}")















                    elif not yt_injected and any(d in caption.lower() for d in ["shopee.vn", "s.shopee.vn", "shope.ee"]):















                        task["logs"].append("🔍 Kiểm tra mô tả YouTube: Đã có sẵn link Shopee Affiliate trong mô tả video.")















                    else:















                        task["logs"].append("ℹ️ Kiểm tra mô tả YouTube: Không tìm thấy link Shopee affiliate để chèn.")































                    res_yt = yt_uploader.upload_short(















                        video_path=video_path,















                        title=clean_yt_comment_ctas(_build_yt_title(title, combined_tags_list)),















                        description=clean_yt_comment_ctas(yt_desc),















                        tags=combined_tags_list if combined_tags_list else ["shorts", "review", "affiliate"],















                        comment_text=None,  # Để None để upload_short không tự comment; app.py quản lý comment bên dưới kèm log và chống trùng lặp tuyệt đối















                        publish_at=yt_publish_at,















                        log_cb=task_log















                    )















                    if res_yt and res_yt.get("video_id"):















                        vid = res_yt.get("video_id")















                        shorts_url = res_yt.get("shorts_url")















                        results["YouTube"] = shorts_url















                        successful_platforms.append("youtube")















                        task["logs"].append(f"✅ YouTube Shorts thành công{schedule_label}: {shorts_url}")















                        if brand_key == "noi_that_dung_that":















                            task["logs"].append("🛡️ Mô tả YouTube Shorts của 'Nói Thật Dùng Thật' giữ sạch link sản phẩm chuẩn quy tắc riêng!")















                        elif yt_injected and yt_urls:















                            task["logs"].append("🛒 Mô tả (Description) YouTube Shorts đã được tự động chèn đầy đủ link Shopee Affiliate!")















                        elif not yt_injected and any(d in caption.lower() for d in ["shopee.vn", "s.shopee.vn", "shope.ee"]):















                            task["logs"].append("🛒 Mô tả (Description) YouTube Shorts đã có sẵn link Shopee Affiliate!")















                        try:















                            record_api_published_video(















                                video_id=vid,















                                platform="youtube",















                                brand_key=brand_key,















                                title=title,















                                app_name="YouTube Data API (Tool)",















                                url=shorts_url















                            )















                        except Exception as _e_reg:















                            print(f"⚠️ Không thể lưu registry YT: {_e_reg}")































                        # Cập nhật Thumbnail cho YouTube Video nếu có















                        if thumbnail_path and os.path.exists(thumbnail_path):















                            try:















                                from googleapiclient.http import MediaFileUpload















                                media_thumb = MediaFileUpload(thumbnail_path, mimetype="image/jpeg", resumable=True)















                                yt_uploader.youtube.thumbnails().set(















                                    videoId=vid,















                                    media_body=media_thumb















                                ).execute()















                                task["logs"].append("🖼️ Đã cập nhật ảnh bìa Thumbnail cho YouTube Shorts thành công!")















                            except Exception as _e_yt_th:















                                print(f"⚠️ Không thể cập nhật thumbnail YouTube: {_e_yt_th}")































                        # Bình luận YouTube (CHỈ COMMENT ĐIỀU HƯỚNG NẾU KÊNH CÓ LINK MÔ TẢ - BỎ QUA KÊNH NÓI THẬT DÙNG THẬT & KÊNH BẬT 'BỎ SHOPEE')
                        if not yt_publish_at and brand_key != "noi_that_dung_that" and not skip_shopee_flag and (yt_urls or yt_injected or comments_list_yt):















                            yt_guide_comment = "📌 Link sản phẩm mình để ở dưới phần mô tả của video nhé"















                            task["logs"].append("💬 Đang kiểm tra và đăng bình luận điều hướng lên YouTube...")















                            try:















                                existing_texts, existing_links = get_existing_yt_comments(yt_uploader.youtube, vid)















                                if yt_guide_comment.strip().lower() in existing_texts:















                                    task["logs"].append("  ℹ️ Bình luận điều hướng đã tồn tại trên video (chống trùng lặp).")















                                else:















                                    time.sleep(2)















                                    yt_uploader.youtube.commentThreads().insert(















                                        part="snippet",















                                        body={















                                            "snippet": {















                                                "videoId": vid,















                                                "topLevelComment": {















                                                    "snippet": {















                                                        "textOriginal": yt_guide_comment















                                                    }















                                                }















                                            }















                                        }















                                    ).execute()















                                    task["logs"].append(f'  ✅ Đã đăng bình luận: "{yt_guide_comment}"')















                            except Exception as ce:















                                err_str = str(ce).lower()















                                if "quotaexceeded" in err_str or "403" in err_str or "quota" in err_str:















                                    task["logs"].append("  ⚠️ YouTube API quota hết hôm nay. Link affiliate đã có sẵn trong Mô tả video.")















                                elif "commentsdisabled" in err_str or "disabled" in err_str:















                                    task["logs"].append("  ⚠️ Video này đã tắt bình luận — link đã có trong Mô tả.")















                                elif "videoidrequired" in err_str or "notfound" in err_str:















                                    task["logs"].append("  ⚠️ Video chưa được YouTube index xong, không thể comment ngay. Link đã có trong Mô tả.")















                                else:















                                    task["logs"].append(f"  ⚠️ Bình luận YouTube: {str(ce)[:120]}")















                        else:















                            task["logs"].append("⏰ YouTube hẹn giờ: Đã bảo đảm link sản phẩm trong Mô tả (video chưa public nên chưa thể ghim comment)")















                    else:















                        err_msg = (res_yt.get("error") if isinstance(res_yt, dict) else None) or getattr(yt_uploader, "last_error", None) or "Lỗi không xác định từ YouTube Data API"















                        results["YouTube"] = f"Thất bại: {err_msg}"















                        failed_platforms.append("youtube")















                        task["logs"].append(f"❌ YouTube Shorts thất bại! Lý do: {err_msg}")















                else:















                    err_msg = getattr(yt_uploader, "last_error", None) or "Không thể xác thực Token OAuth2"















                    results["YouTube"] = f"Lỗi xác thực: {err_msg}"















                    failed_platforms.append("youtube")















                    task["logs"].append(f"❌ Không xác thực được YouTube Token! Lý do: {err_msg}")















            except Exception as e:















                results["YouTube"] = f"Lỗi: {e}"















                failed_platforms.append("youtube")















                task["logs"].append(f"❌ Lỗi YouTube: {e}")















        completed_count += 1















        task["progress"] = int(completed_count / total_platforms * 100)































    # 3. THREADS VIDEO















    if "threads" in platforms:















        if task_id in cancelled_tasks:















            task["status"] = "CANCELLED"















            task["progress_detail"] = "Đã hủy bởi người dùng"















            task["logs"].append("🛑 Tác vụ đã được người dùng nhấn HỦY ĐĂNG!")















            return































        if ig_threads_deferred:















            # Hẹn giờ: lưu vào scheduler queue















            task["logs"].append("⏰ Threads: Đã lưu vào hàng đợi hẹn giờ (scheduler worker)")















            task["progress_detail"] = "Threads → Scheduler Queue"















            try:















                from POST.scheduler import load_queue as sq_load, save_queue as sq_save, QUEUE_FILE















                sq = sq_load()















                th_task = {















                    "id": f"task_th_{task_id}",















                    "brand_key": brand_key,















                    "video_path": os.path.abspath(video_path),















                    "title": title,















                    "caption": (caption or "").strip()[:490] + "..." if len((caption or "").strip()) > 500 else (caption or "").strip(),















                    "comment": "\n".join(comments_list_th),















                    "platforms": ["threads"],















                    "scheduled_time_str": sched_dt.astimezone(timezone(timedelta(hours=7))).strftime("%Y-%m-%d %H:%M:%S") if is_scheduled else "",















                    "scheduled_timestamp": int(sched_dt.timestamp()) if is_scheduled else 0,















                    "status": "PENDING"















                }















                sq.append(th_task)















                sq_save(sq)















                results["Threads"] = f"Đã lên lịch hẹn giờ"















                successful_platforms.append("threads")















                task["logs"].append(f"  ✅ Đã thêm vào queue: {th_task['id']}")















            except Exception as e:















                results["Threads"] = f"Lỗi queue: {e}"















                failed_platforms.append("threads")















                task["logs"].append(f"  ❌ Lỗi thêm Threads vào queue: {e}")















        else:















            # Đăng ngay















            task["current_platform"] = "threads"















            task["logs"].append("▶️ Đang đăng lên Threads Video...")















            threads_mode = (upload_modes.get("threads") if isinstance(upload_modes, dict) else None) or params.get("threads_upload_mode") or load_threads_upload_mode() or "adspower"







            if threads_mode == "adspower":



                task["logs"].append("🚀 [Threads] Đang đăng video qua trình duyệt AdsPower...")



                task["progress_detail"] = "Threads Video (AdsPower)"



                adspower_id = resolve_brand_adspower_id(b_data, "threads")



                if not adspower_id:



                    mapping = {
                        "noi_that_dung_that": "k1grxqdq",
                        "dung_roi_moi_noi": "k1gue5tx",
                        "review_that_viec_that": "k1iha8q0",
                        "setup_phong_xinh": "k1h5p0rj",
                        "cham_da_tiet_kiem": "k1gx03fs",
                        "goc_tap_luyen": "k1h5q34q",
                        "tu_do_mua_moi": "k1gudmir",
                        "cham_cong_nghe": "k1guefcd",
                        "tram_cong_nghe": "k1guefcd",
                        "quan_ao_gia_hoi": "k1h5r3e6",
                        "yeu_da_hon_bo": "k1h5lkyi",
                        "che_that_khen_that": "k1ihagir",
                        "khua_me_cong_nghe": "k1ifhpyg",
                        "cam_nang_me_bim": "k1ihd3u8",
                        "tiem_an_vat_la": "k1ifht4j",
                        "me_do_an_vat": "k1ihd7pw",
                        "boc_phot_my_pham": "k1ifgwx0",
                        "do_choi_cho_be": "k1iha8q0",
                        "choi_cung_con": "k1ifhdty",
                        "hoc_cach_dep_trai": "k1ifhfv3",
                        "khua_nay_hay_an": "k1ihaygf",
                        "nghien_sap_xep": "k1ihd7pw",
                    }



                    adspower_id = mapping.get(brand_key)







                try:



                    from post1.threads_adspower_uploader import upload_threads_info_adspower



                except ImportError:



                    try:



                        from threads_adspower_uploader import upload_threads_info_adspower



                    except Exception:



                        upload_threads_info_adspower = None







                if not upload_threads_info_adspower:



                    results["Threads"] = "Lỗi: Không tìm thấy module threads_adspower_uploader"



                    failed_platforms.append("threads")



                    task["logs"].append("❌ Thiếu module threads_adspower_uploader!")



                else:



                    threads_caption = str(caption or "").strip()
                    threads_exp_user = b_data.get("threads", {}).get("username")
                    res_th = upload_threads_info_adspower(
                        video_path=video_path,
                        caption=threads_caption,
                        comments=comments_list_th,
                        adspower_id=adspower_id,
                        brand_key=brand_key,
                        expected_username=threads_exp_user,
                        brand_name=b_data.get("name"),
                        log_cb=task_log,
                        tags=[b_data.get("name", brand_key)] + (youtube_tags or []) + default_tags
                    )



                    if res_th and res_th.get("success"):



                        permalink = res_th.get("permalink", "https://www.threads.com/")



                        results["Threads"] = permalink



                        successful_platforms.append("threads")



                        task["logs"].append(f"✅ Threads Video (AdsPower) thành công: {permalink}")



                        task["logs"].append("💬 Đã tự động đính kèm các link affiliate vào chuỗi bài Threads!")



                        try:



                            record_api_published_video(



                                video_id=f"ads_{int(time.time())}",



                                platform="threads",



                                brand_key=brand_key,



                                title=title,



                                app_name="Threads (AdsPower)",



                                url=permalink



                            )



                        except Exception as _e_reg:



                            print(f"⚠️ Không thể lưu registry TH AdsPower: {_e_reg}")



                    else:



                        err_msg = (res_th.get("error") if isinstance(res_th, dict) else None) or "Lỗi không xác định từ Threads AdsPower"



                        results["Threads"] = f"Thất bại (AdsPower): {err_msg}"



                        failed_platforms.append("threads")



                        task["logs"].append(f"❌ Threads Video (AdsPower) thất bại: {err_msg}")



            else:



                task["progress_detail"] = "Threads Video (API)"



                try:



                    th_cfg = b_data.get("threads", {})



                    # Truncate caption đúng 500 ký tự trước khi truyền vào uploader



                    threads_caption = str(caption or "").strip()



                    if len(threads_caption) > 497:



                        threads_caption = threads_caption[:494] + "..."



                    th_uploader = ThreadsAPIUploader(threads_user_id=th_cfg["user_id"], access_token=th_cfg["access_token"])



                    res_th = th_uploader.upload_video_thread(



                        video_path=video_path,



                        caption=threads_caption,



                        comment_link=comments_list_th,



                        log_cb=task_log



                    )



                    if res_th and res_th.get("id"):



                        post_id = res_th.get("id")



                        permalink = res_th.get("permalink", f"https://www.threads.com/post/{post_id}")



                        results["Threads"] = permalink



                        successful_platforms.append("threads")



                        task["logs"].append(f"✅ Threads Video thành công: {permalink}")



                        task["logs"].append("💬 Đã tự động reply các link affiliate trên Threads!")



                        try:



                            record_api_published_video(



                                video_id=post_id,



                                platform="threads",



                                brand_key=brand_key,



                                title=title,



                                app_name="Threads API (Tool)",



                                url=permalink



                            )



                        except Exception as _e_reg:



                            print(f"⚠️ Không thể lưu registry TH: {_e_reg}")



                    else:



                        err_msg = (res_th.get("error") if isinstance(res_th, dict) else None) or getattr(th_uploader, "last_error", None) or "Lỗi không xác định từ Threads API"



                        results["Threads"] = f"Thất bại: {err_msg}"



                        failed_platforms.append("threads")



                except Exception as e:



                    results["Threads"] = f"Lỗi: {e}"



                    failed_platforms.append("threads")



                    task["logs"].append(f"❌ Lỗi Threads: {e}")















        completed_count += 1















        task["progress"] = int(completed_count / total_platforms * 100)































    # 4. INSTAGRAM REELS (Đăng cuối cùng sau Facebook, YouTube, Threads - giãn cách 1 phút giữa các kênh)















    if "instagram" in platforms:















        if task_id in cancelled_tasks:















            task["status"] = "CANCELLED"















            task["progress_detail"] = "Đã hủy bởi người dùng"















            task["logs"].append("🛑 Tác vụ đã được người dùng nhấn HỦY ĐĂNG!")















            return































        if ig_threads_deferred:















            # Hẹn giờ: lưu vào scheduler queue, worker sẽ upload đúng giờ















            task["logs"].append("⏰ Instagram: Đã lưu vào hàng đợi hẹn giờ (scheduler worker)")















            task["progress_detail"] = "Instagram → Scheduler Queue"















            try:















                from POST.scheduler import load_queue as sq_load, save_queue as sq_save, QUEUE_FILE















                sq = sq_load()















                ig_task = {















                    "id": f"task_ig_{task_id}",















                    "brand_key": brand_key,















                    "video_path": os.path.abspath(video_path),















                    "title": title,















                    "caption": apply_ig_reels_link_mode(caption, comments_list_ig)[0],















                    "comment": "\n".join(apply_ig_reels_link_mode(caption, comments_list_ig)[1]),















                    "platforms": ["instagram"],















                    "scheduled_time_str": sched_dt.astimezone(timezone(timedelta(hours=7))).strftime("%Y-%m-%d %H:%M:%S") if is_scheduled else "",















                    "scheduled_timestamp": int(sched_dt.timestamp()) if is_scheduled else 0,















                    "status": "PENDING"















                }















                sq.append(ig_task)















                sq_save(sq)















                results["Instagram"] = f"Đã lên lịch hẹn giờ"















                successful_platforms.append("instagram")















                task["logs"].append(f"  ✅ Đã thêm vào queue: {ig_task['id']}")















            except Exception as e:















                results["Instagram"] = f"Lỗi queue: {e}"















                failed_platforms.append("instagram")















                task["logs"].append(f"  ❌ Lỗi thêm IG vào queue: {e}")















        else:

            ig_mode = (upload_modes.get("instagram") if isinstance(upload_modes, dict) else None) or load_platform_upload_mode("instagram")
            if ig_mode == "adspower":
                if str(brand_key or "").lower().strip() == "yeu_da_hon_bo":
                    task["logs"].append("🌐 [Instagram] Kênh Yêu Da Hơn Bồ: mở 'Cửa sổ mới' trên Google Chrome máy Mac để đăng...")
                    task["progress_detail"] = "Instagram Reels (Chrome Mac)"
                else:
                    task["logs"].append("🚀 [Instagram] Đang đăng video qua trình duyệt AdsPower...")
                    task["progress_detail"] = "Instagram Reels (AdsPower)"
                target_now = str(adspower_target or (task.get("params") or {}).get("adspower_target") or "mac").lower().strip()
                _run_instagram_adspower_upload(
                    task_id, task, brand_key, brand_name, b_data, video_path, title, caption,
                    comments_list_ig, comments_list, target_now, results, successful_platforms, failed_platforms, task_log
                )
            else:















                # Đăng ngay: dùng InstagramReelsUploader với hàng đợi điều tiết an toàn 1 phút giữa các kênh















                task["logs"].append("⏳ [Instagram Queue] Đang chờ lượt điều tiết an toàn (giãn cách 1 phút giữa các kênh)...")















                task["progress_detail"] = "Instagram: Chờ lượt..."































                # Sử dụng instagram_upload_lock không chặn cứng để hỗ trợ chuyển ngay sang AdsPower nếu user yêu cầu
                should_redirect_ig_adspower = False
                acquired_ig_lock = False
                import time as _time
                while True:
                    if task_id in cancelled_tasks:
                        task["status"] = "CANCELLED"
                        task["progress_detail"] = "Đã hủy bởi người dùng"
                        task["logs"].append("🛑 Tác vụ đã được người dùng nhấn HỦY ĐĂNG trong lúc chờ Instagram!")
                        return
                    if task_id in redirect_adspower_tasks or task.get("redirect_to_adspower") or (isinstance(upload_modes, dict) and upload_modes.get("instagram") == "adspower"):
                        should_redirect_ig_adspower = True
                        break
                    if instagram_upload_lock.acquire(timeout=0.5):
                        acquired_ig_lock = True
                        break

                did_run_ig_api = False
                if acquired_ig_lock:
                  try:
                    global last_instagram_finish_time
                    if task_id in cancelled_tasks:
                        task["status"] = "CANCELLED"
                        task["progress_detail"] = "Đã hủy bởi người dùng"
                        task["logs"].append("🛑 Tác vụ đã được người dùng nhấn HỦY ĐĂNG trong lúc chờ Instagram!")
                        return
                    if task_id in redirect_adspower_tasks or task.get("redirect_to_adspower") or (isinstance(upload_modes, dict) and upload_modes.get("instagram") == "adspower"):
                        should_redirect_ig_adspower = True
                    else:
                        now_ts = _time.time()
                        time_since_last = now_ts - last_instagram_finish_time
                        if last_instagram_finish_time > 0 and time_since_last < INSTAGRAM_DELAY_SECONDS:
                            wait_sec = int(INSTAGRAM_DELAY_SECONDS - time_since_last)
                            task["logs"].append(f"⏱️ [Instagram Delay] Giãn cách an toàn {wait_sec}s để Meta xử lý xong video kênh trước...")
                            for s in range(wait_sec, 0, -1):
                                if task_id in cancelled_tasks:
                                    task["status"] = "CANCELLED"
                                    return
                                if task_id in redirect_adspower_tasks or task.get("redirect_to_adspower"):
                                    should_redirect_ig_adspower = True
                                    break
                                task["progress_detail"] = f"Instagram: Giãn cách {s}s"
                                _time.sleep(1)

                    if not should_redirect_ig_adspower:
                        did_run_ig_api = True































                    task["current_platform"] = "instagram"















                    task["logs"].append("▶️ Đang đăng lên Instagram Reels...")















                    task["progress_detail"] = "Instagram Reels"















                    try:















                        from uploaders.instagram_uploader import InstagramReelsUploader















                        ig_cfg = b_data.get("instagram", {})















                        ig_token = ig_cfg.get("access_token", "")















                        ig_user_id = ig_cfg.get("ig_user_id", "")















                        ig_uploader = InstagramReelsUploader(ig_user_id=ig_user_id, access_token=ig_token)















                        ig_caption = _build_ig_caption(title, caption, combined_tags_list)















                        res_ig = ig_uploader.upload_reel(
                            video_path=video_path,
                            caption=ig_caption,
                            comment_text=None,
                            log_cb=task_log,
                            should_abort_cb=lambda: (task_id in cancelled_tasks or task_id in redirect_adspower_tasks or bool(task.get("redirect_to_adspower")))
                        )















                        if res_ig and res_ig.get("success"):















                            m_id = res_ig.get("media_id", "")















                            permalink = res_ig.get("permalink") or (f"https://www.instagram.com/reel/{m_id}/" if m_id else "")















                            results["Instagram"] = permalink or f"Media ID: {m_id}"















                            successful_platforms.append("instagram")















                            has_ig_cust = any(p.get("platform") == "instagram" for p in products)















                            ig_cust_txt = " (link custom Instagram)" if has_ig_cust else ""















                            task["logs"].append(f"✅ Instagram Reel thành công: {permalink or m_id}{ig_cust_txt}")































                            # Tự động tạo Instagram Story từ Reel vừa đăng















                            try:















                                story_res = ig_uploader.share_to_story(m_id, video_path=video_path)















                                if story_res and story_res.get("success"):















                                    task["logs"].append("📖 Đã tự động tạo Instagram Story từ Reel!")















                                else:















                                    task["logs"].append("⚠️ Tạo Instagram Story không thành công (Reel vẫn đăng bình thường).")















                            except Exception as _e_story:















                                task["logs"].append(f"⚠️ Lỗi tạo Instagram Story: {_e_story}")































                            try:















                                record_api_published_video(















                                    video_id=m_id,















                                    platform="instagram",















                                    brand_key=brand_key,















                                    title=title,















                                    app_name="Instagram Graph API (Tool)",















                                    url=permalink or ""















                                )















                            except Exception as _e_reg:















                                print(f"⚠️ Không thể lưu registry IG: {_e_reg}")















                        elif isinstance(res_ig, dict) and res_ig.get("aborted_for_adspower"):
                            should_redirect_ig_adspower = True
                            did_run_ig_api = False
                        else:
                            err_msg = (res_ig.get("error") if isinstance(res_ig, dict) else None) or getattr(ig_uploader, "last_error", None) or "Lỗi không xác định từ Meta API"















                            results["Instagram"] = f"Thất bại: {err_msg}"















                            failed_platforms.append("instagram")















                            task["logs"].append(f"❌ Instagram Reels thất bại! Lý do: {err_msg}")















                    except Exception as e:















                        results["Instagram"] = f"Lỗi: {e}"















                        failed_platforms.append("instagram")















                        task["logs"].append(f"❌ Lỗi Instagram: {e}")















                    finally:
                        if did_run_ig_api:
                            last_instagram_finish_time = _time.time()
                  finally:
                    instagram_upload_lock.release()

                if should_redirect_ig_adspower:
                    target_now = str((task.get("params") or {}).get("adspower_target") or adspower_target or "mac").lower().strip()
                    task["logs"].append(f"⚡ [Instagram ➔ AdsPower] Đã thoát hàng đợi API và chuyển thẳng sang AdsPower ({'Windows' if target_now == 'windows' else 'Mac'})!")
                    task["progress_detail"] = "Instagram Reels (AdsPower)"
                    _run_instagram_adspower_upload(
                        task_id, task, brand_key, brand_name, b_data, video_path, title, caption,
                        comments_list_ig, comments_list, target_now, results, successful_platforms, failed_platforms, task_log
                    )

        completed_count += 1















        task["progress"] = int(completed_count / total_platforms * 100)































    task["progress"] = 100















    task["current_platform"] = None
    task["results"] = results
    task["failed_platforms"] = failed_platforms
    task["successful_platforms"] = successful_platforms
    active_task_threads.discard(task_id)































    if task_id in cancelled_tasks or task.get("status") == "CANCELLED":
        _all_p_c = list(dict.fromkeys(task.get("platforms") or platforms or []))
        _inferred_c = _infer_successful_platforms_from_task(task)
        _succ_c = list(dict.fromkeys([p for p in (successful_platforms or []) if p] + [p for p in _all_p_c if p in _inferred_c]))
        _unfinished_c = [p for p in _all_p_c if p not in _succ_c]
        task["successful_platforms"] = _succ_c
        task["failed_platforms"] = _unfinished_c
        task["status"] = "CANCELLED"
        if _unfinished_c:
            task["progress_detail"] = f"Đã hủy giữa chừng — Xong {len(_succ_c)}/{len(_all_p_c)}, còn {len(_unfinished_c)} nền tảng chưa đăng ({', '.join(_unfinished_c)})"
            task["logs"].append(
                f"🛑 Đã dừng tác vụ theo yêu cầu! Đã đăng xong: {', '.join(_succ_c) if _succ_c else 'chưa có'} | "
                f"Chưa đăng/lỗi ({len(_unfinished_c)}): {', '.join(_unfinished_c)}. Hãy bấm '🔁 Đăng lại' để đăng nốt các nền tảng còn lại!"
            )
        else:
            task["progress_detail"] = "Đã hủy bởi người dùng"
        save_persisted_tasks()
        return

    if failed_platforms:















        task["status"] = "FAILED"















        if successful_platforms:















            task["progress_detail"] = f"Lỗi {len(failed_platforms)}/{total_platforms} nền tảng ({', '.join(failed_platforms)})"















            task["logs"].append(f"⚠️ Có {len(failed_platforms)} nền tảng lỗi: {', '.join(failed_platforms)}. Hãy nhấn 'Đăng lại lỗi' để thử lại!")















        else:















            task["progress_detail"] = "Đăng thất bại hoàn toàn"















            task["logs"].append(f"❌ Toàn bộ nền tảng ({', '.join(failed_platforms)}) đều thất bại!")

        # TỰ ĐỘNG ĐĂNG LẠI NỀN TẢNG LỖI (theo số vòng cấu hình trên UI: inputAutoRetryRounds)
        try:
            _max_auto_retries = int(get_adspower_exec_settings().get("auto_retry_rounds", 2))
            _cur_auto_round = int(params.get("_auto_retry_round") or 0)
            _fatal_markers = ("lỗi bảo vệ kênh", "chưa đăng nhập", "chưa có file csv", "không tìm thấy file video")
            _retriable_fails = []
            for _fp in list(failed_platforms):
                _r_val = str(results.get(_fp.capitalize()) or results.get(_fp) or "").lower()
                if not any(_fm in _r_val for _fm in _fatal_markers):
                    _retriable_fails.append(_fp)

            if _retriable_fails and _cur_auto_round < _max_auto_retries and task_id not in cancelled_tasks:
                _next_round = _cur_auto_round + 1
                task["logs"].append(
                    f"🔁 [Tự động đăng lại lỗi — Vòng {_next_round}/{_max_auto_retries}] "
                    f"Sẽ tự động thử lại sau 15s cho: {', '.join(_retriable_fails)} (giữ nguyên các nền tảng đã thành công)..."
                )

                def _delayed_auto_retry(
                    _orig_tid=task_id,
                    _orig_task=task,
                    _orig_params=dict(params),
                    _fails=list(_retriable_fails),
                    _next_r=_next_round,
                    _max_r=_max_auto_retries,
                ):
                    for _s in range(15):
                        if _orig_tid in cancelled_tasks:
                            return
                        time.sleep(1.0)
                    if _orig_tid in cancelled_tasks:
                        return
                    try:
                        _r_params = dict(_orig_params)
                        _r_params["platforms"] = list(_fails)
                        _r_params["_auto_retry_round"] = _next_r
                        _r_params["is_scheduled"] = False
                        _r_params["schedule_time"] = None
                        # Nếu thư mục video vừa được tự động chuyển sang 'video đã đăng', cập nhật lại đường dẫn video mới nhất
                        _vp = _r_params.get("video_path") or ""
                        if _vp and not os.path.exists(_vp):
                            _alt = _vp.replace("/video chưa đăng/", "/video đã đăng/").replace("/Video chưa đăng/", "/video đã đăng/")
                            if os.path.exists(_alt):
                                _r_params["video_path"] = _alt
                        _new_tid = str(uuid.uuid4())[:8]
                        _orig_task["status"] = "RETRIED"
                        _orig_task["logs"].append(f"🔁 Đã tự động tạo tác vụ đăng lại #{_new_tid} (Vòng {_next_r}/{_max_r}) cho: {', '.join(_fails)}")
                        tasks[_new_tid] = {
                            "id": _new_tid,
                            "brand_key": _r_params.get("brand_key"),
                            "brand_name": _orig_task.get("brand_name") or _r_params.get("brand_key"),
                            "status": "QUEUED",
                            "progress": 0,
                            "progress_detail": f"🔁 Tự động đăng lại lỗi (Vòng {_next_r}/{_max_r}): {', '.join(_fails)}",
                            "current_platform": None,
                            "logs": [
                                f"🔁 TỰ ĐỘNG ĐĂNG LẠI LỖI (Vòng {_next_r}/{_max_r}) từ tác vụ #{_orig_tid}",
                                f"🎯 Nền tảng thử lại: {', '.join(_fails)} (bỏ qua các nền tảng đã thành công)",
                            ],
                            "results": {},
                            "successful_platforms": [],
                            "failed_platforms": [],
                            "created_at": datetime.now().strftime("%H:%M:%S"),
                            "created_date": datetime.now().strftime("%d/%m/%Y"),
                            "timestamp": datetime.now().isoformat(),
                            "video_name": os.path.basename(_r_params.get("video_path", "")),
                            "platforms": list(_fails),
                            "schedule_display": "",
                            "youtube_tags": _r_params.get("youtube_tags", []),
                            "params": _r_params,
                            "retried_from": _orig_tid,
                        }
                        save_persisted_tasks()
                        run_upload_task(_new_tid, _r_params)
                    except Exception as _e_ar:
                        print(f"⚠️ Lỗi tự động đăng lại lỗi cho #{_orig_tid}: {_e_ar}")

                threading.Thread(target=_delayed_auto_retry, daemon=True).start()
        except Exception as _e_retry_chk:
            print(f"⚠️ Lỗi kiểm tra auto-retry: {_e_retry_chk}")















    else:















        task["status"] = "COMPLETED"















        task["progress_detail"] = "Hoàn tất"















        if ig_threads_deferred:















            task["logs"].append("🎉 HOÀN TẤT! FB/YouTube đã đăng (hẹn giờ API). IG/Threads sẽ được scheduler worker đăng đúng giờ.")















        else:















            task["logs"].append("🎉 HOÀN TẤT TOÀN BỘ QUÁ TRÌNH ĐĂNG BÀI!")















    # ── Tự động chuyển folder video sang "video đã đăng" khi đăng API thành công ──







    # Cho phép chuyển video sang "video đã đăng" nếu task hoàn tất hoặc có ít nhất 1 nền tảng đăng thành công (không bắt buộc phải có cả Facebook & YouTube)







    should_move = bool(video_path and (successful_platforms or failed_platforms or task_id in cancelled_tasks or str(task.get("status") or "").upper() == "CANCELLED"))







    if should_move:







        try:







            new_vpath = move_posted_video_folder_to_published(video_path, task_log)







            if new_vpath and new_vpath != video_path:







                task["video_path"] = new_vpath







                task["video_name"] = os.path.basename(new_vpath)







                params["video_path"] = new_vpath







                # Xóa nháp cho kênh để khi reload/chọn lại kênh thì hệ thống tự động nhận video chưa đăng tiếp theo







                try:







                    cur_drafts = load_channel_drafts()







                    if brand_key in cur_drafts:







                        del cur_drafts[brand_key]







                        save_channel_drafts(cur_drafts)







                        task_log(f"✨ Đã làm mới nháp cho kênh '{brand_name}', hệ thống sẽ tự động nạp video tiếp theo!")







                except Exception as _e_draft:







                    print(f"⚠️ Lỗi làm mới nháp: {_e_draft}")







        except Exception as _e_move:







            err_move_msg = f"⚠️ Lỗi khi tự động chuyển video sang 'video đã đăng': {_e_move}"







            print(err_move_msg)







            task_log(err_move_msg)







































    try:















        save_persisted_tasks()
        _push_macos_task_notification(task)















        if successful_platforms:















            inject_task_into_analytics_cache(task)















    except Exception as _e_sync_cache:















        print(f"⚠️ Lỗi lưu persisted tasks hoặc inject cache: {_e_sync_cache}")















































def run_manual_adspower_task(task_id, params):















    """Worker chạy trong background thực hiện mở 4 tab và tải video lên qua AdsPower."""















    task = tasks.get(task_id)















    if not task:
        return

    active_task_threads.add(task_id)
    task["params"] = params















    brand_key = params["brand_key"]















    brand_name = params.get("brand_name", brand_key)















    video_path = params["video_path"]















    title = params.get("title", "")















    caption = params.get("caption", "")















    platforms = params.get("platforms", ["youtube", "facebook", "instagram", "threads"])















    comments_map = params.get("comments_map", {})















    privacy = params.get("privacy", "private")































    def progress_callback(pct, msg):















        if pct is not None:















            task["progress"] = pct















        if msg:















            task["progress_detail"] = msg















            task["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")















            print(f"[{brand_name}] ({task.get('progress', 0)}%) {msg}")































    try:















        progress_callback(5, f"🚀 Khởi động đăng qua AdsPower cho kênh '{brand_name}' ({'Chế độ riêng tư' if privacy == 'private' else 'Chế độ công khai'})...")















        brands = load_brands()
        b_info = brands.get(brand_key, {})
        profile_id = b_info.get("adspower_id")
        platform_profile_map = get_brand_adspower_platform_profiles(b_info)
        adspower_target = (params.get("adspower_target") or "mac").lower().strip()
        ig_caption_man, ig_cmts_man = apply_ig_reels_link_mode(caption, (comments_map or {}).get("instagram") or [])
        manual_comments_map = dict(comments_map or {})
        if "instagram" in (platforms or []):
            manual_comments_map["instagram"] = ig_cmts_man

        # Đồng bộ 100% Tiêu đề, Mô tả & Hashtags/Tags YouTube giống như đăng qua API
        manual_default_tags = BRAND_DEFAULT_HASHTAGS.get(brand_key, [])
        manual_raw_tags = params.get("youtube_tags") or []
        manual_combined_tags = []
        _seen_mt = set()
        for _mt in (list(manual_raw_tags) + list(manual_default_tags)):
            _mt_c = str(_mt or "").strip()
            if _mt_c and _mt_c.lower() not in _seen_mt:
                _seen_mt.add(_mt_c.lower())
                manual_combined_tags.append(_mt_c)
        if not manual_combined_tags:
            manual_combined_tags = ["shorts", "review", "affiliate"]
        manual_yt_desc, _, _ = _build_yt_description(
            description=caption,
            tags=manual_combined_tags,
            comments_list_yt=manual_comments_map.get("youtube") or [],
            products=None,
            brand_key=brand_key,
            video_path=video_path,
            title=title,
        )
        manual_yt_title = clean_yt_comment_ctas(_build_yt_title(title, manual_combined_tags))
        manual_caption_map = {"youtube": clean_yt_comment_ctas(manual_yt_desc)}
        if "instagram" in (platforms or []):
            manual_caption_map["instagram"] = ig_caption_man
        manual_title_map = {"youtube": manual_yt_title}

        # Riêng kênh Yêu Da Hơn Bồ + Instagram: LUÔN đăng trên chính Chrome máy Mac này (kể cả khi chọn AdsPower Windows hay AdsPower Mac)
        local_ig_results = {}
        local_ig_succ = []
        local_ig_fail = []
        remaining_platforms = list(platforms or [])
        if str(brand_key or "").lower().strip() == "yeu_da_hon_bo" and "instagram" in remaining_platforms:
            remaining_platforms = [p for p in remaining_platforms if p != "instagram"]
            try:
                from chrome_mac_poster import post_instagram_chrome
                expected_ig_user = (b_info.get("instagram", {}) or {}).get("username") or "yeudahonbo"
                progress_callback(15, "🌐 [Chrome Mac] Kênh Yêu Da Hơn Bồ: đang đăng Instagram trực tiếp trên Chrome máy Mac này...")
                res_cm = post_instagram_chrome(
                    video_path=video_path,
                    title=title,
                    caption=ig_caption_man,
                    comments=ig_cmts_man,
                    expected_username=expected_ig_user,
                    log_cb=lambda msg: task["logs"].append(f"  {msg}"),
                )
                if res_cm and res_cm.get("success"):
                    ig_url = res_cm.get("url") or f"https://www.instagram.com/{expected_ig_user}/"
                    local_ig_results["Instagram"] = f"Đã đăng qua Chrome máy Mac ({ig_url})"
                    local_ig_succ.append("instagram")
                    task["logs"].append(f"  ✅ Instagram Reels (Chrome máy Mac) thành công: {ig_url}")
                else:
                    err_m = (res_cm or {}).get("error") or "Lỗi đăng Instagram trên Chrome máy Mac"
                    local_ig_results["Instagram"] = f"Thất bại (Chrome máy Mac): {err_m}"
                    local_ig_fail.append("instagram")
                    task["logs"].append(f"  ❌ Instagram Reels (Chrome máy Mac) thất bại: {err_m}")
            except Exception as _ecm_man:
                local_ig_results["Instagram"] = f"Lỗi Chrome máy Mac: {_ecm_man}"
                local_ig_fail.append("instagram")
                task["logs"].append(f"  ❌ Ngoại lệ Instagram Chrome máy Mac: {_ecm_man}")

        if not remaining_platforms:
            task["results"] = local_ig_results
            task["successful_platforms"] = local_ig_succ
            task["failed_platforms"] = local_ig_fail
            task["progress"] = 100
            if local_ig_fail:
                task["status"] = "FAILED"
                task["progress_detail"] = local_ig_results.get("Instagram") or "Lỗi Instagram trên Chrome máy Mac"
            else:
                task["status"] = "COMPLETED"
                task["progress_detail"] = "Đã đăng Instagram hoàn tất trên Chrome máy Mac!"
        elif adspower_target == "windows" and sys.platform != "win32":
            from remote_bridge import execute_adspower_platforms_on_windows
            win_res = execute_adspower_platforms_on_windows(
                task_id=task_id,
                task=task,
                cancelled_tasks=cancelled_tasks,
                brand_key=brand_key,
                brand_name=brand_name,
                adspower_id=profile_id or "",
                mac_video_path=video_path,
                title=title,
                caption=ig_caption_man if remaining_platforms == ["instagram"] else caption,
                win_platforms=remaining_platforms,
                comments_map=manual_comments_map,
                expected_usernames={
                    "instagram": b_info.get("instagram", {}).get("username"),
                    "threads": b_info.get("threads", {}).get("username"),
                },
                youtube_tags=manual_combined_tags,
                privacy=privacy,
                is_manual=True,
                tiktok_as_draft=False,
                schedule_time=None,
                caption_map=manual_caption_map,
                title_map=manual_title_map,
                platform_adspower_ids=platform_profile_map,
            )
            merged_res = dict(local_ig_results)
            merged_res.update(win_res.get("results") or {})
            task["results"] = merged_res
            task["successful_platforms"] = list(dict.fromkeys(local_ig_succ + (win_res.get("successful_platforms") or [])))
            task["failed_platforms"] = list(dict.fromkeys(local_ig_fail + (win_res.get("failed_platforms") or [])))
            if task_id in cancelled_tasks or task.get("status") == "CANCELLED" or win_res.get("cancelled"):
                _all_mp = list(dict.fromkeys(task.get("platforms") or platforms or []))
                _unfin_mp = [p for p in _all_mp if p not in task["successful_platforms"]]
                task["failed_platforms"] = _unfin_mp
                task["status"] = "CANCELLED"
                task["progress_detail"] = (
                    f"Đã hủy giữa chừng — Xong {len(task['successful_platforms'])}/{len(_all_mp)}, còn {len(_unfin_mp)} nền tảng chưa đăng ({', '.join(_unfin_mp)})"
                    if _unfin_mp else "Đã hủy bởi người dùng"
                )
            else:
                task["progress"] = 100
                if task["failed_platforms"]:
                    task["status"] = "FAILED"
                    task["progress_detail"] = f"Lỗi: {', '.join(task['failed_platforms'])}"
                else:
                    task["status"] = "COMPLETED"
                    task["progress_detail"] = "Đã đăng hoàn tất!"
        else:
            from adspower_manual_poster import AdsPowerManualPoster
            poster = AdsPowerManualPoster()
            # Nhóm nền tảng theo profile_id riêng (nếu kênh cấu hình adspower_platform_profiles)
            _mac_groups = {}
            for _mp in remaining_platforms:
                _mp_pid = resolve_brand_adspower_id(b_info, _mp) or profile_id or ""
                _mac_groups.setdefault(_mp_pid, []).append(_mp)
            _all_mac_succ = []
            _all_mac_fail_errs = {}
            _last_mac_res = {"success": True, "platforms": []}
            for _g_pid, _g_plats in _mac_groups.items():
                if task_id in cancelled_tasks or task.get("status") == "CANCELLED":
                    break
                if len(_mac_groups) > 1:
                    task["logs"].append(f"🎯 [AdsPower Mac] Profile '{_g_pid}' cho: {', '.join(_g_plats).upper()}")
                res_manual = poster.post_all(
                    profile_id=_g_pid,
                    video_path=video_path,
                    title=title,
                    caption=caption,
                    platforms=_g_plats,
                    comments_map=manual_comments_map,
                    privacy=privacy,
                    expected_username=b_info.get("instagram", {}).get("username"),
                    progress_cb=progress_callback,
                    tags=manual_combined_tags,
                    title_map=manual_title_map,
                    caption_map=manual_caption_map,
                )
                _last_mac_res = res_manual if isinstance(res_manual, dict) else {"success": True, "platforms": list(_g_plats)}
                if isinstance(res_manual, dict) and not res_manual.get("success", True):
                    _all_mac_succ.extend(res_manual.get("platforms") or [])
                    _all_mac_fail_errs.update(res_manual.get("failed_errors") or {p: (res_manual.get("message") or "Lỗi AdsPower") for p in _g_plats if p not in (res_manual.get("platforms") or [])})
                else:
                    _all_mac_succ.extend(_g_plats)
            res_manual = {
                "success": len(_all_mac_fail_errs) == 0,
                "platforms": list(dict.fromkeys(_all_mac_succ)),
                "failed_errors": _all_mac_fail_errs,
                "message": "; ".join(f"{k}: {v}" for k, v in _all_mac_fail_errs.items()) if _all_mac_fail_errs else (_last_mac_res.get("message") or ""),
            }
            task["progress"] = 100
            if task_id in cancelled_tasks or task.get("status") == "CANCELLED":
                _all_mp2 = list(dict.fromkeys(task.get("platforms") or platforms or []))
                _succ_mp2 = list(dict.fromkeys(local_ig_succ + (res_manual.get("platforms") or [] if isinstance(res_manual, dict) else [])))
                _unfin_mp2 = [p for p in _all_mp2 if p not in _succ_mp2]
                task["successful_platforms"] = _succ_mp2
                task["failed_platforms"] = _unfin_mp2
                task["status"] = "CANCELLED"
                task["progress_detail"] = (
                    f"Đã hủy giữa chừng — Xong {len(_succ_mp2)}/{len(_all_mp2)}, còn {len(_unfin_mp2)} nền tảng chưa đăng ({', '.join(_unfin_mp2)})"
                    if _unfin_mp2 else "Đã hủy bởi người dùng"
                )
            elif isinstance(res_manual, dict) and not res_manual.get("success", True):
                task["status"] = "FAILED"
                task["successful_platforms"] = local_ig_succ + (res_manual.get("platforms") or [])
                task["failed_platforms"] = local_ig_fail + list((res_manual.get("failed_errors") or {}).keys())
                task["progress_detail"] = res_manual.get("message") or "Có lỗi khi đăng qua AdsPower"
                if local_ig_results:
                    task["results"] = dict(local_ig_results)
            else:
                task["status"] = "FAILED" if local_ig_fail else "COMPLETED"
                task["successful_platforms"] = local_ig_succ + list(remaining_platforms)
                task["failed_platforms"] = local_ig_fail
                task["progress_detail"] = "Đã đăng hoàn tất và bình luận link affiliate!" if not local_ig_fail else (local_ig_results.get("Instagram") or "Lỗi Instagram trên Chrome máy Mac")
                task["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] 🎉 Hoàn tất đăng qua AdsPower và comment affiliate!")
                task["results"] = {
                    "YouTube": "Đã xuất bản (Không công khai / Unlisted)",
                    **local_ig_results,
                    "Facebook": "Đã xuất bản Facebook Reels",
                    "Instagram": "Đã xuất bản Instagram Reels",
                    "Threads": "Đã xuất bản Threads"
                }
        _push_macos_task_notification(task)















        # Tự động chuyển folder video sang "video đã đăng" khi đăng thủ công hoàn tất







        try:







            _should_move_m = bool(video_path)
            new_vpath = move_posted_video_folder_to_published(video_path, lambda m: task["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] {m}")) if _should_move_m else None







            if new_vpath and new_vpath != video_path:







                task["video_path"] = new_vpath







                task["video_name"] = os.path.basename(new_vpath)







                params["video_path"] = new_vpath







                try:







                    cur_drafts = load_channel_drafts()







                    if brand_key in cur_drafts:







                        del cur_drafts[brand_key]







                        save_channel_drafts(cur_drafts)







                except Exception:







                    pass







        except Exception as _e_move_m:







            print(f"⚠️ Lỗi chuyển video sang 'video đã đăng' (thủ công): {_e_move_m}")























    except Exception as e:















        import traceback















        traceback.print_exc()















        task["status"] = "FAILED"















        task["progress_detail"] = f"Lỗi AdsPower: {str(e)}"















        task["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] ❌ Lỗi: {e}")















    finally:















        try:















            save_persisted_tasks()















        except Exception:















            pass















































@app.route("/api/start_upload", methods=["POST"])















def start_upload():















    try:















        data = request.json or {}















        brand_key = data.get("brand_key")















        video_path = (data.get("video_path") or "").strip()















        excel_path = (data.get("excel_path") or "").strip()















        title = (data.get("title") or "").strip()















        caption = (data.get("caption") or "").strip()















        if "platforms" in data:
            platforms = data.get("platforms") if isinstance(data.get("platforms"), list) else []
            if not platforms:
                return jsonify({
                    "success": False,
                    "skipped": True,
                    "message": "Chưa tích chọn nền tảng nào để đăng — đã bỏ qua kênh này.",
                }), 400
        else:
            platforms = ["youtube", "facebook", "instagram", "threads"]















        youtube_tags = data.get("youtube_tags", [])  # Danh sách tag từ frontend















        schedule_time = (data.get("schedule_time") or "").strip()  # ISO datetime string
        raw_strict = data.get("strict_mode")
        if raw_strict is False or str(raw_strict).strip().lower() in ("false", "0", "off", "no", "chopheptheu", "cho_phep_thieu", "chopheptheu..."):
            strict_mode = False
        elif raw_strict is True or str(raw_strict).strip().lower() in ("true", "1", "on", "yes"):
            strict_mode = True
        else:
            strict_mode = True
        print(f"👉 [API start_upload] brand={brand_key}, strict_mode={strict_mode} (raw={raw_strict})")































        if not brand_key or not video_path:















            return jsonify({"success": False, "message": "Vui lòng chọn kênh và đường dẫn video!"}), 400































        if not os.path.exists(video_path):















            return jsonify({"success": False, "message": f"Không tìm thấy file video: {video_path}"}), 400
        if os.path.getsize(video_path) < 10240:
            return jsonify({"success": False, "message": f"❌ File video bị rỗng/lỗi (< 10KB): {os.path.basename(video_path)}"}), 400



        # KIỂM TRA BẮT BUỘC: Thư mục chứa video phải có file .csv link sản phẩm (Chỉ chặn khi strict_mode = True)
        video_dir = os.path.dirname(os.path.abspath(video_path))
        csv_files_in_dir = [f for f in os.listdir(video_dir) if f.lower().endswith('.csv')] if (os.path.exists(video_dir) and os.path.isdir(video_dir)) else []
        if not csv_files_in_dir and strict_mode:
            return jsonify({
                "success": False,
                "message": f"❌ KHÔNG THỂ ĐĂNG: Thư mục chứa video '{os.path.basename(video_dir)}' chưa có file CSV link sản phẩm! Bắt buộc phải có file CSV trong thư mục video trước khi đăng."
            }), 400

        if csv_files_in_dir:
            if not excel_path or not os.path.exists(excel_path):
                excel_path = os.path.join(video_dir, csv_files_in_dir[0])
        else:
            if not excel_path or not os.path.exists(excel_path):
                excel_path = ""

        if not excel_path and strict_mode:
            return jsonify({"success": False, "message": "Bắt buộc: Vui lòng nhập đường dẫn file Excel/CSV hoặc dán link Shopee affiliate!"}), 400

        if not title:
            if strict_mode:
                return jsonify({"success": False, "message": "Bắt buộc: Vui lòng nhập tiêu đề video!"}), 400
            else:
                brands = load_brands()
                b_name = brands.get(brand_key, {}).get("name", brand_key)
                v_clean = os.path.splitext(os.path.basename(video_path))[0]
                import re
                v_clean = re.sub(r'^\d+[\s_-]*', '', v_clean).strip()
                title = f"{v_clean} - {b_name}" if v_clean else f"Video {b_name}"

        if not caption:
            if strict_mode:
                return jsonify({"success": False, "message": "Bắt buộc: Vui lòng nhập caption / mô tả cho video!"}), 400
            else:
                brands = load_brands()
                b_name = brands.get(brand_key, {}).get("name", brand_key)
                clean_hashtag = b_name.replace(' ', '')
                caption = f"{title}\n\nXem chi tiết và link mua sản phẩm dưới bình luận nhé! #{clean_hashtag} #review #shopee"

        # Đọc sản phẩm — hỗ trợ cả file xlsx/csv lẫn URL affiliate dán trực tiếp (1 hoặc nhiều file/link)















        products = []















        if excel_path:
            if not _is_direct_url_input(excel_path) and not os.path.exists(excel_path):
                if strict_mode:
                    return jsonify({"success": False, "message": f"Không tìm thấy file sản phẩm: {excel_path}"}), 400
                else:
                    excel_path = ""















            try:















                products = load_all_products_from_input(excel_path)















                if _is_direct_url_input(excel_path) and products and video_path:















                    saved_csv = _save_links_as_csv(excel_path, video_path)















                    if saved_csv:















                        excel_path = saved_csv   # Cập nhật excel_path sang file CSV vừa lưu















            except Exception as e:















                return jsonify({"success": False, "message": f"Lỗi đọc file link sản phẩm: {e}"}), 400































        # Tự động lưu/cập nhật link rút gọn vừa thêm vào file danh sách tổng hợp của kênh















        try:















            import sys















            if r"C:\Affiliate" not in sys.path: sys.path.append(r"C:\Affiliate")















            from link_tracker_sync import record_published_short_links















            record_published_short_links(brand_key, excel_input=excel_path, video_path=video_path, products_list=products)















        except Exception as _e_sync:















            print(f"⚠️ Lỗi cập nhật file danh sách link: {_e_sync}")































        # Auto-gen tags nếu chưa có















        if not youtube_tags and products:















            youtube_tags = generate_seo_tags([p["name"] for p in products])































        brands = load_brands()















        brand_name = brands.get(brand_key, {}).get("name", brand_key)































        # Tính schedule display















        schedule_display = ""















        initial_status = "RUNNING"















        if schedule_time:















            try:















                sched_dt = datetime.fromisoformat(schedule_time.replace("Z", "+00:00"))















                vn_tz = timezone(timedelta(hours=7))















                schedule_display = sched_dt.astimezone(vn_tz).strftime("%H:%M %d/%m/%Y")















                initial_status = "SCHEDULED"















            except Exception:















                pass































        task_id = str(uuid.uuid4())[:8]















        tasks[task_id] = {















            "id": task_id,















            "brand_key": brand_key,















            "brand_name": brand_name,















            "status": initial_status,















            "progress": 0,















            "progress_detail": f"Hẹn giờ: {schedule_display}" if schedule_display else "Khởi tạo...",















            "created_at": datetime.now().strftime("%H:%M:%S"),















            "created_date": datetime.now().strftime("%d/%m/%Y"),















            "logs": [],















            "results": {},















            "video_path": video_path,















            "video_name": os.path.basename(video_path),















            "platforms": platforms,















            "schedule_display": schedule_display,















            "youtube_tags": youtube_tags















        }































        # Dọn dẹp task cũ nếu quá nhiều















        while len(tasks) > MAX_TASKS_HISTORY:















            tasks.popitem(last=False)































        adspower_target = (data.get("adspower_target") or "mac").lower().strip()
        params = {
            "adspower_target": adspower_target,
            "brand_key": brand_key,















            "brand_name": brand_name,















            "video_path": video_path,















            "title": title or "Video Review Sản Phẩm Chất Lượng",















            "caption": caption or "Xem chi tiết và link mua sản phẩm dưới bình luận nhé!",















            "products": products,















            "platforms": platforms,















            "youtube_tags": youtube_tags,















            "schedule_time": schedule_time if schedule_time else None,







            "upload_modes": get_effective_upload_modes_for_brand(brand_key, data.get("upload_modes")),
            "threads_upload_mode": get_effective_upload_modes_for_brand(brand_key, data.get("upload_modes")).get("threads", "adspower"),
            "strict_mode": strict_mode















        }















        tasks[task_id]["params"] = params































        t = threading.Thread(target=run_upload_task, args=(task_id, params), daemon=True)















        t.start()































        return jsonify({"success": True, "task_id": task_id})















    except Exception as e:















        import traceback















        traceback.print_exc()















        return jsonify({"success": False, "message": f"Server error: {str(e)}"}), 500















































@app.route("/api/start_manual_adspower_upload", methods=["POST"])















def start_manual_adspower_upload():















    try:















        data = request.json or {}















        brand_key = data.get("brand_key")















        video_path = (data.get("video_path") or "").strip()















        title = (data.get("title") or "").strip()















        caption = (data.get("caption") or "").strip()















        excel_path = (data.get("excel_path") or "").strip()















        privacy = (data.get("privacy") or "private").strip()































        # Luôn đảm bảo cả 4 nền tảng cho chức năng Đăng thủ công















        platforms = ["youtube", "facebook", "instagram", "threads"]































        # Fallback từ channel_drafts nếu thiếu trường dữ liệu















        drafts = load_channel_drafts()















        draft = drafts.get(brand_key, {})















        if not video_path:















            video_path = (draft.get("video") or "").strip()















        if not title:















            title = (draft.get("title") or "").strip()















        if not caption:















            caption = (draft.get("caption") or "").strip()















        if not excel_path:















            excel_path = (draft.get("excel") or "").strip()































        if not brand_key or not video_path:















            return jsonify({"success": False, "message": "Vui lòng chọn kênh và video!"}), 400































        if not os.path.exists(video_path):















            return jsonify({"success": False, "message": f"Không tìm thấy video: {video_path}"}), 400































        brands = load_brands()















        brand_name = brands.get(brand_key, {}).get("name", brand_key)































        # Parse affiliate comments cho từng nền tảng















        products = []















        comments_map = {}















        if excel_path:















            try:















                products = load_all_products_from_input(excel_path)















                templates = load_comment_templates()















                comments_map = {















                    "facebook": get_platform_comments(products, "facebook", brand_key, templates),















                    "youtube": ["__NO_YT_COMMENT__"] if _is_brand_skip_shopee(brand_key) else ["📌 Link sản phẩm mình để ở dưới phần mô tả của video nhé"],















                    "instagram": get_platform_comments(products, "instagram", brand_key, templates),















                    "threads": get_platform_comments(products, "threads", brand_key, templates),















                }















            except Exception as _e_cmt:















                print(f"⚠️ Lỗi phân tích affiliate links: {_e_cmt}")































        # Tự động lưu/cập nhật link rút gọn vừa thêm vào file danh sách tổng hợp (đăng thủ công)















        try:















            import sys















            if r"C:\Affiliate" not in sys.path: sys.path.append(r"C:\Affiliate")















            from link_tracker_sync import record_published_short_links















            record_published_short_links(brand_key, excel_input=excel_path, video_path=video_path, products_list=products)















        except Exception as _e_sync:















            print(f"⚠️ Lỗi cập nhật file danh sách link (thủ công): {_e_sync}")































        task_id = str(uuid.uuid4())[:8]















        tasks[task_id] = {















            "id": task_id,















            "brand_key": brand_key,















            "brand_name": brand_name,















            "status": "RUNNING",















            "progress": 5,















            "progress_detail": f"Đang kết nối AdsPower ({'Riêng tư' if privacy == 'private' else 'Công khai'})...",















            "created_at": datetime.now().strftime("%H:%M:%S"),















            "created_date": datetime.now().strftime("%d/%m/%Y"),















            "logs": [],















            "results": {},















            "video_path": video_path,















            "video_name": os.path.basename(video_path),















            "platforms": platforms,















            "is_manual": True















        }































        params = {















            "brand_key": brand_key,
            "adspower_target": (data.get("adspower_target") or "mac").lower().strip(),















            "brand_name": brand_name,















            "video_path": video_path,















            "title": title or "Review Sản Phẩm Chất Lượng",















            "caption": caption or "Xem chi tiết và link mua sản phẩm dưới bình luận nhé! #review",















            "excel_path": excel_path,















            "privacy": privacy,















            "comments_map": comments_map,
            "youtube_tags": data.get("youtube_tags") or [],
            "platforms": platforms















        }















        tasks[task_id]["params"] = params































        t = threading.Thread(target=run_manual_adspower_task, args=(task_id, params), daemon=True)















        t.start()































        return jsonify({















            "success": True,















            "task_id": task_id,















            "message": f"Đã bắt đầu đăng thủ công 4 nền tảng ({'Riêng tư' if privacy == 'private' else 'Công khai'}) và chuẩn bị comment affiliate!"















        })















    except Exception as e:















        import traceback















        traceback.print_exc()















        return jsonify({"success": False, "message": str(e)}), 500















































@app.route("/api/start_batch_upload", methods=["POST"])















def start_batch_upload():















    try:















        data = request.json or {}















        jobs = data.get("jobs", [])







        batch_upload_modes = data.get("upload_modes") or load_platform_upload_modes()
        batch_threads_mode = batch_upload_modes.get("threads") or load_threads_upload_mode() or "adspower"















        if not jobs:















            return jsonify({"success": False, "message": "Không có kênh nào được cấu hình để đăng!"}), 400































        created_task_ids = []















        brands = load_brands()































        for idx, job in enumerate(jobs):















            brand_key = job.get("brand_key")















            video_path = (job.get("video_path") or "").strip()















            excel_path = (job.get("excel_path") or "").strip()















            title = (job.get("title") or "").strip()















            caption = (job.get("caption") or "").strip()































            brand_name = brands.get(brand_key, {}).get('name', brand_key)







            if not brand_key or not video_path:



                continue







            if not os.path.exists(video_path):



                continue







            raw_strict = job.get("strict_mode")
            if raw_strict is None:
                strict_mode = True
            elif isinstance(raw_strict, str):
                strict_mode = raw_strict.strip().lower() not in ("false", "0", "off", "no", "chopheptheu", "cho_phep_thieu")
            elif raw_strict is False:
                strict_mode = False
            else:
                strict_mode = bool(raw_strict)

            # KIỂM TRA BẮT BUỘC: Thư mục chứa video phải có file .csv link sản phẩm (Chỉ chặn khi strict_mode = True)
            video_dir = os.path.dirname(os.path.abspath(video_path))
            csv_files_in_dir = [f for f in os.listdir(video_dir) if f.lower().endswith('.csv')] if (os.path.exists(video_dir) and os.path.isdir(video_dir)) else []
            if not csv_files_in_dir and strict_mode:
                print(f"⚠️ BỎ QUA [{brand_name}]: Thư mục video '{os.path.basename(video_dir)}' chưa có file CSV link sản phẩm! Không được phép đăng.")
                continue

            # Ưu tiên lấy file CSV trực tiếp trong thư mục video
            if csv_files_in_dir:
                if not excel_path or not os.path.exists(excel_path) or os.path.dirname(os.path.abspath(excel_path)) != video_dir:
                    excel_path = os.path.join(video_dir, csv_files_in_dir[0])
            else:
                excel_path = excel_path if (excel_path and os.path.exists(excel_path)) else ""

            if not title:



                import re



                v_clean = os.path.splitext(os.path.basename(video_path))[0]



                v_clean = re.sub(r'^\d+[\s_-]*', '', v_clean).strip()



                title = f'{v_clean} - {brand_name}' if v_clean else f'Review {brand_name}'







            if not caption:



                clean_hashtag = brand_name.replace(' ', '')



                caption = f'Xem chi tiết và link mua sản phẩm dưới bình luận nhé! #{clean_hashtag} #review #shopee'















            platforms = job.get("platforms", ["youtube", "facebook", "instagram", "threads"])















            youtube_tags = job.get("youtube_tags", [])















            schedule_time = (job.get("schedule_time") or "").strip()































            products = []















            if excel_path:















                try:















                    products = load_all_products_from_input(excel_path)















                    if _is_direct_url_input(excel_path) and products and video_path:















                        saved_csv = _save_links_as_csv(excel_path, video_path)















                        if saved_csv:















                            excel_path = saved_csv















                except Exception:















                    pass































            if not youtube_tags and products:















                youtube_tags = generate_seo_tags([p["name"] for p in products])































            brand_name = brands.get(brand_key, {}).get("name", brand_key)































            schedule_display = ""















            initial_status = "QUEUED"















            if schedule_time:















                try:















                    sched_dt = datetime.fromisoformat(schedule_time.replace("Z", "+00:00"))















                    vn_tz = timezone(timedelta(hours=7))















                    schedule_display = sched_dt.astimezone(vn_tz).strftime("%H:%M %d/%m/%Y")















                    initial_status = "SCHEDULED"















                except Exception:















                    pass































            task_id = str(uuid.uuid4())[:8]















            tasks[task_id] = {















                "id": task_id,















                "brand_key": brand_key,















                "brand_name": brand_name,















                "status": initial_status,















                "progress": 0,















                "progress_detail": f"Hẹn giờ: {schedule_display}" if schedule_display else "Đang chờ luồng...",















                "created_at": datetime.now().strftime("%H:%M:%S"),















                "created_date": datetime.now().strftime("%d/%m/%Y"),















                "logs": [f"📋 Đã thêm vào hàng đợi đăng bài cho kênh: {brand_name}"],















                "results": {},















                "video_path": video_path,















                "video_name": os.path.basename(video_path),















                "platforms": platforms,















                "schedule_display": schedule_display,















                "youtube_tags": youtube_tags















            }































            while len(tasks) > MAX_TASKS_HISTORY:















                tasks.popitem(last=False)































            params = {
                "adspower_target": (data.get("adspower_target") or "mac").lower().strip(),
                "brand_key": brand_key,















                "brand_name": brand_name,















                "video_path": video_path,















                "title": title or f"Review Sản Phẩm Chất Lượng - {brand_name}",















                "caption": caption or "Xem chi tiết và link mua sản phẩm dưới bình luận nhé!",















                "products": products,















                "platforms": platforms,















                "youtube_tags": youtube_tags,















                "schedule_time": schedule_time if schedule_time else None,







                "upload_modes": get_effective_upload_modes_for_brand(job.get("brand_key"), job.get("upload_modes") or batch_upload_modes),
                    "threads_upload_mode": get_effective_upload_modes_for_brand(job.get("brand_key"), job.get("upload_modes") or batch_upload_modes).get("threads", batch_threads_mode),
            "strict_mode": strict_mode















            }















            tasks[task_id]["params"] = params































            t = threading.Thread(target=run_upload_task, args=(task_id, params), daemon=True)















            t.start()















            created_task_ids.append(task_id)































        if not created_task_ids:















            return jsonify({"success": False, "message": "❌ KHÔNG CÓ KÊNH NÀO ĐỦ ĐIỀU KIỆN ĐĂNG: Các thư mục video được chọn đều CHƯA CÓ FILE CSV link sản phẩm! Vui lòng nạp file CSV vào thư mục video trước khi bấm đăng."}), 400































        return jsonify({















            "success": True,















            "message": f"Đã chia luồng an toàn và bắt đầu đăng {len(created_task_ids)} kênh!",















            "task_ids": created_task_ids,















            "count": len(created_task_ids)















        })















    except Exception as e:















        import traceback















        traceback.print_exc()















        return jsonify({"success": False, "message": f"Server error: {str(e)}"}), 500































@app.route("/api/task_status/<task_id>")















def task_status(task_id):















    if task_id not in tasks:















        return jsonify({"success": False, "message": "Không tìm thấy task"}), 404















    return jsonify({"success": True, "task": tasks[task_id]})































@app.route("/api/all_tasks")















def all_tasks():















    """Trả về tất cả các task đang chạy hoặc đã hoàn tất, tự động hợp nhất với các task hẹn giờ trong schedule_queue"""















    # Đồng bộ thêm các task hẹn giờ chưa chạy từ schedule_queue.json nếu server vừa restart















    try:















        from POST.scheduler import load_queue















        q = load_queue()















        for item in q:















            q_id = item.get("id", "")















            # Lấy task_id gốc nếu có tiền tố task_ig_ hoặc task_th_















            m_tid = q_id















            if m_tid.startswith("task_ig_"):















                m_tid = m_tid[len("task_ig_"):]















            elif m_tid.startswith("task_th_"):















                m_tid = m_tid[len("task_th_"):]































            if m_tid not in tasks and item.get("status") in ["PENDING", "PENDING_WINDOWS_SCHEDULER"]:















                brands = load_brands()















                b_name = brands.get(item.get("brand_key", ""), {}).get("name", item.get("brand_key", ""))















                tasks[m_tid] = {















                    "id": m_tid,















                    "brand_key": item.get("brand_key", ""),















                    "brand_name": b_name,















                    "status": "SCHEDULED",















                    "progress": 50,















                    "progress_detail": f"Hẹn giờ: {item.get('scheduled_time_str', '')}",















                    "created_at": item.get("scheduled_time_str", "").split(" ")[-1] if " " in item.get("scheduled_time_str", "") else "Hẹn giờ",















                    "logs": [















                        f"⏰ Đã lên lịch hẹn giờ cho {b_name}",















                        f"📁 Video: {item.get('video_path', '')}",















                        f"🌐 Nền tảng: {', '.join(item.get('platforms', []))}",















                        f"⏰ Thời gian đăng dự kiến: {item.get('scheduled_time_str', '')}"















                    ],















                    "results": {},















                    "video_path": item.get("video_path", ""),















                    "video_name": os.path.basename(item.get("video_path", "")),















                    "platforms": item.get("platforms", []),















                    "schedule_display": item.get("scheduled_time_str", "")















                }















    except Exception as e_sync:















        print(f"⚠️ Lỗi đồng bộ all_tasks với schedule_queue: {e_sync}")































    save_persisted_tasks()















    return jsonify({"success": True, "tasks": dict(tasks)})































@app.route("/api/redirect_task_to_adspower", methods=["POST"])
def api_redirect_task_to_adspower():
    """Chuyển hướng tức thì tác vụ đang chờ hàng đợi API sang đăng qua AdsPower."""
    data = request.get_json(silent=True) or request.json or {}
    tid = str(data.get("task_id") or "").strip()
    target_host = str(data.get("adspower_target") or "").lower().strip()

    targets = []
    if tid and tid != "all":
        t = tasks.get(tid)
        if not t:
            return jsonify({"success": False, "message": f"Không tìm thấy tác vụ #{tid}"}), 404
        targets.append((tid, t))
    else:
        for k, t in list(tasks.items()):
            if t.get("status") in ("RUNNING", "QUEUED"):
                targets.append((k, t))

    if not targets:
        return jsonify({"success": False, "message": "Không có tác vụ đang chạy nào để chuyển!"}), 400

    redirected_ids = []
    respawned_ids = []
    for k, t in targets:
        redirect_adspower_tasks.add(k)
        t["redirect_to_adspower"] = True
        p = t.get("params")
        if isinstance(p, dict):
            if target_host in ("mac", "windows"):
                p["adspower_target"] = target_host
            um = p.get("upload_modes")
            if isinstance(um, dict):
                um["instagram"] = "adspower"
                um["threads"] = "adspower"
            else:
                p["upload_modes"] = {"instagram": "adspower", "threads": "adspower"}
            p["threads_upload_mode"] = "adspower"
        host_label = "Windows" if (target_host or (p or {}).get("adspower_target")) == "windows" else "Mac"
        t.setdefault("logs", []).append(
            f"⚡ [Chuyển hướng tức thì] Người dùng bấm 'Đăng qua AdsPower' — rời hàng đợi API để đăng ngay qua AdsPower ({host_label})!"
        )
        if k not in active_task_threads:
            base_params = dict(p) if isinstance(p, dict) else {}
            all_p = list(base_params.get("platforms") or t.get("platforms") or [])
            if not all_p:
                all_p = list(t.get("failed_platforms") or ["instagram"])
            succ = set(t.get("successful_platforms") or [])
            remaining = [pl for pl in all_p if pl not in succ] or ["instagram"]
            base_params["platforms"] = remaining
            um = dict(base_params.get("upload_modes") or {})
            for pl in remaining:
                um[pl] = "adspower"
            base_params["upload_modes"] = um
            base_params["threads_upload_mode"] = "adspower"
            if target_host in ("mac", "windows"):
                base_params["adspower_target"] = target_host
            if base_params.get("brand_id") or base_params.get("video_path"):
                t["status"] = "QUEUED"
                t["params"] = base_params
                t.setdefault("logs", []).append(
                    "🔄 Tiến trình cũ đã ngắt — tự động khởi chạy lại ngay bằng AdsPower!"
                )
                active_task_threads.add(k)
                threading.Thread(
                    target=run_upload_task,
                    args=(k, base_params),
                    daemon=True,
                ).start()
                respawned_ids.append(k)
            else:
                t["status"] = "FAILED"
                t["failed_platforms"] = remaining
                t.setdefault("logs", []).append(
                    "⚠️ Tiến trình cũ đã ngắt và thiếu tham số khởi chạy — chuyển sang Lỗi để bạn bấm 'Đăng lại lỗi'."
                )
        redirected_ids.append(k)

    return jsonify({"success": True, "redirected": redirected_ids, "respawned": respawned_ids, "count": len(redirected_ids)})


@app.route("/api/cancel_task/<task_id>", methods=["POST"])















def cancel_task(task_id):















    """Hủy một tác vụ đang chạy hoặc đang hẹn giờ"""















    cancelled_tasks.add(task_id)
    try:
        SHOPEE_IOS_CANCELLED.add(task_id)
    except Exception:
        pass















    task = tasks.get(task_id)















    if not task:















        return jsonify({"success": True, "message": f"Đã đánh dấu hủy tác vụ {task_id}"})































    task["status"] = "CANCELLED"
    _all_p_cancel = list(dict.fromkeys(task.get("platforms") or (task.get("params") or {}).get("platforms") or []))
    _succ_cancel = set(_infer_successful_platforms_from_task(task)) | set(task.get("successful_platforms") or [])
    _succ_ordered = [p for p in _all_p_cancel if p in _succ_cancel] or sorted(_succ_cancel)
    _unfinished_cancel = [p for p in _all_p_cancel if p not in _succ_cancel]
    task["successful_platforms"] = _succ_ordered
    task["failed_platforms"] = _unfinished_cancel
    if _unfinished_cancel:
        task["progress_detail"] = f"Đã hủy giữa chừng — Xong {len(_succ_ordered)}/{len(_all_p_cancel)}, còn {len(_unfinished_cancel)} nền tảng chưa đăng ({', '.join(_unfinished_cancel)})"
    else:
        task["progress_detail"] = "Đã hủy bởi người dùng"
    task["logs"].append(
        f"🛑 Người dùng đã nhấn HỦY ĐĂNG! (Đã xong: {', '.join(_succ_ordered) if _succ_ordered else 'chưa có'} | "
        f"Chưa đăng/cần đăng lại: {', '.join(_unfinished_cancel) if _unfinished_cancel else 'không'})"
    )



    # HOÀN TÁC: Nếu video đã bị chuyển sang 'video đã đăng', lập tức đưa về lại 'video chưa đăng'

    vpath = task.get("video_path") or (task.get("params") or {}).get("video_path")

    if vpath:

        try:

            restored = move_posted_video_folder_to_published(vpath, log_cb=lambda m: task["logs"].append(m))

            if restored and restored != vpath:

                task["video_path"] = restored

                if task.get("params"):

                    task["params"]["video_path"] = restored

                task["logs"].append("📦 ĐÃ CHUYỂN: Thư mục video đã được chuyển sang 'video đã đăng' (bấm Đăng lại để lấy đúng từ folder đã đăng)!")

        except Exception as e_move:

            print(f"⚠️ Lỗi hoàn tác thư mục video khi hủy task: {e_move}")

            task["logs"].append(f"⚠️ Lỗi khi hoàn tác thư mục video: {e_move}")



    try:

        with _brand_files_cache_lock:

            _brand_files_cache.clear()

    except Exception:

        pass

































    # Nếu task đang có trong queue hẹn giờ của worker, đổi status trong queue thành CANCELLED















    try:















        from POST.scheduler import load_queue, save_queue















        q = load_queue()















        q_updated = False















        for item in q:















            if item.get("id") in [f"task_ig_{task_id}", f"task_th_{task_id}"] and item.get("status") in ["PENDING", "PENDING_WINDOWS_SCHEDULER"]:















                item["status"] = "CANCELLED"















                item["error"] = "Đã hủy bởi người dùng"















                q_updated = True















        if q_updated:















            save_queue(q)















    except Exception as e:















        print(f"⚠️ Lỗi cập nhật queue khi hủy task: {e}")































    try:















        save_persisted_tasks()















    except Exception:















        pass































    return jsonify({"success": True, "message": f"Đã hủy tác vụ {task_id}", "task": task})































_FULL_AUTO_ABORT_GENERATION = 0
_GEMINI_429_STOP_TS = 0.0
_GEMINI_429_LAST_NOTI_TS = 0.0
_GEMINI_429_LOCK = threading.Lock()


def send_mac_desktop_notification(title: str, body: str, sound: str = "Basso"):
    """Gửi thông báo macOS native kèm âm thanh cảnh báo và lưu lịch sử noti."""
    try:
        from notification_history import record_notification
        record_notification(title=title, body=body, source="system", sound=sound)
    except Exception:
        pass
    try:
        if sys.platform != "darwin":
            return
        as_code = 'on run argv\ndisplay notification (item 1 of argv) with title (item 2 of argv) sound name (item 3 of argv)\nend run'
        subprocess.Popen(
            ["osascript", "-e", as_code, str(body or "")[:240], str(title or "")[:120], str(sound or "Basso")],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


@app.route("/api/notify_desktop", methods=["POST"])
def api_notify_desktop():
    """Gửi thông báo macOS desktop notification (và lưu lịch sử thông báo) từ frontend Full Auto."""
    try:
        data = request.get_json(silent=True) or {}
        title = str(data.get("title") or "Affiliate Dashboard").strip()
        body = str(data.get("body") or "").strip()
        sound = str(data.get("sound") or "Glass").strip()
        send_mac_desktop_notification(title=title, body=body, sound=sound)
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


def _forward_cancel_to_windows_worker(task_ids: list):
    """Chuyển tiếp lệnh hủy task sang Windows AdsPower Worker để dừng ngay các tác vụ bên Windows."""
    if not task_ids:
        return
    try:
        from remote_bridge import _load_saved_windows_endpoint
        win_ip, win_port = _load_saved_windows_endpoint()
        if not win_ip:
            return
        base_url = f"http://{win_ip}:{win_port}"

        def _bg_cancel_win():
            import requests as _rq
            for tid in list(task_ids):
                try:
                    _rq.post(f"{base_url}/api/worker_cancel_task/{tid}", timeout=2.5)
                except Exception:
                    pass

        threading.Thread(target=_bg_cancel_win, daemon=True).start()
    except Exception:
        pass


def _cancel_all_active_tasks_internal(reason: str = "Đã hủy hàng loạt bởi người dùng", bump_abort_gen: bool = True) -> int:
    """Hủy ngay lập tức toàn bộ task đang chạy/chờ trên Mac + Windows Worker và dừng các luồng Gemini AI đang chạy."""
    global _FULL_AUTO_ABORT_GENERATION
    if bump_abort_gen:
        with _GEMINI_429_LOCK:
            _FULL_AUTO_ABORT_GENERATION += 1

    cancelled_count = 0
    win_tids_to_cancel = []
    for tid, t in list(tasks.items()):
        if t.get("status") in ["RUNNING", "PENDING", "INITIALIZING"]:
            cancelled_tasks.add(tid)
            t["status"] = "CANCELLED"
            t["progress_detail"] = reason
            t["logs"].append(f"🛑 {reason}")
            target_h = str((t.get("params") or {}).get("adspower_target") or "").lower().strip()
            if target_h == "windows" or t.get("remote_worker_task_id"):
                win_tids_to_cancel.append(t.get("remote_worker_task_id") or tid)
            vpath = t.get("video_path") or (t.get("params") or {}).get("video_path")
            if vpath:
                try:
                    restored = move_posted_video_folder_to_published(vpath, log_cb=lambda m: t["logs"].append(m))
                    if restored and restored != vpath:
                        t["video_path"] = restored
                        if t.get("params"):
                            t["params"]["video_path"] = restored
                        t["logs"].append("📦 ĐÃ CHUYỂN: Thư mục video đã được chuyển sang 'video đã đăng'!")
                except Exception as e:
                    print(f"Lỗi hoàn tác video khi hủy tất cả: {e}")
            cancelled_count += 1

    if win_tids_to_cancel:
        _forward_cancel_to_windows_worker(win_tids_to_cancel)

    try:
        with _brand_files_cache_lock:
            _brand_files_cache.clear()
    except Exception:
        pass
    return cancelled_count


def _trigger_gemini_429_global_stop(brand_name: str, raw_err_s: str = ""):
    """Khi BẤT KỲ kênh nào dính 429 RESOURCE_EXHAUSTED -> lập tức dừng toàn bộ tiến trình và gửi noti về máy."""
    global _FULL_AUTO_ABORT_GENERATION, _GEMINI_429_STOP_TS, _GEMINI_429_LAST_NOTI_TS
    should_notify = False
    now_t = time.time()
    with _GEMINI_429_LOCK:
        _FULL_AUTO_ABORT_GENERATION += 1
        _GEMINI_429_STOP_TS = now_t
        if (now_t - _GEMINI_429_LAST_NOTI_TS) > 15.0:
            _GEMINI_429_LAST_NOTI_TS = now_t
            should_notify = True

    _cancel_all_active_tasks_internal(
        reason=f"Dừng toàn bộ do hết quota Gemini (429) tại kênh {brand_name}",
        bump_abort_gen=False,
    )

    if should_notify:
        print(f"🛑 [GEMINI 429 GLOBAL STOP] Kênh '{brand_name}' hết quota (429 RESOURCE_EXHAUSTED)! Đã dừng toàn bộ tiến trình & gửi thông báo về máy!", flush=True)
        send_mac_desktop_notification(
            title="🛑 HẾT QUOTA GEMINI API (429)!",
            body=f"Kênh {brand_name} gặp lỗi 429 RESOURCE_EXHAUSTED. Đã dừng toàn bộ tiến trình — vui lòng lấy Gemini API Key mới!",
            sound="Basso",
        )


@app.route("/api/full_auto/cancel", methods=["POST"])
def api_full_auto_cancel():
    """Hủy ngay lập tức toàn bộ tiến trình Tự Động Hóa 100% (A -> Z), dừng cả Gemini AI và tác vụ đăng video trên Mac & Windows."""
    data = request.json or {}
    reason = str(data.get("reason") or "Người dùng đã bấm HỦY tiến trình Tự Động Hóa 100%!").strip()
    cnt = _cancel_all_active_tasks_internal(reason=reason, bump_abort_gen=True)
    return jsonify({
        "success": True,
        "cancelled_count": cnt,
        "abort_generation": _FULL_AUTO_ABORT_GENERATION,
        "message": f"Đã dừng toàn bộ tiến trình tự động hóa và hủy {cnt} tác vụ đang chạy!"
    })


@app.route("/api/gemini_quota_status", methods=["GET"])
def api_gemini_quota_status():
    """Trả về trạng thái hạn mức Gemini API key trong ngày hiện tại."""
    try:
        from gemini_quota_monitor import get_gemini_quota_summary
        api_key = get_gemini_api_key()
        return jsonify({"success": True, "quota": get_gemini_quota_summary(api_key)})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/full_auto/reset_abort", methods=["POST"])
def api_full_auto_reset_abort():
    """Reset trạng thái chặn 429 khi người dùng chủ động bắt đầu phiên Tự Động Hóa mới."""
    global _GEMINI_429_STOP_TS
    with _GEMINI_429_LOCK:
        _GEMINI_429_STOP_TS = 0.0
    return jsonify({"success": True, "abort_generation": _FULL_AUTO_ABORT_GENERATION})


@app.route("/api/cancel_all_tasks", methods=["POST"])
def cancel_all_tasks():
    """Hủy toàn bộ tác vụ đang chạy hoặc đang chờ, hoàn tác video về lại 'video chưa đăng'"""
    cancelled_count = _cancel_all_active_tasks_internal(reason="Đã hủy hàng loạt bởi người dùng", bump_abort_gen=True)



        



    try:



        save_persisted_tasks()



    except Exception:



        pass



        



    return jsonify({"success": True, "message": f"Đã hủy thành công {cancelled_count} tác vụ và hoàn tác video về 'video chưa đăng'!"})











@app.route("/api/retry_failed_tasks", methods=["POST"])















def retry_failed_tasks():















    """















    Đăng lại các tiến trình hoặc nền tảng bị lỗi.















    - Nếu gửi { "task_id": "xxx" }: chỉ đăng lại task cụ thể đó.















    - Nếu không gửi: tìm tất cả các task có status == "FAILED" hoặc có failed_platforms.















    QUAN TRỌNG: CHỈ ĐĂNG LẠI CÁC NỀN TẢNG BỊ LỖI (failed_platforms), giữ nguyên và bỏ qua nền tảng đã thành công.















    """















    try:















        data = request.json or {}
        target_task_id = data.get("task_id")
        requested_platforms = data.get("platforms")
        req_plat_set = (
            [str(p).strip().lower() for p in requested_platforms if p]
            if isinstance(requested_platforms, list) and target_task_id
            else []
        )































        candidates = []















        if target_task_id:















            if target_task_id not in tasks:















                return jsonify({"success": False, "message": f"Không tìm thấy tác vụ #{target_task_id}"}), 404















            candidates.append((target_task_id, tasks[target_task_id]))















        else:















            for tid, t in list(tasks.items()):















                # Chỉ lấy task có lỗi hoặc thất bại và chưa được thử lại















                is_failed = t.get("status") in ["FAILED", "ERROR"]















                has_failed_plats = bool(t.get("failed_platforms"))















                is_not_retried = t.get("status") not in ["RETRIED", "RUNNING", "QUEUED"]















                if (is_failed or has_failed_plats) and is_not_retried:















                    candidates.append((tid, t))































        if not candidates:















            return jsonify({"success": False, "message": "Không có tiến trình nào bị lỗi cần đăng lại!"}), 400































        retried_tasks = []















        for tid, t in candidates:















            # Xác định các nền tảng bị lỗi















            succ = _infer_successful_platforms_from_task(t)
            if succ:
                t["successful_platforms"] = [p for p in (t.get("platforms") or []) if p in succ] or sorted(succ)
            all_failed = [p for p in (t.get("failed_platforms") or []) if p not in succ]
            if not all_failed:
                all_p = t.get("platforms") or (t.get("params") or {}).get("platforms") or ["facebook", "youtube", "instagram", "threads"]
                all_failed = [p for p in all_p if p not in succ]
            if not all_failed:
                if target_task_id:
                    return jsonify({"success": False, "message": "Tất cả nền tảng của tác vụ này đã đăng thành công trước khi hủy/kết thúc!"}), 400
                continue
            if req_plat_set:
                failed_platforms = [p for p in all_failed if str(p).lower() in req_plat_set]
                if not failed_platforms:
                    return jsonify({"success": False, "message": f"Nền tảng được chọn không nằm trong danh sách lỗi/chưa xong ({', '.join(all_failed)})!"}), 400
                remaining_failed = [p for p in all_failed if p not in failed_platforms]
            else:
                failed_platforms = all_failed
                remaining_failed = []































            params = t.get("params")















            if not params:















                params = {
                    "adspower_target": (data.get("adspower_target") or (t.get("params") or {}).get("adspower_target") or "mac").lower().strip(),
                    "brand_key": t.get("brand_key"),















                    "brand_name": t.get("brand_name"),















                    "video_path": t.get("video_path") or "",















                    "title": t.get("title") or f"Review Sản Phẩm Chất Lượng - {t.get('brand_name')}",















                    "caption": t.get("caption") or "Xem chi tiết và link mua sản phẩm dưới bình luận nhé!",















                    "products": t.get("products") or [],















                    "platforms": failed_platforms,















                    "youtube_tags": t.get("youtube_tags") or [],















                    "schedule_time": None















                }































            # CHỈ ĐĂNG LẠI CÁC NỀN TẢNG BỊ LỖI















            retry_params = dict(params)
            # Tự động cập nhật đường dẫn video & CSV nếu thư mục video đã được chuyển từ 'video chưa đăng' -> 'video đã đăng'
            _rvp = retry_params.get("video_path") or ""
            if _rvp and not os.path.exists(_rvp):
                import unicodedata as _ud_r
                _norm_rvp = _ud_r.normalize("NFC", _rvp)
                _found_rvp = None
                for _os_s, _ns_s in (
                    ("video chưa đăng", "video đã đăng"),
                    ("Video chưa đăng", "video đã đăng"),
                    ("Video chưa đăng", "Video đã đăng"),
                    ("video chưa đăng", "Video đã đăng"),
                    ("video dài chưa đăng", "video dài đã đăng"),
                    ("Video dài chưa đăng", "video dài đã đăng"),
                    ("Video dài chưa đăng", "Video dài đã đăng"),
                ):
                    if _os_s in _norm_rvp:
                        _cand_rvp = _norm_rvp.replace(_os_s, _ns_s, 1)
                        if os.path.exists(_cand_rvp):
                            _found_rvp = _cand_rvp
                            break
                if not _found_rvp:
                    _tf_r = _ud_r.normalize("NFC", os.path.basename(_rvp)).lower()
                    _tp_r = _ud_r.normalize("NFC", os.path.basename(os.path.dirname(_rvp))).lower()
                    _parts_r = _norm_rvp.split(os.sep)
                    _vh_i = next((i for i, p in enumerate(_parts_r) if _ud_r.normalize("NFC", p).lower() in ("video_việt_hóa", "video việt hóa")), -1)
                    if _vh_i >= 0:
                        _vh_dir = os.sep.join(_parts_r[:_vh_i + 1])
                        if os.path.isdir(_vh_dir):
                            for _rd, _, _rfs in os.walk(_vh_dir):
                                for _rf in _rfs:
                                    if _ud_r.normalize("NFC", _rf).lower() == _tf_r and _ud_r.normalize("NFC", os.path.basename(_rd)).lower() == _tp_r:
                                        _found_rvp = os.path.join(_rd, _rf)
                                        break
                                if _found_rvp:
                                    break
                if _found_rvp and os.path.exists(_found_rvp):
                    retry_params["video_path"] = _found_rvp
                    _new_vdir = os.path.dirname(_found_rvp)
                    _csvs = [f for f in os.listdir(_new_vdir) if f.lower().endswith(".csv")]
                    if _csvs:
                        retry_params["excel_path"] = os.path.join(_new_vdir, _csvs[0])
                    _old_th = retry_params.get("thumbnail_path") or ""
                    if _old_th and not os.path.exists(_old_th):
                        _cand_th = os.path.join(_new_vdir, os.path.basename(_old_th))
                        if os.path.exists(_cand_th):
                            retry_params["thumbnail_path"] = _cand_th















            retry_params["platforms"] = failed_platforms















            retry_params["schedule_time"] = None  # Đăng ngay khi thử lại
            if data.get("adspower_target"):
                retry_params["adspower_target"] = str(data.get("adspower_target")).lower().strip()
            elif not retry_params.get("adspower_target"):
                retry_params["adspower_target"] = "mac"
            if isinstance(data.get("upload_modes"), dict) and data.get("upload_modes"):
                retry_params["upload_modes"] = data.get("upload_modes")
            else:
                retry_params.pop("upload_modes", None)
            _retry_bk = retry_params.get("brand_key") or t.get("brand_key")
            _retry_modes = get_effective_upload_modes_for_brand(_retry_bk, retry_params.get("upload_modes"))
            retry_params["upload_modes"] = _retry_modes
            retry_params["threads_upload_mode"] = _retry_modes.get("threads") or data.get("threads_upload_mode") or "adspower"
            _mode_tags = [
                "SHOPEE_VIDEO ➔ IPHONE (AIRDROP)" if _p == "shopee_video"
                else ("PINTEREST ➔ ADSPOWER" if _p == "pinterest"
                else f"{_p.upper()} ➔ {(_retry_modes.get(_p) or ('adspower' if _p in ('threads', 'tiktok', 'pinterest') else 'api')).upper()}")
                for _p in failed_platforms
            ]
            try:
                from remote_bridge import WINDOWS_IP as _WIN_IP_CUR
            except Exception:
                _WIN_IP_CUR = "192.168.1.3"
            _target_label = f"Windows ({_WIN_IP_CUR})" if retry_params.get("adspower_target") == "windows" else "Mac (Cục bộ)"































            if remaining_failed:
                t["status"] = "FAILED"
                t["failed_platforms"] = remaining_failed
                t["progress_detail"] = f"Lỗi {len(remaining_failed)} nền tảng ({', '.join(remaining_failed)})"
                t["logs"].append(f"🔁 Đã tách đăng lại riêng: {', '.join(failed_platforms)} (Còn lại lỗi: {', '.join(remaining_failed)})")
            else:
                t["status"] = "RETRIED"
                t["logs"].append(f"🔁 Đã kích hoạt đăng lại cho các nền tảng lỗi: {', '.join(failed_platforms)}")































            # Tạo task mới độc lập















            new_task_id = str(uuid.uuid4())[:8]















            brand_name = retry_params.get("brand_name", retry_params.get("brand_key"))































            tasks[new_task_id] = {















                "id": new_task_id,















                "brand_key": retry_params["brand_key"],















                "brand_name": brand_name,















                "status": "QUEUED",















                "progress": 0,















                "progress_detail": f"Đăng lại ({', '.join(failed_platforms)})...",















                "created_at": datetime.now().strftime("%H:%M:%S"),















                "created_date": datetime.now().strftime("%d/%m/%Y"),















                "logs": [















                    f"🔁 ĐĂNG LẠI từ tác vụ gốc #{tid}",















                    f"🎯 Nền tảng thử lại: {', '.join(failed_platforms)} (các nền tảng đã thành công được bỏ qua)",
                    f"⚙️ Chế độ thử lại: {', '.join(_mode_tags)} | Máy AdsPower: {_target_label}"















                ],















                "results": {},















                "video_path": retry_params.get("video_path", ""),















                "video_name": os.path.basename(retry_params.get("video_path", "")),















                "platforms": failed_platforms,















                "schedule_display": "",















                "youtube_tags": retry_params.get("youtube_tags", []),















                "params": retry_params,















                "retried_from": tid















            }































            while len(tasks) > MAX_TASKS_HISTORY:















                tasks.popitem(last=False)































            thread = threading.Thread(target=run_upload_task, args=(new_task_id, retry_params), daemon=True)















            thread.start()































            retried_tasks.append({















                "old_task_id": tid,















                "new_task_id": new_task_id,















                "brand_name": brand_name,















                "platforms": failed_platforms















            })































        if not retried_tasks:















            return jsonify({"success": False, "message": "Không tìm thấy nền tảng lỗi nào cần đăng lại!"}), 400































        return jsonify({















            "success": True,















            "message": f"Đã bắt đầu đăng lại {len(retried_tasks)} tác vụ lỗi!",















            "retried_count": len(retried_tasks),















            "retried_tasks": retried_tasks















        })















    except Exception as e:















        import traceback















        traceback.print_exc()















        return jsonify({"success": False, "message": f"Server error: {str(e)}"}), 500















































def load_scheduled_tasks():















    queue_path = os.path.join(POST_DIR, "config", "schedule_queue.json")















    if os.path.exists(queue_path):















        try:















            with open(queue_path, "r", encoding="utf-8") as f:















                return json.load(f)















        except Exception:















            return []















    return []































@app.route("/api/analytics", methods=["GET"])















def get_analytics():















    """















    Fetch dữ liệu video, view, like, comment, và tự động tính Ad Decision Score & Metrics.















    Hỗ trợ Cache nền tức thì (Instant Loading <0.05s).















    Query params:















      - brand: Tên kênh cần lọc (hoặc để trống để lấy tất cả)















      - platform: Nền tảng (youtube, facebook, instagram, threads)















      - limit: Giới hạn số video mỗi nền tảng















      - force_refresh: '1' hoặc 'true' để ép quét trực tiếp từ API thay vì đọc cache















    """















    brand = request.args.get("brand", "").strip() or None















    platform = request.args.get("platform", "").strip() or None















    force_refresh = request.args.get("force_refresh", "").strip().lower() in ["1", "true", "yes"]































    try:















        limit_param = request.args.get("limit", default=None)















        limit = int(limit_param) if limit_param and int(limit_param) > 0 else None















    except Exception:















        limit = None















        















    brands = load_brands()















    cached_info = None















    data = None































    # Nếu không yêu cầu force_refresh, ưu tiên đọc từ cache nền















    if not force_refresh:















        cached_obj = load_cached_analytics()















        if cached_obj and isinstance(cached_obj, dict) and "data" in cached_obj:















            all_cached_data = cached_obj["data"]















            # Nếu có lọc theo brand cụ thể, chỉ trích xuất brand đó















            if brand:















                sel_b_lower = brand.lower()















                data = {k: v for k, v in all_cached_data.items() if k.lower() == sel_b_lower}















            else:















                data = all_cached_data































            # Tự động phục hồi nếu nền tảng/kênh được yêu cầu đang bị lỗi trong cache (loại trừ YouTube để không đốt quota)















            if brand and platform and data and platform.lower() != "youtube":















                b_val = data.get(brand, {})















                plat_val = b_val.get("platforms", {}).get(platform, {})















                if not plat_val.get("success", True) or plat_val.get("error"):















                    print(f"🔄 Cache của {brand} ({platform}) bị lỗi, kích hoạt quét mới trực tiếp để tự phục hồi...")















                    data = None































            if data is not None:















                cached_info = {















                    "is_cached": True,















                    "cached_at": cached_obj.get("cached_at", ""),















                    "cached_timestamp": cached_obj.get("cached_timestamp", 0),















                    "refresh_duration_seconds": cached_obj.get("refresh_duration_seconds", 0)















                }































    # Nếu chưa có cache hoặc người dùng yêu cầu force_refresh: quét trực tiếp















    if data is None:















        import time as _t















        _start_t = _t.time()















        data = fetch_all_channels_data(brands, selected_brand=brand, selected_platform=platform, limit=limit)















        _elapsed = _t.time() - _start_t















        # Nếu quét toàn bộ (không lọc riêng lẻ), lưu lại làm cache mới















        if not brand and not platform:















            save_cached_analytics(data, duration_sec=_elapsed)















        else:















            # Nếu người dùng bấm Ép quét mới riêng 1 brand hoặc 1 platform,















            # cập nhật đúng phần mới quét vào cache hiện có để không làm mất dữ liệu các kênh khác















            try:















                cached_obj = load_cached_analytics()















                if cached_obj and isinstance(cached_obj, dict) and "data" in cached_obj:















                    cur_cache_data = cached_obj["data"]















                    for b_k, b_v in data.items():















                        if b_k in cur_cache_data:















                            if platform:















                                cur_cache_data[b_k]["platforms"][platform] = b_v.get("platforms", {}).get(platform, {})















                            else:















                                cur_cache_data[b_k] = b_v















                            if "cross_platform_sync" in b_v:















                                cur_cache_data[b_k]["cross_platform_sync"] = b_v["cross_platform_sync"]















                    save_cached_analytics(cur_cache_data, duration_sec=_elapsed)















            except Exception as e_cache_merge:















                print(f"⚠️ Lỗi merge cache nền tảng/kênh: {e_cache_merge}")































        cached_info = {















            "is_cached": False,















            "cached_at": datetime.now().strftime("%H:%M:%S %d/%m/%Y"),















            "cached_timestamp": datetime.now().timestamp(),















            "refresh_duration_seconds": round(_elapsed, 2)















        }































    # Đọc danh sách bài đã lên lịch (chỉ hiển thị những bài có lịch hẹn trong tương lai)















    scheduled_tasks = load_scheduled_tasks()















    now_vn = datetime.now()















    pending_tasks = []















    for t in scheduled_tasks:















        if t.get("status") in ["SCHEDULED", "PENDING_WINDOWS_SCHEDULER"]:















            sched_str = t.get("scheduled_time_str")















            if sched_str:















                try:















                    sched_dt = datetime.strptime(sched_str, "%Y-%m-%d %H:%M:%S")















                    if sched_dt <= now_vn:















                        continue















                except Exception:















                    pass















            pending_tasks.append(t)































    # Duyệt qua từng brand và platform để chuẩn hóa dữ liệu















    for b_key, b_val in data.items():















        if not isinstance(b_val, dict):















            continue















        platforms = b_val.get("platforms", {})















        















        for plat_key, plat_val in platforms.items():















            if not isinstance(plat_val, dict):















                continue















            















            # Lọc theo platform nếu có yêu cầu















            if platform and plat_key.lower() != platform.lower():















                continue































            videos = plat_val.get("videos", [])















            for v in videos:















                v["status"] = "published"















                enrich_video_metrics(v)















            















            # Tìm các task hẹn giờ thuộc về brand và platform này















            brand_scheduled_vids = []















            for t in pending_tasks:















                if t.get("brand_key") == b_key:















                    task_plats = [p.lower() for p in t.get("platforms", [])]















                    if plat_key.lower() in task_plats or any(plat_key.lower() in p for p in task_plats):















                        task_title = t.get("title") or t.get("product_keyword") or (t.get("caption", "").split("\n")[0] if t.get("caption") else "Video đã hẹn giờ")















                        sched_vid = {















                            "id": t.get("id"),















                            "platform": plat_key.capitalize(),















                            "title": task_title,















                            "published_at": t.get("scheduled_time_str") or "Lên lịch",















                            "published_at_raw": t.get("scheduled_time_str") or "",















                            "status": "scheduled",















                            "views": 0,















                            "likes": 0,















                            "comments": 0,















                            "subscribers_gained": "-",















                            "avg_watch_time": "-",















                            "duration_seconds": 0,















                            "duration_fmt": "-",















                            "url": "",















                            "thumbnail": "",















                            "upload_source": "api",















                            "upload_source_label": "API",















                            "upload_source_detail": "Lên lịch qua Tool",















                            "upload_source_app": "Affiliate Scheduler",















                            "other_comments_count": 0,















                            "intent_comments_count": 0















                        }















                        enrich_video_metrics(sched_vid)















                        brand_scheduled_vids.append(sched_vid)































            from fetch_analytics import parse_video_sort_key















            videos.sort(key=parse_video_sort_key, reverse=True)















            plat_val["videos"] = brand_scheduled_vids + videos































    # Gắn thông tin số lần tối ưu (optimize_count) cho từng video















    try:















        opt_cache = _load_optimized_videos()















        if opt_cache:















            for b_k, b_v in data.items():















                if not isinstance(b_v, dict): continue















                for p_k, p_v in b_v.get("platforms", {}).items():















                    if not isinstance(p_v, dict): continue















                    for vid_item in p_v.get("videos", []):















                        v_id_str = str(vid_item.get("id", "")).strip()















                        if v_id_str in opt_cache:















                            opt_rec = opt_cache[v_id_str]















                            vid_item["optimize_count"] = opt_rec.get("optimize_count", 0)















                            vid_item["last_optimized_at"] = opt_rec.get("last_optimized_at", "")















                        else:















                            vid_item["optimize_count"] = 0















    except Exception as e_opt_enrich:















        print(f"⚠️ Lỗi enrich optimize_count: {e_opt_enrich}")































    # Tính toán thông tin nhân khẩu học và số lượng người theo dõi toàn diện















    audience_overview = get_channel_audience_analytics(brands, brand_key=brand, raw_analytics_data=data)































    return jsonify({















        "success": True,















        "data": data,















        "audience_overview": audience_overview,















        "cache_info": cached_info,















        "youtube_quota": get_youtube_quota_details()















    })















































_youtube_quota_cache = {'ts': 0, 'data': None}































def get_youtube_quota_details():















    """















    Tính toán chi tiết quota YouTube Data API v3:















    - Reset vào 00:00:00 giờ Thái Bình Dương (PT / Pacific Time).















    - Giờ Việt Nam tương ứng: 14:00 (mùa hè PDT, UTC-7) hoặc 15:00 (mùa đông PST, UTC-8).















    - Giới hạn mặc định: 10,000 units / ngày cho toàn bộ project Google Cloud.















    - Kiểm tra thực tế trạng thái hiện tại (AVAILABLE / EXCEEDED).















    """















    import time, datetime, glob, os, json















    from google.oauth2.credentials import Credentials















    from googleapiclient.discovery import build















    from googleapiclient.errors import HttpError































    now_ts = time.time()















    if _youtube_quota_cache['data'] and (now_ts - _youtube_quota_cache['ts'] < 60):















        res = dict(_youtube_quota_cache['data'])















        elapsed = int(now_ts - _youtube_quota_cache['ts'])















        sec_left = max(0, res['total_seconds_left'] - elapsed)















        res['total_seconds_left'] = sec_left















        res['hours_left'] = sec_left // 3600















        res['minutes_left'] = (sec_left % 3600) // 60















        res['seconds_left'] = sec_left % 60















        return res































    now_utc = datetime.datetime.now(datetime.timezone.utc)















    year = now_utc.year















    mar1 = datetime.datetime(year, 3, 1, 2, 0, tzinfo=datetime.timezone.utc)















    dst_start = mar1 + datetime.timedelta(days=(6 - mar1.weekday() + 7) % 7 + 7)















    nov1 = datetime.datetime(year, 11, 1, 2, 0, tzinfo=datetime.timezone.utc)















    dst_end = nov1 + datetime.timedelta(days=(6 - nov1.weekday()) % 7)































    is_dst = dst_start <= now_utc < dst_end















    pt_offset = -7 if is_dst else -8















    pt_tz_name = 'PDT (UTC-7)' if is_dst else 'PST (UTC-8)'































    tz_pt = datetime.timezone(datetime.timedelta(hours=pt_offset))















    tz_vn = datetime.timezone(datetime.timedelta(hours=7))































    now_pt = now_utc.astimezone(tz_pt)















    now_vn = now_utc.astimezone(tz_vn)































    next_midnight_pt = (now_pt + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)















    time_left = next_midnight_pt - now_pt















    total_seconds = max(0, int(time_left.total_seconds()))















    hours = total_seconds // 3600















    minutes = (total_seconds % 3600) // 60















    seconds = total_seconds % 60































    next_reset_vn = next_midnight_pt.astimezone(tz_vn)































    # Thử gọi 1 request cực nhẹ (1 unit) để xác thực trạng thái sống















    tok_files = glob.glob(r"C:\Affiliate\post1\POST\credentials\youtube_tokens\*.json")















    is_available = True















    error_msg = ''















    tested_token = None































    if tok_files:















        tested_token = tok_files[0]















        try:















            with open(tested_token, 'r') as f:















                t_data = json.load(f)















            creds = Credentials.from_authorized_user_info(t_data)















            youtube = build('youtube', 'v3', credentials=creds)















            youtube.channels().list(mine=True, part='id').execute()















            is_available = True















        except HttpError as he:















            err_str = str(he)















            if 'quotaExceeded' in err_str:















                is_available = False















                error_msg = 'The request cannot be completed because you have exceeded your quota.'















            else:















                error_msg = err_str















        except Exception as e:















            error_msg = str(e)































    data = {















        'status': 'AVAILABLE' if is_available else 'EXCEEDED',















        'is_available': is_available,















        'daily_limit': 10000,















        'now_vn': now_vn.strftime('%H:%M:%S %d/%m/%Y'),















        'now_pt': now_pt.strftime('%H:%M:%S %d/%m/%Y'),















        'pt_tz_name': pt_tz_name,















        'reset_time_vn': next_reset_vn.strftime('%H:%M:%S %d/%m/%Y'),















        'reset_hour_vn': next_reset_vn.strftime('%H:%M'),















        'hours_left': hours,















        'minutes_left': minutes,















        'seconds_left': seconds,















        'total_seconds_left': total_seconds,















        'error_msg': error_msg,















        'project_id': 'fir-5e3b2',















        'tested_token': os.path.basename(tested_token) if tested_token else None















    }















    _youtube_quota_cache['ts'] = now_ts















    _youtube_quota_cache['data'] = data















    return data































@app.route("/api/youtube-quota", methods=["GET"])















def get_youtube_quota_api():















    """API trả về thông tin quota YouTube hiện tại và đếm ngược thời gian refresh"""















    return jsonify({















        "success": True,















        "quota": get_youtube_quota_details()















    })
































@app.route("/api/youtube_unreplied_comments", methods=["GET"])
def get_youtube_unreplied_comments():
    force_refresh = request.args.get("force_refresh", "").lower() in ("true", "1", "yes")
    brand_filter = request.args.get("brand_key", "").strip()
    cache_file = os.path.join(POST_DIR, "config", "youtube_unreplied_comments_cache.json")

    prev_cached_data = None
    if os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                prev_cached_data = json.load(f)
            cache_age_sec = time.time() - os.path.getmtime(cache_file)
            if not force_refresh and cache_age_sec <= 14400:
                comments = prev_cached_data.get("comments", [])
                if brand_filter and brand_filter.lower() != "all":
                    comments = [c for c in comments if c.get("brand_key") == brand_filter]
                return jsonify({
                    "success": True,
                    "total_unreplied": len(comments),
                    "all_count": prev_cached_data.get("total_unreplied", 0),
                    "updated_at": prev_cached_data.get("updated_at", ""),
                    "comments": comments
                })
        except Exception:
            pass

    prev_by_brand = {}
    if isinstance(prev_cached_data, dict):
        for c in prev_cached_data.get("comments", []) or []:
            bk = c.get("brand_key")
            if bk:
                prev_by_brand.setdefault(bk, []).append(c)

    try:
        import html as _html
        from concurrent.futures import ThreadPoolExecutor
        from datetime import datetime
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        try:
            import httplib2
            import google_auth_httplib2
        except Exception:
            httplib2 = None
            google_auth_httplib2 = None

        brands = load_brands()
        tok_dir = os.path.join(POST_DIR, "credentials", "youtube_tokens")

        def _scan_one_channel(b_key, b_cfg):
            tok_file = os.path.join(tok_dir, f"{b_key}.json")
            if not os.path.exists(tok_file):
                return b_key, None, []
            try:
                with open(tok_file, "r", encoding="utf-8") as fh:
                    t_data = json.load(fh)
                if not t_data.get("refresh_token") and not t_data.get("token"):
                    return b_key, None, []
                creds = Credentials.from_authorized_user_info(t_data)
                if httplib2 is not None and google_auth_httplib2 is not None:
                    authed_http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=15))
                    yt = build("youtube", "v3", http=authed_http, cache_discovery=False)
                else:
                    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)

                ch_res = yt.channels().list(mine=True, part="id,snippet").execute()
                items = ch_res.get("items", [])
                if not items:
                    return b_key, True, []
                ch_id = str(items[0]["id"]).strip()
                ch_id_low = ch_id.lower()
                ch_snip = items[0].get("snippet") or {}
                ch_yt_title_low = str(ch_snip.get("title") or "").strip().lower()
                ch_handle_low = str(ch_snip.get("customUrl") or "").strip().lower()
                ch_title = b_cfg.get("name", ch_snip.get("title", b_key))
                owner_names = {x for x in (ch_yt_title_low, ch_handle_low, str(ch_title).strip().lower()) if x}

                def _is_owner_snippet(snip_obj):
                    if not isinstance(snip_obj, dict):
                        return False
                    ac = str((snip_obj.get("authorChannelId") or {}).get("value") or "").strip().lower()
                    if ac and ac == ch_id_low:
                        return True
                    adn = str(snip_obj.get("authorDisplayName") or "").strip().lower()
                    if adn and adn in owner_names:
                        return True
                    return False

                # Lấy tối đa 200 commentThreads gần nhất (2 trang x 100)
                thread_items = []
                page_token = None
                for _ in range(2):
                    threads_res = yt.commentThreads().list(
                        part="snippet,replies",
                        allThreadsRelatedToChannelId=ch_id,
                        maxResults=100,
                        order="time",
                        pageToken=page_token
                    ).execute()
                    thread_items.extend(threads_res.get("items", []))
                    page_token = threads_res.get("nextPageToken")
                    if not page_token:
                        break

                ch_pending = []
                ch_vids = set()
                for it in thread_items:
                    snip = it.get("snippet", {})
                    top = snip.get("topLevelComment", {}).get("snippet", {})
                    if _is_owner_snippet(top):
                        continue

                    author = top.get("authorDisplayName")
                    _raw_txt = top.get("textOriginal") or top.get("textDisplay") or ""
                    text = _html.unescape(_raw_txt.replace("<br>", "\n").replace("<br/>", "\n").replace("<br />", "\n"))
                    published_at = top.get("publishedAt")
                    reply_count = int(snip.get("totalReplyCount", 0) or 0)
                    v_id = snip.get("videoId")
                    comment_id = it.get("id")
                    if not v_id:
                        continue

                    has_owner_reply = False
                    embedded_reps = (it.get("replies") or {}).get("comments") or []
                    for rep in embedded_reps:
                        if _is_owner_snippet(rep.get("snippet", {})):
                            has_owner_reply = True
                            break

                    # YouTube API commentThreads chỉ trả tối đa 5 replies gần nhất -> nếu totalReplyCount > số replies trả về, gọi comments.list kiểm tra đủ!
                    if not has_owner_reply and reply_count > len(embedded_reps) and comment_id:
                        try:
                            full_reps = yt.comments().list(
                                part="snippet",
                                parentId=comment_id,
                                maxResults=100
                            ).execute()
                            for rep in full_reps.get("items", []):
                                if _is_owner_snippet(rep.get("snippet", {})):
                                    has_owner_reply = True
                                    break
                        except Exception:
                            pass

                    if not has_owner_reply:
                        time_str = published_at
                        pub_ts = 0.0
                        try:
                            dt = datetime.fromisoformat(str(published_at).replace("Z", "+00:00"))
                            pub_ts = dt.timestamp()
                            time_str = dt.astimezone().strftime("%H:%M %d/%m/%Y")
                        except Exception:
                            pass

                        ch_vids.add(v_id)
                        ch_pending.append({
                            "brand_key": b_key,
                            "brand_name": ch_title,
                            "channel_id": ch_id,
                            "comment_id": comment_id,
                            "video_id": v_id,
                            "video_title": "Video YouTube",
                            "author": author,
                            "author_avatar": top.get("authorProfileImageUrl", ""),
                            "text": text,
                            "published_at": time_str,
                            "published_ts": pub_ts,
                            "reply_count": reply_count,
                            "video_url": f"https://www.youtube.com/watch?v={v_id}&lc={comment_id}",
                            "studio_url": f"https://studio.youtube.com/video/{v_id}/comments"
                        })

                if ch_pending and ch_vids:
                    vid_title_map = {}
                    vid_list = list(ch_vids)
                    for i_v in range(0, len(vid_list), 50):
                        try:
                            v_res = yt.videos().list(part="snippet", id=",".join(vid_list[i_v:i_v+50])).execute()
                            for v_it in v_res.get("items", []):
                                vid_title_map[v_it["id"]] = (v_it.get("snippet") or {}).get("title") or ""
                        except Exception:
                            pass
                    for c_obj in ch_pending:
                        vt = vid_title_map.get(c_obj["video_id"])
                        if vt:
                            c_obj["video_title"] = vt

                return b_key, True, ch_pending
            except Exception as e:
                print(f"[YouTube Comments] Error scanning {b_key}: {e}")
                return b_key, False, []

        all_unreplied = []
        ok_count = 0
        fail_count = 0
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(_scan_one_channel, bk, bc) for bk, bc in brands.items()]
            for fut in futures:
                b_key, status, ch_items = fut.result()
                if status is True:
                    ok_count += 1
                    all_unreplied.extend(ch_items)
                elif status is False:
                    fail_count += 1
                    all_unreplied.extend(prev_by_brand.get(b_key, []))

        # Nếu toàn bộ kênh đều lỗi mạng/DNS (offline) mà có cache cũ -> giữ nguyên cache cũ, không ghi đè mất dữ liệu
        if ok_count == 0 and fail_count > 0 and isinstance(prev_cached_data, dict):
            comments = prev_cached_data.get("comments", [])
            if brand_filter and brand_filter.lower() != "all":
                comments = [c for c in comments if c.get("brand_key") == brand_filter]
            return jsonify({
                "success": True,
                "total_unreplied": len(comments),
                "all_count": prev_cached_data.get("total_unreplied", 0),
                "updated_at": prev_cached_data.get("updated_at", ""),
                "comments": comments
            })

        all_unreplied.sort(key=lambda x: x.get("published_ts", 0), reverse=True)

        cache_data = {
            "total_unreplied": len(all_unreplied),
            "updated_at": datetime.now().strftime("%H:%M:%S %d/%m/%Y"),
            "comments": all_unreplied
        }
        os.makedirs(os.path.dirname(cache_file), exist_ok=True)
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(cache_data, f, ensure_ascii=False, indent=2)

        comments = all_unreplied
        if brand_filter and brand_filter.lower() != "all":
            comments = [c for c in comments if c.get("brand_key") == brand_filter]

        return jsonify({
            "success": True,
            "total_unreplied": len(comments),
            "all_count": len(all_unreplied),
            "updated_at": cache_data["updated_at"],
            "comments": comments
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/youtube_open_all_rep_adspower", methods=["POST"])
@app.route("/api/social_open_all_rep_adspower", methods=["POST"])
def youtube_open_all_rep_adspower():
    """Mở toàn bộ video/bài viết chưa trả lời (YouTube, Instagram, Threads) trong đúng profile AdsPower của từng kênh (hỗ trợ Mac hoặc Windows)."""
    try:
        data = request.get_json(silent=True) or {}
        target = str(data.get("target") or "mac").lower().strip()
        platform = str(data.get("platform") or "youtube").lower().strip()
        items = data.get("items")
        if not items:
            cache_map = {
                "youtube": "youtube_unreplied_comments_cache.json",
                "instagram": "instagram_unreplied_comments_cache.json",
                "threads": "threads_unreplied_comments_cache.json",
            }
            cache_file = os.path.join(POST_DIR, "config", cache_map.get(platform, "youtube_unreplied_comments_cache.json"))
            if os.path.exists(cache_file):
                with open(cache_file, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                items = [
                    {
                        "brand_key": c.get("brand_key"),
                        "brand_name": c.get("brand_name"),
                        "channel_id": c.get("channel_id"),
                        "comment_id": c.get("comment_id"),
                        "video_id": c.get("video_id"),
                        "url": c.get("video_url") or (f"https://www.youtube.com/watch?v={c.get('video_id', '')}&lc={c.get('comment_id', '')}"),
                    }
                    for c in (cached.get("comments") or [])
                ]

        if not items:
            return jsonify({"success": False, "message": "Không có bình luận nào chưa phản hồi để mở."})

        from remote_bridge import open_adspower_urls_by_profile, open_adspower_urls_on_windows
        if target == "windows" and sys.platform != "win32":
            res = open_adspower_urls_on_windows(items)
        else:
            res = open_adspower_urls_by_profile(items)
        return jsonify(res)
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi mở AdsPower: {str(e)}"}), 500


def _run_cached_unreplied_scan(cache_filename: str, force_refresh: bool, brand_filter: str, channel_scanner_fn, max_workers: int = 8):
    """Helper dùng chung: đọc cache 4h, quét song song các kênh, giữ cache kênh lỗi/offline, sort mới nhất trước."""
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime

    cache_file = os.path.join(POST_DIR, "config", cache_filename)
    prev_cached_data = None
    if os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                prev_cached_data = json.load(f)
            cache_age_sec = time.time() - os.path.getmtime(cache_file)
            if not force_refresh and cache_age_sec <= 14400:
                comments = prev_cached_data.get("comments", [])
                if brand_filter and brand_filter.lower() != "all":
                    comments = [c for c in comments if c.get("brand_key") == brand_filter]
                return {
                    "success": True,
                    "total_unreplied": len(comments),
                    "all_count": prev_cached_data.get("total_unreplied", 0),
                    "updated_at": prev_cached_data.get("updated_at", ""),
                    "comments": comments,
                }
        except Exception:
            pass

    prev_by_brand = {}
    if isinstance(prev_cached_data, dict):
        for c in prev_cached_data.get("comments", []) or []:
            bk = c.get("brand_key")
            if bk:
                prev_by_brand.setdefault(bk, []).append(c)

    brands = load_brands()
    all_unreplied = []
    ok_count = 0
    fail_count = 0
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(channel_scanner_fn, bk, bc) for bk, bc in brands.items()]
        for fut in futures:
            b_key, status, ch_items = fut.result()
            if status is True:
                ok_count += 1
                all_unreplied.extend(ch_items)
            elif status is False:
                fail_count += 1
                all_unreplied.extend(prev_by_brand.get(b_key, []))

    if ok_count == 0 and fail_count > 0 and isinstance(prev_cached_data, dict):
        comments = prev_cached_data.get("comments", [])
        if brand_filter and brand_filter.lower() != "all":
            comments = [c for c in comments if c.get("brand_key") == brand_filter]
        return {
            "success": True,
            "total_unreplied": len(comments),
            "all_count": prev_cached_data.get("total_unreplied", 0),
            "updated_at": prev_cached_data.get("updated_at", ""),
            "comments": comments,
        }

    all_unreplied.sort(key=lambda x: x.get("published_ts", 0), reverse=True)
    cache_data = {
        "total_unreplied": len(all_unreplied),
        "updated_at": datetime.now().strftime("%H:%M:%S %d/%m/%Y"),
        "comments": all_unreplied,
    }
    os.makedirs(os.path.dirname(cache_file), exist_ok=True)
    with open(cache_file, "w", encoding="utf-8") as f:
        json.dump(cache_data, f, ensure_ascii=False, indent=2)

    comments = all_unreplied
    if brand_filter and brand_filter.lower() != "all":
        comments = [c for c in comments if c.get("brand_key") == brand_filter]

    return {
        "success": True,
        "total_unreplied": len(comments),
        "all_count": len(all_unreplied),
        "updated_at": cache_data["updated_at"],
        "comments": comments,
    }


def _parse_iso_to_vn(ts_raw: str):
    from datetime import datetime
    pub_ts = 0.0
    time_str = str(ts_raw or "")
    try:
        dt = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00").replace("+0000", "+00:00"))
        pub_ts = dt.timestamp()
        time_str = dt.astimezone().strftime("%H:%M %d/%m/%Y")
    except Exception:
        pass
    return time_str, pub_ts


def _scan_instagram_unreplied_channel(b_key: str, b_cfg: dict):
    ig = b_cfg.get("instagram") or {}
    ig_uid = str(ig.get("ig_user_id") or "").strip()
    tok = str(ig.get("access_token") or "").strip()
    if not ig_uid or not tok:
        return b_key, None, []

    ig_uname = str(ig.get("username") or "").strip().lower()
    brand_name = b_cfg.get("name", ig.get("username", b_key))

    def _is_owner(obj):
        if not isinstance(obj, dict):
            return False
        fid = str((obj.get("from") or {}).get("id") or "").strip()
        if fid and fid == ig_uid:
            return True
        un = str(obj.get("username") or (obj.get("from") or {}).get("username") or "").strip().lower()
        if ig_uname and un == ig_uname:
            return True
        return False

    try:
        r = requests.get(
            f"https://graph.facebook.com/v21.0/{ig_uid}/media",
            params={
                "fields": "id,caption,permalink,timestamp,comments_count,comments.limit(50){id,text,username,timestamp,from,replies.limit(50){id,text,username,timestamp,from}}",
                "limit": 40,
                "access_token": tok,
            },
            timeout=15,
        )
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:160]}")
        media_items = (r.json() or {}).get("data") or []
        pending = []
        for m in media_items:
            if not (m.get("comments_count") or 0):
                continue
            m_id = str(m.get("id") or "")
            permalink = m.get("permalink") or (f"https://www.instagram.com/{ig_uname}/" if ig_uname else "https://www.instagram.com/")
            caption_raw = (m.get("caption") or "").strip()
            m_title = caption_raw.splitlines()[0][:90] if caption_raw else "Instagram Reel/Post"
            cmts = ((m.get("comments") or {}).get("data") or [])
            for c in cmts:
                if _is_owner(c):
                    continue
                reps_obj = c.get("replies") or {}
                reps = reps_obj.get("data") or []
                has_owner_reply = any(_is_owner(rep) for rep in reps)
                # Nếu comment có phân trang replies tiếp theo mà chưa thấy chủ kênh trả lời -> kiểm tra thêm
                if not has_owner_reply and (reps_obj.get("paging") or {}).get("next") and c.get("id"):
                    try:
                        r_rep = requests.get(
                            f"https://graph.facebook.com/v21.0/{c['id']}/replies",
                            params={"fields": "id,username,from", "limit": 100, "access_token": tok},
                            timeout=10,
                        )
                        if r_rep.status_code == 200:
                            has_owner_reply = any(_is_owner(rep) for rep in ((r_rep.json() or {}).get("data") or []))
                    except Exception:
                        pass
                if has_owner_reply:
                    continue

                author_un = str(c.get("username") or (c.get("from") or {}).get("username") or "Người xem").strip()
                time_str, pub_ts = _parse_iso_to_vn(c.get("timestamp"))
                pending.append({
                    "platform": "instagram",
                    "brand_key": b_key,
                    "brand_name": brand_name,
                    "channel_id": ig_uid,
                    "comment_id": str(c.get("id") or ""),
                    "video_id": m_id,
                    "video_title": m_title,
                    "author": f"@{author_un}" if not author_un.startswith("@") else author_un,
                    "author_avatar": "",
                    "text": c.get("text") or "",
                    "published_at": time_str,
                    "published_ts": pub_ts,
                    "reply_count": len(reps),
                    "video_url": permalink,
                    "studio_url": permalink,
                })
        return b_key, True, pending
    except Exception as e:
        print(f"[Instagram Comments] Error scanning {b_key}: {e}")
        return b_key, False, []


def _scan_threads_unreplied_channel(b_key: str, b_cfg: dict):
    from concurrent.futures import ThreadPoolExecutor

    th = b_cfg.get("threads") or {}
    th_uid = str(th.get("user_id") or "").strip()
    tok = str(th.get("access_token") or "").strip()
    if not th_uid or not tok:
        return b_key, None, []

    brand_name = b_cfg.get("name", th.get("username", b_key))
    owner_names = {str(th.get("username") or "").strip().lower()} - {""}
    try:
        r = requests.get(
            f"https://graph.threads.net/v1.0/{th_uid}/threads",
            params={"fields": "id,text,permalink,timestamp,username", "limit": 25, "access_token": tok},
            timeout=15,
        )
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:160]}")
        posts = (r.json() or {}).get("data") or []
        for p in posts:
            pu = str(p.get("username") or "").strip().lower()
            if pu:
                owner_names.add(pu)

        if not owner_names:
            try:
                r_me = requests.get(f"https://graph.threads.net/v1.0/{th_uid}", params={"fields": "id,username", "access_token": tok}, timeout=8)
                if r_me.status_code == 200:
                    mu = str((r_me.json() or {}).get("username") or "").strip().lower()
                    if mu:
                        owner_names.add(mu)
            except Exception:
                pass

        def _scan_post_conv(post):
            pid = str(post.get("id") or "")
            if not pid:
                return []
            rc = requests.get(
                f"https://graph.threads.net/v1.0/{pid}/conversation",
                params={"fields": "id,text,username,timestamp,permalink,replied_to", "limit": 100, "access_token": tok},
                timeout=12,
            )
            if rc.status_code != 200:
                return []
            items = (rc.json() or {}).get("data") or []
            if not items:
                return []

            owner_replied_to_ids = {
                str((it.get("replied_to") or {}).get("id") or "").strip()
                for it in items
                if str(it.get("username") or "").strip().lower() in owner_names
            }
            post_raw = (post.get("text") or "").strip()
            post_title = post_raw.splitlines()[0][:90] if post_raw else "Bài viết Threads"
            post_permalink = post.get("permalink") or "https://www.threads.com/"
            res_p = []
            for it in items:
                iu = str(it.get("username") or "").strip()
                if iu.lower() in owner_names:
                    continue
                cid = str(it.get("id") or "").strip()
                if cid in owner_replied_to_ids:
                    continue
                time_str, pub_ts = _parse_iso_to_vn(it.get("timestamp"))
                res_p.append({
                    "platform": "threads",
                    "brand_key": b_key,
                    "brand_name": brand_name,
                    "channel_id": th_uid,
                    "comment_id": cid,
                    "video_id": pid,
                    "video_title": post_title,
                    "author": f"@{iu}" if iu and not iu.startswith("@") else (iu or "Người xem"),
                    "author_avatar": "",
                    "text": it.get("text") or "",
                    "published_at": time_str,
                    "published_ts": pub_ts,
                    "reply_count": 0,
                    "video_url": it.get("permalink") or post_permalink,
                    "studio_url": post_permalink,
                })
            return res_p

        pending = []
        with ThreadPoolExecutor(max_workers=5) as tp:
            for res_p in tp.map(_scan_post_conv, posts):
                pending.extend(res_p)
        return b_key, True, pending
    except Exception as e:
        print(f"[Threads Comments] Error scanning {b_key}: {e}")
        return b_key, False, []


@app.route("/api/instagram_unreplied_comments", methods=["GET"])
def get_instagram_unreplied_comments():
    try:
        force_refresh = request.args.get("force_refresh", "").lower() in ("true", "1", "yes")
        brand_filter = request.args.get("brand_key", "").strip()
        return jsonify(_run_cached_unreplied_scan(
            "instagram_unreplied_comments_cache.json",
            force_refresh,
            brand_filter,
            _scan_instagram_unreplied_channel,
        ))
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/threads_unreplied_comments", methods=["GET"])
def get_threads_unreplied_comments():
    try:
        force_refresh = request.args.get("force_refresh", "").lower() in ("true", "1", "yes")
        brand_filter = request.args.get("brand_key", "").strip()
        return jsonify(_run_cached_unreplied_scan(
            "threads_unreplied_comments_cache.json",
            force_refresh,
            brand_filter,
            _scan_threads_unreplied_channel,
        ))
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

_STORIES_LAST_SYNC_TS = {}


@app.route("/api/analytics/stories", methods=["GET"])
def get_analytics_stories():
    """Liệt kê tất cả Story Facebook & Instagram đã đăng (phân trang 20/trang, mới nhất trước)."""
    try:
        import workflow_db
        from fetch_analytics import sync_stories_to_db

        brand = (request.args.get("brand") or "").strip()
        platform = (request.args.get("platform") or "").strip().lower()
        page = request.args.get("page", 1, type=int) or 1
        page_size = request.args.get("page_size", 20, type=int) or 20
        force_refresh = str(request.args.get("refresh", "")).lower() in ("1", "true", "yes")

        # Chuẩn hóa platform filter: chỉ sync Meta cho '', 'all', 'facebook', 'instagram'
        sync_scope = (brand if brand.lower() not in ("all", "tất cả") else "", platform if platform in ("facebook", "instagram") else "")
        now_ts = time.time()
        last_ts = _STORIES_LAST_SYNC_TS.get(sync_scope, 0)
        global_last_ts = _STORIES_LAST_SYNC_TS.get(("", ""), 0)

        need_sync = force_refresh
        if not need_sync and platform in ("", "all", "tất cả", "facebook", "instagram"):
            # Nếu chưa sync lần nào (hoặc quá 5 phút)
            q_preview = workflow_db.query_published_stories(brand_key=brand, platform=platform, page=1, page_size=1)
            if (q_preview["total"] == 0 and (now_ts - max(last_ts, global_last_ts)) > 60) or ((now_ts - max(last_ts, global_last_ts)) > 300):
                need_sync = True

        sync_info = None
        if need_sync and platform in ("", "all", "tất cả", "facebook", "instagram"):
            brands = load_brands()
            sync_info = sync_stories_to_db(brands, brand_key=brand, platform=platform)
            _STORIES_LAST_SYNC_TS[sync_scope] = time.time()

        result = workflow_db.query_published_stories(
            brand_key=brand,
            platform=platform,
            page=page,
            page_size=page_size,
        )
        result["success"] = True
        result["sync_info"] = sync_info
        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/analytics/refresh-cache", methods=["POST"])















def trigger_refresh_analytics_cache():















    """Endpoint kích hoạt chạy ngầm làm mới cache thống kê"""















    brands = load_brands()















    def _bg_job():















        try:















            refresh_analytics_cache_job(brands, limit=None)















        except Exception as e_bg:















            print(f"⚠️ Lỗi refresh cache ngầm: {e_bg}")































    t = threading.Thread(target=_bg_job, daemon=True)















    t.start()















    return jsonify({















        "success": True,















        "message": "Đang chạy ngầm quét và làm mới số liệu cho toàn bộ 10 kênh..."















    })















































@app.route("/api/token_quota_status", methods=["GET"])















def api_token_quota_status():















    """Lấy dữ liệu hạn mức token, quota và ngày refresh của YouTube, Meta (FB, IG), Threads."""















    try:















        force = request.args.get("force", "").lower() in ["1", "true", "yes"]















        from POST.token_quota_manager import get_token_quota_status















        data = get_token_quota_status(force_refresh=force)















        return jsonify({"success": True, "data": data})















    except Exception as e:















        return jsonify({"success": False, "error": str(e)}), 500















































@app.route("/api/refresh_all_tokens", methods=["POST"])















def api_refresh_all_tokens():















    """Chạy quy trình quét và làm mới token cho toàn bộ hệ thống."""















    try:















        from POST.token_quota_manager import refresh_all_system_tokens















        res = refresh_all_system_tokens()















        return jsonify(res)















    except Exception as e:















        return jsonify({"success": False, "error": str(e)}), 500















































@app.route("/api/analytics/compare-source", methods=["GET"])















def compare_publish_source():















    """















    API endpoint so sánh hiệu quả giữa video đăng qua API và video đăng bằng tay (MANUAL).















    Query params:















      - brand_key: Mã kênh (ví dụ: 'noi_that_dung_that', 'all' hoặc để trống để so sánh tất cả kênh)















      - platform: Lọc theo nền tảng (youtube, facebook, instagram, threads hoặc để trống)















      - limit: Số lượng video lấy từ mỗi nền tảng (mặc định 30)















    """















    brand_key = request.args.get("brand_key", "").strip() or request.args.get("brand", "").strip() or None















    platform = request.args.get("platform", "").strip() or None















    try:















        limit = int(request.args.get("limit", 30))















    except Exception:















        limit = 30































    try:















        brands = load_brands()















        raw_data = fetch_all_channels_data(brands, selected_brand=brand_key, selected_platform=platform, limit=limit)















        















        all_videos = []















        for b_k, b_val in raw_data.items():















            if not isinstance(b_val, dict):















                continue















            for plat_k, plat_data in b_val.get("platforms", {}).items():















                if isinstance(plat_data, dict) and plat_data.get("success"):















                    for v in plat_data.get("videos", []):















                        enrich_video_metrics(v)















                        all_videos.append(v)































        comparison = get_publish_source_comparison(all_videos)















        return jsonify({















            "success": True,















            "brand_key": brand_key or "all",















            "platform": platform or "all",















            "total_videos_analyzed": len(all_videos),















            "comparison": comparison















        })















    except Exception as e:















        return jsonify({















            "success": False,















            "error": str(e),















            "comparison": {















                "API": {"video_count": 0, "median_views": 0.0, "mean_views": 0.0, "avg_engagement_rate": 0.0, "avg_retention_rate": 0.0},















                "MANUAL": {"video_count": 0, "median_views": 0.0, "mean_views": 0.0, "avg_engagement_rate": 0.0, "avg_retention_rate": 0.0}















            }















        }), 500















































# ──────── NATIVE FILE PICKER (không copy file, chỉ lấy đường dẫn gốc) ────────















import subprocess































def _open_file_dialog(title, file_filter):















    """Mở hộp thoại chọn file của Windows qua PowerShell, trả về đường dẫn gốc."""















    ps_script = f'''















Add-Type -AssemblyName System.Windows.Forms















$dlg = New-Object System.Windows.Forms.OpenFileDialog















$dlg.Title = "{title}"















$dlg.Filter = "{file_filter}"















$dlg.Multiselect = $false















if ($dlg.ShowDialog() -eq "OK") {{ $dlg.FileName }} else {{ "" }}















'''















    try:















        result = subprocess.run(















            ["powershell", "-NoProfile", "-Command", ps_script],















            capture_output=True, text=True, timeout=120















        )















        path = result.stdout.strip()















        return path if path and os.path.exists(path) else None















    except Exception as e:















        print(f"⚠️ Lỗi mở file dialog: {e}")















        return None















































def _bring_media_player_to_front():















    """Đưa cửa sổ Media Player lên trên cùng màn hình ngay sau khi mở."""















    import time















    import ctypes















    from ctypes import wintypes































    user32 = ctypes.windll.user32















    DESKTOPENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)































    # Thử tìm cửa sổ trong vòng 3.5 giây















    for _ in range(12):















        time.sleep(0.3)















        hdesk = user32.OpenDesktopW("Default", 0, False, 0x01FF)















        media_hwnds = []































        def enum_callback(hwnd, lparam):















            length = user32.GetWindowTextLengthW(hwnd)















            if length > 0:















                buff = ctypes.create_unicode_buffer(length + 1)















                user32.GetWindowTextW(hwnd, buff, length + 1)















                t = buff.value.lower()















                if "media player" in t:















                    media_hwnds.append(hwnd)















            return True































        if hdesk:















            user32.EnumDesktopWindows(hdesk, DESKTOPENUMPROC(enum_callback), 0)















        else:















            user32.EnumWindows(DESKTOPENUMPROC(enum_callback), 0)































        if media_hwnds:















            for hwnd in media_hwnds:















                try:















                    # Bỏ qua hạn chế SetForegroundWindow của Windows bằng keybd_event Alt















                    user32.ShowWindow(hwnd, 9) # SW_RESTORE















                    user32.BringWindowToTop(hwnd)















                    user32.keybd_event(0x12, 0, 0, 0) # Alt down















                    user32.SetForegroundWindow(hwnd)















                    user32.keybd_event(0x12, 0, 2, 0) # Alt up















                    # Đặt HWND_TOPMOST tạm thời rồi hoàn tác để đảm bảo hiển thị trên mọi cửa sổ















                    user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002) # HWND_TOPMOST















                    user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0001 | 0x0002) # HWND_NOTOPMOST















                except Exception:















                    pass















            break















































@app.route("/api/open_video_player", methods=["POST"])















def open_video_player():















    """Mở file video trực tiếp trên máy bằng trình phát Media Player và hiển thị ngay trước màn hình."""















    data = request.get_json(silent=True) or {}















    file_path = (data.get("file_path") or "").strip().strip('"').strip("'")















    if not file_path:















        return jsonify({"success": False, "message": "Đường dẫn video trống"}), 400































    file_path = os.path.normpath(file_path)















    if not os.path.exists(file_path):















        return jsonify({"success": False, "message": f"Không tìm thấy file: {file_path}"}), 404































    try:















        # Kích hoạt mở video bằng Media Player















        os.startfile(file_path)















        # Chạy thread đẩy cửa sổ Media Player lên phía trước màn hình ngay lập tức















        import threading















        threading.Thread(target=_bring_media_player_to_front, daemon=True).start()















        return jsonify({"success": True, "message": f"Đã mở video: {os.path.basename(file_path)}"})















    except Exception as e:















        print(f"⚠️ Lỗi mở video player: {e}")















        return jsonify({"success": False, "message": str(e)}), 500















































@app.route("/api/pick_video", methods=["POST"])















def pick_video():















    """Mở hộp thoại Windows chọn file video → trả về đường dẫn gốc (KHÔNG copy file)."""















    path = _open_file_dialog(















        "Chọn Video để đăng",















        "Video Files (*.mp4;*.mov;*.avi;*.mkv)|*.mp4;*.mov;*.avi;*.mkv|All Files (*.*)|*.*"















    )















    if path:















        size_mb = round(os.path.getsize(path) / (1024 * 1024), 2)















        return jsonify({















            "success": True,















            "file_path": path,















            "file_name": os.path.basename(path),















            "size_mb": size_mb















        })















    return jsonify({"success": False, "message": "Chưa chọn file nào"})















































@app.route("/api/pick_excel", methods=["POST"])















def pick_excel():















    """Mở hộp thoại Windows chọn file Excel/CSV → trả về đường dẫn gốc + parse sản phẩm."""















    path = _open_file_dialog(















        "Chọn File Link Sản Phẩm",















        "Excel/CSV (*.xlsx;*.xls;*.csv)|*.xlsx;*.xls;*.csv|All Files (*.*)|*.*"















    )















    if path:















        # Parse link sản phẩm trực tiếp từ file gốc















        try:















            products = parse_link_file(path)















            product_names = [p["name"] for p in products]















            auto_tags = generate_seo_tags(product_names)















        except Exception:















            products = []















            auto_tags = []































        return jsonify({















            "success": True,















            "file_path": path,















            "file_name": os.path.basename(path),















            "count": len(products),















            "products": products,















            "auto_tags": auto_tags















        })















    return jsonify({"success": False, "message": "Chưa chọn file nào"})















































def _extract_base_key_for_pairing(filename: str) -> str:















    """















    Chuẩn hóa tên file để ghép đôi (auto-pairing) video và link sản phẩm.















    Ví dụ: 'tập 1.mp4' -> 'ep_1', 'Tập 1.xlsx' -> 'ep_1', '1.mp4' -> 'ep_1', 'bàn làm việc.mp4' -> 'bàn làm việc'















    """















    import unicodedata















    name_no_ext = os.path.splitext(filename)[0]















    norm = unicodedata.normalize("NFC", name_no_ext).lower().strip()















    norm = re.sub(r'[_\-\s]+', ' ', norm).strip()















    if re.search(r'^(?:đợt|dot)\s*\d+$', norm):















        return f"batch_{norm}"















    norm = re.sub(r'affiliatebatchcustomlinks\d*', '', norm).strip()















    norm = re.sub(r'batch custom links\s*(\(\d+\))?', '', norm).strip()















    m = re.search(r'(?:t[aậ]p|ep|part|b[àa]i)\s*(\d+)', norm)















    if m:















        return f"ep_{int(m.group(1))}"















    m2 = re.search(r'(?:^|[^\d])(\d+)(?:[^\d]|$)', norm)















    if m2:















        return f"ep_{int(m2.group(1))}"















    return norm















































def is_old_batch_folder(path_or_name: str, brand_key: str = "") -> bool:
    """
    Kiểm tra xem thư mục hoặc file có thuộc các đợt cũ (< đợt 4, ví dụ: đợt 1, đợt 2, đợt 3) hay không.
    LƯU Ý: CHỈ áp dụng riêng cho kênh cũ 'noi_that_dung_that' (do có đợt 2 cũ tồn dư đã đăng).
    Tuyệt đối KHÔNG áp dụng cho các kênh mới (Bóc Phốt Mỹ Phẩm, Chê Thật Khen Thật,...) hay các kênh khác,
    vì các kênh mới hoàn toàn bắt đầu đăng từ đợt 1, đợt 2, đợt 3.
    """
    if not path_or_name:
        return False
    import unicodedata
    norm = unicodedata.normalize("NFC", str(path_or_name)).lower().replace("\\", "/")
    
    # Nếu truyền brand_key mà không phải noi_that_dung_that -> Không phải đợt cũ
    if brand_key and brand_key != "noi_that_dung_that":
        return False
        
    # Nếu không có brand_key, kiểm tra trong đường dẫn xem có phải kênh Nói Thật Dùng Thật không
    if "nói thật dùng thật" not in norm and "noi_that_dung_that" not in norm and "noi that dung that" not in norm:
        return False















    # Tìm các số đợt xuất hiện trong đường dẫn (ví dụ: đợt 1, đợt 2, đợt 3, dot 1, dot 2, dot 3, đợt_1, dot_2, dot_3)















    matches = re.findall(r'(?:đợt|dot)[\s_-]*(\d+)', norm)















    for m in matches:















        try:















            if int(m) < 4:















                return True















        except ValueError:















            pass















    return False















































def find_brand_viet_hoa_folder(brand_dir: str):















    """















    Tìm thư mục 'video_việt_hóa' hoặc 'video_viet_hoa' của brand.















    Thư mục này chứa toàn bộ các video (cả 'video chưa đăng' và 'video đã đăng').















    """















    if not brand_dir or not os.path.exists(brand_dir):















        return None















    import unicodedata















    candidates = []















    try:















        for d in os.listdir(brand_dir):















            full_sub = os.path.join(brand_dir, d)















            if os.path.isdir(full_sub):















                norm = unicodedata.normalize("NFC", d).lower()















                if "việt_hóa" in norm or "viet_hoa" in norm or "video_việt" in norm or "video_viet" in norm:















                    candidates.append(full_sub)















    except Exception:















        pass















    if candidates:















        return candidates[0]















    return None















































def find_brand_chua_dang_folder(brand_dir: str):















    """















    Tìm thư mục 'video chưa đăng' hoặc 'video chua dang' trong thư mục của brand.















    Ưu tiên thư mục nằm trong 'video_việt_hóa' / 'video_viet_hoa' nếu có.















    """















    if not brand_dir or not os.path.exists(brand_dir):















        return None















    candidates = []















    import unicodedata















    for root, dirs, _ in os.walk(brand_dir):















        for d in dirs:















            norm = unicodedata.normalize("NFC", d).lower()















            if "chưa đăng" in norm or "chua dang" in norm:















                candidates.append(os.path.join(root, d))















    if not candidates:















        return None















    # Ưu tiên thư mục có 'việt_hóa' hoặc 'viet_hoa'















    candidates.sort(key=lambda p: (















        0 if ("việt_hóa" in unicodedata.normalize("NFC", p).lower() or "viet_hoa" in unicodedata.normalize("NFC", p).lower()) else 1,















        len(p)















    ))















    return candidates[0]















































def resolve_brand_folder_path(brand_cfg: dict):















    """Tìm thư mục vật lý thực tế của brand trên ổ đĩa, xử lý sai lệch encoding tiếng Việt có dấu và ưu tiên thư mục chứa video."""















    import unicodedata















    raw_folder = (brand_cfg.get("folder") or "").strip()















    if not raw_folder:















        return None















    parent_dir = AFFILIATE_ROOT  # Thư mục gốc C:\Affiliate















    















    norm_nfc = unicodedata.normalize("NFC", raw_folder).lower()















    norm_nfd = unicodedata.normalize("NFD", raw_folder).lower()















    















    candidates = []















    try:















        for entry in os.listdir(parent_dir):















            full_entry = os.path.join(parent_dir, entry)















            if not os.path.isdir(full_entry):















                continue















            e_nfc = unicodedata.normalize("NFC", entry).lower()















            e_nfd = unicodedata.normalize("NFD", entry).lower()















            if e_nfc == norm_nfc or e_nfd == norm_nfd:















                candidates.append(full_entry)















    except Exception:















        pass































    if not candidates:















        direct = os.path.join(parent_dir, raw_folder)















        if os.path.exists(direct) and os.path.isdir(direct):















            return direct















        return None































    if len(candidates) == 1:















        return candidates[0]































    # Nếu có nhiều hơn 1 folder trùng tên (do NFD vs NFC): ưu tiên thư mục chứa video và nhiều file hơn















    def folder_score(p):















        score = 0















        try:















            sub_items = os.listdir(p)















            score += len(sub_items) * 10















            for item in sub_items:















                item_lower = unicodedata.normalize("NFC", item).lower()















                if "video" in item_lower:















                    score += 1000















                if "việt_hóa" in item_lower or "viet_hoa" in item_lower:















                    score += 500















        except Exception:















            pass















        return score































    candidates.sort(key=folder_score, reverse=True)















    return candidates[0]























































@app.route("/api/debug-affiliate", methods=["GET"])







def debug_affiliate():







    return jsonify({







        "BASE_DIR": BASE_DIR,







        "AFFILIATE_ROOT": AFFILIATE_ROOT,







        "AFFILIATE_ROOT_exists": os.path.exists(AFFILIATE_ROOT),







        "AFFILIATE_ROOT_list": os.listdir(AFFILIATE_ROOT) if os.path.exists(AFFILIATE_ROOT) else [],







        "resolve_noi_that": resolve_brand_folder_path(load_brands().get("noi_that_dung_that", {}))







    })















_brand_files_cache = {}







_brand_files_cache_lock = threading.Lock()







BRAND_FILES_CACHE_TTL = 15  # Cache trong 15 giây để tăng tốc độ phản hồi















def find_douyin_video_for_viet_hoa(viet_hoa_path, channel_folder):







    """







    Tìm file video Douyin gốc tương ứng với 1 file video việt hóa:







    1. Kiểm tra file *_goc.mp4 ngay trong cùng thư mục với video việt hóa.







    2. Nếu chưa có, quét trong thư mục Video_douyin của kênh:







       - Khớp theo đợt (đợt 8 <-> đợt 8)







       - Khớp theo số tập/mã số (004 <-> 20261027_004_...)







    """







    if not viet_hoa_path or not channel_folder:







        return None







        







    vh_dir = os.path.dirname(viet_hoa_path)







    vh_name = os.path.basename(viet_hoa_path)







    







    # Ưu tiên 1: File *_goc.mp4 ngay trong cùng thư mục







    if os.path.exists(vh_dir):







        try:







            for f in os.listdir(vh_dir):







                fl = f.lower()







                if fl.endswith(".mp4") and (fl.endswith("_goc.mp4") or "video_goc" in fl or "_goc." in fl):







                    return os.path.join(vh_dir, f)







        except Exception:







            pass







                







    # Ưu tiên 2: Tìm trong Video_douyin của kênh







    douyin_root = os.path.join(channel_folder, "Video_douyin")







    if not os.path.exists(douyin_root):







        return None







        







    # Lấy đợt từ viet_hoa_path







    batch_m = re.search(r'(?:đợt|dot)[\s_-]*(\d+)', viet_hoa_path.replace("\\", "/"), re.I)







    batch_num = batch_m.group(1) if batch_m else None







    







    # Lấy số tập từ vh_name hoặc vh_dir







    num_m = re.search(r'(?:^|[^\d])(\d+)(?:[^\d]|$)', vh_name) or re.search(r'(?:^|[^\d])(\d+)(?:[^\d]|$)', os.path.basename(vh_dir))







    ep_num = num_m.group(1) if num_m else None







    







    candidates = []







    try:







        for root, dirs, files in os.walk(douyin_root):







            for f in files:







                if not f.lower().endswith(('.mp4', '.mov')):







                    continue







                fp = os.path.join(root, f)







                rel = os.path.relpath(fp, douyin_root).replace("\\", "/")







                







                f_batch_m = re.search(r'(?:đợt|dot)[\s_-]*(\d+)', rel, re.I)







                f_batch = f_batch_m.group(1) if f_batch_m else None







                if batch_num and f_batch and batch_num != f_batch:







                    continue







                    







                f_num_m = re.search(r'_(\d{2,4})_', f) or re.search(r'(?:^|[^\d])(\d+)(?:\.mp4|\.mov|_|\s)', f)







                f_ep = f_num_m.group(1) if f_num_m else None







                







                score = 0







                if batch_num and f_batch and batch_num == f_batch:







                    score += 10







                if ep_num and f_ep and int(ep_num) == int(f_ep):







                    score += 50







                    







                vh_words = set(re.findall(r'\w+', vh_name.lower()))







                f_words = set(re.findall(r'\w+', f.lower()))







                overlap = len(vh_words & f_words)







                score += overlap







                







                if score >= 50:







                    candidates.append((score, fp))







    except Exception:







        pass







                







    if candidates:







        candidates.sort(key=lambda x: x[0], reverse=True)







        return candidates[0][1]







    return None























@app.route("/api/brand-files", methods=["GET"])







def get_brand_files():







    import unicodedata, re







    """







    Quét toàn bộ thư mục video của brand (bao gồm 'Video chưa đăng' của mọi đợt và 'video đã đăng'):







    - Lọc danh sách video (.mp4, .mov) trong 'Video_việt_hóa' (cả video chưa đăng và đã đăng)







    - Lọc danh sách file excel (.xlsx, .csv) trong 'Video_việt_hóa' và thư mục 'Link customed'







    - Phân loại rõ ràng:







        + Video chưa đăng: sắp xếp theo đợt mới nhất lên đầu, số tập tăng dần







        + Video đã đăng: sắp xếp theo đợt mới nhất, tập và thời gian sửa đổi







    - Tự động ghép cặp (auto-pairing) với file link sản phẩm tương ứng







    - Đề xuất cặp file mới nhất từ video CHƯA ĐĂNG







    """







    brand_key = request.args.get("brand_key", "").strip()







    force_refresh = request.args.get("refresh", "").lower() in ["1", "true"]















    # Kiểm tra cache







    now = time.time()







    with _brand_files_cache_lock:







        cached = _brand_files_cache.get(brand_key)







        if cached and not force_refresh and (now - cached["timestamp"] < BRAND_FILES_CACHE_TTL):







            return jsonify(cached["data"])















    brands = load_brands()







    if brand_key not in brands:







        return jsonify({"success": False, "message": f"Không tìm thấy brand: {brand_key}"}), 404































    b_cfg = brands[brand_key]















    folder_path = resolve_brand_folder_path(b_cfg)















    if not folder_path or not os.path.exists(folder_path):















        return jsonify({















            "success": True,















            "brand_key": brand_key,















            "folder": b_cfg.get("folder", ""),















            "folder_path": folder_path,















            "chua_dang_path": None,















            "videos": [],















            "excels": [],















            "pairs": [],















            "latest_pair": None,















            "message": "Chưa tìm thấy thư mục của kênh này trên máy tính."















        })































    # Tìm thư mục 'Video_việt_hóa' của brand (chứa cả 'video chưa đăng' và 'video đã đăng')















    viet_hoa_path = find_brand_viet_hoa_folder(folder_path)















    chua_dang_path = find_brand_chua_dang_folder(folder_path)















    scan_video_dir = viet_hoa_path if viet_hoa_path and os.path.exists(viet_hoa_path) else (















        chua_dang_path if chua_dang_path and os.path.exists(chua_dang_path) else folder_path















    )































    video_files = []















    excel_files = []































    try:















        # 1. QUÉT VIDEO (.mp4, .mov) trong scan_video_dir (Bỏ qua đợt 1, 2, 3 - chỉ lấy từ đợt 4, đợt 5 trở đi)















        skip_early_batches = (brand_key == "noi_that_dung_that")
        for root, dirs, files in os.walk(scan_video_dir):















            dirs[:] = [















                d for d in dirs 















                if d.lower() not in ["node_modules", ".git", ".venv", "__pycache__", "video_douyin", "video douyin", "douyin"]
                and not (skip_early_batches and re.search(r'(?:đợt|dot)[\s_-]*0*([123])(?!\d)', d, re.IGNORECASE))















            ]















            for f in files:















                ext = os.path.splitext(f)[1].lower()















                if ext not in [".mp4", ".mov"]:















                    continue















                # Bỏ qua file video gốc nếu có lưu kèm trong folder







                fl_lower = f.lower()







                if fl_lower.endswith("_goc.mp4") or "_goc" in fl_lower or "video_goc" in fl_lower or "(goc)" in fl_lower:







                    continue















                fp = os.path.join(root, f)

                try:
                    if os.path.getsize(fp) < 10240:
                        continue
                except Exception:
                    continue

                # Lọc bỏ nếu đường dẫn thuộc đợt 1, đợt 2, đợt 3















                norm_full = fp.replace("\\", "/").lower()















                if skip_early_batches and re.search(r'(?:đợt|dot)[\s_-]*0*([123])(?!\d)', norm_full):















                    continue















                fp = os.path.join(root, f)















                rel = os.path.relpath(fp, scan_video_dir).replace("\\", "/")































                # Rút gọn tiền tố hiển thị cho đẹp mắt:















                # 'video chưa đăng/đợt 5/6/file.mp4' -> 'đợt 5/6/file.mp4'















                # 'video đã đăng/file.mp4' -> 'đã đăng/file.mp4'















                display_name = rel















                norm_rel = unicodedata.normalize("NFC", rel).lower()















                for prefix in ["video chưa đăng/", "video chua dang/", "video đã đăng/", "video da dang/"]:















                    if norm_rel.startswith(prefix):















                        disp_core = rel[len(prefix):]















                        if "đã đăng" in prefix or "da dang" in prefix:















                            display_name = "đã đăng/" + disp_core















                        else:















                            display_name = disp_core















                        break































                try:















                    stat = os.stat(fp)















                    mtime = stat.st_mtime















                    size_mb = round(stat.st_size / (1024 * 1024), 2)















                except Exception:















                    mtime = 0















                    size_mb = 0































                bkey = _extract_base_key_for_pairing(f)















                parent_dir_name = os.path.basename(root)















                folder_ep = _extract_base_key_for_pairing(parent_dir_name) if not parent_dir_name.lower().startswith(("đợt", "dot")) else ""































                video_files.append({















                    "name": f,















                    "rel_path": rel,















                    "display_name": display_name,















                    "full_path": fp,















                    "dir_path": root,















                    "size_mb": size_mb,















                    "mtime": mtime,















                    "base_key": bkey,















                    "folder_ep": folder_ep















                })















        # Gắn đường dẫn Video Douyin gốc cho từng video việt hóa







        for vf in video_files:







            dg = find_douyin_video_for_viet_hoa(vf["full_path"], folder_path)







            if dg and os.path.exists(dg):







                vf["douyin_path"] = dg







                vf["douyin_name"] = os.path.basename(dg)







                try:







                    vf["douyin_size_mb"] = round(os.path.getsize(dg) / (1024 * 1024), 2)







                except Exception:







                    vf["douyin_size_mb"] = vf["size_mb"]







                rel_d = os.path.relpath(dg, folder_path).replace("\\", "/")







                for pfx in ["video_douyin/", "video douyin/"]:







                    if rel_d.lower().startswith(pfx):







                        rel_d = rel_d[len(pfx):]







                        break







                vf["douyin_display_name"] = rel_d







            else:







                vf["douyin_path"] = vf["full_path"]







                vf["douyin_name"] = vf["name"]







                vf["douyin_display_name"] = vf["display_name"]







                vf["douyin_size_mb"] = vf["size_mb"]















        # Gắn AI Metadata (Tiêu đề, Mô tả, Options đã gen) nếu có trong folder video







        for vf in video_files:







            v_dir = vf.get("dir_path")







            if v_dir and os.path.exists(v_dir):







                for thumb_name in ["thumb.jpg", "thumb.png", "thumb.jpeg", "thumb.webp", "thumbnail.jpg", "thumbnail.png"]:



                    th_p = os.path.join(v_dir, thumb_name)



                    if os.path.exists(th_p):



                        vf["thumb_path"] = th_p



                        break



                m_path = os.path.join(v_dir, "ai_metadata.json")







                if os.path.exists(m_path):







                    try:







                        with open(m_path, "r", encoding="utf-8") as mf:







                            m_data = json.load(mf)







                            vf["has_ai_generated"] = True







                            vf["ai_title"] = m_data.get("title", "")







                            vf["ai_caption"] = m_data.get("caption", "")







                            vf["ai_options"] = m_data.get("options", [])







                            vf["ai_tags"] = m_data.get("tags", [])







                            vf["ai_detected_products"] = m_data.get("detected_products", [])







                            vf["ai_matched_affiliate"] = m_data.get("matched_affiliate_products", [])
                            if m_data.get("thumbnail_design"):
                                vf["ai_thumbnail_design"] = m_data.get("thumbnail_design")







                    except Exception as _mfe:







                        pass

        # Gắn danh sách nền tảng đã đăng thành công cho từng video (từ tasks + upload_tasks_history.json + zalo_posted_history.json)
        try:
            def _norm_vid_stem(raw_name: str) -> str:
                base = os.path.basename(str(raw_name or "").replace("\\", "/")).strip().lower()
                stem = os.path.splitext(base)[0]
                for sfx in ("_goc", "_zalo"):
                    if stem.endswith(sfx):
                        stem = stem[:-len(sfx)]
                return stem.strip()

            def _is_generic_dir(dname: str) -> bool:
                dl = dname.strip().lower()
                return (not dl) or dl.startswith("đợt ") or dl.startswith("dot ") or dl in (
                    "video chưa đăng", "video đã đăng", "video_việt_hóa", "video_douyin", "downloads", "video_viet_hoa"
                )

            plats_by_key = {}
            def _add_plats(keys_list, plist):
                for k in keys_list:
                    if not k:
                        continue
                    s = plats_by_key.setdefault(k, set())
                    for p in plist:
                        pn = str(p or "").strip().lower()
                        if pn == "zalovideo":
                            pn = "zalo"
                        if pn:
                            s.add(pn)

            hist_items = []
            try:
                hist_file = os.path.join(BASE_DIR, "POST", "config", "upload_tasks_history.json")
                if os.path.exists(hist_file):
                    with open(hist_file, "r", encoding="utf-8") as hf:
                        hraw = json.load(hf)
                    hist_items.extend(hraw.values() if isinstance(hraw, dict) else (hraw if isinstance(hraw, list) else []))
            except Exception:
                pass
            try:
                if isinstance(tasks, dict):
                    hist_items.extend(list(tasks.values()))
            except Exception:
                pass

            for t in hist_items:
                if not isinstance(t, dict) or t.get("brand_key") != brand_key:
                    continue
                succ_p = t.get("successful_platforms") or []
                if not succ_p:
                    continue
                t_keys = []
                vp = str(t.get("video_path") or "").replace("\\", "/").strip()
                vn = str(t.get("video_name") or "").strip()
                if vp:
                    t_keys.append("stem:" + _norm_vid_stem(vp))
                    pdir = os.path.basename(os.path.dirname(vp)).strip().lower()
                    if not _is_generic_dir(pdir):
                        t_keys.append("dir:" + pdir)
                if vn:
                    t_keys.append("stem:" + _norm_vid_stem(vn))
                _add_plats(t_keys, succ_p)

            try:
                zalo_hist_file = os.path.join(BASE_DIR, "POST", "config", "zalo_posted_history.json")
                if os.path.exists(zalo_hist_file):
                    with open(zalo_hist_file, "r", encoding="utf-8") as zf:
                        zraw = json.load(zf)
                    prefix = f"{brand_key}_"
                    if isinstance(zraw, dict):
                        for zk in zraw.keys():
                            if str(zk).startswith(prefix):
                                vstem = _norm_vid_stem(str(zk)[len(prefix):])
                                if vstem:
                                    _add_plats(["stem:" + vstem], ["zalo"])
            except Exception:
                pass

            plat_order = ["youtube", "facebook", "threads", "instagram", "tiktok", "zalo", "pinterest"]
            for vf in video_files:
                cand_keys = []
                if vf.get("name"):
                    cand_keys.append("stem:" + _norm_vid_stem(vf["name"]))
                if vf.get("douyin_name"):
                    cand_keys.append("stem:" + _norm_vid_stem(vf["douyin_name"]))
                if vf.get("base_key"):
                    cand_keys.append("stem:" + str(vf["base_key"]).strip().lower())
                vdir_name = os.path.basename(str(vf.get("dir_path") or "").replace("\\", "/")).strip().lower()
                if not _is_generic_dir(vdir_name):
                    cand_keys.append("dir:" + vdir_name)
                found = set()
                for ck in cand_keys:
                    if ck in plats_by_key:
                        found.update(plats_by_key[ck])
                ordered = [p for p in plat_order if p in found] + sorted([p for p in found if p not in plat_order])
                vf["posted_platforms"] = ordered
        except Exception as _e_pp:
            print(f"⚠️ Lỗi gắn posted_platforms: {_e_pp}")































        # 2. QUÉT EXCEL/CSV:















        # 2a. Quét trong scan_video_dir (toàn bộ các đợt)















        scanned_excel_paths = set()















        for root, dirs, files in os.walk(scan_video_dir):















            dirs[:] = [d for d in dirs if d.lower() not in ["node_modules", ".git", ".venv", "__pycache__"] and "douyin" not in d.lower()]















            for f in files:















                if f.startswith("~$"):















                    continue















                ext = os.path.splitext(f)[1].lower()















                if ext not in [".xlsx", ".csv"]:















                    continue















                fp = os.path.join(root, f)















                rel = os.path.relpath(fp, scan_video_dir).replace("\\", "/")















                if fp in scanned_excel_paths:















                    continue















                scanned_excel_paths.add(fp)































                display_name = rel if rel != f else f































                try:















                    stat = os.stat(fp)















                    mtime = stat.st_mtime















                    size_mb = round(stat.st_size / (1024 * 1024), 2)















                except Exception:















                    mtime = 0















                    size_mb = 0































                bkey = _extract_base_key_for_pairing(f)















                parent_dir_name = os.path.basename(root)















                folder_ep = _extract_base_key_for_pairing(parent_dir_name) if not parent_dir_name.lower().startswith(("đợt", "dot")) else ""































                excel_files.append({















                    "name": f,















                    "rel_path": rel,















                    "display_name": display_name,















                    "full_path": fp,















                    "dir_path": root,















                    "size_mb": size_mb,















                    "mtime": mtime,















                    "base_key": bkey,















                    "folder_ep": folder_ep















                })































        # 2b. Quét thêm trong thư mục 'Link customed' nếu có















        customed_candidates = [















            os.path.join(folder_path, "Link customed"),















            os.path.join(os.path.dirname(folder_path), "Link customed")















        ]















        for cdir in customed_candidates:















            if os.path.exists(cdir) and os.path.isdir(cdir):















                for root, dirs, files in os.walk(cdir):















                    dirs[:] = [d for d in dirs if d.lower() not in ["node_modules", ".git", ".venv", "__pycache__"]]















                    for f in files:















                        if f.startswith("~$"):















                            continue















                        ext = os.path.splitext(f)[1].lower()















                        if ext not in [".xlsx", ".csv"]:















                            continue















                        fp = os.path.join(root, f)















                        if fp in scanned_excel_paths:















                            continue















                        scanned_excel_paths.add(fp)































                        rel = os.path.relpath(fp, folder_path).replace("\\", "/")















                        try:















                            stat = os.stat(fp)















                            mtime = stat.st_mtime















                            size_mb = round(stat.st_size / (1024 * 1024), 2)















                        except Exception:















                            mtime = 0















                            size_mb = 0































                        bkey = _extract_base_key_for_pairing(f)















                        excel_files.append({















                            "name": f,















                            "rel_path": rel,















                            "display_name": rel,















                            "full_path": fp,















                            "dir_path": root,















                            "size_mb": size_mb,















                            "mtime": mtime,















                            "base_key": bkey,















                            "folder_ep": ""















                        })















                break































    except Exception as e:















        return jsonify({"success": False, "message": f"Lỗi quét thư mục: {str(e)}"}), 500































    # 2.5. XÁC ĐỊNH TRẠNG THÁI ĐÃ ĐĂNG / CHƯA ĐĂNG CHO TỪNG VIDEO















    history_uploaded_paths = set()
    history_posted_ts = {}

    def _record_history_upload(t_item):
        vp_raw = t_item.get("video_path") or ""
        vp_norm = vp_raw.replace("\\", "/").lower().strip()
        if not vp_norm:
            return
        history_uploaded_paths.add(vp_norm)
        ts_val = 0.0
        c_date = str(t_item.get("created_date") or "").strip()
        c_time = str(t_item.get("created_at") or "").strip()
        if c_date:
            dt_str = f"{c_date} {c_time}" if c_time else c_date
            for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y"):
                try:
                    ts_val = datetime.strptime(dt_str, fmt).timestamp()
                    break
                except Exception:
                    continue
        if ts_val > 0:
            if ts_val > history_posted_ts.get(vp_norm, 0.0):
                history_posted_ts[vp_norm] = ts_val
            bname = os.path.basename(vp_norm)
            if bname and ts_val > history_posted_ts.get(bname, 0.0):
                history_posted_ts[bname] = ts_val















    for tid, t_item in tasks.items():















        if t_item.get("brand_key") == brand_key and t_item.get("video_path"):















            st = t_item.get("status")















            if st in ["COMPLETED", "RUNNING", "SCHEDULED", "QUEUED"]:
                _record_history_upload(t_item)































    if os.path.exists(TASKS_STORAGE_PATH):















        try:















            with open(TASKS_STORAGE_PATH, "r", encoding="utf-8") as f:















                h_data = json.load(f)















                for tid, t_item in h_data.items():















                    if t_item.get("brand_key") == brand_key and t_item.get("video_path"):















                        st = t_item.get("status")















                        if st in ["COMPLETED", "RUNNING", "SCHEDULED", "QUEUED"]:
                            _record_history_upload(t_item)















        except Exception:















            pass































    for vf in video_files:















        vf_norm = vf["full_path"].replace("\\", "/").lower().strip()















        vf_rel_norm = unicodedata.normalize("NFC", vf["rel_path"]).lower().replace("\\", "/").strip()































        # Kiểm tra 0: Thuộc thư mục video đã đăng















        is_in_da_dang = ("video đã đăng" in vf_rel_norm or "video da dang" in vf_rel_norm or 















                         "đã đăng cho đợt cũ" in vf_rel_norm or "da dang cho dot cu" in vf_rel_norm or















                         "video đã đăng" in vf_norm or "video da dang" in vf_norm)































        # Kiểm tra 1: Trong thư mục video có file kết quả link affiliate (AffiliateBatchCustomLinks*.csv/xlsx)















        has_aff_csv = False















        dir_p = vf["dir_path"]















        try:















            for fname in os.listdir(dir_p):















                fl = fname.lower()















                if (fl.endswith(".csv") or fl.endswith(".xlsx")) and not fl.startswith("~$"):















                    if "affiliatebatchcustomlinks" in fl or "batch custom links" in fl or "batch_custom_links" in fl:















                        has_aff_csv = True















                        break















        except Exception:















            pass































        # Kiểm tra 2: Video có trong lịch sử tác vụ upload















        in_history = False















        if vf_norm in history_uploaded_paths or any(hp.endswith("/" + os.path.basename(vf_norm)) for hp in history_uploaded_paths):















            in_history = True































        vf["has_custom_links"] = has_aff_csv















        # Kiểm tra đợt cũ (< đợt 4: đợt 1, đợt 2, đợt 3): Theo yêu cầu người dùng, bỏ qua không tính vào chưa đăng







        is_old_batch = is_old_batch_folder(vf["full_path"], brand_key) or is_old_batch_folder(vf["rel_path"], brand_key)















        # CHỈ coi là "Đã đăng" khi:







        # 1. Thuộc thư mục 'video đã đăng'/'đã đăng cho đợt cũ'







        # 2. Hoặc nằm trong lịch sử tác vụ upload thành công / đang chạy (COMPLETED, RUNNING, SCHEDULED, QUEUED)







        # 3. Hoặc thuộc các đợt cũ < đợt 4 (đợt 1, 2, 3) người dùng yêu cầu bỏ đi







        if is_in_da_dang or in_history or is_old_batch:















            vf["is_uploaded"] = True















            vf["upload_status"] = "Đã đăng"















        else:















            vf["is_uploaded"] = False















            vf["upload_status"] = "Chưa đăng"































    # Sắp xếp danh sách:















    # - Video CHƯA ĐĂNG đưa lên ĐẦU: Đợt mới nhất lên đầu (đợt 5 -> đợt 4 -> đợt 3...), trong cùng đợt thì tập nhỏ lên trước (1 -> 2 -> 3)



    # Trích xuất số đợt, số tập và thời gian đăng gần nhất cho từng video



    for vf in video_files:
        s_all = (
            vf.get("full_path", "") + " " +
            vf.get("display_name", "") + " " +
            vf.get("rel_path", "") + " " +
            vf.get("douyin_display_name", "") + " " +
            vf.get("douyin_path", "")
        ).lower()
        m_batch = re.search(r'(?:đợt|dot)[\s_-]*(\d+)', s_all)
        vf["batch_num"] = int(m_batch.group(1)) if m_batch else 0
        m_num = re.search(r'(?:/|\\|_|^)(\d{1,4})(?:_|\.|\s|/|\\)', vf.get("name", ""))
        if not m_num:
            m_num = re.search(r'(?:/|\\|^)(\d{1,4})(?:/|\\|\.mp4|\.mov|_|\s)', vf.get("display_name", ""))
        vf["ep_num"] = int(m_num.group(1)) if m_num else 0
        vf["is_post_later"] = ("đăng sau" in s_all or "dang sau" in s_all)

        # Tính posted_timestamp: ưu tiên thời gian đăng thực tế trong history, fallback sang file_mtime (không dùng dir_mtime tránh bị lệch khi thao tác folder)
        vf_norm_key = vf.get("full_path", "").replace("\\", "/").lower().strip()
        vf_bname_key = os.path.basename(vf_norm_key)
        hist_ts = history_posted_ts.get(vf_norm_key) or history_posted_ts.get(vf_bname_key) or 0.0
        file_mtime = vf.get("mtime", 0)
        vf["posted_timestamp"] = hist_ts if hist_ts > 0 else file_mtime

    unposted_videos = [v for v in video_files if not v["is_uploaded"]]
    posted_videos = [v for v in video_files if v["is_uploaded"]]

    # Video CHƯA ĐĂNG: Ưu tiên video chưa đăng bình thường trước, sau đó mới đến 'video đăng sau'.
    # Trong mỗi nhóm: ĐỢT TĂNG DẦN (đợt 1 -> đợt 2 -> đợt 3...), cùng đợt thì tập nhỏ lên trước
    unposted_videos.sort(key=lambda x: (
        1 if x.get("is_post_later") else 0,
        x.get("batch_num", 0) if x.get("batch_num", 0) > 0 else 999999,
        x.get("ep_num", 999),
        x.get("display_name", "")
    ))

    # Video ĐÃ ĐĂNG: ĐĂNG GẦN NHẤT LÊN ĐẦU (thời gian posted_timestamp / mtime giảm dần, rồi đợt mới nhất, tập mới nhất)
    posted_videos.sort(key=lambda x: (
        x.get("posted_timestamp", 0) or x.get("mtime", 0),
        x.get("batch_num", 0),
        x.get("ep_num", 0)
    ), reverse=True)

    sorted_video_files = unposted_videos + posted_videos































    excel_files.sort(key=lambda x: x["mtime"], reverse=True)































    # 3. AUTO-PAIRING (GHÉP CẶP VIDEO VỚI FILE LINK SẢN PHẨM)















    pairs = []















    for vf in sorted_video_files:















        matched_ef = None















        match_type = ""































        # Ưu tiên 1: Cùng thư mục con trực tiếp với video (ví dụ cùng trong đợt 4\9 hoặc đợt 8\009...)







        same_dir_excels = [







            ef for ef in excel_files 







            if ef["dir_path"] == vf["dir_path"]







        ]







        if same_dir_excels:







            same_dir_excels.sort(key=lambda x: (







                3 if "affiliatebatchcustomlinks" in x["name"].lower() else 1,







                2 if x["name"].lower().endswith(".csv") else 0,







                1 if "batch custom links" in x["name"].lower() else 0,







                x["mtime"]







            ), reverse=True)







            matched_ef = same_dir_excels[0]







            match_type = "cùng thư mục"































        # Ưu tiên 2: Trùng base_key trong CÙNG CỤM THƯ MỤC CHA (hỗ trợ chuẩn hóa NFC/NFD)







        if not matched_ef and vf["base_key"] and len(vf["base_key"]) >= 3 and not vf["base_key"].startswith("ep_"):







            vf_bkey_nfc = unicodedata.normalize("NFC", vf["base_key"]).lower().strip()







            key_candidates = [







                ef for ef in excel_files 







                if ef["base_key"] and unicodedata.normalize("NFC", ef["base_key"]).lower().strip() == vf_bkey_nfc and "link customed" not in ef["full_path"].lower()







            ]







            if key_candidates:







                key_candidates.sort(key=lambda x: (1 if x["name"].lower().endswith(".xlsx") else 0, x["mtime"]), reverse=True)







                matched_ef = key_candidates[0]







                match_type = "trùng tên file"















        # Ưu tiên 3: Tìm trong Link customed chỉ khi TÊN SẢN PHẨM THỰC CHẤT trùng nhau (chuẩn hóa NFC)







        if not matched_ef and vf["base_key"] and not vf["base_key"].startswith("ep_"):







            v_stem = unicodedata.normalize("NFC", vf["name"].lower().split(".")[0]).strip()







            if len(v_stem) >= 4 and not re.match(r'^(?:t[aậ]p\s*\d+|\d+|ep\s*\d+|part\s*\d+)$', v_stem):







                custom_matches = [







                    ef for ef in excel_files 







                    if "link customed" in ef["full_path"].lower() and v_stem in unicodedata.normalize("NFC", ef["name"].lower())







                ]







                if custom_matches:







                    custom_matches.sort(key=lambda x: x["mtime"], reverse=True)







                    matched_ef = custom_matches[0]







                    match_type = "link customed"































        if matched_ef:















            vf["has_matched_excel"] = True















            vf["matched_excel_name"] = matched_ef["name"]















            vf["matched_excel_path"] = matched_ef["full_path"]















            vf["match_type"] = match_type







            if not vf.get("is_uploaded"):







                try:







                    vf["origin_links"] = extract_origin_links_from_file_or_dir(matched_ef["full_path"])







                except Exception:







                    vf["origin_links"] = []















            pairs.append({















                "video": vf,















                "excel": matched_ef,















                "pair_name": vf["display_name"],















                "match_type": match_type,















                "mtime": max(vf["mtime"], matched_ef["mtime"])















            })















        else:















            vf["has_matched_excel"] = False















            vf["matched_excel_name"] = None















            vf["matched_excel_path"] = None















            vf["match_type"] = None































    pairs.sort(key=lambda x: x["mtime"], reverse=True)































    # Đề xuất cặp file mới nhất: CHỈ đề xuất từ video CHƯA ĐĂNG















    unposted_pairs = [p for p in pairs if not p["video"].get("is_uploaded")]















    latest_pair = None















    if unposted_pairs:















        latest_pair = {















            "video_path": unposted_pairs[0]["video"]["full_path"],















            "video_name": unposted_pairs[0]["video"]["display_name"],















            "excel_path": unposted_pairs[0]["excel"]["full_path"],















            "excel_name": unposted_pairs[0]["excel"]["display_name"],



            "thumb_path": unposted_pairs[0]["video"].get("thumb_path", ""),















            "pair_type": "matched_pair",















            "origin_links": extract_origin_links_from_file_or_dir(unposted_pairs[0]["excel"]["full_path"])















        }















    elif unposted_videos:
        # KHÔNG lấy bừa excel_files[0] từ video khác để tránh nhiễm link sản phẩm cũ sang video mới!
        _v0_path = unposted_videos[0].get("full_path", "")
        _v0_dir = os.path.dirname(_v0_path) if _v0_path else ""
        _v0_excel = ""
        _v0_excel_name = ""
        if _v0_dir and os.path.isdir(_v0_dir):
            for _ef in excel_files:
                _ef_p = _ef.get("full_path", "")
                if _ef_p and os.path.dirname(_ef_p) == _v0_dir:
                    _v0_excel = _ef_p
                    _v0_excel_name = _ef.get("display_name", "")
                    break
        latest_pair = {
            "video_path": _v0_path,
            "video_name": unposted_videos[0]["display_name"],
            "excel_path": _v0_excel,
            "excel_name": _v0_excel_name,
            "thumb_path": unposted_videos[0].get("thumb_path", ""),
            "pair_type": "matched_pair" if _v0_excel else "video_only",
            "origin_links": extract_origin_links_from_file_or_dir(_v0_excel)[:3] if _v0_excel else []
        }















    # Đính kèm origin_links cho các video chưa đăng có file link khớp







    for uv in unposted_videos:







        if uv.get("matched_excel_path"):







            uv["origin_links"] = extract_origin_links_from_file_or_dir(uv["matched_excel_path"])































    res_payload = {







        "success": True,







        "brand_key": brand_key,







        "folder": b_cfg.get("folder", ""),







        "folder_path": folder_path,







        "chua_dang_path": chua_dang_path,







        "videos_count": len(sorted_video_files),







        "unposted_count": len(unposted_videos),







        "uploaded_count": len(posted_videos),







        "excels_count": len(excel_files),







        "pairs_count": len(pairs),







        "videos": sorted_video_files,







        "excels": excel_files,







        "pairs": pairs,







        "latest_pair": latest_pair







    }







    with _brand_files_cache_lock:







        _brand_files_cache[brand_key] = {







            "timestamp": time.time(),







            "data": res_payload







        }







    return jsonify(res_payload)















































@app.route("/api/photo-post/trigger-manual", methods=["POST"])















def trigger_photo_post_manual():















    """















    Endpoint cho phép bấm nút test đăng bài viết dạng ảnh (Photo Post)















    ngay lập tức cho 1 kênh hoặc toàn bộ 10 kênh từ giao diện Dashboard.















    """















    try:















        data = request.json or {}















        brand_key = data.get("brand_key", "").strip()































        # Import động module daily_photo_poster















        sys.path.insert(0, os.path.join(BASE_DIR, "POST"))















        try:















            import daily_photo_poster















        except ImportError:















            from POST import daily_photo_poster































        if brand_key:















            res = daily_photo_poster.publish_daily_photo_post(brand_key)















            return jsonify(res)















        else:















            # Chạy nền cho toàn bộ kênh nếu không truyền brand_key















            def _run_all():















                daily_photo_poster.run_daily_photo_job()































            t = threading.Thread(target=_run_all, daemon=True)















            t.start()















            return jsonify({















                "success": True,















                "message": "Đã kích hoạt tiến trình đăng bài ảnh tự động cho toàn bộ 10 thương hiệu!"















            })















    except Exception as e:















        return jsonify({"success": False, "message": f"Lỗi trigger photo post: {str(e)}"}), 500































































@app.route("/api/analyze_video", methods=["POST"])















def analyze_video():
    """
    Phân tích video bằng Gemini API:
    - Trích xuất toàn bộ kho sản phẩm/link của kênh và giao nhiệm vụ trực tiếp cho Gemini đối chiếu sản phẩm trong video với kho link.
    - Tự động tạo 3 phương án A/B testing: Hook tò mò CTR, Lợi ích chuyển đổi, Chuẩn SEO Search.
    - Tự động đề xuất 3 bộ hashtags tối ưu tương ứng.
    - Khớp chính xác sản phẩm tương đồng/cùng bản chất, loại trừ hoàn toàn việc ghép nhầm chủng loại.
    """
    data = request.json or {}
    my_abort_gen = _FULL_AUTO_ABORT_GENERATION
    if (time.time() - _GEMINI_429_STOP_TS) < 20.0:
        return jsonify({
            "success": False,
            "quota_exhausted": True,
            "aborted": True,
            "error_code": "GEMINI_429_RESOURCE_EXHAUSTED",
            "message": "🛑 Hệ thống vừa dừng toàn bộ do hết quota Gemini (429 RESOURCE_EXHAUSTED). Vui lòng lấy Gemini API Key mới rồi chạy lại!"
        }), 429
    video_goc_path = (data.get("video_goc_path") or "").strip()
    edited_video_path = (data.get("video_path") or "").strip()
    # Ưu tiên sử dụng video Douyin gốc để Gemini phân tích hình ảnh và chữ tiếng Trung
    video_path = video_goc_path if (video_goc_path and os.path.exists(video_goc_path)) else edited_video_path
    target_save_dir = (
        os.path.dirname(edited_video_path)
        if (edited_video_path and os.path.exists(edited_video_path))
        else (os.path.dirname(video_path) if video_path else "")
    )
    excel_path = (data.get("excel_path") or "").strip()  # Nhận thêm excel_path / URL list
    brand_key = (data.get("brand_key") or "").strip()
    brand_name = ""
    if brand_key:
        try:
            brands = load_brands()
            brand_name = brands.get(brand_key, {}).get("name", "")
        except Exception:
            pass
    b_name = brand_name or brand_key or "Kênh không xác định"
    v_name = os.path.basename(video_path) if video_path else "Chưa chọn file"

    if not video_path or not os.path.exists(video_path):
        return jsonify({
            "success": False,
            "brand_key": brand_key,
            "brand_name": b_name,
            "video_path": video_path,
            "video_name": v_name,
            "message": f"Kênh [{b_name}] - Không tìm thấy file video '{v_name}' trên máy tính"
        }), 400

    # Kiểm tra kích thước file (giới hạn 20MB cho Gemini inline)
    file_size_mb = os.path.getsize(video_path) / (1024 * 1024)

    try:
        from google import genai
        from google.genai import types

        # Ưu tiên lấy API key sẵn sàng từ kho luân phiên (tự đổi key khi hết hạn mức / hồi quota)
        api_key = ""
        try:
            from gemini_quota_monitor import get_active_gemini_key
            api_key = get_active_gemini_key("gemini-flash-lite-latest")
        except Exception:
            api_key = ""
        if not api_key:
            api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not api_key:
            env_path = os.path.join(BASE_DIR, ".env")
            if os.path.exists(env_path):
                with open(env_path, "r", encoding="utf-8") as ef:
                    for line in ef:
                        line = line.strip()
                        if line.startswith("GEMINI_API_KEY="):
                            api_key = line.split("=", 1)[1].strip().strip('"').strip("'")
                        elif line.startswith("GOOGLE_API_KEY="):
                            api_key = line.split("=", 1)[1].strip().strip('"').strip("'")

        if not api_key:
            return jsonify({
                "success": False,
                "message": "Chưa cấu hình GEMINI_API_KEY. Hãy tạo file .env với nội dung: GEMINI_API_KEY=your_key"
            }), 400

        client = genai.Client(api_key=api_key)

        # Chuẩn bị file upload: Đảm bảo đường dẫn file và tên file thuần ASCII 100%
        # Tránh lỗi 'ascii' codec can't encode character do HTTP header X-Goog-Upload-File-Name của SDK
        import time as _time
        import tempfile
        import subprocess
        import shutil
        import mimetypes

        temp_target_path = None
        ext = os.path.splitext(video_path)[1].lower() or ".mp4"
        temp_ascii_file = os.path.join(tempfile.gettempdir(), f"gemini_vid_{int(_time.time())}_{uuid.uuid4().hex[:6]}{ext}")
        need_compress = file_size_mb > 20   # Nén sớm hơn — file > 20MB là nén
        compressed_success = False

        if need_compress:
            print(f"🎬 Đang nén video tối ưu cho AI (360p @ 2fps): {video_path} ({file_size_mb:.1f}MB) -> {temp_ascii_file}")
            cmd = [
                "ffmpeg", "-y", "-i", video_path,
                "-vf", "scale=-2:480:flags=fast_bilinear,fps=4",  # 480p 4fps: nét gấp 3 lần, nhận diện rõ nét từng nhãn mác, chữ Trung & thương hiệu trên bao bì
                "-c:v", "libx264", "-crf", "28", "-preset", "ultrafast",
                "-c:a", "aac", "-b:a", "64k",    # Audio vừa đủ cho AI nhận diện giọng nói
                temp_ascii_file
            ]
            try:
                subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                new_size_mb = os.path.getsize(temp_ascii_file) / (1024 * 1024)
                print(f"✅ Nén xong! Dung lượng gửi AI chỉ còn: {new_size_mb:.1f}MB (gốc {file_size_mb:.1f}MB)")
                temp_target_path = temp_ascii_file
                compressed_success = True
            except Exception as fe:
                print(f"⚠️ Không thể nén qua ffmpeg, sao chép file với tên thuần ASCII: {fe}")

        if not compressed_success:
            # Copy sang file tạm thuần ASCII để Google SDK httpx không bị lỗi Unicode header
            shutil.copy2(video_path, temp_ascii_file)
            temp_target_path = temp_ascii_file

        upload_target = temp_target_path

        # Upload video lên Gemini (Chỉ định rõ mime_type để tránh lỗi Unknown mime type)
        guessed_type, _ = mimetypes.guess_type(video_path)
        if not guessed_type:
            guessed_type = "video/mp4"

        print(f"📤 Đang upload video [{os.path.basename(video_path)}] lên Gemini (Đường dẫn: {video_path}, Nguồn: {'VIDEO DOUYIN GỐC' if video_path == video_goc_path else 'VIDEO EDIT'})...")
        video_file = client.files.upload(
            file=upload_target,
            config=types.UploadFileConfig(
                mime_type=guessed_type,
                display_name=f"review_video_{int(_time.time())}"
            )
        )

        # Chờ video xử lý xong — timeout 90s
        _poll_start = _time.time()
        while video_file.state.name == "PROCESSING":
            if _time.time() - _poll_start > 90:
                if temp_target_path and os.path.exists(temp_target_path):
                    try:
                        os.remove(temp_target_path)
                    except Exception:
                        pass
                return jsonify({"success": False, "message": "Gemini xử lý video quá lâu (>90s). Thử lại."}), 500
            _time.sleep(3)
            video_file = client.files.get(name=video_file.name)

        if video_file.state.name == "FAILED":
            if temp_target_path and os.path.exists(temp_target_path):
                try:
                    os.remove(temp_target_path)
                except Exception:
                    pass
            return jsonify({"success": False, "message": "Gemini không thể xử lý video này"}), 500

        # LẤY TOÀN BỘ KHO LINK / SẢN PHẨM ĐÃ ĐĂNG CỦA KÊNH ĐỂ GIAO NHIỆM VỤ CHO GEMINI ĐỐI CHIẾU
        channel_folder = ""
        channel_catalog_items = {}
        catalog_prompt_lines = []
        catalog_index_map = {}  # idx -> item dict

        try:
            import sys
            if r"C:\Affiliate" not in sys.path:
                sys.path.append(r"C:\Affiliate")
            from link_tracker_sync import get_channel_folder_name, read_channel_current_data
            channel_folder = get_channel_folder_name(brand_key)
            if channel_folder:
                channel_catalog_items, _ = read_channel_current_data(channel_folder)
                for c_idx, (item_k, item_data) in enumerate(channel_catalog_items.items(), 1):
                    p_name = item_data.get("name", "")
                    if p_name:
                        catalog_index_map[c_idx] = item_data
                        catalog_prompt_lines.append(f"[{c_idx}] {p_name}")
        except Exception as _ce:
            print(f"⚠️ Lỗi đọc catalog cho kênh {brand_key}: {_ce}")

        catalog_context = ""
        if catalog_prompt_lines:
            catalog_context = (
                f"\n\nDANH SÁCH TOÀN BỘ KHO SẢN PHẨM & LINK ĐÃ TỪNG ĐĂNG CỦA KÊNH [{b_name}] ({len(catalog_prompt_lines)} sản phẩm):\n"
                + "\n".join(catalog_prompt_lines)
            )

        # Parse danh sách sản phẩm từ excel_path hoặc URL trực tiếp nếu có
        hint_products = []
        if excel_path:
            try:
                if _is_direct_url_input(excel_path):
                    hint_products = parse_direct_urls(excel_path)
                elif os.path.exists(excel_path):
                    hint_products = parse_link_file(excel_path)
            except Exception:
                pass

        product_context = ""
        if hint_products:
            lines_hint = []
            for i, p in enumerate(hint_products, 1):
                name = p.get("name", "Sản phẩm chính hãng")
                link = p.get("link", "")
                lines_hint.append(f"  {i}. {name} → {link}")
            product_context = (
                "\n\nGợi ý sản phẩm affiliate đi kèm (LƯU Ý ĐẶC BIỆT: Đây CHỈ là gợi ý đối chiếu. Video thực tế là chân lý tuyệt đối! NẾU sản phẩm xuất hiện/được review trong video KHÁC HOÀN TOÀN so với danh sách gợi ý này, bạn BẮT BUỘC phải đặt tiêu đề, mô tả và hashtag theo ĐÚNG sản phẩm thực tế trong video, TUYỆT ĐỐI KHÔNG dùng tên sản phẩm gợi ý bị sai lệch):\n"
                + "\n".join(lines_hint)
            )

        try:
            from post1.thumbnail_generator import build_thumbnail_prompt_section, generate_and_save_thumbnail
        except ImportError:
            from thumbnail_generator import build_thumbnail_prompt_section, generate_and_save_thumbnail

        thumb_skill_prompt = build_thumbnail_prompt_section()

        prompt = f"""Bạn là Giám đốc Sáng tạo Nội dung và Chuyên gia SEO Affiliate hàng đầu cho các nền tảng video ngắn (YouTube Shorts, Facebook Reels, Instagram Reels, TikTok, Threads).
Nhiệm vụ: Xem kỹ toàn bộ âm thanh, hình ảnh, văn bản (on-screen text), ngữ cảnh và sản phẩm xuất hiện trong video này.
Mục tiêu:
1. Nhận diện các sản phẩm thương mại xuất hiện trong video và ĐỐI CHIẾU TRỰC TIẾP với "DANH SÁCH KHO SẢN PHẨM & LINK ĐÃ ĐĂNG CỦA KÊNH" ở bên dưới để tìm sản phẩm trùng khớp hoặc tương đồng nhất.
2. Tạo ra ĐÚNG 3 PHƯƠNG ÁN (A/B TESTING) Tiêu đề, Mô tả và Bộ Hashtags tương ứng để người dùng thử nghiệm A/B hiệu quả trên Facebook Reels và YouTube Shorts.

{f'Kênh phân phối: {brand_name}' if brand_name else ''}{catalog_context}{product_context}

QUY TẮC NHẬN DIỆN VÀ ĐỐI CHIẾU SẢN PHẨM (detected_products) - CỰC KỲ QUAN TRỌNG:
- Hãy quan sát kỹ toàn bộ video: Đây là video Douyin gốc nên trên bao bì sản phẩm và trên màn hình có chữ tiếng Trung (on-screen text/phụ đề) cùng tên thương hiệu/nhãn hàng cụ thể (ví dụ: SK-II Nước Thần Essence, Bioderma, La Roche-Posay, Derma Forte, Estee Lauder...).
- BẮT BUỘC ĐỌC CHÍNH XÁC tên thương hiệu, nhãn hàng, thành phần hoặc công dụng cốt lõi của sản phẩm xuất hiện trong video, không được đoán chung chung hoặc đoán bừa sang chủng loại khác!
- BẮT BUỘC VIẾT TÊN SẢN PHẨM TRONG `detected_products[].name` BẰNG TIẾNG VIỆT CÓ DẤU RÕ RÀNG ĐỂ TÌM KIẾM TRÊN SHOPEE VIỆT NAM (giữ nguyên tên thương hiệu quốc tế như DJI Neo, FILA, Bambu Lab, Vaseline, Paula's Choice, JBL...; TUYỆT ĐỐI KHÔNG trả về chữ tiếng Trung như '安修泽油橄榄祛痘精华' — phải dịch rõ sang tiếng Việt như 'Tinh chất dầu ô liu giảm mụn' hoặc 'Mặt nạ giấy dưỡng ẩm phục hồi'!).
- Không dùng dấu '/' nối nhiều tên trong 1 phần tử `name`, mỗi sản phẩm chỉ ghi 1 tên tìm kiếm ngắn gọn chuẩn Shopee (3-6 từ).
- Sau khi xác định chính xác sản phẩm trong video, TIÊU ĐỀ (Title) và MÔ TẢ (Description) của cả 3 phương án A/B BẮT BUỘC phải tập trung ĐÚNG vào sản phẩm thực tế đó (tên sản phẩm, công dụng, giải pháp), TUYỆT ĐỐI KHÔNG viết nội dung lan man hay sai lệch về sản phẩm khác!
- Với MỖI sản phẩm phát hiện được trong video, BẠN HÃY ĐỐI SOÁT NGAY với "DANH SÁCH TOÀN BỘ KHO SẢN PHẨM & LINK ĐÃ TỪNG ĐĂNG CỦA KÊNH" ở trên:
  * NẾU TÌM THẤY SẢN PHẨM TRÙNG KHỚP HOẶC GẦN GIỐNG NHẤT (cùng chủng loại, cùng tính năng công dụng và bản chất):
    Ví dụ 1: Video có "Nồi điện đa năng phân thể" -> Khớp với sản phẩm có từ khóa "nồi điện chia tách / lẩu điện phân thể" (ví dụ item 35: Lẩu điện chia tách nồi điện...).
    Ví dụ 2: Video có "Ổ cắm điện đa năng thông minh" -> Khớp với sản phẩm ổ cắm điện (ví dụ item 69: Ổ cắm điện đa năng 2500W...).
    Khi đó đặt:
    "name": "<Tên sản phẩm quan sát thấy trong video>",
    "matched": true,
    "matched_index": <Số thứ tự [index] của sản phẩm trong kho ở trên, ví dụ 35 hoặc 69>,
    "matched_name": "<Tên chính xác 100% của sản phẩm trong kho>",
    "score": <Điểm tương đồng từ 75 đến 100>,
    "match_reason": "<Lý do ngắn gọn bằng tiếng Việt vì sao sản phẩm này khớp, ví dụ: Cùng là lẩu điện đa năng thiết kế chia tách/phân thể>"
  * NGUYÊN TẮC BẢO VỆ CHỦNG LOẠI (TUYỆT ĐỐI KHÔNG ĐƯỢC GHÉP SAI BẢN CHẤT):
    - Ổ cắm điện / củ sạc / cáp sạc TUYỆT ĐỐI KHÔNG ĐƯỢC ghép với nồi điện, chảo điện, ấm siêu tốc hay nồi chiên.
    - Quạt / máy làm mát TUYỆT ĐỐI KHÔNG ĐƯỢC ghép với máy sấy tóc / bàn ủi.
    - Khăn lau / giẻ lau TUYỆT ĐỐI KHÔNG ĐƯỢC ghép với kệ để đồ / giá treo / móc dán.
    - Nếu sản phẩm quan sát thấy trong video hoàn toàn chưa có trong kho link của kênh, BẮT BUỘC ĐÁNH DẤU CHƯA CÓ:
      "name": "<Tên sản phẩm quan sát thấy trong video>",
      "matched": false,
      "matched_index": null,
      "matched_name": "",
      "score": 0,
      "match_reason": "Sản phẩm mới chưa có trong danh sách link đã đăng của kênh"
- Nếu video không có bất kỳ sản phẩm thương mại nào, trả về detected_products là mảng rỗng [].

3 CHIẾN LƯỢC TIÊU ĐỀ & MÔ TẢ (A/B TESTING):
1. PHƯƠNG ÁN 1 (Option A) - Chiến lược: "HOOK & TÒ MÒ CỰC MẠNH (Tối ưu CTR Bùng Nổ Shorts/Reels)":
   - Tiêu đề: 50 - 75 ký tự, mở đầu bằng các mẫu Hook kích thích tò mò cao.
   - Mô tả: Nhấn mạnh chi tiết bất ngờ nhất ở 3s đầu (TUYỆT ĐỐI KHÔNG viết câu kêu gọi xem link ở bình luận/comment/bio).
   - Hashtags: 7-8 tag tập trung vào trending, viral, shorts, reels.
2. PHƯƠNG ÁN 2 (Option B) - Chiến lược: "NỖI ĐAU & LỢI ÍCH (Tối ưu Chuyển Đổi Đơn Hàng / Conversion)":
   - Tiêu đề: 50 - 75 ký tự, nêu bật ngay công dụng giải cứu vấn đề + tên sản phẩm.
   - Mô tả: 2-4 câu chỉ rõ ưu điểm đáng tiền, lý do nên sở hữu (KHÔNG ghi câu link ở bình luận/comment).
   - Hashtags: 7-8 tag tập trung vào ngách sản phẩm và hành vi mua sắm.
3. PHƯƠNG ÁN 3 (Option C) - Chiến lược: "CHUẨN SEO TỪ KHÓA TÌM KIẾM (Tối ưu Lên Top Đề Xuất Lâu Dài)":
   - Tiêu đề: 55 - 80 ký tự, cấu trúc: [Tên Sản Phẩm] - [Tính Năng Nổi Bật] + [Đánh Giá / Hướng Dẫn].
   - Mô tả: Đoạn văn phong phú từ khóa chính & phụ, review chân thực (KHÔNG ghi câu link ở bình luận/comment).
   - Hashtags: 7-8 tag chuẩn SEO (tên SP không dấu, ngành hàng, nền tảng).

Hashtags: Viết liền không dấu (slug), TUYỆT ĐỐI KHÔNG chứa ký tự '#'.
Toàn bộ bằng tiếng Việt tự nhiên, hấp dẫn, chuẩn văn phong review affiliate hiện đại.
{thumb_skill_prompt}

Hãy trả về KẾT QUẢ THEO ĐỊNH DẠNG JSON DUY NHẤT (TUYỆT ĐỐI KHÔNG bọc markdown ```json, KHÔNG có bất kỳ lời dẫn hay giải thích thừa thãi nào):
{{
  "detected_products": [
    {{
      "name": "Tên sản phẩm 1 quan sát thấy trong video",
      "matched": true,
      "matched_index": 35,
      "matched_name": "Tên chính xác sản phẩm tương ứng trong kho",
      "score": 90,
      "match_reason": "Cùng loại sản phẩm lẩu điện đa năng thiết kế phân thể"
    }},
    {{
      "name": "Tên sản phẩm 2 quan sát thấy trong video",
      "matched": false,
      "matched_index": null,
      "matched_name": "",
      "score": 0,
      "match_reason": "Sản phẩm mới chưa có trong kho link của kênh"
    }}
  ],
  "options": [
    {{
      "id": 1,
      "style": "Hook & Tò Mò (Tối Ưu CTR Shorts/Reels)",
      "badge": "🔥 Hook CTR Cao",
      "title": "Tiêu đề phương án 1 chứa tên SP + hook tò mò + emoji",
      "description": "Mô tả phương án 1 đánh trúng tâm lý tò mò (KHÔNG ghi câu link ở bình luận/comment)",
      "hashtags": ["tag_san_pham_1", "tag_san_pham_2", "tag_ngach_1", "tag_ngach_2", "shorts", "reels", "trending"]
    }},
    {{
      "id": 2,
      "style": "Nỗi Đau & Lợi Ích (Tối Ưu Chuyển Đổi Đơn Hàng)",
      "badge": "💰 Tăng Chuyển Đổi",
      "title": "Tiêu đề phương án 2 nêu giải pháp + tên SP + lợi ích vượt trội",
      "description": "Mô tả phương án 2 nêu ưu điểm giải quyết nỗi đau (KHÔNG ghi câu link ở bình luận/comment)",
      "hashtags": ["tag_san_pham_1", "tag_san_pham_2", "tag_ngach_1", "tag_ngach_2", "shorts", "reels", "review"]
    }},
    {{
      "id": 3,
      "style": "Chuẩn SEO Search (Tối Ưu Đề Xuất Lâu Dài)",
      "badge": "🔍 Chuẩn SEO Đề Xuất",
      "title": "Tiêu đề phương án 3 chuẩn từ khóa tìm kiếm YouTube/Facebook Search",
      "description": "Mô tả phương án 3 giàu từ khóa ngữ cảnh (KHÔNG ghi câu link ở bình luận/comment)",
      "hashtags": ["tag_san_pham_1", "tag_san_pham_2", "tag_ngach_1", "tag_ngach_2", "shorts", "reels", "seotop"]
    }}
  ],
  "thumbnail_design": {{
    "visual_description": "Hyper-realistic vertical 9:16 commercial advertising illustration showing the idealized benefit scene..., no text, no letters, no watermark",
    "text_overlay_config": {{
      "headline": "ĐỪNG MUA VỘI!",
      "sub_highlight": "TEST THẬT TẠI NHÀ",
      "position": "upper_30",
      "font_style": "Condensed Black",
      "text_color": "#FFE600",
      "outline_color": "#000000",
      "badge_text": "REVIEW",
      "badge_color": "#EF4444",
      "arrow_enabled": true,
      "arrow_target_x_pct": 0.48,
      "arrow_target_y_pct": 0.56
    }}
  }}
}}"""

        # Ưu tiên các model flash ổn định cao & khả dụng trên khóa API hiện tại
        video_models_to_try = [
            "gemini-3-flash-preview",   # Flash thế hệ 3 đa phương thức ổn định
            "gemini-3.5-flash-lite",    # Siêu tốc
            "gemini-3.1-flash-lite",    # Dự phòng nhẹ
            "gemini-flash-lite-latest", # Dự phòng Lite GA
            "gemini-3.8-flash",
            "gemini-3.6-flash",
            "gemini-3.5-flash",
        ]
        response = None
        last_api_err = None
        aborted_midway = False
        tried_api_keys = set()
        try:
            for _key_round in range(4):
                tried_api_keys.add(api_key)
                if _key_round > 0:
                    print(f"🔄 [Gemini Auto-Rotate] Đang upload lại video sang Key dự phòng (vòng {_key_round + 1})...")
                    client = genai.Client(api_key=api_key)
                    video_file = client.files.upload(
                        file=upload_target,
                        config=types.UploadFileConfig(
                            mime_type=guessed_type,
                            display_name=f"review_video_{int(_time.time())}"
                        )
                    )
                    _ps2 = _time.time()
                    while video_file.state.name == "PROCESSING":
                        if _time.time() - _ps2 > 90 or _FULL_AUTO_ABORT_GENERATION != my_abort_gen:
                            aborted_midway = True
                            break
                        _time.sleep(3)
                        video_file = client.files.get(name=video_file.name)
                    if aborted_midway or video_file.state.name == "FAILED":
                        break

                for v_model in video_models_to_try:
                    if _FULL_AUTO_ABORT_GENERATION != my_abort_gen or (time.time() - _GEMINI_429_STOP_TS) < 20.0:
                        aborted_midway = True
                        break
                    for attempt in range(2):
                        if _FULL_AUTO_ABORT_GENERATION != my_abort_gen or (time.time() - _GEMINI_429_STOP_TS) < 20.0:
                            aborted_midway = True
                            break
                        try:
                            print(f"🤖 Đang phân tích video chuẩn SEO bằng {v_model} (lần {attempt + 1})...")
                            response = client.models.generate_content(
                                model=v_model,
                                contents=[video_file, prompt]
                            )
                            if response and (response.text or "").strip():
                                print(f"✅ Model {v_model} phân tích video thành công!")
                                try:
                                    from gemini_quota_monitor import record_gemini_usage
                                    record_gemini_usage(api_key, v_model, f"Phân tích SEO ({b_name})")
                                except Exception:
                                    pass
                                break
                        except Exception as me:
                            err_s = str(me)
                            last_api_err = me
                            print(f"⚠️ {v_model} (lần {attempt + 1}) gặp lỗi: {err_s}")
                            if _FULL_AUTO_ABORT_GENERATION != my_abort_gen:
                                aborted_midway = True
                                break
                            # Nếu hết hạn mức NGÀY (GenerateRequestsPerDay / per day limit exceeded) thì không lãng phí ngủ 2s thử lại cùng model
                            is_daily_429 = ("GenerateRequestsPerDay" in err_s) or ("per day limit exceeded" in err_s.lower())
                            if is_daily_429:
                                break
                            # Nếu là 503 (quá tải) hoặc 429 ngắn hạn (RPM) thì đợi 2 giây thử lại 1 lần
                            if ("503" in err_s or "UNAVAILABLE" in err_s or "429" in err_s or "RESOURCE_EXHAUSTED" in err_s) and attempt == 0:
                                _time.sleep(2)
                            else:
                                break
                    if aborted_midway or (response and (response.text or "").strip()):
                        break

                if aborted_midway or (response and (response.text or "").strip()):
                    break

                # Nếu key hiện tại hết hạn mức 429 -> tự xoay sang key dự phòng trong kho và chạy tiếp ngay
                raw_round_err = str(last_api_err or "")
                if ("429" in raw_round_err or "RESOURCE_EXHAUSTED" in raw_round_err) and os.path.exists(upload_target):
                    try:
                        client.files.delete(name=video_file.name)
                    except Exception:
                        pass
                    rotated_next = None
                    try:
                        from gemini_quota_monitor import record_gemini_429
                        r429 = record_gemini_429(api_key, "gemini-flash-lite-latest", f"Phân tích SEO ({b_name})", raw_round_err, notify=False)
                        rotated_next = r429.get("rotated_key")
                    except Exception:
                        rotated_next = None
                    if rotated_next and rotated_next not in tried_api_keys:
                        api_key = rotated_next
                        continue
                break
        finally:
            if temp_target_path and os.path.exists(temp_target_path):
                try:
                    os.remove(temp_target_path)
                except Exception:
                    pass

        if aborted_midway:
            try:
                client.files.delete(name=video_file.name)
            except Exception:
                pass
            is_q_stop = (time.time() - _GEMINI_429_STOP_TS) < 30.0
            return jsonify({
                "success": False,
                "aborted": True,
                "quota_exhausted": is_q_stop,
                "brand_key": brand_key,
                "brand_name": b_name,
                "video_path": video_path,
                "video_name": v_name,
                "message": (
                    "🛑 Hệ thống đã dừng toàn bộ do hết quota Gemini (429 RESOURCE_EXHAUSTED). Vui lòng lấy Gemini API Key mới!"
                    if is_q_stop else
                    "🛑 Đã dừng phân tích AI ngay lập tức theo lệnh hủy của người dùng."
                )
            }), (429 if is_q_stop else 499)

        if not response or not (response.text or "").strip():
            raw_err_s = str(last_api_err)
            if "429" in raw_err_s or "RESOURCE_EXHAUSTED" in raw_err_s:
                try:
                    client.files.delete(name=video_file.name)
                except Exception:
                    pass
                _trigger_gemini_429_global_stop(b_name, raw_err_s)
                return jsonify({
                    "success": False,
                    "quota_exhausted": True,
                    "error_code": "GEMINI_429_RESOURCE_EXHAUSTED",
                    "brand_key": brand_key,
                    "brand_name": b_name,
                    "video_path": video_path,
                    "video_name": v_name,
                    "message": f"🛑 Hết hạn mức TẤT CẢ Gemini API Key trong kho (429 RESOURCE_EXHAUSTED) tại kênh [{b_name}]! Hệ thống đã dừng toàn bộ tiến trình & thông báo về máy — vui lòng thêm Gemini API Key mới hoặc đợi key cũ hồi!"
                }), 429
            elif "503" in raw_err_s or "UNAVAILABLE" in raw_err_s:
                clean_msg = "Máy chủ Gemini đang quá tải tạm thời (503 UNAVAILABLE). Hệ thống đã tự động thử các model dự phòng nhưng chưa được. Vui lòng bấm 'Thử lại kênh này' sau 5-10 giây."
            else:
                clean_msg = f"Không nhận được phản hồi từ AI ({raw_err_s[:150]})"
            raise Exception(clean_msg)

        result_text = (response.text or "").strip()
        # Clean markdown code block nếu có
        if result_text.startswith("```"):
            result_text = re.sub(r'^```\w*\n?', '', result_text)
            result_text = re.sub(r'\n?```$', '', result_text)

        json_match = re.search(r'\{[\s\S]*\}', result_text)
        if json_match:
            result_text = json_match.group(0)

        result = json.loads(result_text)

        # Cleanup Gemini file
        try:
            client.files.delete(name=video_file.name)
        except Exception:
            pass

        # Trích xuất danh sách sản phẩm nhận diện được trong video
        raw_products = result.get("detected_products") or []
        detected_products = []
        matched_affiliate_products = []

        if isinstance(raw_products, list):
            for p in raw_products:
                p_name = ""
                p_matched = False
                p_matched_idx = None
                p_matched_name = ""
                p_score = 0
                p_reason = ""

                if isinstance(p, dict):
                    p_name = (p.get("name") or "").strip()
                    p_matched = bool(p.get("matched"))
                    p_matched_idx = p.get("matched_index")
                    p_matched_name = (p.get("matched_name") or "").strip()
                    p_score = int(p.get("score") or 0)
                    p_reason = (p.get("match_reason") or "").strip()
                elif isinstance(p, str) and p.strip():
                    p_name = p.strip()

                if not p_name:
                    continue

                detected_products.append(p_name)

                # 1. Thử lấy trực tiếp từ matched_index mà Gemini đã đối soát (kèm kiểm tra Category Guard chống AI ghép nhầm danh mục)
                matched_item = None
                _cat_guard_rejected_reason = ""
                if p_matched:
                    if p_matched_idx is not None:
                        try:
                            idx_int = int(p_matched_idx)
                            if idx_int in catalog_index_map:
                                matched_item = catalog_index_map[idx_int]
                        except (ValueError, TypeError):
                            pass

                    if not matched_item and p_matched_name:
                        for item in channel_catalog_items.values():
                            if item.get("name", "").strip().lower() == p_matched_name.strip().lower():
                                matched_item = item
                                break

                    # Kiểm tra Category Guard: chặn ngay nếu AI ghép nhầm chủng loại (vd: DJI Mini 4 Pro -> Ốp iPad, Tai nghe -> Nón lông)
                    if matched_item:
                        try:
                            if AFFILIATE_ROOT not in sys.path:
                                sys.path.append(AFFILIATE_ROOT)
                            from link_tracker_sync import detect_product_category
                            _q_cat = detect_product_category(p_name)
                            _t_cat = detect_product_category(matched_item.get("name", ""))
                            if _q_cat and _t_cat and _q_cat != _t_cat:
                                _cat_guard_rejected_reason = f"Chặn ghép nhầm danh mục ({_q_cat} ≠ {_t_cat}): '{p_name}' ≠ '{matched_item.get('name', '')[:40]}'"
                                print(f"🛡️ [Category Guard] {_cat_guard_rejected_reason}")
                                matched_item = None
                        except Exception:
                            pass

                if matched_item and (p_score == 0 or p_score >= 75):
                    short_links = sorted(list(matched_item.get("short_links", set())))
                    primary_short = short_links[0] if short_links else ""
                    orig_url = matched_item.get("orig_url", "")
                    tag_links = short_links if short_links else ([orig_url] if orig_url else [])

                    matched_affiliate_products.append({
                        "detected_name": p_name,
                        "matched": True,
                        "matched_name": matched_item.get("name", p_matched_name),
                        "score": p_score or 90,
                        "match_reason": p_reason,
                        "orig_url": orig_url,
                        "short_url": primary_short,
                        "all_short_urls": short_links,
                        "status": matched_item.get("status", "✅ Đã có link rút gọn" if short_links else "⚠️ Chưa có link rút gọn"),
                        "tag_links": tag_links,
                        "primary_link": primary_short or orig_url,
                        "brand_key": brand_key,
                        "channel_folder": channel_folder
                    })
                else:
                    # Nếu Gemini ĐÃ đánh giá là dict với matched=False (sau khi xem toàn bộ kho kênh) -> TÔN TRỌNG quyết định đó,
                    # KHÔNG ghi đè bằng fallback ghép từ yếu (tránh 'Tai nghe không dây' -> 'Nón lông dưới không độ C')!
                    _ai_explicitly_unmatched = isinstance(p, dict) and ("matched" in p) and (not bool(p.get("matched")))
                    fb_item = None
                    if not _ai_explicitly_unmatched and not _cat_guard_rejected_reason:
                        fb_matches = find_best_matching_products([p_name], brand_key=brand_key, min_score=80)
                        if fb_matches and fb_matches[0].get("matched") and int(fb_matches[0].get("score") or 0) >= 80:
                            fb_item = fb_matches[0]
                    if fb_item:
                        matched_affiliate_products.append(fb_item)
                    else:
                        matched_affiliate_products.append({
                            "detected_name": p_name,
                            "matched": False,
                            "matched_name": "",
                            "score": 0,
                            "match_reason": _cat_guard_rejected_reason or p_reason or "Chưa có trong danh sách link đã đăng của kênh",
                            "orig_url": "",
                            "short_url": "",
                            "all_short_urls": [],
                            "status": "Chưa có trong danh sách",
                            "tag_links": [],
                            "primary_link": "",
                            "brand_key": brand_key,
                            "channel_folder": channel_folder
                        })
        elif isinstance(raw_products, str) and raw_products.strip():
            for x in raw_products.split(","):
                x_clean = x.strip()
                if x_clean:
                    detected_products.append(x_clean)
            matched_affiliate_products = find_best_matching_products(detected_products, brand_key=brand_key, min_score=80)

        # Chuẩn hóa danh sách options để luôn có 3 phương án hợp lệ
        raw_options = result.get("options")
        options = []
        if isinstance(raw_options, list) and len(raw_options) > 0:
            options = raw_options
        else:
            # Fallback nếu Gemini chỉ trả về dạng đơn
            options = [
                {
                    "id": 1,
                    "style": "Hook & Tò Mò (Tối Ưu CTR Shorts/Reels)",
                    "badge": "🔥 Hook CTR Cao",
                    "title": result.get("title", ""),
                    "description": result.get("description", ""),
                    "hashtags": result.get("hashtags", [])
                }
            ]

        # Đảm bảo mỗi option có đầy đủ các trường chuẩn
        badge_defaults = ["🔥 Hook CTR Cao", "💰 Tăng Chuyển Đổi", "🔍 Chuẩn SEO Đề Xuất"]
        style_defaults = [
            "Hook & Tò Mò (Tối Ưu CTR Shorts/Reels)",
            "Nỗi Đau & Lợi Ích (Tối Ưu Chuyển Đổi Đơn Hàng)",
            "Chuẩn SEO Search (Tối Ưu Đề Xuất Lâu Dài)"
        ]
        for idx, opt in enumerate(options, 1):
            if not opt.get("id"):
                opt["id"] = idx
            if not opt.get("style"):
                opt["style"] = style_defaults[idx - 1] if idx <= len(style_defaults) else f"Phương án {idx}"
            if not opt.get("badge"):
                opt["badge"] = badge_defaults[idx - 1] if idx <= len(badge_defaults) else "✨ Tối Ưu SEO"
            if not opt.get("title"):
                opt["title"] = result.get("title", "")
            if not opt.get("description"):
                opt["description"] = result.get("description", "")
            if not opt.get("hashtags"):
                opt["hashtags"] = result.get("hashtags", [])

        default_opt = options[0]
        try:
            print(f"✅ Phân tích video thành công ({len(detected_products)} sản phẩm, {len(options)} phương án A/B): {default_opt.get('title', '?')}")
            matched_count = sum(1 for m in matched_affiliate_products if m.get("matched"))
            print(f"🎯 Đã khớp {matched_count}/{len(detected_products)} sản phẩm từ kho cho kênh [{b_name}]")
        except Exception:
            pass

        thumbnail_design = result.get("thumbnail_design") if isinstance(result.get("thumbnail_design"), dict) else {}
        thumb_path = ""
        thumb_generated = False
        thumb_quota_blocked = False
        thumb_message = ""
        thumb_model = ""
        if thumbnail_design.get("visual_description") and target_save_dir and os.path.exists(target_save_dir):
            try:
                thumb_res = generate_and_save_thumbnail(
                    video_path=video_path,
                    target_dir=target_save_dir,
                    thumbnail_design=thumbnail_design,
                    api_key=api_key,
                    filename="thumb.jpg",
                )
                if thumb_res.get("success") and thumb_res.get("thumb_path"):
                    thumb_path = thumb_res["thumb_path"]
                    thumb_generated = True
                    thumb_model = thumb_res.get("model", "")
                    thumb_message = f"✅ Đã vẽ và lưu Thumbnail AI 9:16 tại: {thumb_path}"
                    print(f"🖼️ {thumb_message}")
                else:
                    thumb_quota_blocked = bool(thumb_res.get("quota_blocked"))
                    thumb_message = thumb_res.get("error") or "Không tạo được ảnh thumbnail AI."
                    print(f"ℹ️ Thumbnail AI: {thumb_message}")
            except Exception as _eth:
                thumb_message = f"Lỗi tạo thumbnail AI: {_eth}"
                print(f"⚠️ {thumb_message}")

        # Tự động lưu nháp vào file backend để khi F5/reload trang không bị mất
        if brand_key:
            try:
                cur_drafts = load_channel_drafts()
                b_draft = cur_drafts.get(brand_key, {})
                b_draft.update({
                    "video": edited_video_path or video_path,
                    "excel": excel_path,
                    "options": options,
                    "aiOptions": options,
                    "aiSelectedIdx": 0,
                    "aiBoxVisible": True,
                    "detected_products": detected_products,
                    "aiDetectedProducts": detected_products,
                    "matched_affiliate_products": matched_affiliate_products,
                    "aiProductsBoxVisible": True,
                    "title": default_opt.get("title", ""),
                    "caption": default_opt.get("description", ""),
                    "tags": default_opt.get("hashtags", []),
                    "thumbnail_design": thumbnail_design,
                    "aiBadgeTitle": True,
                    "aiBadgeCaption": True,
                    "savedAt": int(time.time() * 1000)
                })
                if thumb_path:
                    b_draft["thumb"] = thumb_path
                cur_drafts[brand_key] = b_draft
                save_channel_drafts(cur_drafts)
            except Exception as se:
                print(f"⚠️ Lỗi lưu nháp video cho {brand_key}: {se}")

        # Tự động lưu file ai_metadata.json trực tiếp vào thư mục chứa video
        try:
            vid_dir = target_save_dir or os.path.dirname(video_path)
            if vid_dir and os.path.exists(vid_dir):
                meta_file = os.path.join(vid_dir, "ai_metadata.json")
                meta_payload = {
                    "video_path": edited_video_path or video_path,
                    "analysis_video_path": video_path,
                    "title": default_opt.get("title", ""),
                    "caption": default_opt.get("description", ""),
                    "tags": default_opt.get("hashtags", []),
                    "options": options,
                    "detected_products": detected_products,
                    "matched_affiliate_products": matched_affiliate_products,
                    "thumbnail_design": thumbnail_design,
                    "thumb_path": thumb_path,
                    "thumbnail_generated": thumb_generated,
                    "thumbnail_quota_blocked": thumb_quota_blocked,
                    "thumbnail_message": thumb_message,
                    "saved_at": int(time.time() * 1000)
                }
                with open(meta_file, "w", encoding="utf-8") as mf:
                    json.dump(meta_payload, mf, ensure_ascii=False, indent=2)
                print(f"💾 Đã lưu ai_metadata.json vào thư mục video: {meta_file}")
        except Exception as e_meta:
            print(f"⚠️ Lỗi lưu ai_metadata.json: {e_meta}")

        try:
            _b_noti = brand_name or brand_key or "Kênh Affiliate"
            _v_noti = os.path.basename(edited_video_path or video_path or "")
            _t_noti = str((default_opt or {}).get("title") or "").strip()
            _n_opts = len(options or [])
            _n_prods = len(detected_products or [])
            _body_parts = []
            if _v_noti:
                _body_parts.append(_v_noti)
            if _t_noti:
                _body_parts.append(_t_noti)
            else:
                _body_parts.append(f"Đã tạo {_n_opts} phương án • {_n_prods} sản phẩm")
            send_mac_desktop_notification(
                title=f"✨ Gemini Gen xong: {_b_noti}",
                body="\n".join(_body_parts),
                sound="Glass",
            )
        except Exception:
            pass

        fallback_csv_info = None
        if not (detected_products or []) and brand_key and target_save_dir and not _is_brand_skip_shopee(brand_key):
            try:
                _fb_res = _copy_latest_published_csv_to_video_folder(brand_key, target_save_dir)
                if _fb_res.get("success"):
                    fallback_csv_info = _fb_res
                    print(f"  ♻️ [Analyze Video] {_fb_res.get('message')}")
            except Exception as _e_afb:
                print(f"  ⚠️ [Analyze Video] Lỗi tự copy CSV fallback: {_e_afb}")

        return jsonify({
            "success": True,
            "options": options,
            "detected_products": detected_products,
            "matched_affiliate_products": matched_affiliate_products,
            "fallback_csv_info": fallback_csv_info,
            "title": default_opt.get("title", ""),
            "description": default_opt.get("description", ""),
            "hashtags": default_opt.get("hashtags", []),
            "thumbnail_design": thumbnail_design,
            "thumbnail_generated": thumb_generated,
            "thumbnail_quota_blocked": thumb_quota_blocked,
            "thumbnail_path": thumb_path,
            "thumbnail_message": thumb_message,
            "thumbnail_model": thumb_model
        })

    except ImportError:
        v_name = os.path.basename(video_path) if video_path else "Chưa chọn file"
        b_name = brand_name or brand_key or "Kênh không xác định"
        return jsonify({
            "success": False,
            "brand_key": brand_key,
            "brand_name": b_name,
            "video_path": video_path,
            "video_name": v_name,
            "message": f"Kênh [{b_name}] - Chưa cài thư viện google-genai. Chạy: python -m pip install google-genai"
        }), 500
    except json.JSONDecodeError as e:
        v_name = os.path.basename(video_path) if video_path else "Chưa chọn file"
        b_name = brand_name or brand_key or "Kênh không xác định"
        return jsonify({
            "success": False,
            "brand_key": brand_key,
            "brand_name": b_name,
            "video_path": video_path,
            "video_name": v_name,
            "message": f"Kênh [{b_name}] - Video '{v_name}': Gemini trả về định dạng JSON không hợp lệ ({str(e)})"
        }), 500
    except Exception as e:
        import traceback
        traceback.print_exc()
        v_name = os.path.basename(video_path) if video_path else "Chưa chọn file"
        b_name = brand_name or brand_key or "Kênh không xác định"
        clean_err = str(e)
        return jsonify({
            "success": False,
            "brand_key": brand_key,
            "brand_name": b_name,
            "video_path": video_path,
            "video_name": v_name,
            "message": f"Kênh [{b_name}] - Video '{v_name}': {clean_err}"
        }), 500


@app.route("/api/generate_thumbnail", methods=["POST"])
def api_generate_thumbnail():
    """Tạo/vẽ lại Thumbnail AI 9:16 từ prompt thiết kế đã phân tích và lưu thẳng vào thư mục chứa video."""
    try:
        data = request.get_json(silent=True) or {}
        brand_key = (data.get("brand_key") or "").strip()
        edited_video_path = (data.get("video_path") or "").strip()
        video_goc_path = (data.get("video_goc_path") or "").strip()
        src_video = video_goc_path if (video_goc_path and os.path.exists(video_goc_path)) else edited_video_path
        target_dir = (
            os.path.dirname(edited_video_path)
            if (edited_video_path and os.path.exists(edited_video_path))
            else (os.path.dirname(src_video) if src_video else "")
        )
        if not target_dir or not os.path.exists(target_dir):
            return jsonify({"success": False, "message": "Chưa chọn file video hợp lệ trên máy tính."}), 400

        design = data.get("thumbnail_design") if isinstance(data.get("thumbnail_design"), dict) else {}
        meta_file = os.path.join(target_dir, "ai_metadata.json")
        meta_data = {}
        if os.path.exists(meta_file):
            try:
                with open(meta_file, "r", encoding="utf-8") as mf:
                    meta_data = json.load(mf) or {}
            except Exception:
                meta_data = {}
        if not design and isinstance(meta_data.get("thumbnail_design"), dict):
            design = meta_data["thumbnail_design"]
        if not design.get("visual_description"):
            return jsonify({
                "success": False,
                "message": "Video này chưa có Prompt Art Director (thumbnail_design). Hãy bấm 'Gemini: Phân Tích Video' trước."
            }), 400

        try:
            from post1.thumbnail_generator import generate_and_save_thumbnail
        except ImportError:
            from thumbnail_generator import generate_and_save_thumbnail

        api_key = get_gemini_api_key()
        res = generate_and_save_thumbnail(
            video_path=src_video,
            target_dir=target_dir,
            thumbnail_design=design,
            api_key=api_key,
            filename="thumb.jpg",
        )
        if res.get("success") and res.get("thumb_path"):
            tpath = res["thumb_path"]
            meta_data["thumb_path"] = tpath
            meta_data["thumbnail_generated"] = True
            meta_data["thumbnail_quota_blocked"] = False
            meta_data["thumbnail_message"] = f"Đã vẽ và lưu Thumbnail 9:16 ({os.path.basename(tpath)})"
            try:
                with open(meta_file, "w", encoding="utf-8") as mf:
                    json.dump(meta_data, mf, ensure_ascii=False, indent=2)
            except Exception:
                pass
            if brand_key:
                try:
                    cur_drafts = load_channel_drafts()
                    if brand_key in cur_drafts:
                        cur_drafts[brand_key]["thumb"] = tpath
                        save_channel_drafts(cur_drafts)
                except Exception:
                    pass
            return jsonify({
                "success": True,
                "thumbnail_generated": True,
                "thumbnail_path": tpath,
                "thumbnail_model": res.get("model", ""),
                "thumbnail_design": design,
                "thumbnail_message": f"✅ Đã lưu Thumbnail AI 9:16 tại: {tpath}"
            })
        return jsonify({
            "success": False,
            "thumbnail_generated": False,
            "thumbnail_quota_blocked": bool(res.get("quota_blocked")),
            "thumbnail_design": design,
            "message": res.get("error") or "Không thể tạo thumbnail AI."
        }), (429 if res.get("quota_blocked") else 500)
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi tạo Thumbnail AI: {e}"}), 500


@app.route("/api/match_affiliate_product", methods=["POST"])















def match_affiliate_product():















    """















    API tìm kiếm link affiliate phù hợp từ kho cho sản phẩm hoặc danh sách sản phẩm do AI phát hiện.















    """















    data = request.json or {}















    brand_key = (data.get("brand_key") or "").strip()















    detected_products = data.get("detected_products") or []
    detected_products = [str(p).strip() for p in detected_products if str(p).strip()]















    query = (data.get("query") or "").strip()















    if query and not detected_products:















        detected_products = [query]































    if not detected_products:















        return jsonify({"success": False, "message": "Chưa có tên sản phẩm cần tìm link", "matches": []}), 400































    try:















        matches = find_best_matching_products(detected_products, brand_key=brand_key, min_score=45)















        return jsonify({















            "success": True,















            "matches": matches,















            "count": len(matches)















        })















    except Exception as e:















        return jsonify({"success": False, "message": f"Lỗi tìm kiếm link: {str(e)}", "matches": []}), 500































































# ─────────────────────────────────────────────────────────────















# CHANNEL DRAFTS PERSISTENCE (LƯU & KHÔI PHỤC KHI F5/RELOAD)















# ─────────────────────────────────────────────────────────────















DRAFTS_FILE = os.path.join(BASE_DIR, "channel_drafts.json")































def load_channel_drafts() -> dict:















    try:















        if os.path.exists(DRAFTS_FILE):















            with open(DRAFTS_FILE, "r", encoding="utf-8") as f:















                return json.load(f)















    except Exception as e:















        print(f"⚠️ Lỗi đọc channel_drafts.json: {e}")















    return {}































def save_channel_drafts(drafts: dict):







    try:







        safe_json_write(DRAFTS_FILE, drafts)







    except Exception as e:







        print(f"⚠️ Lỗi ghi channel_drafts.json: {e}")















CHANNEL_PLATFORMS_FILE = os.path.join(BASE_DIR, "channel_platforms.json")















def load_channel_platforms():







    if os.path.exists(CHANNEL_PLATFORMS_FILE):







        try:







            with open(CHANNEL_PLATFORMS_FILE, "r", encoding="utf-8") as f:







                return json.load(f)







        except Exception:







            pass







    return {}















def save_channel_platforms(data):







    try:







        with open(CHANNEL_PLATFORMS_FILE, "w", encoding="utf-8") as f:







            json.dump(data, f, ensure_ascii=False, indent=2)







    except Exception:







        pass















@app.route("/api/channel_platforms", methods=["GET"])







def get_channel_platforms():







    """Lấy cấu hình nền tảng đã lưu của 10 kênh."""







    return jsonify({"success": True, "platforms": load_channel_platforms()})















@app.route("/api/channel_platforms", methods=["POST"])







def set_channel_platforms():







    """Lưu cấu hình nền tảng của kênh (giữ nguyên kể cả khi reload hoặc xóa data)."""







    req = request.get_json(silent=True) or {}







    brand_key = req.get("brand_key")







    plats = req.get("platforms")







    if brand_key and isinstance(plats, list):







        data = load_channel_platforms()







        data[brand_key] = plats







        save_channel_platforms(data)







    return jsonify({"success": True})















# =========================================================================



# THREADS UPLOAD MODE (API vs ADSPOWER)



# =========================================================================



PLATFORM_UPLOAD_MODES_FILE = os.path.join(BASE_DIR, "platform_upload_modes.json")
THREADS_UPLOAD_MODE_FILE = os.path.join(BASE_DIR, "threads_upload_mode.json")
CHANNEL_PLATFORM_MODES_FILE = os.path.join(BASE_DIR, "channel_platform_modes.json")

def _resolve_pinterest_task_link(products=None, comments_pin=None, comments_fallback=None, video_path=""):
    """Resolve Pinterest destination affiliate link via pinterest_adspower_uploader."""
    try:
        try:
            from post1.pinterest_adspower_uploader import resolve_pinterest_affiliate_link
        except ImportError:
            from pinterest_adspower_uploader import resolve_pinterest_affiliate_link
        return resolve_pinterest_affiliate_link(
            comments=(comments_pin or comments_fallback or []),
            products=products,
            video_path=video_path or "",
        )
    except Exception:
        return ""


DEFAULT_PLATFORM_MODES = {
    "facebook": "api",
    "instagram": "api",
    "youtube": "api",
    "threads": "adspower",
    "pinterest": "adspower"
}

def load_platform_upload_modes():
    modes = dict(DEFAULT_PLATFORM_MODES)
    if os.path.exists(PLATFORM_UPLOAD_MODES_FILE):
        try:
            with open(PLATFORM_UPLOAD_MODES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    modes.update(data)
        except Exception:
            pass
    if os.path.exists(THREADS_UPLOAD_MODE_FILE):
        try:
            with open(THREADS_UPLOAD_MODE_FILE, "r", encoding="utf-8") as f:
                t_data = json.load(f)
                if isinstance(t_data, dict) and "mode" in t_data:
                    modes["threads"] = t_data["mode"]
        except Exception:
            pass
    return modes

ALL_MODE_PLATFORMS = ["facebook", "instagram", "youtube", "threads", "tiktok", "zalo", "pinterest"]
ZALO_NATIVE_DEFAULT_CHANNELS = {"review_that_viec_that", "noi_that_dung_that", "dung_roi_moi_noi"}

def _normalize_platform_mode_value(plat: str, raw_mode: str) -> str:
    m = str(raw_mode or "").lower().strip()
    if plat == "pinterest":
        return "adspower"
    if m == "adspower":
        return "adspower"
    if m in ("native", "local", "mac", "default"):
        return "native"
    if plat in ("tiktok", "zalo") and m != "adspower":
        return "native" if m else ("adspower" if plat == "tiktok" else "native")
    return "api"

def load_channel_platform_modes():
    ch_modes = {p: {} for p in ALL_MODE_PLATFORMS}
    if os.path.exists(CHANNEL_PLATFORM_MODES_FILE):
        try:
            with open(CHANNEL_PLATFORM_MODES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    for p in ALL_MODE_PLATFORMS:
                        if isinstance(data.get(p), dict):
                            for bk, m in data[p].items():
                                ch_modes[p][str(bk).strip()] = _normalize_platform_mode_value(p, m)
        except Exception:
            pass
    return ch_modes

def save_channel_platform_modes(ch_modes_update: dict):
    try:
        current = load_channel_platform_modes()
        for p in ALL_MODE_PLATFORMS:
            if isinstance(ch_modes_update.get(p), dict):
                for bk, m in ch_modes_update[p].items():
                    current[p][str(bk).strip()] = _normalize_platform_mode_value(p, m)
        with open(CHANNEL_PLATFORM_MODES_FILE, "w", encoding="utf-8") as f:
            json.dump(current, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"⚠️ Lỗi lưu channel_platform_modes: {e}")

IG_REELS_LINK_MODE_FILE = os.path.join(BASE_DIR, "ig_reels_link_mode.json")
IG_REELS_LINK_MODES = ("no_comment", "link_in_caption", "comment_link")

def get_ig_reels_link_mode() -> str:
    try:
        if os.path.exists(IG_REELS_LINK_MODE_FILE):
            with open(IG_REELS_LINK_MODE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            m = str((data or {}).get("mode") or "").strip()
            if m in IG_REELS_LINK_MODES:
                return m
    except Exception:
        pass
    return "no_comment"

def set_ig_reels_link_mode(mode: str) -> str:
    m = str(mode or "").strip()
    if m not in IG_REELS_LINK_MODES:
        m = "no_comment"
    try:
        with open(IG_REELS_LINK_MODE_FILE, "w", encoding="utf-8") as f:
            json.dump({"mode": m}, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"⚠️ Lỗi lưu ig_reels_link_mode: {e}")
    return m

def apply_ig_reels_link_mode(caption_text, comments_ig, comments_fallback=None):
    """Áp dụng tùy chọn Instagram Reels (no_comment / link_in_caption / comment_link) và luôn giữ caption."""
    mode = get_ig_reels_link_mode()
    raw_cmts = comments_ig or comments_fallback or []
    ig_caption = caption_text or ""
    ig_cmts_out = []
    if mode == "link_in_caption" and raw_cmts:
        links_txt = "\n".join(str(c).strip() for c in raw_cmts if str(c).strip())
        if links_txt:
            ig_caption = f"{ig_caption}\n\n{links_txt}" if ig_caption.strip() else links_txt
    elif mode == "comment_link":
        ig_cmts_out = list(raw_cmts)
    return ig_caption, ig_cmts_out

@app.route("/api/ig_reels_link_mode", methods=["GET", "POST"])
def api_ig_reels_link_mode():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        m = set_ig_reels_link_mode(data.get("mode"))
        return jsonify({"success": True, "mode": m})
    return jsonify({"success": True, "mode": get_ig_reels_link_mode()})


ADSPOWER_EXEC_SETTINGS_FILE = os.path.join(BASE_DIR, "data", "adspower_exec_settings.json")


def get_adspower_exec_settings():
    defaults = {"max_concurrent_profiles": 4, "auto_retry_rounds": 2}
    try:
        if os.path.exists(ADSPOWER_EXEC_SETTINGS_FILE):
            with open(ADSPOWER_EXEC_SETTINGS_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f) or {}
            mcp = max(1, min(20, int(raw.get("max_concurrent_profiles", 4))))
            arr = max(0, min(5, int(raw.get("auto_retry_rounds", 2))))
            return {"max_concurrent_profiles": mcp, "auto_retry_rounds": arr}
    except Exception:
        pass
    return defaults


def set_adspower_exec_settings(max_concurrent_profiles=None, auto_retry_rounds=None):
    cur = get_adspower_exec_settings()
    if max_concurrent_profiles is not None:
        try:
            cur["max_concurrent_profiles"] = max(1, min(20, int(max_concurrent_profiles)))
        except Exception:
            pass
    if auto_retry_rounds is not None:
        try:
            cur["auto_retry_rounds"] = max(0, min(5, int(auto_retry_rounds)))
        except Exception:
            pass
    try:
        os.makedirs(os.path.dirname(ADSPOWER_EXEC_SETTINGS_FILE), exist_ok=True)
        with open(ADSPOWER_EXEC_SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(cur, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    # Đồng bộ ngay giới hạn luồng sang Windows Worker nếu đang online
    try:
        from remote_bridge import WINDOWS_BASE_URL
        requests.post(
            f"{WINDOWS_BASE_URL}/api/worker_settings",
            json={"max_concurrent_profiles": cur["max_concurrent_profiles"]},
            timeout=2.0,
        )
    except Exception:
        pass
    return cur


@app.route("/api/adspower_execution_settings", methods=["GET", "POST"])
def api_adspower_execution_settings():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        cfg = set_adspower_exec_settings(
            max_concurrent_profiles=data.get("max_concurrent_profiles"),
            auto_retry_rounds=data.get("auto_retry_rounds"),
        )
        return jsonify({"success": True, **cfg})
    return jsonify({"success": True, **get_adspower_exec_settings()})


# ═══════════════════════════════════════════════════════════════════════════
# GOOGLE DRIVE UPLOADER (ĐẨY VIDEO ĐÃ ĐĂNG LÊN DRIVE THEO KÊNH / HÀNG LOẠT)
# ═══════════════════════════════════════════════════════════════════════════
@app.route("/api/gdrive/channels-summary", methods=["GET"])
def api_gdrive_channels_summary():
    try:
        from gdrive_video_uploader import get_channels_drive_summary, get_drive_auth_status, get_selected_drive_folder
        source_type = (request.args.get("source_type") or "published").strip().lower()
        brands = load_brands()
        items = get_channels_drive_summary(brands, source_type=source_type)
        redir = request.host_url.rstrip("/") + "/api/gdrive/oauth-callback"
        auth = get_drive_auth_status(redirect_uri=redir)
        sel = get_selected_drive_folder()
        return jsonify({
            "success": True,
            "source_type": "douyin" if source_type == "douyin" else "published",
            "channels": items,
            "selected_folder": sel,
            "drive_url": sel["url"],
            "auth": auth,
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/gdrive/folders", methods=["GET"])
def api_gdrive_folders_list():
    try:
        from gdrive_video_uploader import list_drive_root_folders
        return jsonify(list_drive_root_folders())
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/gdrive/folders/select", methods=["POST"])
def api_gdrive_folders_select():
    try:
        from gdrive_video_uploader import set_selected_drive_folder
        data = request.get_json(silent=True) or {}
        fid = str(data.get("folder_id") or "").strip()
        fname = str(data.get("folder_name") or "").strip()
        if not fid:
            return jsonify({"success": False, "message": "Thiếu folder_id"}), 400
        sel = set_selected_drive_folder(fid, fname)
        return jsonify({"success": True, "selected_folder": sel, "drive_url": sel["url"]})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/gdrive/folders/create", methods=["POST"])
def api_gdrive_folders_create():
    try:
        from gdrive_video_uploader import create_drive_root_folder
        data = request.get_json(silent=True) or {}
        fname = str(data.get("folder_name") or "").strip()
        select_default = bool(data.get("select_as_default", True))
        res = create_drive_root_folder(fname, select_as_default=select_default)
        return jsonify(res), (200 if res.get("success") else 400)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/gdrive/auth-status", methods=["GET"])
def api_gdrive_auth_status():
    try:
        from gdrive_video_uploader import get_drive_auth_status
        redir = request.host_url.rstrip("/") + "/api/gdrive/oauth-callback"
        return jsonify(get_drive_auth_status(redirect_uri=redir))
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/gdrive/oauth-callback", methods=["GET"])
def api_gdrive_oauth_callback():
    try:
        from gdrive_video_uploader import exchange_drive_oauth_code
        code = (request.args.get("code") or "").strip()
        state = (request.args.get("state") or "").strip()
        err = (request.args.get("error") or "").strip()
        if err:
            return f"<html><body style='background:#0f172a;color:#fca5a5;font-family:sans-serif;padding:40px;text-align:center;'><h2>❌ Đăng nhập Google Drive bị hủy: {err}</h2><p>Bạn có thể đóng tab này.</p></body></html>", 400
        if not code:
            return "<html><body style='background:#0f172a;color:#fca5a5;font-family:sans-serif;padding:40px;text-align:center;'><h2>❌ Thiếu mã xác thực (code)</h2></body></html>", 400
        redir = request.host_url.rstrip("/") + "/api/gdrive/oauth-callback"
        res = exchange_drive_oauth_code(code=code, state=state, redirect_uri=redir)
        em = res.get("email") or "Google Drive"
        return (
            "<html><body style='background:#0f172a;color:#6ee7b7;font-family:sans-serif;padding:48px;text-align:center;'>"
            f"<h2>✅ Đã kết nối Google Drive thành công ({em})!</h2>"
            "<p style='color:#cbd5e1;'>Token đã được lưu vĩnh viễn trên máy Mac. Bạn có thể đóng tab này và quay lại Dashboard bấm Upload ngay.</p>"
            "<script>try{if(window.opener&&window.opener.openDriveUploadModal){window.opener.openDriveUploadModal();}}catch(e){}</script>"
            "</body></html>"
        )
    except Exception as e:
        return f"<html><body style='background:#0f172a;color:#fca5a5;font-family:sans-serif;padding:40px;text-align:center;'><h2>❌ Lỗi lưu token Google Drive</h2><pre>{e}</pre></body></html>", 500


@app.route("/api/gdrive/upload", methods=["POST"])
def api_gdrive_upload():
    try:
        from gdrive_video_uploader import start_drive_upload_job
        data = request.get_json(silent=True) or {}
        brand_keys = data.get("brand_keys") or []
        if isinstance(brand_keys, str):
            brand_keys = [brand_keys]
        if not brand_keys and data.get("brand_key"):
            brand_keys = [data.get("brand_key")]
        upload_all = bool(data.get("upload_all", False))
        try:
            count_per_channel = max(1, int(data.get("count_per_channel") or 1))
        except Exception:
            count_per_channel = 1
        delete_mp4 = bool(data.get("delete_mp4_after_upload", False))
        target_folder_id = str(data.get("target_folder_id") or "").strip() or None
        target_folder_name = str(data.get("target_folder_name") or "").strip() or None
        source_type = str(data.get("source_type") or "published").strip().lower()
        brands = load_brands()
        res = start_drive_upload_job(
            brands_dict=brands,
            brand_keys=brand_keys,
            count_per_channel=count_per_channel,
            upload_all=upload_all,
            delete_mp4_after_upload=delete_mp4,
            target_root_folder_id=target_folder_id,
            target_root_folder_name=target_folder_name,
            source_type=source_type,
        )
        return jsonify(res), (200 if res.get("success") else 400)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/gdrive/job/<job_id>", methods=["GET"])
def api_gdrive_job_status(job_id):
    try:
        from gdrive_video_uploader import get_drive_job_status
        st = get_drive_job_status(job_id)
        if not st:
            return jsonify({"success": False, "message": "Không tìm thấy tiến trình upload Drive"}), 404
        return jsonify({"success": True, "job": st})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/gdrive/job/<job_id>/cancel", methods=["POST"])
def api_gdrive_job_cancel(job_id):
    try:
        from gdrive_video_uploader import cancel_drive_job
        ok = cancel_drive_job(job_id)
        return jsonify({"success": ok})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/gdrive/pending-cleanup", methods=["GET"])
def api_gdrive_pending_cleanup():
    try:
        from gdrive_video_uploader import list_uploaded_not_deleted_videos
        items = list_uploaded_not_deleted_videos()
        total_mb = round(sum(x.get("size_mb", 0) for x in items), 1)
        return jsonify({"success": True, "items": items, "total_mb": total_mb})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/gdrive/trash-local", methods=["POST"])
def api_gdrive_trash_local():
    try:
        from gdrive_video_uploader import trash_uploaded_video_mp4s
        data = request.get_json(silent=True) or {}
        paths = data.get("folder_paths") or []
        if isinstance(paths, str):
            paths = [paths]
        if not paths and data.get("folder_path"):
            paths = [data.get("folder_path")]
        res = trash_uploaded_video_mp4s(paths)
        return jsonify(res), (200 if res.get("success") else 400)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

def get_effective_upload_modes_for_brand(brand_key=None, explicit_modes=None):
    global_modes = load_platform_upload_modes()
    ch_modes = load_channel_platform_modes() if brand_key else {}
    bk = str(brand_key).strip() if brand_key else ""
    exp_ch_modes = explicit_modes.get("channel_modes") if isinstance(explicit_modes, dict) and isinstance(explicit_modes.get("channel_modes"), dict) else {}
    result = {}
    for p in ALL_MODE_PLATFORMS:
        m = None
        if bk and isinstance(exp_ch_modes.get(p), dict) and exp_ch_modes[p].get(bk):
            m = exp_ch_modes[p][bk]
        elif bk and isinstance(ch_modes.get(p), dict) and ch_modes[p].get(bk):
            m = ch_modes[p][bk]
        elif isinstance(explicit_modes, dict) and explicit_modes.get(p):
            m = explicit_modes.get(p)
        else:
            if p in ("tiktok", "pinterest"):
                m = "adspower"
            elif p == "zalo":
                m = "native" if bk.lower() in ZALO_NATIVE_DEFAULT_CHANNELS else "adspower"
            else:
                m = global_modes.get(p, DEFAULT_PLATFORM_MODES.get(p, "api"))
        result[p] = _normalize_platform_mode_value(p, m)
    return result

def save_platform_upload_modes(modes: dict):
    try:
        current = load_platform_upload_modes()
        current.update(modes)
        with open(PLATFORM_UPLOAD_MODES_FILE, "w", encoding="utf-8") as f:
            json.dump(current, f, ensure_ascii=False, indent=2)
        if "threads" in modes:
            save_threads_upload_mode(modes["threads"])
    except Exception as e:
        print(f"⚠️ Lỗi lưu platform_upload_modes: {e}")

def load_platform_upload_mode(plat: str) -> str:
    modes = load_platform_upload_modes()
    return modes.get(plat, DEFAULT_PLATFORM_MODES.get(plat, "api"))

def load_threads_upload_mode():
    return load_platform_upload_mode("threads")

def save_threads_upload_mode(mode):
    try:
        with open(THREADS_UPLOAD_MODE_FILE, "w", encoding="utf-8") as f:
            json.dump({"mode": mode}, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

@app.route("/api/platform_upload_modes", methods=["GET"])
def api_get_platform_upload_modes():
    """Lấy cấu hình chế độ đăng cho cả 4 nền tảng (toàn cục + từng kênh)."""
    return jsonify({
        "success": True,
        "modes": load_platform_upload_modes(),
        "channels": load_channel_platform_modes()
    })

@app.route("/api/platform_upload_modes", methods=["POST"])
def api_set_platform_upload_modes():
    """Lưu cấu hình chế độ đăng cho các nền tảng (toàn cục hoặc từng kênh)."""
    req = request.get_json(silent=True) or {}
    modes = req.get("modes") or {}
    if not isinstance(modes, dict):
        modes = {}
    cleaned = {}
    for p, m in modes.items():
        p_clean = str(p).lower().strip()
        m_clean = str(m).lower().strip()
        if p_clean in ["facebook", "instagram", "youtube", "threads"]:
            cleaned[p_clean] = "adspower" if m_clean == "adspower" else "api"
    if cleaned:
        save_platform_upload_modes(cleaned)

    ch_update = {}
    single_bk = str(req.get("brand_key") or "").strip()
    single_plat = str(req.get("platform") or "").lower().strip()
    single_mode = str(req.get("mode") or "").lower().strip()
    if single_bk and single_plat in ALL_MODE_PLATFORMS and single_mode:
        ch_update[single_plat] = {single_bk: _normalize_platform_mode_value(single_plat, single_mode)}
    elif isinstance(req.get("channels"), dict):
        raw_ch = req.get("channels")
        if single_plat in ALL_MODE_PLATFORMS:
            ch_update[single_plat] = raw_ch
        else:
            for p_k in ALL_MODE_PLATFORMS:
                if isinstance(raw_ch.get(p_k), dict):
                    ch_update[p_k] = raw_ch[p_k]
    if ch_update:
        save_channel_platform_modes(ch_update)

    return jsonify({
        "success": True,
        "modes": load_platform_upload_modes(),
        "channels": load_channel_platform_modes()
    })

@app.route("/api/threads_upload_mode", methods=["GET"])
def get_threads_upload_mode():
    """Lấy cấu hình chế độ đăng Threads (api | adspower)."""
    return jsonify({"success": True, "mode": load_threads_upload_mode()})

@app.route("/api/threads_upload_mode", methods=["POST"])
def set_threads_upload_mode():
    """Lưu cấu hình chế độ đăng Threads (api | adspower)."""
    req = request.get_json(silent=True) or {}
    mode = (req.get("mode") or "api").strip().lower()
    if mode not in ["api", "adspower"]:
        mode = "api"
    save_platform_upload_modes({"threads": mode})
    return jsonify({"success": True, "mode": mode})























@app.route("/api/channel_drafts", methods=["GET"])















def get_channel_drafts():















    """Lấy toàn bộ dữ liệu nháp của các kênh để khôi phục khi reload trang."""















    return jsonify({"success": True, "drafts": load_channel_drafts()})































@app.route("/api/channel_drafts", methods=["POST"])















def update_channel_drafts():















    """Cập nhật dữ liệu nháp từ frontend (tự động đồng bộ 2 chiều)."""















    data = request.json or {}















    cur_drafts = load_channel_drafts()















    if "drafts" in data and isinstance(data["drafts"], dict):















        cur_drafts.update(data["drafts"])















    elif "brand_key" in data:















        bk = data["brand_key"]















        draft_body = data.get("draft") or {}















        if draft_body:















            cur_drafts[bk] = draft_body















        elif bk in cur_drafts:















            del cur_drafts[bk]















    save_channel_drafts(cur_drafts)















    return jsonify({"success": True})































@app.route("/api/channel_drafts/<brand_key>/clear", methods=["POST"])















def clear_single_channel_draft(brand_key):















    """Xóa dữ liệu nháp của 1 kênh khi người dùng ấn nút Làm mới."""















    cur_drafts = load_channel_drafts()















    if brand_key in cur_drafts:















        del cur_drafts[brand_key]















        save_channel_drafts(cur_drafts)















    return jsonify({"success": True})































@app.route("/api/channel_drafts/clear_all", methods=["POST"])















def clear_all_channel_drafts():















    """Xóa toàn bộ nháp của cả 10 kênh."""















    save_channel_drafts({})















    return jsonify({"success": True})















































# ─────────────────────────────────────────────────────────────















# AI ASSISTANT (CHAT, CODE FIX, PROMPT EDITOR LIKE ANTIGRAVITY)















# ─────────────────────────────────────────────────────────────















def get_gemini_api_key():















    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")















    if not api_key:















        env_path = os.path.join(BASE_DIR, ".env")















        if os.path.exists(env_path):















            with open(env_path, "r", encoding="utf-8") as ef:















                for line in ef:















                    line = line.strip()















                    if line.startswith("GEMINI_API_KEY="):















                        api_key = line.split("=", 1)[1].strip().strip('"').strip("'")















                        break















                    elif line.startswith("GOOGLE_API_KEY="):















                        api_key = line.split("=", 1)[1].strip().strip('"').strip("'")















                        break















    return api_key































@app.route("/api/ai_chat", methods=["POST"])















def ai_chat():















    """















    Trợ lý AI lập trình và sửa code trực tiếp giống Antigravity:















    - Nhận tin nhắn, ngữ cảnh file hoặc code















    - Sử dụng Gemini API (GEMINI_API_KEY)















    - Hỗ trợ xem code, giải thích, viết code, sửa lỗi















    """















    data = request.json or {}















    user_prompt = (data.get("prompt") or "").strip()















    history = data.get("history") or []  # [{role: 'user'|'model', text: '...'}]















    file_context = data.get("file_context") or ""















    selected_file = data.get("selected_file") or ""































    if not user_prompt:















        return jsonify({"success": False, "message": "Nội dung câu hỏi không được để trống"}), 400































    api_key = get_gemini_api_key()















    if not api_key:















        return jsonify({















            "success": False,















            "message": "Chưa tìm thấy GEMINI_API_KEY trong file .env hoặc biến môi trường!"















        }), 400































    try:















        from google import genai















        client = genai.Client(api_key=api_key)































        # Xây dựng system prompt định hướng chuyên gia coding giống Antigravity















        system_instruction = (















            "Bạn là Antigravity AI Code Assistant - một trợ lý lập trình chuyên sâu, thông minh và thân thiện.\n"















            "Bạn đang trực tiếp hỗ trợ nhà phát triển tại dự án Affiliate Publisher (Python Flask, JavaScript, Multi-Platform Uploaders, HTML/CSS).\n"















            "Nhiệm vụ của bạn:\n"















            "1. Phân tích lỗi, sửa code, debug, refactor hoặc viết tính năng mới theo yêu cầu của người dùng.\n"















            "2. Khi sửa code hoặc đề xuất giải pháp, luôn giải thích rõ ràng, cung cấp đoạn code chính xác, có thể copy hoặc áp dụng ngay.\n"















            "3. Trả lời bằng tiếng Việt tự nhiên, ngắn gọn, súc tích, định dạng Markdown đẹp mắt với code block (```python, ```javascript, ```html...).\n"















            "4. Nếu người dùng hỏi về phân tích video, marketing, prompt TikTok/Shorts/Reels, hãy tối ưu prompt và đưa ra gợi ý xuất sắc nhất."















        )































        full_content = ""















        if selected_file and file_context:















            full_content += f"=== NỘI DUNG FILE HIỆN TẠI ({selected_file}) ===\n```\n{file_context[:15000]}\n```\n\n"















        full_content += f"Người dùng yêu cầu:\n{user_prompt}"































        # Thử với gemini-3.8-flash và các đời 3.x















        models_to_try = ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.7-flash", "gemini-3.1-flash-lite"]















        reply_text = None















        last_err = None































        for m in models_to_try:















            try:















                chat_prompt = f"{system_instruction}\n\n"















                if history:















                    chat_prompt += "=== LỊCH SỬ CHAT TRƯỚC ĐÓ ===\n"















                    for h in history[-6:]:  # Lấy 6 lượt chat gần nhất















                        role = "User" if h.get("role") == "user" else "AI"















                        chat_prompt += f"{role}: {h.get('text', '')}\n"















                    chat_prompt += "\n=== LƯỢT CHAT MỚI ===\n"















                chat_prompt += full_content































                resp = client.models.generate_content(















                    model=m,















                    contents=chat_prompt















                )















                if resp and resp.text:
                    try:
                        from gemini_quota_monitor import record_gemini_usage
                        record_gemini_usage(api_key, m, "AI Chat Dashboard")
                    except Exception:
                        pass















                    reply_text = resp.text















                    break















            except Exception as ex:















                last_err = ex















                continue































        if not reply_text:















            return jsonify({















                "success": False,















                "message": f"Không thể lấy phản hồi từ Gemini ({last_err})"















            }), 500































        return jsonify({















            "success": True,















            "reply": reply_text















        })































    except Exception as e:















        return jsonify({















            "success": False,















            "message": f"Lỗi gọi Gemini AI: {str(e)}"















        }), 500































@app.route("/api/project_files", methods=["GET"])















def get_project_files():















    """Lấy danh sách các file mã nguồn trong dự án để AI Assistant có thể đọc nhanh"""















    allowed_exts = {".py", ".html", ".js", ".css", ".json", ".txt", ".md", ".env", ".bat"}















    file_list = []















    try:















        for root, dirs, files in os.walk(BASE_DIR):















            # Bỏ qua các thư mục không cần thiết















            dirs[:] = [d for d in dirs if d not in [".git", "__pycache__", "venv", ".idea", ".vscode", "node_modules", ".gemini"]]















            for f in files:















                ext = os.path.splitext(f)[1].lower()















                if ext in allowed_exts:















                    full_p = os.path.join(root, f)















                    rel_p = os.path.relpath(full_p, BASE_DIR)















                    file_list.append(rel_p)















        file_list.sort()















        return jsonify({"success": True, "files": file_list})















    except Exception as e:















        return jsonify({"success": False, "message": str(e), "files": []})































@app.route("/api/get_file_content", methods=["POST"])















def get_file_content():















    """Đọc nội dung một file trong dự án"""















    data = request.json or {}















    rel_path = (data.get("filename") or "").strip()















    if not rel_path:















        return jsonify({"success": False, "message": "Chưa cung cấp tên file"}), 400















    















    # Bảo vệ chống path traversal















    safe_path = os.path.abspath(os.path.join(BASE_DIR, rel_path))















    if not safe_path.startswith(BASE_DIR):















        return jsonify({"success": False, "message": "Đường dẫn không hợp lệ"}), 403















    















    if not os.path.exists(safe_path):















        return jsonify({"success": False, "message": "File không tồn tại"}), 404































    try:















        with open(safe_path, "r", encoding="utf-8", errors="replace") as f:















            content = f.read()















        return jsonify({"success": True, "filename": rel_path, "content": content})















    except Exception as e:















        return jsonify({"success": False, "message": str(e)}), 500































@app.route("/api/save_file_content", methods=["POST"])















def save_file_content():















    """Lưu cập nhật code trực tiếp từ AI Code Editor"""















    data = request.json or {}















    rel_path = (data.get("filename") or "").strip()















    content = data.get("content")















    if not rel_path or content is None:















        return jsonify({"success": False, "message": "Thiếu dữ liệu"}), 400































    safe_path = os.path.abspath(os.path.join(BASE_DIR, rel_path))















    if not safe_path.startswith(BASE_DIR):















        return jsonify({"success": False, "message": "Đường dẫn không hợp lệ"}), 403































    try:















        with open(safe_path, "w", encoding="utf-8") as f:















            f.write(content)















        return jsonify({"success": True, "message": f"Đã lưu file {rel_path} thành công!"})















    except Exception as e:















        return jsonify({"success": False, "message": str(e)}), 500















































@app.route("/api/repost_comments", methods=["POST"])















def repost_comments():















    """















    Đăng lại link Affiliate vào phần bình luận của video đã đăng.















    Hỗ trợ: YouTube, Facebook, Instagram, Threads.















    Payload JSON:















      - platform   : "youtube" | "facebook" | "instagram" | "threads"















      - brand_key  : mã kênh















      - video_id   : ID video trên nền tảng















      - links      : list URL string (mỗi URL là 1 bình luận riêng)















      - excel_path : (tuỳ chọn) đường dẫn file .xlsx/.csv để tự parse link















    """















    try:















        data = request.json or {}















        platform   = (data.get("platform") or "").strip().lower()















        brand_key  = (data.get("brand_key") or "").strip()















        video_id   = (data.get("video_id") or "").strip()















        links      = data.get("links") or []          # list[str] — URL thô















        excel_path = (data.get("excel_path") or "").strip()































        if not platform or not brand_key:















            return jsonify({"success": False, "message": "Thiếu platform hoặc brand_key"}), 400































        # Với dry_run không cần video_id















        if not data.get("dry_run") and not video_id:















            return jsonify({"success": False, "message": "Thiếu video_id"}), 400































        brands = load_brands()















        brand_cfg = brands.get(brand_key)















        if not brand_cfg:















            return jsonify({"success": False, "message": f"Không tìm thấy cấu hình kênh: {brand_key}"}), 404































        # --- Parse sản phẩm từ Excel nếu có ---















        products = []















        if excel_path and os.path.exists(excel_path):















            try:















                products = parse_link_file(excel_path)















            except Exception as e:















                return jsonify({"success": False, "message": f"Lỗi đọc file Excel: {e}"}), 400















        elif links:















            # Dán link thủ công: mỗi URL là 1 sản phẩm tên chung















            for url in links:















                url = str(url).strip()















                if url.startswith("http"):















                    products.append({"name": "Sản phẩm chính hãng", "link": url, "link_goc": ""})































        if not products:















            return jsonify({"success": False, "message": "Không có link nào để đăng bình luận"}), 400































        # Tạo danh sách comment theo template luân phiên (ưu tiên đúng nền tảng)















        comment_list = get_platform_comments(products, platform, brand_key)















        if not comment_list:















            comment_list = format_affiliate_comments(products, brand_key)















        if not comment_list:















            return jsonify({"success": False, "message": "Không tạo được nội dung bình luận"}), 400































        # Chế độ dry_run: chỉ trả preview, không đăng thật















        if data.get("dry_run"):















            return jsonify({















                "success": True,















                "message": f"Preview {len(comment_list)} bình luận sẵn sàng.",















                "comments_preview": comment_list,















                "posted": [],















                "errors": []















            })































        posted = []















        errors = []































        # ── YouTube ──────────────────────────────────────────────────────────















        if "youtube" in platform:















            try:















                from google.auth.transport.requests import Request as GRequest















                from google.oauth2.credentials import Credentials as GCreds















                from googleapiclient.discovery import build as yt_build































                yt_cfg    = brand_cfg.get("youtube", {})















                tok_file  = yt_cfg.get("token_file", "")















                tok_path  = os.path.join(BASE_DIR, "POST", tok_file) if not os.path.isabs(tok_file) else tok_file















                yt_scopes = ["https://www.googleapis.com/auth/youtube.force-ssl"]































                creds = GCreds.from_authorized_user_file(tok_path, yt_scopes)















                if creds and creds.expired and creds.refresh_token:















                    creds.refresh(GRequest())















                    with open(tok_path, "w", encoding="utf-8") as tf:















                        tf.write(creds.to_json())































                # Chống trùng lặp comment YouTube khi repost















                existing_texts, existing_links = get_existing_yt_comments(yt_service, video_id)































                for idx, cmt in enumerate(comment_list, 1):















                    if is_duplicate_yt_comment(cmt, existing_texts, existing_links):















                        posted.append(f"YouTube #{idx} (Đã có sẵn trên video, bỏ qua)")















                        continue















                    try:















                        time.sleep(2)















                        yt_service.commentThreads().insert(















                            part="snippet",















                            body={















                                "snippet": {















                                    "videoId": video_id,















                                    "topLevelComment": {















                                        "snippet": {"textOriginal": cmt}















                                    }















                                }















                            }















                        ).execute()















                        existing_texts.add(cmt.strip().lower())















                        for u in re.findall(r'https?://[^\s<>"]+', cmt):















                            existing_links.add(u.rstrip("/?#&").lower())















                        posted.append(f"YouTube #{idx}")















                    except Exception as ce:















                        errors.append(f"YouTube #{idx}: {ce}")















            except Exception as e:















                errors.append(f"YouTube setup lỗi: {e}")































        # ── Facebook ─────────────────────────────────────────────────────────















        elif "facebook" in platform:















            fb_cfg = brand_cfg.get("facebook", {})















            tok    = fb_cfg.get("access_token", "")















            if not tok:















                return jsonify({"success": False, "message": "Chưa có Facebook access_token"}), 400















            for idx, cmt in enumerate(comment_list, 1):















                try:















                    time.sleep(2)















                    r = requests.post(















                        f"https://graph.facebook.com/v19.0/{video_id}/comments",















                        data={"message": cmt, "access_token": tok},















                        timeout=20















                    ).json()















                    if "id" in r:















                        posted.append(f"Facebook #{idx}")















                    else:















                        errors.append(f"Facebook #{idx}: {r.get('error', {}).get('message', r)}")















                except Exception as ce:















                    errors.append(f"Facebook #{idx}: {ce}")































        # ── Instagram ────────────────────────────────────────────────────────















        elif "instagram" in platform:















            ig_cfg = brand_cfg.get("instagram", {})















            tok    = ig_cfg.get("access_token", "")















            if not tok:















                return jsonify({"success": False, "message": "Chưa có Instagram access_token"}), 400















            for idx, cmt in enumerate(comment_list, 1):















                try:















                    time.sleep(2)















                    r = requests.post(















                        f"https://graph.facebook.com/v19.0/{video_id}/comments",















                        data={"message": cmt, "access_token": tok},















                        timeout=20















                    ).json()















                    if "id" in r:















                        posted.append(f"Instagram #{idx}")















                    else:















                        errors.append(f"Instagram #{idx}: {r.get('error', {}).get('message', r)}")















                except Exception as ce:















                    errors.append(f"Instagram #{idx}: {ce}")































        # ── Threads ──────────────────────────────────────────────────────────















        elif "threads" in platform:















            th_cfg  = brand_cfg.get("threads", {})















            tok     = th_cfg.get("access_token", "")















            user_id = th_cfg.get("user_id", "")















            if not tok or not user_id:















                return jsonify({"success": False, "message": "Chưa cấu hình Threads user_id / access_token"}), 400















            for idx, cmt in enumerate(comment_list, 1):















                try:















                    # Tạo reply container















                    r_create = requests.post(















                        f"https://graph.threads.net/v1.0/{user_id}/threads",















                        data={















                            "media_type": "TEXT",















                            "text": cmt,















                            "reply_to_id": video_id,















                            "access_token": tok















                        },















                        timeout=25















                    ).json()















                    if "id" not in r_create:















                        errors.append(f"Threads #{idx} tạo container lỗi: {r_create}")















                        continue















                    time.sleep(2)















                    # Publish reply















                    r_pub = requests.post(















                        f"https://graph.threads.net/v1.0/{user_id}/threads_publish",















                        data={"creation_id": r_create["id"], "access_token": tok},















                        timeout=20















                    ).json()















                    if "id" in r_pub:















                        posted.append(f"Threads #{idx}")















                    else:















                        errors.append(f"Threads #{idx} publish lỗi: {r_pub}")















                except Exception as ce:















                    errors.append(f"Threads #{idx}: {ce}")















        else:















            return jsonify({"success": False, "message": f"Nền tảng '{platform}' không hỗ trợ đăng lại comment"}), 400































        # ── Tổng kết ─────────────────────────────────────────────────────────















        total    = len(comment_list)















        ok_count = len(posted)















        if ok_count == 0:















            return jsonify({















                "success": False,















                "message": f"Đăng thất bại toàn bộ {total} bình luận.",















                "errors": errors















            })















        return jsonify({















            "success": True,















            "message": f"✅ Đã đăng {ok_count}/{total} bình luận thành công!",















            "posted": posted,















            "errors": errors,















            "comments_preview": comment_list















        })































    except Exception as e:















        import traceback















        traceback.print_exc()















        return jsonify({"success": False, "message": f"Server error: {str(e)}"}), 500















































@app.route("/api/regenerate_title_desc", methods=["POST"])















def regenerate_title_desc():















    """















    Dùng Gemini API (text-only) để gen lại Tiêu đề & Mô tả chuẩn SEO















    dựa trên tiêu đề hiện tại + tên thương hiệu + nền tảng.















    Không cần upload lại video.















    """















    try:















        data = request.json or {}















        current_title = (data.get("title") or "").strip()















        current_desc = (data.get("description") or "").strip()















        brand_key = (data.get("brand_key") or "").strip()















        platform = (data.get("platform") or "").strip()































        if not current_title and not current_desc:















            return jsonify({"success": False, "message": "Cần có tiêu đề hoặc mô tả hiện tại để gen lại"}), 400































        api_key = get_gemini_api_key()















        if not api_key:















            return jsonify({"success": False, "message": "Chưa cấu hình GEMINI_API_KEY trong file .env"}), 400































        brands = load_brands()















        brand_name = brands.get(brand_key, {}).get("name", brand_key) if brand_key else ""































        prompt = f"""Bạn là Giám đốc Sáng tạo Nội dung kiêm Chuyên gia SEO Affiliate hàng đầu, chuyên tối ưu video ngắn đạt CTR và chuyển đổi đơn hàng cao nhất trên YouTube Shorts, Facebook Reels, Instagram Reels và Threads.































Nhiệm vụ: Dựa vào thông tin video hiện có, viết lại Tiêu đề và Mô tả CHUẨN SEO — hook mạnh hơn, từ khóa tối ưu hơn, CTR cao hơn, thúc đẩy click affiliate tốt hơn.































━━━ THÔNG TIN VIDEO HIỆN TẠI ━━━















Tiêu đề hiện tại : {current_title if current_title else '(chưa có)'}















Mô tả hiện tại   : {current_desc[:400] if current_desc else '(chưa có)'}















Kênh phân phối   : {brand_name if brand_name else '(không rõ)'}















Nền tảng đăng    : {platform if platform else 'YouTube Shorts / Facebook Reels / Instagram Reels'}















━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━































Trả về DUY NHẤT chuỗi JSON hợp lệ (TUYỆT ĐỐI không bọc markdown ```json, không giải thích, không thêm bất kỳ text nào ngoài JSON):































{{















  "title": "...",















  "description": "...",















  "hashtags": ["tag1", "tag2", "tag3", "tag4", "tag5", "tag6", "tag7", "tag8"]















}}































━━━ QUY TẮC SEO BẮT BUỘC ━━━































【TIÊU ĐỀ — Title】















• Độ dài: 55–80 ký tự (hiển thị trọn vẹn trên mobile, không bị cắt '...' ở YouTube Shorts & Facebook Reels).















• Phải chứa TÊN HOẶC LOẠI SẢN PHẨM CỤ THỂ (ví dụ: "kính cường lực", "đệm lưng công thái học", "máy hút mụn").















• Bắt đầu bằng một trong các Hook kích thích tâm lý mạnh nhất:















  - Nỗi đau → Giải pháp : "Hết Đau Lưng Khi Ngồi Máy Tính Với Đệm Công Thái Học Này! 🔥"















  - Cảnh báo / Sốc nhẹ : "Đừng Mua Kính Cường Lực Nếu Chưa Xem Clip Này! ⚠️"















  - So sánh / Listicle  : "Test 5 Loại Kính Cường Lực iPhone: Loại Nào Xứng Đáng Nhất? 🤔"















  - Bí quyết / Hack     : "Cách Chọn Đệm Lưng Đúng Chuẩn Công Thái Học — Dân Văn Phòng Cần Biết ✨"















• CUỐI tiêu đề BẮT BUỘC chèn đúng 1 hashtag sản phẩm slug viết liền (ví dụ: "#kinhcuongluc", "#demlung") + "#Shorts". Ví dụ hoàn chỉnh: "Đừng Mua Kính Cường Lực Nếu Chưa Xem Clip Này! ⚠️ #kinhcuongluc #Shorts"















• 1–2 emoji trong câu, không spam.















• TUYỆT ĐỐI không dùng tiêu đề dạng "Review [Tên SP]" khô khan, thiếu hook.































【MÔ TẢ / CAPTION — Description】















• Cấu trúc 3 phần rõ ràng:















  1. Hook câu đầu (1 câu): Đánh thẳng vào nỗi đau hoặc lợi ích lớn nhất.















  2. Thân bài (1–2 câu): 2–3 tính năng nổi bật, lồng từ khóa phụ + ngữ cảnh người dùng.















  3. CTA dứt khoát: "Link mua chính hãng + ưu đãi mình đã ghim sẵn ở bình luận nhé! 👇"















• Sau CTA, THÊM 1 dòng trống rồi chèn 3–5 hashtag slug (ví dụ: "#kinhcuongluc #phukieniphone #reviewcongnghe #Shorts #Reels"). Đây là hashtag dành cho phần mô tả YouTube và caption Instagram.















• Tổng độ dài phần mô tả (chưa kể hashtag): 3–5 câu, tối đa 450 ký tự.















• Ngôn ngữ tiếng Việt tự nhiên, gần gũi, đúng văn phong review affiliate.































【HASHTAGS — field riêng trong JSON】















• 7–8 hashtag slug viết liền, KHÔNG chứa '#' (hệ thống tự thêm '#' khi dùng).















• Cơ cấu BẮT BUỘC:















  - Tag [0] và [1]: tên / loại sản phẩm cụ thể slug (dùng trong tiêu đề YouTube)















  - Tag [2]–[4]: ngách / hành vi mua (reviewgiadung, meovat, congthaihoc…)















  - Tag [5]–[6]: nền tảng xu hướng (shorts, reels)















  - Tag [7]: tên kênh slug nếu có (noithatdungthat, setupphongxinh…)















• Tất cả viết liền không dấu cách, không ký tự đặc biệt.































【NGÔN NGỮ】 100% tiếng Việt tự nhiên, giọng review thật — không quảng cáo lộ liễu.































CHỈ TRẢ VỀ DUY NHẤT CHUỖI JSON HỢP LỆ."""































        from google import genai















        client = genai.Client(api_key=api_key)































        models_to_try = ["gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite"]















        result_text = None















        last_err = None































        for model_name in models_to_try:















            try:















                resp = client.models.generate_content(model=model_name, contents=prompt)
                if resp and (resp.text or "").strip():
                    try:
                        from gemini_quota_monitor import record_gemini_usage
                        record_gemini_usage(api_key, model_name, "Tạo lại SEO / Cứu Flop")
                    except Exception:
                        pass















                    result_text = resp.text.strip()















                    break















            except Exception as me:















                last_err = me















                continue































        if not result_text:















            return jsonify({"success": False, "message": f"Gemini không phản hồi: {last_err}"}), 500































        # Clean markdown nếu Gemini vẫn bọc ```json















        if result_text.startswith("```"):















            result_text = re.sub(r'^```\w*\n?', '', result_text)















            result_text = re.sub(r'\n?```$', '', result_text.strip())































        result = json.loads(result_text.strip())















        return jsonify({















            "success": True,















            "title": result.get("title", ""),















            "description": result.get("description", ""),















            "hashtags": result.get("hashtags", [])















        })































    except json.JSONDecodeError as e:















        return jsonify({"success": False, "message": f"Gemini trả về JSON không hợp lệ: {e}"}), 500















    except ImportError:















        return jsonify({"success": False, "message": "Chưa cài google-genai. Chạy: pip install google-genai"}), 500















    except Exception as e:















        return jsonify({"success": False, "message": f"Lỗi gen lại tiêu đề: {str(e)}"}), 500















































@app.route("/api/analytics/ai_optimize_flop", methods=["POST"])















def ai_optimize_flop():















    """















    Dùng Gemini AI chuyên biệt để 'CỨU FLOP' cho video bị đứng view sau 24h:















    - Phân tích nguyên nhân video flop (thiếu tò mò, hook yếu, sai từ khóa, hashtag bão hòa)















    - Viết lại Tiêu đề có tỷ lệ click (CTR) cao đột phá, giật tít đánh trúng tâm lý người xem















    - Viết lại Caption/Mô tả dẫn dắt giữ chân và chốt sale affiliate















    - Bộ 7-8 Hashtag ngách mới để thuật toán phân phối lại tệp người xem mới















    """















    try:















        data = request.json or {}















        current_title = (data.get("title") or "").strip()















        current_desc = (data.get("description") or "").strip()















        brand_key = (data.get("brand_key") or "").strip()















        platform = (data.get("platform") or "").strip()















        views = data.get("views", 0)















        likes = data.get("likes", 0)















        comments = data.get("comments", 0)















        age_hours = data.get("age_hours", 24)































        if not current_title and not current_desc:















            return jsonify({"success": False, "message": "Cần có tiêu đề hoặc mô tả hiện tại của video flop"}), 400































        api_key = get_gemini_api_key()















        if not api_key:















            return jsonify({"success": False, "message": "Chưa cấu hình GEMINI_API_KEY trong file .env"}), 400































        brands = load_brands()















        brand_name = brands.get(brand_key, {}).get("name", brand_key) if brand_key else ""































        prompt = f"""Bạn là Bậc Thầy Tối Ưu Thuật Toán Video Ngắn (YouTube Shorts, Facebook Reels, TikTok) chuyên giải cứu các video bị FLOP / BỊ BÓP TƯƠNG TÁC / ĐỨNG VIEW sau 24h đăng.































NGUYÊN TẮC THUẬT TOÁN:















Khi video bị flop (ít view sau 24h), thuật toán đã dừng phân phối vì:















1. Tỷ lệ click (CTR) quá thấp do Tiêu đề nhàm chán, không kích thích tò mò hoặc đánh đúng nỗi đau.















2. Từ khóa/Hashtag quá chung chung hoặc cạnh tranh quá cao, khiến AI phân phối nhầm tệp khán giả.















3. Phần mở đầu (Hook) trong mô tả thiếu sự cấp bách hoặc tranh cãi ngầm.































NHIỆM VỤ: Hãy "TÁI SINH" lại siêu dữ liệu (Metadata) cho video này để thuật toán kích hoạt vòng thử nghiệm phân phối mới!































━━━ THÔNG TIN VIDEO BỊ FLOP ━━━















• Tiêu đề hiện tại : {current_title if current_title else '(chưa có)'}















• Mô tả hiện tại   : {current_desc[:350] if current_desc else '(chưa có)'}















• Kênh sở hữu      : {brand_name if brand_name else '(không rõ)'}















• Nền tảng         : {platform if platform else 'Facebook Reels / YouTube Shorts'}















• Thời gian đã đăng: {age_hours} giờ















• Chỉ số hiện tại  : {views} views, {likes} likes, {comments} bình luận (Bị Flop nặng)















━━━━━━━━━━━━━━━━━━━━━━━━━━━━━































YÊU CẦU ĐẶC BIỆT KHI CỨU FLOP:















1. TIÊU ĐỀ (Title):















   - Tuyệt đối KHÔNG giữ cách đặt tên cũ khô khan hay theo khuôn sáo "Review..."















   - Áp dụng các công thức Viral Hook tâm lý cực mạnh:















     + Hook Nghịch lý / Gây sốc: "Tưởng Phí Tiền Hóa Ra Lại Quá Đỉnh..."















     + Hook Cảnh báo: "Ai Đang Dùng Cái Này Thì Bỏ Ngay Đi! ⚠️"















     + Hook Tò mò cực độ: "Lý Do Người Ta Giấu Không Cho Bạn Biết Mẹo Này... 🤫"















     + Hook Tiết kiệm / Tránh bẫy: "Đừng Mua Nếu Chưa Biết 1 Điều Này Về..."















   - Chiều dài: 55 - 80 ký tự (chuẩn mobile, không bị che mất chữ).















   - Thêm 1 hashtag sản phẩm ngắn gọn + #Shorts (hoặc #Reels) ở cuối.































2. MÔ TẢ / CAPTION (Description):















   - Câu đầu tiên phải kích thích tranh luận hoặc đồng cảm sâu sắc.















   - 2-3 câu ngắn nêu giải pháp & tính năng thực tế.















   - TUYỆT ĐỐI KHÔNG viết các câu kêu gọi xem link dưới bình luận/comment/bio (như "Link ở dưới phần bình luận nha", "Link chi tiết mình để dưới bình luận/bio nhé"). Chỉ tập trung vào nội dung review sản phẩm tự nhiên.















   - Kèm 3-5 hashtag đuôi.































3. HASHTAGS (Danh sách 7-8 tags):















   - Tránh tag quá chung chung 100M views (như #viral, #trending).















   - Hãy chọn tag ngách có tính chuyển đổi cao, tag giải quyết vấn đề, tag sản phẩm cụ thể.































4. GIẢI THÍCH CHIẾN LƯỢC (strategy_reason):















   - Tóm tắt 1-2 câu ngắn giải thích vì sao tiêu đề và cách tiếp cận mới này sẽ giúp video thoát flop và kích hoạt lại thuật toán đề xuất.































Trả về DUY NHẤT chuỗi JSON hợp lệ (KHÔNG bọc markdown ```json, không thêm chữ thừa nào ngoài JSON):















{{















  "title": "...",















  "description": "...",















  "hashtags": ["tag1", "tag2", "tag3", "tag4", "tag5", "tag6", "tag7", "tag8"],















  "strategy_reason": "..."















}}"""































        from google import genai















        client = genai.Client(api_key=api_key)































        models_to_try = ["gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite"]















        result_text = None















        last_err = None































        for model_name in models_to_try:















            try:















                resp = client.models.generate_content(model=model_name, contents=prompt)
                if resp and (resp.text or "").strip():
                    try:
                        from gemini_quota_monitor import record_gemini_usage
                        record_gemini_usage(api_key, model_name, "Tạo lại SEO / Cứu Flop")
                    except Exception:
                        pass















                    result_text = resp.text.strip()















                    break















            except Exception as me:















                last_err = me















                continue































        if not result_text:















            return jsonify({"success": False, "message": f"Gemini không phản hồi: {last_err}"}), 500































        if result_text.startswith("```"):















            result_text = re.sub(r'^```\w*\n?', '', result_text)















            result_text = re.sub(r'\n?```$', '', result_text.strip())































        result = json.loads(result_text.strip())















        return jsonify({















            "success": True,















            "title": result.get("title", ""),















            "description": result.get("description", ""),















            "hashtags": result.get("hashtags", []),















            "strategy_reason": result.get("strategy_reason", "")















        })































    except json.JSONDecodeError as e:















        return jsonify({"success": False, "message": f"Gemini trả về JSON không hợp lệ: {e}"}), 500















    except ImportError:















        return jsonify({"success": False, "message": "Chưa cài google-genai. Chạy: pip install google-genai"}), 500















    except Exception as e:















        return jsonify({"success": False, "message": f"Lỗi tối ưu flop AI: {str(e)}"}), 500























































@app.route("/api/analytics/optimized_flop_videos_list", methods=["GET"])







def get_optimized_flop_videos_list():







    """Lấy danh sách tất cả các video đã được quét và tối ưu bởi AI (cứu flop)."""







    try:







        from fetch_analytics import load_cached_analytics, _load_optimized_videos







        opt_cache = _load_optimized_videos()







        cached = load_cached_analytics()







        data = cached.get("data", {}) if isinstance(cached, dict) else {}







        brands_cfg = load_brands()















        enriched_list = []







        for v_id, opt in opt_cache.items():







            b_key = opt.get("brand_key", "")







            brand_name = brands_cfg.get(b_key, {}).get("name", b_key)







            p = (opt.get("platform") or "").lower()







            item = dict(opt)







            item["brand_name"] = brand_name







            







            # Khớp thông tin video từ analytics cache (views, thumbnail, url,...)







            matched = None







            if b_key in data and p in data[b_key].get("platforms", {}):







                for cv in data[b_key]["platforms"][p].get("videos", []):







                    if str(cv.get("id", "")).strip() == str(v_id).strip():







                        matched = cv







                        break







            







            if matched:







                item["views"] = matched.get("views", 0)







                item["likes"] = matched.get("likes", 0)







                item["comments"] = matched.get("comments", 0)







                item["url"] = matched.get("url", "")







                item["published_at"] = matched.get("published_at", "")







                item["thumbnail"] = matched.get("thumbnail", "")







                if not item.get("last_title"):







                    item["last_title"] = matched.get("title", "")







            else:







                item.setdefault("views", 0)







                item.setdefault("likes", 0)







                item.setdefault("comments", 0)







                item.setdefault("url", f"https://youtube.com/shorts/{v_id}" if "youtube" in p else f"https://facebook.com/reel/{v_id}")







                item.setdefault("thumbnail", "")







                item.setdefault("published_at", "")















            enriched_list.append(item)















        # Sắp xếp mới nhất lên đầu (theo thời gian tối ưu gần nhất)







        def _sort_key(x):







            return str(x.get("last_optimized_at") or "")







        enriched_list.sort(key=_sort_key, reverse=True)















        # Thống kê tổng quan







        yt_count = sum(1 for x in enriched_list if "youtube" in (x.get("platform") or "").lower())







        fb_count = sum(1 for x in enriched_list if "facebook" in (x.get("platform") or "").lower())







        round1_count = sum(1 for x in enriched_list if x.get("optimize_count") == 1)







        round2_count = sum(1 for x in enriched_list if x.get("optimize_count") == 2)







        round3_count = sum(1 for x in enriched_list if (x.get("optimize_count") or 0) >= 3)















        return jsonify({







            "success": True,







            "total": len(enriched_list),







            "stats": {







                "youtube": yt_count,







                "facebook": fb_count,







                "round1": round1_count,







                "round2": round2_count,







                "round3_or_more": round3_count







            },







            "videos": enriched_list







        })







    except Exception as e:







        return jsonify({"success": False, "message": str(e)}), 500























_FLOP_SETTINGS_DEFAULTS = {
    "enabled": True,
    "view_threshold": 200,
    "min_age_hours": 24,
    "max_age_hours": 96,
    "cooldown_hours": 24,
    "max_optimizations": 3,
    "batch_size_per_run": 20,
    "cache_max_age_hours": 3,
    "scan_limit_per_channel": 25,
    "min_views_rehook_hint": 20,
    "auto_schedule_enabled": True,
    "schedule_hours": ["09:00", "21:00"],
    "platforms": ["youtube", "facebook"],
    "ai_models": ["gemini-flash-lite-latest", "gemini-3-flash-preview", "gemini-flash-latest"],
}


def _load_flop_settings_dict():
    """Đọc POST/config/flop_settings.json kèm giá trị mặc định an toàn."""
    settings_file = os.path.join(POST_DIR, "config", "flop_settings.json")
    merged = dict(_FLOP_SETTINGS_DEFAULTS)
    if os.path.exists(settings_file):
        try:
            with open(settings_file, "r", encoding="utf-8") as sf:
                raw = json.load(sf) or {}
                if isinstance(raw, dict):
                    merged.update(raw)
        except Exception:
            pass
    return merged, settings_file


def _load_auto_flop_state_dict():
    """Đọc trạng thái chạy gần nhất của tiến trình cứu flop."""
    state_file = os.path.join(POST_DIR, "config", "auto_flop_state.json")
    if os.path.exists(state_file):
        try:
            with open(state_file, "r", encoding="utf-8") as sf:
                return json.load(sf) or {}
        except Exception:
            pass
    return {}


def _is_auto_flop_running():
    with _AUTO_FLOP_PROC_LOCK:
        return _AUTO_FLOP_PROC is not None and _AUTO_FLOP_PROC.poll() is None


@app.route("/api/analytics/auto_flop_log", methods=["GET"])
def get_auto_flop_log():
    """Lấy log và trạng thái gần nhất của tiến trình tự động cứu flop."""
    try:
        log_file = os.path.join(AFFILIATE_ROOT, "post1", "logs", "auto_flop_rescue.log")
        if not os.path.exists(log_file):
            log_file = os.path.join(BASE_DIR, "logs", "auto_flop_rescue.log")
        recent_logs = []
        if os.path.exists(log_file):
            with open(log_file, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
                recent_logs = [l.strip() for l in lines[-60:] if l.strip()]

        opt_cache = _load_optimized_videos()
        settings, _ = _load_flop_settings_dict()
        state = _load_auto_flop_state_dict()
        return jsonify({
            "success": True,
            "logs": recent_logs,
            "total_optimized_records": len(opt_cache),
            "settings": settings,
            "state": state,
            "running": _is_auto_flop_running(),
            "host_os": "windows" if sys.platform == "win32" else "mac"
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/analytics/flop_settings", methods=["GET", "POST"])
def analytics_flop_settings():
    """Đọc hoặc bật/tắt cấu hình Tự động Cứu Video Flop (hỗ trợ cả Mac và Windows)."""
    try:
        settings, settings_file = _load_flop_settings_dict()
        if request.method == "GET":
            return jsonify({
                "success": True,
                "settings": settings,
                "state": _load_auto_flop_state_dict(),
                "running": _is_auto_flop_running(),
                "host_os": "windows" if sys.platform == "win32" else "mac"
            })

        data = request.get_json(silent=True) or {}
        if "enabled" in data:
            is_enabled = bool(data["enabled"])
            settings["enabled"] = is_enabled
            if "auto_schedule_enabled" not in data:
                settings["auto_schedule_enabled"] = is_enabled
        if "auto_schedule_enabled" in data:
            settings["auto_schedule_enabled"] = bool(data["auto_schedule_enabled"])
        for int_key in ("view_threshold", "batch_size_per_run", "cache_max_age_hours", "min_views_rehook_hint"):
            if int_key in data:
                try:
                    settings[int_key] = max(1, int(data[int_key]))
                except Exception:
                    pass
        if isinstance(data.get("schedule_hours"), list) and data["schedule_hours"]:
            settings["schedule_hours"] = [str(s).strip() for s in data["schedule_hours"] if str(s).strip()]

        os.makedirs(os.path.dirname(settings_file), exist_ok=True)
        safe_json_write(settings_file, settings)
        status_txt = "BẬT" if settings.get("enabled", True) else "TẮT"
        host_label = "Windows" if sys.platform == "win32" else "Mac"
        return jsonify({
            "success": True,
            "settings": settings,
            "state": _load_auto_flop_state_dict(),
            "running": _is_auto_flop_running(),
            "host_os": "windows" if sys.platform == "win32" else "mac",
            "message": f"Đã {status_txt} Tự động Cứu Video Flop riêng trên máy {host_label}!"
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


_AUTO_FLOP_PROC = None
_AUTO_FLOP_PROC_LOCK = threading.Lock()


def _trigger_auto_flop_subprocess(force: bool = False):
    """Khởi chạy auto_rescue_flop.py ngầm, đảm bảo không chạy trùng tiến trình."""
    global _AUTO_FLOP_PROC
    import subprocess
    script_path = os.path.join(BASE_DIR, "auto_rescue_flop.py")
    if not os.path.exists(script_path):
        script_path = os.path.join(AFFILIATE_ROOT, "auto_rescue_flop.py")
    if not os.path.exists(script_path):
        return False, "missing", f"Không tìm thấy script auto_rescue_flop.py tại {BASE_DIR} hoặc {AFFILIATE_ROOT}"
    with _AUTO_FLOP_PROC_LOCK:
        if _AUTO_FLOP_PROC is not None and _AUTO_FLOP_PROC.poll() is None:
            return True, "already_running", "Tiến trình tự động cứu flop đang chạy ngầm!"
        win_py = os.path.join(AFFILIATE_ROOT, "python311", "python.exe")
        py_exe = win_py if (sys.platform == "win32" and os.path.exists(win_py)) else (sys.executable or "python3")
        cmd = [py_exe, "-u", script_path]
        if force:
            cmd.append("--force")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        _AUTO_FLOP_PROC = subprocess.Popen(cmd, cwd=BASE_DIR, creationflags=creationflags)
        return True, "started", "Đã kích hoạt tiến trình tự động cứu flop thành công! Tiến trình đang chạy ngầm và ghi log."


@app.route("/api/analytics/run_auto_flop_now", methods=["POST"])
def run_auto_flop_now_endpoint():
    """Kích hoạt tiến trình tự động cứu flop ngay lập tức (hỗ trợ cả Windows và macOS)."""
    try:
        data = request.get_json(silent=True) or {}
        force = bool(data.get("force", True))
        ok, state, msg = _trigger_auto_flop_subprocess(force=force)
        if not ok:
            return jsonify({"success": False, "message": msg}), 404
        return jsonify({
            "success": True,
            "already_running": (state == "already_running"),
            "message": msg
        })
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi kích hoạt cứu flop: {str(e)}"}), 500























@app.route("/api/update_video", methods=["POST"])















def update_video():















    """















    Cập nhật Tiêu đề, Mô tả, Thumbnail cho Video trên YouTube, Facebook, hoặc Thêm comment ghim cho Instagram















    """















    try:















        platform = request.form.get("platform", "").strip().lower()















        brand_key = request.form.get("brand_key", "").strip()















        video_id = request.form.get("video_id", "").strip()















        title = request.form.get("title")















        description = request.form.get("description")















        comment_text = request.form.get("comment_text")































        if not platform or not brand_key or not video_id:















            return jsonify({"success": False, "message": "Thiếu thông tin bắt buộc (platform, brand_key, video_id)"}), 400































        brands = load_brands()















        brand_cfg = brands.get(brand_key)















        if not brand_cfg:















            return jsonify({"success": False, "message": f"Không tìm thấy cấu hình cho kênh: {brand_key}"}), 404































        # Xử lý file thumbnail tải lên nếu có















        thumbnail_path = None















        if "thumbnail" in request.files:















            thumb_file = request.files["thumbnail"]















            if thumb_file and thumb_file.filename:















                import tempfile















                ext = os.path.splitext(thumb_file.filename)[1] or ".jpg"















                temp_thumb = tempfile.NamedTemporaryFile(delete=False, suffix=ext)















                thumb_file.save(temp_thumb.name)















                temp_thumb.close()















                thumbnail_path = temp_thumb.name































        try:















            if "youtube" in platform:















                res = update_youtube_video(















                    brand_cfg=brand_cfg,















                    video_id=video_id,















                    title=title,















                    description=description,















                    thumbnail_path=thumbnail_path















                )















            elif "facebook" in platform:















                res = update_facebook_video(















                    brand_cfg=brand_cfg,















                    video_id=video_id,















                    title=title,















                    description=description,















                    thumbnail_path=thumbnail_path















                )















            elif "instagram" in platform:















                res = update_instagram_post(















                    brand_cfg=brand_cfg,















                    media_id=video_id,















                    caption=description,















                    comment_text=comment_text















                )















            else:















                return jsonify({"success": False, "message": f"Nền tảng {platform} không hỗ trợ chỉnh sửa qua API"}), 400































            # Nếu cập nhật thành công, ghi nhận tăng số lần tối ưu















            if isinstance(res, dict) and res.get("success"):















                try:















                    strategy_reason = request.form.get("strategy_reason", "")















                    opt_count = record_video_optimization(















                        platform=platform,















                        brand_key=brand_key,















                        video_id=video_id,















                        new_title=title or "",















                        new_desc=description or "",















                        strategy_reason=strategy_reason















                    )















                    res["optimize_count"] = opt_count















                except Exception as e_rec:















                    print(f"⚠️ Lỗi record_video_optimization trong update_video: {e_rec}")































            return jsonify(res)















        finally:















            if thumbnail_path and os.path.exists(thumbnail_path):















                try:















                    os.remove(thumbnail_path)















                except Exception:















                    pass















    except Exception as e:















        return jsonify({"success": False, "message": str(e)}), 500































@app.route("/api/video/sync-yt-thumbnail-to-fb", methods=["POST"])















def sync_yt_thumbnail_to_fb_route():















    """















    1-Click đồng bộ Thumbnail từ YouTube sang Facebook Video.















    Payload: { "brand_key": "...", "fb_video_id": "...", "yt_video_id": "..." }















    """















    try:















        req_data = request.get_json(silent=True) or request.form















        brand_key = req_data.get("brand_key", "").strip()















        fb_video_id = req_data.get("fb_video_id", "").strip()















        yt_video_id = req_data.get("yt_video_id", "").strip()































        if not brand_key or not fb_video_id or not yt_video_id:















            return jsonify({"success": False, "message": "Thiếu tham số brand_key, fb_video_id hoặc yt_video_id"}), 400































        brands = load_brands()















        brand_cfg = brands.get(brand_key)















        if not brand_cfg:















            return jsonify({"success": False, "message": f"Không tìm thấy cấu hình cho kênh: {brand_key}"}), 404































        res = sync_youtube_thumbnail_to_facebook(















            brand_cfg=brand_cfg,















            fb_video_id=fb_video_id,















            yt_video_id=yt_video_id















        )















        return jsonify(res)















    except Exception as e:















        return jsonify({"success": False, "message": f"Lỗi đồng bộ thumbnail: {str(e)}"}), 500































@app.route("/api/video/get-yt-thumbnail", methods=["GET"])















def get_yt_thumbnail_route():















    """















    Lấy thông tin và link ảnh Thumbnail nét nhất từ YouTube (hỗ trợ ID hoặc URL).















    Query: ?yt_video_id=...















    """















    try:















        yt_vid = request.args.get("yt_video_id", "").strip()















        if not yt_vid:















            return jsonify({"success": False, "message": "Thiếu tham số yt_video_id"}), 400















        















        img_bytes, selected_url, mime = get_best_youtube_thumbnail_bytes(yt_vid)















        if not selected_url or not img_bytes:















            return jsonify({"success": False, "message": f"Không thể lấy thumbnail cho video: {yt_vid}"}), 404















        















        m_id = re.search(r'(?:v=|\/shorts\/|\/embed\/|\/v\/|youtu\.be\/|\/vi\/)?([a-zA-Z0-9_-]{11})', yt_vid)















        clean_id = m_id.group(1) if m_id else yt_vid















        















        return jsonify({















            "success": True,















            "yt_video_id": clean_id,















            "thumbnail_url": selected_url,















            "bytes_size": len(img_bytes),















            "mime_type": mime,















            "download_url": f"/api/video/download-yt-thumbnail?yt_video_id={clean_id}"















        })















    except Exception as e:















        return jsonify({"success": False, "message": str(e)}), 500































@app.route("/api/video/download-yt-thumbnail", methods=["GET"])















def download_yt_thumbnail_route():















    """















    Tải file ảnh Thumbnail chất lượng cao từ YouTube trực tiếp về máy tính (.jpg).















    Query: ?yt_video_id=...















    """















    try:















        from io import BytesIO















        yt_vid = request.args.get("yt_video_id", "").strip()















        if not yt_vid:















            return jsonify({"success": False, "message": "Thiếu tham số yt_video_id"}), 400















        















        img_bytes, selected_url, mime = get_best_youtube_thumbnail_bytes(yt_vid)















        if not img_bytes:















            return jsonify({"success": False, "message": "Không thể tải thumbnail từ YouTube"}), 404















        















        m_id = re.search(r'(?:v=|\/shorts\/|\/embed\/|\/v\/|youtu\.be\/|\/vi\/)?([a-zA-Z0-9_-]{11})', yt_vid)















        clean_id = m_id.group(1) if m_id else "youtube"















        















        return send_file(















            BytesIO(img_bytes),















            mimetype=mime or "image/jpeg",















            as_attachment=True,















            download_name=f"{clean_id}_thumbnail.jpg"















        )















    except Exception as e:















        return jsonify({"success": False, "message": str(e)}), 500































# ─────────────────────────────────────────────────────────────────────────────















# TẠO & XUẤT FILE BATCH CUSTOM LINKS (.XLSX) CHO 7 NỀN TẢNG (SHOPEE AFFILIATE)















# ─────────────────────────────────────────────────────────────────────────────































@app.route("/api/generate_batch_custom_links", methods=["POST"])















def generate_batch_custom_links():















    """















    Tạo file Batch Custom Links.xlsx đúng cấu trúc Shopee Affiliate:















    - 6 Cột chuẩn: ['Liên kết gốc', 'Sub_id1', 'Sub_id2', 'Sub_id3', 'Sub_id4', 'Sub_id5']















    - 7 Nền tảng: facebook, instagram, threads, shopeevideo, zalovideo, pinterest, youtube















    - 1 link gốc -> 7 dòng; 2 link gốc -> 14 dòng; N link -> N * 7 dòng















    - Lưu file vào: C:\\Affiliate\\<BrandFolder>\\Link gốc\\<Folder>\\Batch Custom Links.xlsx















    - Trả về đường dẫn và download_url để tự động tải về















    """















    try:















        data = request.json or {}















        brand_key = (data.get("brand_key") or "").strip()















        raw_links = data.get("links") or []















        sub2_prefix = (data.get("sub2_prefix") or "").strip()















        video_path = (data.get("video_path") or "").strip()































        if not brand_key:















            return jsonify({"success": False, "message": "Thiếu mã kênh (brand_key)"}), 400































        # Lọc danh sách link Shopee hợp lệ (dedup & giới hạn cứng tối đa 3 sản phẩm/video)
        clean_links = []
        for l in raw_links:
            u = str(l).strip()
            if (u.startswith("http://") or u.startswith("https://")) and u not in clean_links:
                clean_links.append(u)
        clean_links = clean_links[:3]

        if not clean_links:
            return jsonify({"success": False, "message": "Vui lòng nhập ít nhất 1 đường link Shopee gốc hợp lệ!"}), 400































        brands = load_brands()















        b_data = brands.get(brand_key, {})















        folder_name = b_data.get("folder", brand_key)































        channel_sub3 = get_brand_sub_id3(brand_key)































        # Tạo openpyxl Workbook















        wb = openpyxl.Workbook()















        ws = wb.active















        ws.title = "Sheet1"































        # 6 Cột chuẩn















        headers = ["Liên kết gốc", "Sub_id1", "Sub_id2", "Sub_id3", "Sub_id4", "Sub_id5"]















        ws.append(headers)































        video_name = os.path.splitext(os.path.basename(video_path))[0] if video_path else ""































        # Ghi các dòng: gom theo từng nền tảng (7 nền tảng)















        total_rows = 0















        for plat in BATCH_CUSTOM_PLATFORMS:















            for idx, link in enumerate(clean_links, start=1):















                sub2 = make_sub_id2(link, idx=idx, prefix=sub2_prefix, video_name=video_name)















                ws.append([link, plat, sub2, channel_sub3, "video", "organic"])















                total_rows += 1































        # Xác định thư mục lưu file: Lưu thẳng vào folder chứa video















        target_dir = ""















        if video_path:















            raw_vpath = video_path.strip().strip('"').strip("'")















            if os.path.isabs(raw_vpath):















                # Đường dẫn tuyệt đối như C:\Affiliate\Nói Thật Dùng Thật\Video_việt_hóa\Video chưa đăng\đợt 4\9\9.mp4















                if os.path.isdir(raw_vpath):















                    target_dir = raw_vpath















                else:















                    target_dir = os.path.dirname(raw_vpath)















            else:















                # Đường dẫn tương đối















                brand_dir = os.path.join(AFFILIATE_ROOT, folder_name)















                candidate_paths = [















                    os.path.join(brand_dir, raw_vpath),















                    os.path.join(brand_dir, "Video_việt_hóa", "Video chưa đăng", raw_vpath),















                    os.path.join(brand_dir, "video_việt_hóa", "video chua dang", raw_vpath),















                    os.path.join(brand_dir, "Video chưa đăng", raw_vpath),















                ]















                for cand in candidate_paths:















                    if os.path.exists(cand):















                        target_dir = cand if os.path.isdir(cand) else os.path.dirname(cand)















                        break















                if not target_dir:















                    base_cand = os.path.join(brand_dir, raw_vpath)















                    target_dir = base_cand if os.path.isdir(base_cand) else os.path.dirname(base_cand)































        if target_dir:















            os.makedirs(target_dir, exist_ok=True)















        else:















            # Fallback nếu chưa có đường dẫn video: lưu vào thư mục Link gốc















            brand_dir = os.path.join(AFFILIATE_ROOT, folder_name)















            link_goc_base = os.path.join(brand_dir, "Link gốc")















            os.makedirs(link_goc_base, exist_ok=True)































            sub_folder = ""















            if sub2_prefix:















                sub_folder = sub2_prefix















            else:















                first_name = extract_product_name_from_url(clean_links[0])















                if first_name:















                    sub_folder = first_name[:25].strip()































            if not sub_folder:















                sub_folder = datetime.now().strftime("%Y%m%d_%H%M%S")































            sub_folder_clean = re.sub(r'[\\/*?:"<>|]', '_', sub_folder).strip()















            target_dir = os.path.join(link_goc_base, sub_folder_clean)















            os.makedirs(target_dir, exist_ok=True)































        target_filepath = os.path.join(target_dir, "Batch Custom Links.xlsx")















        wb.save(target_filepath)































        # Tự động lưu link gốc vào file danh sách tổng hợp (dạng Chưa có link rút gọn)















        try:















            import sys















            if r"C:\Affiliate" not in sys.path: sys.path.append(r"C:\Affiliate")















            from link_tracker_sync import record_pasted_origin_links















            record_pasted_origin_links(folder_name, clean_links)















        except Exception as _e_sync:















            print(f"⚠️ Lỗi lưu link gốc vào file danh sách: {_e_sync}")































        import urllib.parse















        encoded_path = urllib.parse.quote(target_filepath)















        download_url = f"/api/download_batch_custom_links?path={encoded_path}"







        # Tự động tải ảnh HD sản phẩm từ link Shopee về thư mục chứa video



        downloaded_products = []



        try:



            import sys
            post1_dir_local = os.path.dirname(os.path.abspath(__file__))
            aff_root_local = os.path.dirname(post1_dir_local)
            for p_cand in (post1_dir_local, aff_root_local, r"C:\Affiliate"):
                if os.path.exists(p_cand) and p_cand not in sys.path:
                    sys.path.append(p_cand)
            from shopee_image_helper import fetch_shopee_image_with_fallbacks

            print(f"📸 Bắt đầu tự động tải ảnh HD cho {len(clean_links)} link Shopee vào thư mục {target_dir}...", flush=True)

            for idx, lnk in enumerate(clean_links, start=1):
                try:
                    p_info = fetch_shopee_image_with_fallbacks(lnk, save_dir=target_dir, file_prefix=f"product_{idx}")
                    p_path = p_info.get("saved_path") or ""
                    enc_p_path = urllib.parse.quote(p_path) if p_path else ""
                    downloaded_products.append({
                        "index": idx,
                        "title": p_info.get("title") or f"Sản phẩm {idx}",
                        "image_url": p_info.get("image_url", ""),
                        "saved_path": p_path,
                        "preview_url": f"/api/serve_product_image?path={enc_p_path}" if p_path else (p_info.get("image_url") or ""),
                        "link": lnk
                    })
                except Exception as _ep:
                    print(f"⚠️ Lỗi tải ảnh sản phẩm #{idx} ({lnk}): {_ep}", flush=True)
        except Exception as _e_shopee:
            print(f"⚠️ Lỗi module shopee_image_helper: {_e_shopee}", flush=True)



































        result_data = {



            "success": True,



            "exists": True,



            "message": f"Đã tạo file Batch Custom Links thành công ({len(clean_links)} link × 7 nền tảng = {total_rows} dòng)!",



            "file_path": target_filepath,



            "file_name": "Batch Custom Links.xlsx",



            "rows_count": total_rows,



            "links_count": len(clean_links),



            "download_url": download_url,



            "products": downloaded_products,



            "origin_links": clean_links



        }



        try:



            info_json_path = os.path.join(target_dir, "batch_custom_links_info.json")



            with open(info_json_path, "w", encoding="utf-8") as _fj:



                json.dump(result_data, _fj, ensure_ascii=False, indent=2)



        except Exception as _e_json:



            print(f"⚠️ Lỗi lưu batch_custom_links_info.json: {_e_json}")







        return jsonify(result_data)















    except Exception as e:















        print(f"❌ Lỗi tạo file Batch Custom Links: {e}", flush=True)















        return jsonify({"success": False, "message": f"Lỗi tạo file Excel: {str(e)}"}), 500































@app.route("/api/download_batch_custom_links", methods=["GET"])















def download_batch_custom_links():















    """Tải trực tiếp file Batch Custom Links.xlsx về máy tính qua trình duyệt"""















    try:















        path = request.args.get("path", "").strip()















        if not path or not os.path.exists(path):















            return jsonify({"success": False, "message": "Không tìm thấy file"}), 404















        abs_path = os.path.abspath(path)















        return send_file(abs_path, as_attachment=True, download_name="Batch Custom Links.xlsx")















    except Exception as e:















        return jsonify({"success": False, "message": str(e)}), 500















































@app.route("/api/serve_product_image", methods=["GET"])



def serve_product_image():



    """Phục vụ ảnh sản phẩm cục bộ để hiển thị thumbnail trực tiếp trên dashboard"""



    try:



        path = request.args.get("path", "").strip()



        if not path or not os.path.exists(path):



            return jsonify({"error": "File not found"}), 404



        mime_guessed, _ = mimetypes.guess_type(path)
        return send_file(os.path.abspath(path), mimetype=mime_guessed or "image/jpeg")



    except Exception as e:



        return jsonify({"error": str(e)}), 500











@app.route("/api/check_batch_custom_links", methods=["POST"])



def check_batch_custom_links():



    """



    Kiểm tra xem folder chứa video đã có file 'Batch Custom Links.xlsx' và ảnh sản phẩm hay chưa.



    Nếu có, trả về đầy đủ metadata để giao diện tự động khôi phục khối hiển thị (khi reload trang hoặc đổi video).



    """



    try:



        data = request.json or {}



        brand_key = (data.get("brand_key") or "").strip()



        video_path = (data.get("video_path") or "").strip()







        if not video_path:



            return jsonify({"success": True, "exists": False, "message": "Chưa có video_path"}), 200







        brands = load_brands()



        b_data = brands.get(brand_key, {})



        folder_name = b_data.get("folder", brand_key)







        target_dir = ""



        raw_vpath = video_path.strip().strip('"').strip("'")



        if os.path.isabs(raw_vpath):



            if os.path.isdir(raw_vpath):



                target_dir = raw_vpath



            else:



                target_dir = os.path.dirname(raw_vpath)



        else:



            brand_dir = os.path.join(AFFILIATE_ROOT, folder_name)



            candidate_paths = [



                os.path.join(brand_dir, raw_vpath),



                os.path.join(brand_dir, "Video_việt_hóa", "Video chưa đăng", raw_vpath),



                os.path.join(brand_dir, "video_việt_hóa", "video chưa đăng", raw_vpath),



                os.path.join(brand_dir, "Video_việt_hóa", "video chưa đăng", raw_vpath),



                os.path.join(brand_dir, "video_việt_hóa", "video chua dang", raw_vpath),



                os.path.join(brand_dir, "Video chưa đăng", raw_vpath),



                os.path.join(brand_dir, "video chưa đăng", raw_vpath),



            ]



            for cand in candidate_paths:



                if os.path.exists(cand):



                    target_dir = cand if os.path.isdir(cand) else os.path.dirname(cand)



                    break



            if not target_dir:



                base_cand = os.path.join(brand_dir, raw_vpath)



                target_dir = base_cand if os.path.isdir(base_cand) else os.path.dirname(base_cand)







        if not target_dir or not os.path.exists(target_dir):



            return jsonify({"success": True, "exists": False}), 200







        target_filepath = os.path.join(target_dir, "Batch Custom Links.xlsx")



        if not os.path.exists(target_filepath):



            return jsonify({"success": True, "exists": False}), 200







        import urllib.parse



        encoded_path = urllib.parse.quote(target_filepath)



        download_url = f"/api/download_batch_custom_links?path={encoded_path}"







        # Kiểm tra file batch_custom_links_info.json đã lưu sẵn



        info_json_path = os.path.join(target_dir, "batch_custom_links_info.json")



        if os.path.exists(info_json_path):



            try:



                with open(info_json_path, "r", encoding="utf-8") as _fj:



                    info_data = json.load(_fj)



                if isinstance(info_data, dict) and info_data.get("file_path"):



                    info_data["download_url"] = download_url



                    for p in info_data.get("products", []):



                        sp = p.get("saved_path") or ""



                        if sp and os.path.exists(sp):



                            p["preview_url"] = f"/api/serve_product_image?path={urllib.parse.quote(sp)}"



                    info_data["success"] = True



                    info_data["exists"] = True



                    return jsonify(info_data)



            except Exception as _e_load_info:



                print(f"⚠️ Lỗi đọc batch_custom_links_info.json: {_e_load_info}")







        # Đọc trực tiếp từ Batch Custom Links.xlsx



        wb = openpyxl.load_workbook(target_filepath, data_only=True)



        ws = wb.active



        rows = list(ws.iter_rows(values_only=True))



        data_rows = rows[1:] if len(rows) > 1 else []



        clean_links = []



        for r in data_rows:



            if r and r[0] and str(r[0]).startswith("http") and str(r[0]) not in clean_links:



                clean_links.append(str(r[0]))







        total_rows = len(data_rows)



        links_count = len(clean_links) if clean_links else 1







        # Nạp cache Shopee để lấy tiêu đề và ảnh



        cache_file = r"C:\Affiliate\shopee_product_cache.json"



        shopee_cache = {}



        if os.path.exists(cache_file):



            try:



                with open(cache_file, "r", encoding="utf-8") as _cf:



                    shopee_cache = json.load(_cf)



            except:



                pass







        import glob



        products = []



        for idx, lnk in enumerate(clean_links, start=1):



            c_info = shopee_cache.get(lnk) or {}



            title = c_info.get("title") or ""



            saved_path = c_info.get("saved_path") or ""



            if not saved_path or not os.path.exists(saved_path):



                cand_exact = os.path.join(target_dir, f"product_{idx}.jpg")



                if os.path.exists(cand_exact):



                    saved_path = cand_exact



                else:



                    cand_list = glob.glob(os.path.join(target_dir, f"product_{idx}_*.jpg")) + glob.glob(os.path.join(target_dir, f"product_{idx}_*.png"))



                    if cand_list:



                        saved_path = cand_list[0]



            if not title:



                base_name = os.path.basename(saved_path) if saved_path else ""



                if f"product_{idx}_" in base_name:



                    title = os.path.splitext(base_name.split(f"product_{idx}_")[-1])[0]



                else:



                    title = f"Sản phẩm {idx}"







            enc_sp = urllib.parse.quote(saved_path) if saved_path else ""



            products.append({



                "index": idx,



                "title": title,



                "image_url": c_info.get("image_url", ""),



                "saved_path": saved_path,



                "preview_url": f"/api/serve_product_image?path={enc_sp}" if saved_path else (c_info.get("image_url") or ""),



                "link": lnk



            })







        result = {



            "success": True,



            "exists": True,



            "file_path": target_filepath,



            "file_name": "Batch Custom Links.xlsx",



            "rows_count": total_rows,



            "links_count": links_count,



            "download_url": download_url,



            "products": products,



            "origin_links": clean_links



        }



        try:



            with open(info_json_path, "w", encoding="utf-8") as _fj:



                json.dump(result, _fj, ensure_ascii=False, indent=2)



        except Exception:



            pass







        return jsonify(result)



    except Exception as e:



        print(f"❌ Lỗi check_batch_custom_links: {e}", flush=True)



        return jsonify({"success": False, "exists": False, "message": str(e)}), 500




















import os
import sys
import glob
import csv
import json
import re
import threading
from datetime import datetime

# Helper functions to be placed in app.py

def clean_orig_url(url: str) -> str:
    if not url:
        return ""
    u = str(url).strip()
    if "?" in u:
        u = u.split("?")[0]
    return u.rstrip("/")


def parse_existing_csv_products(csv_path):
    """
    Đọc file CSV và gom nhóm theo từng sản phẩm (giới hạn cứng tối đa 3 sản phẩm).
    """
    if not os.path.exists(csv_path):
        return []

    encodings = ["utf-8-sig", "utf-8", "cp1258", "latin1"]
    rows = []
    for enc in encodings:
        try:
            with open(csv_path, "r", encoding=enc, errors="replace") as f:
                reader = csv.reader(f)
                for r in reader:
                    if any(r):
                        rows.append([str(c or "").strip() for c in r])
            if rows:
                break
        except Exception:
            continue

    if not rows or len(rows) < 2:
        return []

    header = [c.lower() for c in rows[0]]
    goc_col, sub1_col, sub2_col, custom_col, name_col = 0, 1, 2, 6, None
    for idx, h in enumerate(header):
        if any(k in h for k in ["liên kết gốc", "lien ket goc", "link gốc"]):
            goc_col = idx
        elif any(k in h for k in ["sub_id1", "sub1", "nền tảng"]):
            sub1_col = idx
        elif any(k in h for k in ["sub_id2", "sub2"]):
            sub2_col = idx
        elif any(k in h for k in ["chuyển đổi", "chuyen doi", "short", "rút gọn"]):
            custom_col = idx
        elif any(k in h for k in ["tên sản phẩm", "ten san pham", "title", "name"]):
            name_col = idx

    products_map = {}
    order_keys = []

    for r in rows[1:]:
        if not any(r):
            continue
        orig = r[goc_col] if len(r) > goc_col else ""
        sub1 = (r[sub1_col] if len(r) > sub1_col else "").lower()
        sub2 = r[sub2_col] if len(r) > sub2_col else ""
        custom = r[custom_col] if len(r) > custom_col else ""
        p_name = r[name_col] if (name_col is not None and len(r) > name_col) else ""

        key = clean_orig_url(orig) if orig else (sub2 or custom)
        if not key:
            continue

        if key not in products_map:
            if len(order_keys) >= 3:
                continue
            order_keys.append(key)
            products_map[key] = {
                "orig_url": orig,
                "name": p_name or extract_product_name_from_url(orig) or f"Sản phẩm {len(order_keys) + 1}",
                "sub2": sub2,
                "platform_links": {}
            }

        if sub1 and custom:
            products_map[key]["platform_links"][sub1] = custom
        elif custom and not products_map[key]["platform_links"]:
            for plat in BATCH_CUSTOM_PLATFORMS:
                products_map[key]["platform_links"][plat] = custom

    return [products_map[k] for k in order_keys]


def merge_and_write_video_csv(folder_path, new_items=None, new_raw_rows=None, brand_key=None, video_path=None, goc_col=0, sub1_col=1, sub2_col=2, custom_col=6, replace_existing=False):
    """
    Ghi/gộp sản phẩm trong folder video:
    - Nếu replace_existing=True (khi phân bổ Master CSV mới): thay thế sạch sản phẩm cũ để KHÔNG dính link cũ hoặc vượt quá 3 sản phẩm.
    - Giới hạn cứng TỐI ĐA 3 sản phẩm, không bị trùng lặp.
    - Ghi lại 1 file AffiliateBatchCustomLinks.csv DUY NHẤT chuẩn 7 nền tảng.
    """
    MAX_PRODS = 3
    if not folder_path or not os.path.exists(folder_path):
        return {"success": False, "message": f"Thư mục không tồn tại: {folder_path}"}

    existing_products = []
    seen_keys = set()
    main_csv = os.path.join(folder_path, "AffiliateBatchCustomLinks.csv")

    if not replace_existing:
        # 1. Đọc AffiliateBatchCustomLinks.csv chính nếu đã có
        if os.path.exists(main_csv):
            for p in parse_existing_csv_products(main_csv):
                k = clean_orig_url(p.get("orig_url")) or p.get("name")
                if k and k not in seen_keys and len(existing_products) < MAX_PRODS:
                    seen_keys.add(k)
                    existing_products.append(p)

        # 2. Đọc các file CSV khác trong folder (nếu có file cũ từ Shopee tải về)
        for f in glob.glob(os.path.join(folder_path, "*.csv")):
            if os.path.abspath(f) == os.path.abspath(main_csv):
                continue
            for p in parse_existing_csv_products(f):
                k = clean_orig_url(p.get("orig_url")) or p.get("name")
                if k and k not in seen_keys and len(existing_products) < MAX_PRODS:
                    seen_keys.add(k)
                    existing_products.append(p)

    # 3. Gộp new_items (dạng dict object)
    if new_items:
        for item in new_items:
            orig = item.get("orig_url") or item.get("link") or ""
            name = item.get("matched_name") or item.get("name") or item.get("detected_name") or ""
            shorts = item.get("all_short_urls") or []
            primary_short = item.get("short_url") or item.get("primary_short_url") or item.get("primary_link") or (shorts[0] if shorts else orig)

            k = clean_orig_url(orig) if orig else name
            if not k:
                continue

            found_p = None
            for ep in existing_products:
                ep_k = clean_orig_url(ep.get("orig_url")) or ep.get("name")
                if ep_k == k:
                    found_p = ep
                    break

            if found_p:
                if shorts and len(shorts) >= len(BATCH_CUSTOM_PLATFORMS):
                    for idx, plat in enumerate(BATCH_CUSTOM_PLATFORMS):
                        found_p["platform_links"][plat] = shorts[idx]
                elif primary_short:
                    for plat in BATCH_CUSTOM_PLATFORMS:
                        if not found_p["platform_links"].get(plat):
                            found_p["platform_links"][plat] = primary_short
            else:
                if len(existing_products) < MAX_PRODS:
                    plat_map = {}
                    if shorts and len(shorts) >= len(BATCH_CUSTOM_PLATFORMS):
                        for idx, plat in enumerate(BATCH_CUSTOM_PLATFORMS):
                            plat_map[plat] = shorts[idx]
                    elif primary_short:
                        for plat in BATCH_CUSTOM_PLATFORMS:
                            plat_map[plat] = primary_short
                    elif orig:
                        for plat in BATCH_CUSTOM_PLATFORMS:
                            plat_map[plat] = orig

                    new_p = {
                        "orig_url": orig,
                        "name": name or extract_product_name_from_url(orig) or f"Sản phẩm {len(existing_products)+1}",
                        "sub2": item.get("sub2", ""),
                        "platform_links": plat_map
                    }
                    existing_products.append(new_p)

    # 4. Gộp new_raw_rows (từ Master CSV)
    if new_raw_rows:
        for r in new_raw_rows:
            orig = r[goc_col] if len(r) > goc_col else ""
            sub1 = (r[sub1_col] if len(r) > sub1_col else "").lower()
            sub2 = r[sub2_col] if len(r) > sub2_col else ""
            custom = r[custom_col] if len(r) > custom_col else ""
            k = clean_orig_url(orig) if orig else sub2
            if not k:
                continue

            found_p = None
            for ep in existing_products:
                ep_k = clean_orig_url(ep.get("orig_url")) or ep.get("sub2")
                if ep_k == k:
                    found_p = ep
                    break

            if found_p:
                if sub1 and custom:
                    found_p["platform_links"][sub1] = custom
            else:
                if len(existing_products) < MAX_PRODS:
                    new_p = {
                        "orig_url": orig,
                        "name": extract_product_name_from_url(orig) or f"Sản phẩm {len(existing_products)+1}",
                        "sub2": sub2,
                        "platform_links": {sub1: custom} if (sub1 and custom) else {}
                    }
                    existing_products.append(new_p)

    if not existing_products:
        return {"success": False, "message": "Không có sản phẩm nào để tạo file CSV!"}

    # Giới hạn cứng tối đa 3 sản phẩm
    final_products = existing_products[:MAX_PRODS]

    # Xóa ảnh product_4.jpg thừa (nếu trước đây từng lưu 4 sản phẩm)
    if replace_existing:
        _extra_img = os.path.join(folder_path, "product_4.jpg")
        if os.path.exists(_extra_img):
            try:
                os.remove(_extra_img)
            except Exception:
                pass

    channel_sub3 = get_brand_sub_id3(brand_key) if brand_key else "affiliate"
    video_name = os.path.splitext(os.path.basename(video_path))[0] if video_path else ""

    csv_header = ["Liên kết gốc", "Sub_id1", "Sub_id2", "Sub_id3", "Sub_id4", "Sub_id5", "Liên kết chuyển đổi", "Lí do thất bại", "Tên sản phẩm"]
    csv_rows = []

    for idx, p in enumerate(final_products, start=1):
        orig_url = p.get("orig_url") or ""
        sub2 = p.get("sub2") or make_sub_id2(orig_url, idx=idx, video_name=video_name)
        p_name = p.get("name") or f"Sản phẩm {idx}"

        # Đảm bảo có đủ 7 nền tảng
        first_available = next((v for v in p.get("platform_links", {}).values() if v), orig_url)

        for plat in BATCH_CUSTOM_PLATFORMS:
            c_link = p.get("platform_links", {}).get(plat) or first_available
            csv_rows.append([
                orig_url,
                plat,
                sub2,
                channel_sub3,
                "video",
                "organic",
                c_link,
                "",
                p_name
            ])

    # Ghi file AffiliateBatchCustomLinks.csv duy nhất
    with open(main_csv, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(csv_header)
        writer.writerows(csv_rows)

    # Tải ảnh sản phẩm trong background thread (không block request)
    def _download_images_bg():
        try:
            from shopee_image_helper import fetch_shopee_image_with_fallbacks
            for idx, p in enumerate(final_products, start=1):
                img_path = os.path.join(folder_path, f"product_{idx}.jpg")
                if not os.path.exists(img_path) and p.get("orig_url"):
                    try:
                        fetch_shopee_image_with_fallbacks(
                            p["orig_url"],
                            save_dir=folder_path,
                            file_prefix=f"product_{idx}",
                            title_hint=p.get("name") or ""
                        )
                    except Exception:
                        pass
        except Exception:
            pass

    threading.Thread(target=_download_images_bg, daemon=True).start()

    # Tạo tag lines cho frontend
    tag_lines = []
    for p in final_products:
        p_name = p.get("name") or "Sản phẩm"
        for plat in BATCH_CUSTOM_PLATFORMS:
            lnk = p.get("platform_links", {}).get(plat)
            if lnk:
                tag_lines.append(f"{plat}: {lnk}")

    return {
        "success": True,
        "csv_path": main_csv,
        "count": len(final_products),
        "total_rows": len(csv_rows),
        "products": final_products,
        "tag_lines": tag_lines
    }



@app.route("/api/sync_video_product_to_folder", methods=["POST"])
def sync_video_product_to_folder():
    """
    API nhận 1 hoặc nhiều sản phẩm từ frontend (khi bấm 'Nạp Link Này' hoặc 'Nạp Vào Video Này'
    hoặc dán nhanh link affiliate), tự động GỘP vào file AffiliateBatchCustomLinks.csv
    trong folder video và tự động tải ảnh product_*.jpg.
    """
    try:
        data = request.get_json(silent=True) or request.json or {}
        brand_key = (data.get("brand_key") or "").strip()
        video_path = (data.get("video_path") or "").strip()
        product = data.get("product") or {}
        products_list = data.get("products") or []
        quick_url = (data.get("quick_url") or "").strip()

        if not video_path:
            return jsonify({"success": False, "message": "Vui lòng chọn hoặc nhập đường dẫn video cho kênh này trước!"}), 400

        items_to_add = []
        if product and isinstance(product, dict) and any(product.values()):
            items_to_add.append(product)
        if products_list and isinstance(products_list, list):
            items_to_add.extend([p for p in products_list if isinstance(p, dict)])

        if quick_url:
            u_clean = quick_url.strip()
            if u_clean.startswith("http://") or u_clean.startswith("https://"):
                resolved_orig = u_clean
                primary_s = u_clean
                if "s.shopee.vn" in u_clean or "shp.ee" in u_clean:
                    try:
                        import sys
                        if r"C:\Affiliate" not in sys.path:
                            sys.path.append(r"C:\Affiliate")
                        from link_tracker_sync import resolve_short_url
                        resolved_orig = resolve_short_url(u_clean) or u_clean
                    except Exception:
                        pass
                p_title = extract_product_name_from_url(resolved_orig) or "Sản phẩm mới"
                items_to_add.append({
                    "name": p_title,
                    "orig_url": resolved_orig,
                    "short_url": primary_s,
                    "primary_short_url": primary_s,
                    "primary_link": primary_s,
                    "all_short_urls": [primary_s]
                })

        if not items_to_add:
            return jsonify({"success": False, "message": "Chưa có thông tin sản phẩm cần nạp vào video!"}), 400

        brands = load_brands()
        b_data = brands.get(brand_key, {})
        folder_name = b_data.get("folder", brand_key)

        raw_vpath = video_path.strip().strip('"').strip("'")
        target_dir = ""
        if os.path.isabs(raw_vpath):
            target_dir = raw_vpath if os.path.isdir(raw_vpath) else os.path.dirname(raw_vpath)
        else:
            brand_dir = os.path.join(AFFILIATE_ROOT, folder_name)
            candidate_paths = [
                os.path.join(brand_dir, raw_vpath),
                os.path.join(brand_dir, "Video_việt_hóa", "Video chưa đăng", raw_vpath),
                os.path.join(brand_dir, "video_việt_hóa", "video chua dang", raw_vpath),
                os.path.join(brand_dir, "Video chưa đăng", raw_vpath),
            ]
            for cand in candidate_paths:
                if os.path.exists(cand):
                    target_dir = cand if os.path.isdir(cand) else os.path.dirname(cand)
                    break
            if not target_dir:
                base_cand = os.path.join(brand_dir, raw_vpath)
                target_dir = base_cand if os.path.isdir(base_cand) else os.path.dirname(base_cand)

        if not target_dir or not os.path.exists(target_dir):
            if target_dir:
                os.makedirs(target_dir, exist_ok=True)
            else:
                return jsonify({"success": False, "message": f"Không xác định được thư mục video: {video_path}"}), 400

        merge_res = merge_and_write_video_csv(target_dir, new_items=items_to_add, brand_key=brand_key, video_path=video_path)
        if not merge_res.get("success"):
            return jsonify({"success": False, "message": merge_res.get("message", "Lỗi gộp CSV")}), 500

        main_csv = merge_res["csv_path"]
        parsed_products = parse_link_file(main_csv)
        tag_lines = []
        if parsed_products:
            for p in parsed_products:
                plat = p.get("platform") or ""
                link = p.get("link") or ""
                if plat and link:
                    tag_lines.append(f"{plat}: {link}")
                elif link:
                    tag_lines.append(link)
        else:
            tag_lines = merge_res.get("tag_lines", [])

        return jsonify({
            "success": True,
            "csv_path": main_csv,
            "count": merge_res.get("count", 1),
            "total_rows": merge_res.get("total_rows", 7),
            "products": parsed_products or merge_res.get("products", []),
            "tag_lines": tag_lines,
            "message": f"🎯 Đã tự động gộp sản phẩm vào file CSV của video ({merge_res.get('count', 1)} SP)!"
        })
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi đồng bộ sản phẩm: {str(e)}"}), 500



@app.route("/api/copy_latest_published_csv", methods=["POST"])
def api_copy_latest_published_csv():
    """Tự động copy file CSV affiliate từ video đã đăng gần nhất của kênh vào thư mục video hiện tại."""
    try:
        data = request.get_json(silent=True) or request.json or {}
        brand_key = (data.get("brand_key") or "").strip()
        video_path = (data.get("video_path") or "").strip()
        res = _copy_latest_published_csv_to_video_folder(brand_key, video_path)
        return jsonify(res), (200 if res.get("success") else 404)
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi copy CSV video gần nhất: {e}"}), 500


@app.route("/api/load_folder_link_file", methods=["POST"])
def load_folder_link_file():
    """
    Quét và TỰ ĐỘNG GỘP (MERGE) toàn bộ file CSV trong folder video thành 1 file
    AffiliateBatchCustomLinks.csv duy nhất, sau đó nạp các link custom cho giao diện.
    """
    try:
        data = request.get_json(silent=True) or request.json or {}
        brand_key = (data.get("brand_key") or "").strip()
        video_path = (data.get("video_path") or "").strip()

        if not video_path:
            return jsonify({"success": False, "found": False, "message": "Vui lòng chọn hoặc nhập đường dẫn video trước!"}), 400

        brands = load_brands()
        b_data = brands.get(brand_key, {})
        folder_name = b_data.get("folder", brand_key)

        raw_vpath = video_path.strip().strip('"').strip("'")
        target_dir = ""
        if os.path.isabs(raw_vpath):
            target_dir = raw_vpath if os.path.isdir(raw_vpath) else os.path.dirname(raw_vpath)
        else:
            brand_dir = os.path.join(AFFILIATE_ROOT, folder_name)
            candidate_paths = [
                os.path.join(brand_dir, raw_vpath),
                os.path.join(brand_dir, "Video_việt_hóa", "Video chưa đăng", raw_vpath),
                os.path.join(brand_dir, "video_việt_hóa", "video chua dang", raw_vpath),
                os.path.join(brand_dir, "Video chưa đăng", raw_vpath),
            ]
            for cand in candidate_paths:
                if os.path.exists(cand):
                    target_dir = cand if os.path.isdir(cand) else os.path.dirname(cand)
                    break
            if not target_dir:
                base_cand = os.path.join(brand_dir, raw_vpath)
                target_dir = base_cand if os.path.isdir(base_cand) else os.path.dirname(base_cand)

        if not target_dir or not os.path.exists(target_dir):
            return jsonify({"success": False, "found": False, "message": f"Thư mục video không tồn tại: {target_dir}"}), 404

        merge_res = merge_and_write_video_csv(target_dir, new_items=None, brand_key=brand_key, video_path=video_path)
        if not merge_res.get("success"):
            return jsonify({
                "success": False,
                "found": False,
                "folder": target_dir,
                "message": merge_res.get("message") or f"Không tìm thấy file kết quả CSV trong folder: {target_dir}"
            }), 404

        main_csv = merge_res["csv_path"]
        parsed_products = parse_link_file(main_csv)
        tag_lines = []
        if parsed_products:
            for p in parsed_products:
                plat = p.get("platform") or ""
                link = p.get("link") or ""
                if plat and link:
                    tag_lines.append(f"{plat}: {link}")
                elif link:
                    tag_lines.append(link)
        else:
            tag_lines = merge_res.get("tag_lines", [])

        return jsonify({
            "success": True,
            "found": True,
            "file_path": main_csv,
            "file_name": "AffiliateBatchCustomLinks.csv",
            "folder": target_dir,
            "count": merge_res.get("count", len(parsed_products)),
            "products": parsed_products or merge_res.get("products", []),
            "tag_lines": tag_lines,
            "message": f"🎯 Đã gộp và nạp thành công {merge_res.get('count', len(parsed_products))} sản phẩm từ folder video!"
        })
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi nạp và gộp file link: {str(e)}"}), 500


@app.route("/api/sync_zalo_products", methods=["POST"])



def sync_zalo_products():



    """



    Tự động đồng bộ các link sản phẩm Shopee Affiliate trong CSV vào Zalo Video Creator Center



    (Trang sản phẩm: https://video.zalo.me/creator/trang-thong-tin).



    Áp dụng riêng cho 2 kênh: 'noi_that_dung_that' và 'dung_roi_moi_noi'.



    """



    try:



        try:



            from post1.zalo_adspower_uploader import sync_zalo_products_from_csv



        except ImportError:



            from zalo_adspower_uploader import sync_zalo_products_from_csv







        data = request.get_json(silent=True) or request.json or {}



        brand_key = (data.get("brand_key") or "").strip()



        video_path = (data.get("video_path") or "").strip()



        csv_path = (data.get("csv_path") or "").strip()







        if not brand_key:



            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400







        if brand_key not in ["noi_that_dung_that", "dung_roi_moi_noi", "review_that_viec_that"]:



            return jsonify({"success": True, "skipped": True, "message": f"Kênh {brand_key} không thuộc diện Zalo Video"})







        # Cho phép đồng bộ sản phẩm cho mọi video kể cả video trong video đã đăng







        res = sync_zalo_products_from_csv(brand_key=brand_key, video_path=video_path, csv_path=csv_path)



        return jsonify(res)



    except Exception as e:



        print(f"❌ Lỗi API sync_zalo_products: {e}", flush=True)



        return jsonify({"success": False, "message": f"Lỗi đồng bộ Zalo Shop: {str(e)}"}), 500


@app.route("/api/zalo_schedule/start", methods=["POST"])
def api_zalo_schedule_start():
    try:
        data = request.get_json(silent=True) or request.json or {}
        brand_key = (data.get("brand_key") or "").strip()
        count = int(data.get("count", 20))
        if not brand_key:
            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400
        if brand_key not in ["noi_that_dung_that", "dung_roi_moi_noi", "review_that_viec_that"]:
            return jsonify({"success": False, "message": f"Kênh {brand_key} không hỗ trợ hẹn giờ Zalo Video"}), 400
        
        try:
            from post1.zalo_channel_scheduler import get_zalo_scheduler
        except ImportError:
            from zalo_channel_scheduler import get_zalo_scheduler
        scheduler = get_zalo_scheduler(brand_key)
        res = scheduler.start(count=count)
        return jsonify(res)
    except Exception as e:
        print(f"❌ Lỗi API zalo_schedule/start: {e}", flush=True)
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/zalo_schedule/cancel", methods=["POST"])
def api_zalo_schedule_cancel():
    try:
        data = request.get_json(silent=True) or request.json or {}
        brand_key = (data.get("brand_key") or "").strip()
        if not brand_key:
            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400
        
        try:
            from post1.zalo_channel_scheduler import get_zalo_scheduler
        except ImportError:
            from zalo_channel_scheduler import get_zalo_scheduler
        scheduler = get_zalo_scheduler(brand_key)
        res = scheduler.cancel()
        return jsonify(res)
    except Exception as e:
        print(f"❌ Lỗi API zalo_schedule/cancel: {e}", flush=True)
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/zalo_schedule/status", methods=["GET"])
def api_zalo_schedule_status():
    try:
        brand_key = (request.args.get("brand_key") or "").strip()
        if not brand_key:
            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400
        
        try:
            from post1.zalo_channel_scheduler import get_zalo_scheduler
        except ImportError:
            from zalo_channel_scheduler import get_zalo_scheduler
        scheduler = get_zalo_scheduler(brand_key)
        status_info = scheduler.get_status()
        return jsonify({"success": True, "data": status_info})
    except Exception as e:
        print(f"❌ Lỗi API zalo_schedule/status: {e}", flush=True)
        return jsonify({"success": False, "message": str(e)}), 500


SHOPEE_IOS_TASKS = {}
SHOPEE_IOS_CANCELLED = set()
SHOPEE_IOS_LOCK = threading.Lock()


@app.route("/api/shopee_video_ios/status", methods=["GET"])
def api_shopee_video_ios_status():
    try:
        from shopee_video_ios_uploader import check_iphone_mirroring_status
        return jsonify(check_iphone_mirroring_status())
    except Exception as e:
        return jsonify({"online": False, "error": str(e)}), 500


@app.route("/api/shopee_video_ios/upload", methods=["POST"])
def api_shopee_video_ios_upload():
    try:
        data = request.get_json(silent=True) or {}
        brand_key = (data.get("brand_key") or "noi_that_dung_that").strip()
        video_path = (data.get("video_path") or "").strip()
        title = (data.get("title") or "").strip()
        caption = (data.get("caption") or "").strip()
        tags = data.get("tags") or []
        auto_publish = bool(data.get("auto_publish", True))

        brands = load_brands()
        brand_name = brands.get(brand_key, {}).get("name", brand_key)

        tid = str(uuid.uuid4())[:8]
        params = {
            "brand_key": brand_key,
            "brand_name": brand_name,
            "video_path": video_path,
            "title": title or (os.path.splitext(os.path.basename(video_path))[0] if video_path else f"Video {brand_name}"),
            "caption": caption,
            "products": [],
            "platforms": ["shopee_video"],
            "youtube_tags": tags,
            "schedule_time": None,
            "auto_publish": auto_publish,
            "strict_mode": False,
            "adspower_target": "mac",
        }
        tasks[tid] = {
            "id": tid,
            "brand_key": brand_key,
            "brand_name": brand_name,
            "status": "RUNNING",
            "progress": 5,
            "progress_detail": "Đang bắt đầu đăng Shopee Video (AirDrop ➔ iPhone)...",
            "created_at": datetime.now().strftime("%H:%M:%S"),
            "created_date": datetime.now().strftime("%d/%m/%Y"),
            "logs": [f"📡 Bắt đầu tác vụ Shopee Video iOS (AirDrop ➔ Phản chiếu iPhone) cho {brand_name}"],
            "results": {},
            "video_path": video_path,
            "video_name": os.path.basename(video_path) if video_path else "",
            "platforms": ["shopee_video"],
            "schedule_display": "",
            "youtube_tags": tags,
            "successful_platforms": [],
            "failed_platforms": [],
            "params": params,
        }
        while len(tasks) > MAX_TASKS_HISTORY:
            tasks.popitem(last=False)

        with SHOPEE_IOS_LOCK:
            SHOPEE_IOS_TASKS[tid] = {
                "id": tid,
                "brand_key": brand_key,
                "status": "RUNNING",
                "message": tasks[tid]["progress_detail"],
                "logs": list(tasks[tid]["logs"]),
            }

        save_persisted_tasks()
        threading.Thread(target=run_upload_task, args=(tid, params), daemon=True).start()
        return jsonify({"success": True, "task_id": tid})
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi khởi tạo Shopee Video iOS: {e}"}), 500


@app.route("/api/shopee_video_ios/task/<tid>", methods=["GET"])
def api_shopee_video_ios_task(tid):
    main_t = tasks.get(tid)
    if main_t:
        return jsonify({
            "success": True,
            "task": {
                "id": tid,
                "brand_key": main_t.get("brand_key"),
                "status": main_t.get("status"),
                "message": main_t.get("progress_detail") or "",
                "logs": list(main_t.get("logs") or []),
                "results": dict(main_t.get("results") or {}),
            }
        })
    with SHOPEE_IOS_LOCK:
        t = SHOPEE_IOS_TASKS.get(tid)
        if not t:
            return jsonify({"success": False, "message": "Không tìm thấy tác vụ"}), 404
        return jsonify({"success": True, "task": dict(t, logs=list(t.get("logs") or []))})


@app.route("/api/shopee_video_ios/cancel", methods=["POST"])
def api_shopee_video_ios_cancel():
    data = request.get_json(silent=True) or {}
    tid = (data.get("task_id") or "").strip()
    with SHOPEE_IOS_LOCK:
        if tid:
            SHOPEE_IOS_CANCELLED.add(tid)
            cancelled_tasks.add(tid)
            if tid in SHOPEE_IOS_TASKS and SHOPEE_IOS_TASKS[tid].get("status") == "RUNNING":
                SHOPEE_IOS_TASKS[tid]["message"] = "Đang hủy tiến trình..."
            if tid in tasks and tasks[tid].get("status") in ("RUNNING", "QUEUED"):
                tasks[tid]["status"] = "CANCELLED"
                tasks[tid]["progress_detail"] = "Đang hủy đăng Shopee Video..."
                tasks[tid].setdefault("logs", []).append("🛑 Người dùng đã bấm Hủy Đăng Shopee Video!")
                save_persisted_tasks()
        else:
            for k, v in list(tasks.items()):
                if v.get("status") in ("RUNNING", "QUEUED") and "shopee_video" in (v.get("platforms") or []):
                    SHOPEE_IOS_CANCELLED.add(k)
                    cancelled_tasks.add(k)
                    v["status"] = "CANCELLED"
                    v["progress_detail"] = "Đang hủy đăng Shopee Video..."
                    v.setdefault("logs", []).append("🛑 Người dùng đã bấm Hủy Đăng Shopee Video!")
            for k, v in SHOPEE_IOS_TASKS.items():
                if v.get("status") == "RUNNING":
                    SHOPEE_IOS_CANCELLED.add(k)
    return jsonify({"success": True, "message": "Đã gửi lệnh hủy đăng Shopee Video!"})


@app.route("/api/tiktok_schedule/start", methods=["POST"])
def api_tiktok_schedule_start():
    try:
        data = request.get_json(silent=True) or request.json or {}
        brand_key = (data.get("brand_key") or "").strip()
        count = int(data.get("count", 20))
        if not brand_key:
            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400
        if brand_key not in ["noi_that_dung_that", "dung_roi_moi_noi"]:
            return jsonify({"success": False, "message": f"Kênh {brand_key} không hỗ trợ hẹn giờ TikTok Studio"}), 400
        
        try:
            from post1.tiktok_channel_scheduler import get_tiktok_scheduler
        except ImportError:
            from tiktok_channel_scheduler import get_tiktok_scheduler
        scheduler = get_tiktok_scheduler(brand_key)
        res = scheduler.start(count=count)
        return jsonify(res)
    except Exception as e:
        print(f"❌ Lỗi API tiktok_schedule/start: {e}", flush=True)
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/tiktok_schedule/cancel", methods=["POST"])
def api_tiktok_schedule_cancel():
    try:
        data = request.get_json(silent=True) or request.json or {}
        brand_key = (data.get("brand_key") or "").strip()
        if not brand_key:
            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400
        
        try:
            from post1.tiktok_channel_scheduler import get_tiktok_scheduler
        except ImportError:
            from tiktok_channel_scheduler import get_tiktok_scheduler
        scheduler = get_tiktok_scheduler(brand_key)
        res = scheduler.cancel()
        return jsonify(res)
    except Exception as e:
        print(f"❌ Lỗi API tiktok_schedule/cancel: {e}", flush=True)
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/tiktok_schedule/status", methods=["GET"])
def api_tiktok_schedule_status():
    try:
        brand_key = (request.args.get("brand_key") or "").strip()
        if not brand_key:
            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400
        
        try:
            from post1.tiktok_channel_scheduler import get_tiktok_scheduler
        except ImportError:
            from tiktok_channel_scheduler import get_tiktok_scheduler
        scheduler = get_tiktok_scheduler(brand_key)
        status_info = scheduler.get_status()
        return jsonify({"success": True, "data": status_info})
    except Exception as e:
        print(f"❌ Lỗi API tiktok_schedule/status: {e}", flush=True)
        return jsonify({"success": False, "message": str(e)}), 500




















































@app.route("/api/generate_master_batch_custom_links", methods=["POST"])















def generate_master_batch_custom_links():















    """















    Gom toàn bộ link sản phẩm gốc của TẤT CẢ các kênh có nhập liệu















    và xuất ra 1 FILE MASTER DUY NHẤT: Master_Batch_Custom_Links.xlsx.















    Cấu trúc: 6 cột chuẩn Shopee (Liên kết gốc, Sub_id1, Sub_id2, Sub_id3, Sub_id4, Sub_id5).















    Mỗi link gốc nhân thành 7 dòng cho 7 nền tảng.















    Sub_id3 lưu mã định danh của kênh (ví dụ: noithatdungthat, reviewthatt, ...).















    Sub_id2 lưu định danh thư mục video / sản phẩm.















    """















    try:















        data = request.get_json(silent=True) or request.json or {}















        channels_input = data.get("channels") or []































        if not channels_input:















            return jsonify({"success": False, "message": "Không có kênh nào có link gốc để gom!"}), 400































        brands = load_brands()















        wb = openpyxl.Workbook()















        ws = wb.active















        ws.title = "Sheet1"































        headers = ["Liên kết gốc", "Sub_id1", "Sub_id2", "Sub_id3", "Sub_id4", "Sub_id5"]















        ws.append(headers)































        import datetime















        now_str = datetime.datetime.now().strftime("%Y%m%d%H%M")















        master_map = {















            "timestamp": now_str,















            "created_at": datetime.datetime.now().strftime("%H:%M:%S %d/%m/%Y"),















            "channels": {}















        }































        total_rows = 0















        total_links = 0















        channels_processed = []































        # Quét bổ sung các kênh hoạt động còn lại nếu chưa có trong channels_input (nếu không có cờ selected_only)
        if not data.get("selected_only", False):
            processed_input_keys = { (c.get("brand_key") or "").strip() for c in channels_input if c.get("brand_key") }
            for bk, bv in brands.items():
                if bv.get("disabled") or bk in processed_input_keys:
                    continue
                channels_input.append({
                    "brand_key": bk,
                    "links": [],
                    "video_path": "",
                    "excel_path": ""
                })

        for ch in channels_input:















            bkey = (ch.get("brand_key") or "").strip()















            raw_links = ch.get("links") or []















            vpath = (ch.get("video_path") or "").strip()















            epath = (ch.get("excel_path") or "").strip()















            clean_links = []















            for l in raw_links:















                if isinstance(l, str):















                    l_str = l.strip()















                    if l_str.startswith("http://") or l_str.startswith("https://"):















                        if l_str not in clean_links:















                            clean_links.append(l_str)















            b_cfg = brands.get(bkey, {})







            folder_name = b_cfg.get("folder", bkey)







            brand_base = resolve_brand_folder_path(b_cfg) or os.path.join(AFFILIATE_ROOT, folder_name)















            # NẾU CHƯA CÓ LINK GỐC TỪ FRONTEND: TỰ ĐỘNG TÌM & TRÍCH XUẤT TỪ FILE EXCEL / THƯ MỤC VIDEO







            if not clean_links:







                if epath:







                    clean_links = extract_origin_links_from_file_or_dir(epath)







                if not clean_links and vpath:







                    vdir = vpath if os.path.isdir(vpath) else os.path.dirname(vpath)







                    clean_links = extract_origin_links_from_file_or_dir(vdir)







                # Chỉ tự quét Video chưa đăng khi CHƯA chọn video cụ thể (vpath trống),
                # tránh lấy nhầm link của video khác đè lên video hiện tại
                if not clean_links and not vpath:







                    unposted_dir = os.path.join(brand_base, "Video_việt_hóa", "Video chưa đăng")







                    if os.path.exists(unposted_dir):







                        found_candidates = []







                        for root, dirs, files in os.walk(unposted_dir):







                            if "Batch Custom Links.xlsx" in files:







                                f_full = os.path.join(root, "Batch Custom Links.xlsx")







                                found_candidates.append((os.path.getmtime(f_full), f_full, root))







                            else:







                                for f in files:







                                    if f.endswith(".xlsx") or f.endswith(".csv"):







                                        f_full = os.path.join(root, f)







                                        found_candidates.append((os.path.getmtime(f_full), f_full, root))







                                        break







                        found_candidates.sort(key=lambda x: x[0], reverse=True)







                        for _, f_cand, root_cand in found_candidates:







                            ext_links = extract_origin_links_from_file(f_cand)







                            if ext_links:







                                clean_links = ext_links







                                if not vpath:







                                    for f in os.listdir(root_cand):







                                        if f.endswith('.mp4'):







                                            vpath = os.path.join(root_cand, f)







                                            break







                                break















            if not clean_links:
                continue
            # Giới hạn cứng tối đa 3 sản phẩm/kênh trong Master Batch
            clean_links = clean_links[:3]































            b_cfg = brands.get(bkey, {})















            bname = b_cfg.get("name", bkey)















            folder_name = b_cfg.get("folder", bkey)















            sub_id3_val = get_brand_sub_id3(bkey)















            brand_base = resolve_brand_folder_path(b_cfg) or os.path.join(AFFILIATE_ROOT, folder_name)































            # Xác định folder video















            video_dir = ""















            folder_slug = ""















            if vpath:















                raw_vp = vpath.strip().strip('"').strip("'")















                if os.path.isabs(raw_vp):















                    video_dir = raw_vp if os.path.isdir(raw_vp) else os.path.dirname(raw_vp)















                else:















                    video_dir = os.path.join(brand_base, raw_vp)















                    if not os.path.exists(video_dir):















                        video_dir = os.path.dirname(video_dir)































                if video_dir and os.path.exists(video_dir):















                    base_folder = os.path.basename(video_dir)















                    parent_base = os.path.basename(os.path.dirname(video_dir))















                    # Ghép parent_base + base_folder nếu ngắn (ví dụ dot4_9)















                    combined = f"{parent_base}_{base_folder}" if parent_base and parent_base not in [folder_name, "Video chưa đăng"] else base_folder















                    folder_slug = re.sub(r'[^a-zA-Z0-9]', '', remove_accents_str(combined).lower())































            if not folder_slug:















                folder_slug = "sp"































            for idx, link_goc in enumerate(clean_links, 1):















                total_links += 1















                sub2 = make_sub_id2(link_goc, idx, video_name=folder_slug[:12])















                for plat in BATCH_CUSTOM_PLATFORMS:















                    ws.append([link_goc, plat, sub2, sub_id3_val, "video", "organic"])















                    total_rows += 1































            channels_processed.append({















                "brand_key": bkey,















                "brand_name": bname,















                "links_count": len(clean_links),















                "links": clean_links,















                "folder_path": video_dir,















                "sub_id3": sub_id3_val















            })































            master_map["channels"][bkey] = {















                "brand_key": bkey,















                "brand_name": bname,















                "sub_id3": sub_id3_val,















                "video_path": vpath,















                "folder_path": video_dir,















                "links": clean_links















            }































        if total_rows == 0:















            return jsonify({"success": False, "message": "Không tìm thấy link gốc hợp lệ nào để tạo file Master!"}), 400































        # 1. Tự động tạo folder đợt tiếp theo trong "C:\Affiliate\Tổng hợp Link Affiliate"















        tong_hop_base = os.path.join(AFFILIATE_ROOT, "Tổng hợp Link Affiliate")















        os.makedirs(tong_hop_base, exist_ok=True)































        existing_dirs = [d for d in os.listdir(tong_hop_base) if os.path.isdir(os.path.join(tong_hop_base, d))]















        max_idx = 0















        for d in existing_dirs:















            m = re.search(r'(?:Batch|Đợt)\s*(\d+)', d, re.IGNORECASE)















            if m:















                try:















                    max_idx = max(max_idx, int(m.group(1)))















                except Exception:















                    pass















        next_idx = (max_idx + 1) if max_idx > 0 else (len(existing_dirs) + 1)















        from datetime import datetime as _dt















        today_str = _dt.now().strftime("%Y-%m-%d")















        now_str = _dt.now().strftime("%Y%m%d_%H%M%S")















        batch_folder_name = f"Batch {next_idx} - {today_str}"















        batch_dir = os.path.join(tong_hop_base, batch_folder_name)















        os.makedirs(batch_dir, exist_ok=True)































        # Lưu file Master_Batch_Custom_Links.xlsx vào folder Batch tiếp theo này















        batch_master_path = os.path.join(batch_dir, "Master_Batch_Custom_Links.xlsx")















        wb.save(batch_master_path)































        # Lưu thêm 1 bản tại gốc C:\Affiliate để tải về nhanh















        master_file_name = "Master_Batch_Custom_Links.xlsx"















        master_filepath = os.path.join(AFFILIATE_ROOT, master_file_name)















        wb.save(master_filepath)































        # Lưu thông tin batch folder vào master_map















        master_map["batch_folder"] = batch_dir















        master_map["batch_folder_name"] = batch_folder_name















        master_map["batch_index"] = next_idx































        # Lưu master map để khi người dùng upload file kết quả thì tự động lưu file CSV vào cùng folder Batch này















        data_dir = os.path.join(BASE_DIR, "data")















        try:















            os.makedirs(data_dir, exist_ok=True)















            map_file = os.path.join(data_dir, "batch_master_map.json")















            with open(map_file, "w", encoding="utf-8") as f:















                json.dump(master_map, f, ensure_ascii=False, indent=2)















        except Exception as _e_map:















            print(f"⚠️ Không thể lưu batch_master_map.json: {_e_map}")































        # Lưu thêm 1 bản backup theo timestamp trong data/















        try:















            backup_name = f"Master_Batch_Custom_Links_{now_str}.xlsx"















            backup_path = os.path.join(data_dir, backup_name)















            wb.save(backup_path)















        except Exception:















            pass































        import urllib.parse















        encoded_path = urllib.parse.quote(master_filepath)















        download_url = f"/api/download_batch_custom_links?path={encoded_path}"































        # Tự động lưu link gốc vào file danh sách tổng hợp từng kênh















        try:















            import sys















            if r"C:\Affiliate" not in sys.path: sys.path.append(r"C:\Affiliate")















            from link_tracker_sync import record_pasted_origin_links















            for ch in channels_processed:















                bkey = ch.get("brand_key")















                ch_links = master_map.get("channels", {}).get(bkey, {}).get("links", [])















                if ch_links:















                    record_pasted_origin_links(bkey, ch_links)















        except Exception as _e_sync:















            print(f"⚠️ Lỗi lưu link gốc master vào file danh sách: {_e_sync}")































        return jsonify({















            "success": True,















            "message": f"Đã gom và tạo thành công file Master cho {len(channels_processed)} kênh ({total_links} link gốc × 7 nền tảng = {total_rows} dòng)! Đã tạo folder: {batch_folder_name}",















            "file_path": master_filepath,















            "file_name": master_file_name,















            "batch_folder": batch_dir,















            "batch_folder_name": batch_folder_name,















            "download_url": download_url,















            "channels_count": len(channels_processed),















            "links_count": total_links,















            "rows_count": total_rows,















            "channels_processed": channels_processed,















            "channels": channels_processed















        })















    except Exception as e:















        print(f"❌ Lỗi tạo file Master Batch Custom Links: {e}", flush=True)















        return jsonify({"success": False, "message": f"Lỗi tạo file Master: {str(e)}"}), 500















































@app.route("/api/distribute_master_custom_links", methods=["POST"])















def distribute_master_custom_links():















    """















    Nhận 1 file CSV/Excel kết quả tổng từ Shopee Affiliate (AffiliateBatchCustomLinks*.csv),















    tự động phân loại các dòng theo kênh (Sub_id3) và thư mục video (Sub_id2),















    sau đó tự động tách và lưu file AffiliateBatchCustomLinks.csv con vào đúng từng folder video của kênh,















    đồng thời trả về danh sách link custom để giao diện tự cập nhật thẻ tags và preview.















    """















    try:















        import csv as _csv















        brands = load_brands()















        raw_rows = []















        filename = ""































        # 1. Nhận file upload hoặc đường dẫn















        if "file" in request.files:















            uploaded_file = request.files["file"]















            filename = uploaded_file.filename















            data_dir = os.path.join(BASE_DIR, "data")















            os.makedirs(data_dir, exist_ok=True)















            temp_path = os.path.join(data_dir, f"temp_master_{int(time.time())}_{filename}")















            uploaded_file.save(temp_path)















            raw_filepath = temp_path















        else:















            data = request.get_json(silent=True) or request.form or {}















            raw_filepath = (data.get("file_path") or "").strip()















            filename = os.path.basename(raw_filepath) if raw_filepath else ""































        if not raw_filepath or not os.path.exists(raw_filepath):















            return jsonify({"success": False, "message": "Vui lòng chọn hoặc tải lên file CSV/Excel kết quả từ Shopee!"}), 400































        # Lấy state kênh từ frontend (nếu có) để biết chính xác video_path hiện tại của kênh















        channels_state = {}















        if request.is_json:















            channels_state = (request.json or {}).get("channels_state") or {}















        elif "channels_state" in request.form:















            try:















                channels_state = json.loads(request.form["channels_state"])















            except Exception:















                pass































        # Đọc map đã lưu từ lần tạo master gần nhất















        master_map = {}















        try:















            map_file = os.path.join(BASE_DIR, "data", "batch_master_map.json")















            if os.path.exists(map_file):















                with open(map_file, "r", encoding="utf-8") as f:















                    master_map = json.load(f)















        except Exception:















            pass































        # 2. Đọc nội dung file CSV/Excel















        fl_lower = raw_filepath.lower()















        if fl_lower.endswith(".xlsx") or fl_lower.endswith(".xls"):















            wb = openpyxl.load_workbook(raw_filepath, data_only=True)















            sheet = wb.active















            for r in sheet.iter_rows(values_only=True):















                if any(r):















                    raw_rows.append([str(c or "").strip() for c in r])















        else:















            encodings = ["utf-8-sig", "utf-8", "cp1258", "latin1"]















            for enc in encodings:















                try:















                    with open(raw_filepath, "r", encoding=enc, errors="replace") as f:















                        reader = _csv.reader(f)















                        for r in reader:















                            if any(r):















                                raw_rows.append([str(c or "").strip() for c in r])















                    if raw_rows:















                        break















                except Exception:















                    continue































        if not raw_rows:















            return jsonify({"success": False, "message": "File tải lên không có dữ liệu!"}), 400































        # 3. Phân tích Header















        header = [c.lower() for c in raw_rows[0]]















        goc_col, sub1_col, sub2_col, sub3_col = 0, 1, 2, 3















        sub4_col, sub5_col = 4, 5















        custom_col = None































        for idx, h in enumerate(header):















            if any(k in h for k in ["liên kết gốc", "lien ket goc", "link gốc"]):















                goc_col = idx















            elif any(k in h for k in ["sub_id1", "sub1", "nền tảng"]):















                sub1_col = idx















            elif any(k in h for k in ["sub_id2", "sub2"]):















                sub2_col = idx















            elif any(k in h for k in ["sub_id3", "sub3"]):















                sub3_col = idx















            elif any(k in h for k in ["chuyển đổi", "chuyen doi", "short", "rút gọn"]):















                custom_col = idx































        # Nếu không có header 'chuyển đổi', tìm cột chứa s.shopee.vn















        if custom_col is None:















            for r in raw_rows[1:10]:















                for idx, c in enumerate(r):















                    if "s.shopee.vn" in c or "shp.ee" in c:















                        custom_col = idx















                        break















                if custom_col is not None:















                    break































        if custom_col is None:















            custom_col = len(header) - 2 if len(header) >= 8 else 6































        # 4. Gom nhóm các dòng theo kênh (Sub_id3)















        grouped_by_channel = {}  # { brand_key: [row, ...] }















        for r in raw_rows[1:]:















            if not any(r):















                continue















            sub3_val = r[sub3_col] if len(r) > sub3_col else ""















            bkey = get_brand_key_from_sub_id3(sub3_val)















            if not bkey:















                # Thử tìm trực tiếp















                for bk in brands:















                    if bk in sub3_val.lower() or sub3_val.lower() in bk:















                        bkey = bk















                        break















            if not bkey:















                # Nếu không tìm thấy, thử tra trong master_map















                for bk, ch_info in master_map.get("channels", {}).items():















                    if ch_info.get("sub_id3", "").lower() == sub3_val.lower():















                        bkey = bk















                        break































            if not bkey:















                continue































            if bkey not in grouped_by_channel:















                grouped_by_channel[bkey] = []















            grouped_by_channel[bkey].append(r)































        if not grouped_by_channel:















            return jsonify({















                "success": False,















                "message": "Không tìm thấy mã kênh (Sub_id3) nào khớp với 10 kênh trong hệ thống! Vui lòng đảm bảo file được tạo từ nút Tạo File Master."















            }), 400































        # 5. Phân bổ và lưu file CSV con vào từng thư mục video tương ứng















        from datetime import datetime as _dt















        timestamp_str = _dt.now().strftime("%Y%m%d%H%M")















        distributed_channels = []















        total_custom_links = 0































        for bkey, rows in grouped_by_channel.items():















            b_cfg = brands.get(bkey, {})















            bname = b_cfg.get("name", bkey)















            folder_name = b_cfg.get("folder", bkey)















            brand_base = resolve_brand_folder_path(b_cfg) or os.path.join(AFFILIATE_ROOT, folder_name)































            # Xác định folder đích















            target_folder = ""















            # Ưu tiên 1: Video path đang được chọn trên giao diện















            active_vp = channels_state.get(bkey, {}).get("video_path", "").strip()















            if active_vp:















                raw_avp = active_vp.strip('"').strip("'")















                if os.path.isabs(raw_avp):















                    target_folder = raw_avp if os.path.isdir(raw_avp) else os.path.dirname(raw_avp)















                else:















                    cand = os.path.join(brand_base, raw_avp)















                    target_folder = cand if os.path.isdir(cand) else os.path.dirname(cand)































            # Ưu tiên 2: Tra từ master_map















            if (not target_folder or not os.path.exists(target_folder)) and bkey in master_map.get("channels", {}):















                mapped_folder = master_map["channels"][bkey].get("folder_path")















                if mapped_folder and os.path.exists(mapped_folder):















                    target_folder = mapped_folder































            # Ưu tiên 3: Quét thư mục video chưa đăng mới nhất của kênh















            if not target_folder or not os.path.exists(target_folder):















                cand_vdirs = [















                    os.path.join(brand_base, "Video_việt_hóa", "Video chưa đăng"),















                    os.path.join(brand_base, "Video chưa đăng"),















                    brand_base















                ]















                for cv in cand_vdirs:















                    if os.path.exists(cv):















                        subdirs = [os.path.join(cv, d) for d in os.listdir(cv) if os.path.isdir(os.path.join(cv, d))]















                        if subdirs:















                            subdirs.sort(key=lambda x: os.path.getmtime(x), reverse=True)















                            target_folder = subdirs[0]















                            break















                        else:















                            target_folder = cv















                            break































            if not target_folder or not os.path.exists(target_folder):















                target_folder = os.path.join(brand_base, "Link gốc")















                os.makedirs(target_folder, exist_ok=True)































            # Lưu file AffiliateBatchCustomLinks.csv duy nhất vào folder đích (gọn gàng, không tạo file timestamp thừa)
















            # Đối soát với master_map để CHẶN TUYỆT ĐỐI việc file CSV đợt cũ đè link sai sang video đợt mới!
            _rows_to_write = rows
            _mm_ch = (master_map.get("channels") or {}).get(bkey) if isinstance(master_map, dict) else None
            if _mm_ch and isinstance(_mm_ch.get("links"), list) and _mm_ch.get("links"):
                _mm_folder = (_mm_ch.get("folder_path") or "").strip()
                _same_video_folder = (
                    (not _mm_folder)
                    or (os.path.abspath(_mm_folder) == os.path.abspath(target_folder))
                )
                if _same_video_folder:
                    def _url_item_sig(u):
                        u_c = clean_orig_url(u)
                        m_id = re.search(r'i\.(\d+)\.(\d+)', u_c)
                        return f"id:{m_id.group(1)}.{m_id.group(2)}" if m_id else u_c.lower()
                    _expected_sigs = {_url_item_sig(u) for u in _mm_ch["links"][:3] if u}
                    _matched_rows = [
                        r for r in rows
                        if len(r) > goc_col and _url_item_sig(r[goc_col]) in _expected_sigs
                    ]
                    if _matched_rows:
                        _rows_to_write = _matched_rows
                    else:
                        print(f"🛡️ [Chặn CSV cũ/sai kênh] Kênh '{bname}' ({bkey}): CSV tải về KHÔNG khớp bất kỳ link nào trong Master Batch hiện tại — bỏ qua để không gắn sai sản phẩm!")
                        continue

            # Ghi SẠCH (replace_existing=True) file AffiliateBatchCustomLinks.csv vào folder đích (tối đa 3 sản phẩm)
            merge_res = merge_and_write_video_csv(
                target_folder,
                new_raw_rows=_rows_to_write,
                brand_key=bkey,
                video_path=active_vp,
                goc_col=goc_col,
                sub1_col=sub1_col,
                sub2_col=sub2_col,
                custom_col=custom_col,
                replace_existing=True,
            )
            target_csv_path = os.path.join(target_folder, "AffiliateBatchCustomLinks.csv")
            products = parse_link_file(target_csv_path)
            tag_lines = []
            for p in products:
                plat = p.get("platform") or ""
                link = p.get("link") or ""
                if plat and link:
                    tag_lines.append(f"{plat}: {link}")
                elif link:
                    tag_lines.append(link)
            total_custom_links += len(products)















            distributed_channels.append({















                "brand_key": bkey,















                "brand_name": bname,















                "folder_path": target_folder,















                "csv_path": target_csv_path,















                "count": len(products),















                "products": products,















                "tag_lines": tag_lines















            })

        if not distributed_channels:
            return jsonify({
                "success": False,
                "message": "🛡️ File CSV từ Shopee KHÔNG khớp bất kỳ link nào trong file Master đợt hiện tại (có thể là file CSV cũ của đợt trước)! Hệ thống đã chặn không ghi đè để tránh gắn sai sản phẩm."
            }), 400

        # Tự động lưu 1 bản file CSV/XLSX kết quả vào đúng folder Batch trong "Tổng hợp Link Affiliate"















        batch_folder_saved = ""















        try:















            tong_hop_base = os.path.join(AFFILIATE_ROOT, "Tổng hợp Link Affiliate")















            batch_dest_folder = master_map.get("batch_folder")















            if not batch_dest_folder or not os.path.exists(batch_dest_folder):















                if os.path.exists(tong_hop_base):















                    all_subdirs = [os.path.join(tong_hop_base, d) for d in os.listdir(tong_hop_base) if os.path.isdir(os.path.join(tong_hop_base, d))]















                    if all_subdirs:















                        all_subdirs.sort(key=lambda p: os.path.getmtime(p), reverse=True)















                        batch_dest_folder = all_subdirs[0]































            if batch_dest_folder and os.path.exists(batch_dest_folder):















                dest_csv_name = filename or f"AffiliateBatchCustomLinks_{timestamp_str}.csv"















                dest_csv_full = os.path.join(batch_dest_folder, dest_csv_name)















                import shutil















                shutil.copy2(raw_filepath, dest_csv_full)















                batch_folder_saved = batch_dest_folder















                print(f"✅ Đã lưu file kết quả CSV vào folder batch: {dest_csv_full}", flush=True)















        except Exception as _e_save_batch:















            print(f"⚠️ Không thể copy file CSV vào batch folder: {_e_save_batch}", flush=True)































        # Dọn dẹp file temp upload nếu có















        try:















            if "temp_master_" in raw_filepath and os.path.exists(raw_filepath):















                os.remove(raw_filepath)















        except Exception:















            pass































        return jsonify({















            "success": True,















            "total_channels": len(distributed_channels),















            "total_custom_links": total_custom_links,















            "distributed_channels": distributed_channels,















            "batch_folder_saved": batch_folder_saved,















            "message": f"✅ Đã tự động phân bổ thành công {total_custom_links} link custom về đúng {len(distributed_channels)} thư mục video tương ứng!"















        })















    except Exception as e:















        print(f"❌ Lỗi phân bổ file Master Custom Links: {e}", flush=True)















        return jsonify({"success": False, "message": f"Lỗi phân bổ file: {str(e)}"}), 500















































@app.route("/api/video/sync-all-yt-thumbnails-to-fb", methods=["POST"])















def sync_all_yt_thumbnails_to_fb_route():















    """















    Đồng bộ HÀNG LOẠT (Batch) Thumbnail từ YouTube sang tất cả các video Facebook được gửi lên.















    Payload: { "items": [ { "brand_key": "...", "fb_video_id": "...", "yt_video_id": "...", "title": "..." }, ... ] }















    """















    try:















        req_data = request.get_json(silent=True) or {}















        items = req_data.get("items", [])















        if not items:















            return jsonify({"success": False, "message": "Danh sách video cần đồng bộ trống!"}), 400































        brands = load_brands()















        results = []















        success_count = 0















        fail_count = 0































        # Chạy đồng bộ lần lượt (hoặc thread pool tối đa 3 worker để tránh spam Meta rate limit)















        from concurrent.futures import ThreadPoolExecutor































        def _sync_one(it):















            b_key = it.get("brand_key", "").strip()















            fb_vid = it.get("fb_video_id", "").strip()















            yt_vid = it.get("yt_video_id", "").strip()















            title = it.get("title", "")















            if not b_key or not fb_vid or not yt_vid:















                return {"fb_video_id": fb_vid, "title": title, "success": False, "message": "Thiếu thông tin"}































            b_cfg = brands.get(b_key)















            if not b_cfg:















                return {"fb_video_id": fb_vid, "title": title, "success": False, "message": f"Không tìm thấy cấu hình {b_key}"}































            res = sync_youtube_thumbnail_to_facebook(brand_cfg=b_cfg, fb_video_id=fb_vid, yt_video_id=yt_vid)















            return {















                "brand_key": b_key,















                "fb_video_id": fb_vid,















                "yt_video_id": yt_vid,















                "title": title,















                "success": res.get("success", False),















                "message": res.get("message", ""),















                "youtube_thumb_url": res.get("youtube_thumb_url", "")















            }































        with ThreadPoolExecutor(max_workers=3) as executor:















            for out in executor.map(_sync_one, items):















                results.append(out)















                if out.get("success"):















                    success_count += 1















                else:















                    fail_count += 1































        return jsonify({















            "success": True,















            "total": len(items),















            "success_count": success_count,















            "fail_count": fail_count,















            "results": results,















            "message": f"Đã hoàn tất đồng bộ {success_count}/{len(items)} thumbnail từ YouTube sang Facebook!"















        })















    except Exception as e:















        return jsonify({"success": False, "message": f"Lỗi đồng bộ hàng loạt: {str(e)}"}), 500















































# ─────────────────────────────────────────────────────────────────────────────















# TAB "ĐĂNG BÀI VIẾT" - API ROUTES ĐĂNG BÀI ẢNH ĐA NỀN TẢNG (FB, IG, THREADS, YT)















# ─────────────────────────────────────────────────────────────────────────────































@app.route("/api/article-post/generate-image", methods=["POST"])
def api_article_post_generate_image():
    """Tạo Bài Viết trọn gói cho 1 kênh: random link Shopee -> tải ảnh gốc -> gen N ảnh mới (Gemini API Key hoặc Chrome Gemini Web) -> gen caption bằng Gemini API."""
    try:
        from urllib.parse import quote
        from gemini_web_image_gen import prepare_channel_article_image

        data = request.json or {}
        brand_key = (data.get("brand_key") or "").strip()
        if not brand_key:
            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400
        product_name = (data.get("product_name") or "").strip()
        product_link = (data.get("product_link") or "").strip()
        image_source = (data.get("image_source") or "chrome").strip().lower()
        try:
            image_count = max(1, min(10, int(data.get("image_count") or 1)))
        except Exception:
            image_count = 1

        res = prepare_channel_article_image(
            brand_key=brand_key,
            product_name=product_name,
            product_link=product_link,
            image_source=image_source,
            image_count=image_count,
        )
        ts_now = int(time.time())
        if res.get("success"):
            paths = res.get("image_paths") or ([res["image_path"]] if res.get("image_path") else [])
            res["image_paths"] = paths
            res["image_urls"] = [f"/api/article-post/image?path={quote(p)}&t={ts_now}_{i}" for i, p in enumerate(paths)]
            res["image_path"] = paths[0] if paths else ""
            res["image_url"] = res["image_urls"][0] if res["image_urls"] else ""
        else:
            res["message"] = res.get("error") or "Không tạo được ảnh Gemini"
        return jsonify(res)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "message": f"Lỗi tạo bài viết: {str(e)}"}), 500


@app.route("/api/article-post/generate-caption", methods=["POST"])
def api_article_post_generate_caption():
    """Dùng Gemini API Key viết caption bài đăng (không có câu CTA bình luận cũ, hashtag 100% chữ thường)."""
    try:
        from gemini_web_image_gen import generate_article_caption_with_gemini
        data = request.json or {}
        brand_key = (data.get("brand_key") or "").strip()
        product_name = (data.get("product_name") or "").strip()
        try:
            image_count = max(1, min(10, int(data.get("image_count") or 1)))
        except Exception:
            image_count = 1
        if not brand_key:
            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400
        res = generate_article_caption_with_gemini(brand_key=brand_key, product_name=product_name, image_count=image_count)
        return jsonify(res)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/article-post/image", methods=["GET"])
def api_article_post_serve_image():
    """Trả về file ảnh preview bài viết đã gen/chọn trong thư mục Affiliate."""
    from flask import send_file
    raw_p = (request.args.get("path") or "").strip()
    if not raw_p or not os.path.exists(raw_p):
        return jsonify({"success": False, "message": "Không tìm thấy ảnh"}), 404
    abs_p = os.path.abspath(raw_p)
    aff_root = os.path.abspath(os.path.dirname(BASE_DIR))
    if not abs_p.startswith(aff_root):
        return jsonify({"success": False, "message": "Đường dẫn ảnh không hợp lệ"}), 403
    return send_file(abs_p)


@app.route("/api/article-post/upload-image", methods=["POST"])
def api_article_post_upload_image():
    """Cho phép chọn/upload 1 hoặc nhiều ảnh thủ công cho 1 kênh ở tab Đăng Bài Viết."""
    try:
        from urllib.parse import quote
        from gemini_web_image_gen import _resolve_brand_root

        brand_key = (request.form.get("brand_key") or "").strip()
        files = request.files.getlist("images") or []
        if not files and request.files.get("image"):
            files = [request.files.get("image")]
        if not brand_key or not files:
            return jsonify({"success": False, "message": "Thiếu brand_key hoặc file ảnh"}), 400
        root_dir = _resolve_brand_root(brand_key) or os.path.join(BASE_DIR, "scratch")
        out_dir = os.path.join(root_dir, "video_việt_hóa", "_article_images", "manual")
        os.makedirs(out_dir, exist_ok=True)
        ts_now = int(time.time())
        saved_paths = []
        saved_urls = []
        for idx, f in enumerate(files[:10], 1):
            ext = os.path.splitext(f.filename or "img.png")[1].lower() or ".png"
            out_path = os.path.join(out_dir, f"{brand_key}_{ts_now}_{idx}{ext}")
            f.save(out_path)
            saved_paths.append(out_path)
            saved_urls.append(f"/api/article-post/image?path={quote(out_path)}&t={ts_now}_{idx}")
        return jsonify({
            "success": True,
            "image_path": saved_paths[0],
            "image_url": saved_urls[0],
            "image_paths": saved_paths,
            "image_urls": saved_urls,
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


def _import_post_daily_photo_poster():
    import importlib.util
    dpp_path = os.path.join(POST_DIR, "daily_photo_poster.py")
    if POST_DIR not in sys.path:
        sys.path.insert(0, POST_DIR)
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
    spec = importlib.util.spec_from_file_location("post1_daily_photo_poster", dpp_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@app.route("/api/article-post/publish", methods=["POST"])















def api_article_post_publish():















    """















    API đăng bài viết (kèm bộ ảnh sản phẩm thực tế) cho 1 kênh:















    - Nhận: brand_key, platforms (mảng), product_name, product_link, caption, schedule_time.















    - Hỗ trợ Đăng Ngay hoặc Đăng Hẹn Giờ.















    """















    try:















        data = request.json or {}















        brand_key = data.get("brand_key")















        if not brand_key:















            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400































        platforms = data.get("platforms", ["facebook", "threads", "instagram", "youtube"])















        product_name = data.get("product_name")















        product_link = data.get("product_link")















        caption = data.get("caption")















        schedule_time = data.get("schedule_time")































        _dpp_mod = _import_post_daily_photo_poster()
        publish_daily_photo_post = _dpp_mod.publish_daily_photo_post















        res = publish_daily_photo_post(















            brand_key=brand_key,















            platforms=platforms,















            product_name_custom=product_name,















            product_link_custom=product_link,















            caption_custom=caption,















            schedule_time=schedule_time,
            custom_image_path=data.get("image_path"),
            custom_image_paths=data.get("image_paths") if isinstance(data.get("image_paths"), list) else None,
            publish_mode=(data.get("publish_mode") or "api").strip().lower(),
        )















        return jsonify(res)















    except Exception as e:















        import traceback















        traceback.print_exc()















        return jsonify({"success": False, "message": f"Lỗi đăng bài viết: {str(e)}"}), 500















































@app.route("/api/article-post/publish-all", methods=["POST"])















def api_article_post_publish_all():















    """















    API Master Bar: Đăng hết lên 10 kênh cho các nền tảng được chọn (Đăng Ngay hoặc Hẹn Giờ).















    """















    try:















        data = request.json or {}















        platforms = data.get("platforms", ["facebook", "threads", "instagram", "youtube"])















        schedule_time = data.get("schedule_time")































        _dpp_mod = _import_post_daily_photo_poster()
        run_daily_photo_job = _dpp_mod.run_daily_photo_job

        publish_mode = (data.get("publish_mode") or "api").strip().lower()
        results = run_daily_photo_job(platforms=platforms, schedule_time=schedule_time, publish_mode=publish_mode)















        return jsonify({















            "success": True,















            "message": f"Đã thực hiện đăng bài viết cho {len(results)} kênh!",















            "results": results















        })















    except Exception as e:















        import traceback















        traceback.print_exc()















        return jsonify({"success": False, "message": f"Lỗi đăng tất cả bài viết: {str(e)}"}), 500















































@app.route("/api/article-post/history", methods=["GET"])















def api_article_post_history():















    """















    Lấy danh sách lịch sử đăng bài viết gần nhất.















    """















    try:















        _dpp_mod = _import_post_daily_photo_poster()
        load_photo_history = _dpp_mod.load_photo_history















        history = load_photo_history()















        return jsonify({"success": True, "history": history[-30:][::-1]})















    except Exception as e:















        return jsonify({"success": False, "message": str(e), "history": []})















































def start_background_analytics_scheduler():















    """















    [ĐÃ TẮT ĐỊNH KỲ ĐỂ BẢO VỆ 100% QUOTA YOUTUBE]















    Dữ liệu thống kê được lưu bền vững trong analytics_cache.json và tự động cập nhật















    mỗi khi bạn đăng video mới (qua inject_task_into_analytics_cache) hoặc khi bạn















    chủ động bấm 'Làm mới số liệu' (Force Refresh) trên giao diện.















    """















    pass































def start_background_queue_scheduler():















    """Luồng worker chạy ngầm tự động quét hàng đợi hẹn giờ (Instagram, Threads,...) từ schedule_queue.json."""















    def _scheduler_loop():















        # Chờ 3 giây để hệ thống ổn định sau khi khởi động















        time.sleep(3)















        print("⏰ [Scheduler Worker] Luồng tự động quét hàng đợi hẹn giờ đã khởi động!")















        try:















            from POST.scheduler import run_scheduled_worker















            run_scheduled_worker()















        except Exception as e_sc:















            print(f"⚠️ Lỗi trong scheduler worker: {e_sc}")































    t_sc = threading.Thread(target=_scheduler_loop, daemon=True)















    t_sc.start()































# TẮT QUÉT THỐNG KÊ NGẦM ĐỊNH KỲ ĐỂ BẢO VỆ 100% QUOTA YOUTUBE (Chỉ quét khi người dùng bấm 'Làm mới số liệu')















# start_background_analytics_scheduler()















start_background_queue_scheduler()


def start_background_flop_scheduler():
    """Luồng chạy định kỳ Cứu Flop theo khung giờ trong flop_settings.json (mặc định 09:00 & 21:00)."""
    def _flop_loop():
        time.sleep(15)
        settings_path = os.path.join(POST_DIR, "config", "flop_settings.json")
        state_path = os.path.join(POST_DIR, "config", "auto_flop_state.json")
        while True:
            try:
                cfg = {}
                if os.path.exists(settings_path):
                    with open(settings_path, "r", encoding="utf-8") as f:
                        cfg = json.load(f) or {}
                if cfg.get("enabled", True) and cfg.get("auto_schedule_enabled", True):
                    hours = cfg.get("schedule_hours") or ["09:00", "21:00"]
                    now_dt = datetime.now()
                    today_str = now_dt.strftime("%Y-%m-%d")
                    state = {}
                    if os.path.exists(state_path):
                        try:
                            with open(state_path, "r", encoding="utf-8") as sf:
                                state = json.load(sf) or {}
                        except Exception:
                            state = {}
                    last_slot = str(state.get("last_schedule_slot") or "")
                    for slot in hours:
                        try:
                            hh, mm = [int(x) for x in str(slot).strip().split(":")[:2]]
                            slot_dt = now_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
                            diff_sec = (now_dt - slot_dt).total_seconds()
                            slot_key = f"{today_str} {hh:02d}:{mm:02d}"
                            if 0 <= diff_sec <= 1800 and last_slot != slot_key:
                                state["last_schedule_slot"] = slot_key
                                safe_json_write(state_path, state)
                                ok, st, msg = _trigger_auto_flop_subprocess()
                                print(f"🎯 [Flop Scheduler] Kích hoạt khung giờ {slot_key}: ok={ok} ({st}) - {msg}", flush=True)
                                break
                        except Exception:
                            continue
            except Exception as _e_fl:
                print(f"⚠️ [Flop Scheduler] Lỗi vòng lặp: {_e_fl}")
            time.sleep(60)

    t_fl = threading.Thread(target=_flop_loop, daemon=True)
    t_fl.start()


start_background_flop_scheduler()















































# ─────────────────────────────────────────────────────────────────────────────















# ĐỒNG BỘ LINK GỐC & LINK RÚT GỌN VÀO FILE DANH SÁCH TỔNG HỢP (AFFILIATE)















# ─────────────────────────────────────────────────────────────────────────────































@app.route("/api/record_origin_links", methods=["POST"])















def api_record_origin_links():















    try:















        data = request.json or {}















        brand_key = data.get("brand_key")















        links = data.get("links") or []















        if not brand_key or not links:















            return jsonify({"success": False, "message": "Thiếu dữ liệu"}), 400















        import sys















        if r"C:\Affiliate" not in sys.path: sys.path.append(r"C:\Affiliate")















        from link_tracker_sync import record_pasted_origin_links















        res = record_pasted_origin_links(brand_key, links)















        return jsonify(res)















    except Exception as e:















        return jsonify({"success": False, "message": str(e)}), 500































@app.route("/api/sync_published_links", methods=["POST"])















def api_sync_published_links():















    try:















        data = request.json or {}















        brand_key = data.get("brand_key")















        video_path = data.get("video_path")















        excel_path = data.get("excel_path")















        tags = data.get("tags") or []















        products = data.get("products") or []















        if not brand_key:















            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400















        import sys















        if r"C:\Affiliate" not in sys.path: sys.path.append(r"C:\Affiliate")















        from link_tracker_sync import record_published_short_links















        res = record_published_short_links(brand_key, short_links=tags, excel_input=excel_path, video_path=video_path, products_list=products)















        return jsonify(res)















    except Exception as e:















        return jsonify({"success": False, "message": str(e)}), 500

















































def get_channel_published_videos(brand_folder, limit=25):
    """
    Quet danh sach cac video da dang gan day nhat cua kenh cung toan bo link goc va link affiliate Shopee.
    """
    import os, glob, csv, json, urllib.parse, re, datetime
    ch_path = brand_folder if os.path.isabs(str(brand_folder)) else os.path.join(AFFILIATE_ROOT, brand_folder)
    if not os.path.exists(ch_path):
        return []

    pub_dir = None
    for root, dirs, files in os.walk(ch_path):
        for d in dirs:
            if "đã đăng" in d.lower() or "da dang" in d.lower():
                pub_dir = os.path.join(root, d)
                break
        if pub_dir:
            break

    if not pub_dir or not os.path.exists(pub_dir):
        return []

    video_folders = []
    for root, dirs, files in os.walk(pub_dir):
        has_mp4 = any(f.lower().endswith(".mp4") for f in files)
        has_csv = any(f.lower().endswith((".csv", ".xlsx")) for f in files)
        has_meta = "ai_metadata.json" in files or "batch_custom_links_info.json" in files
        if (has_mp4 or has_csv or has_meta) and root != pub_dir:
            try:
                mtime = max([os.path.getmtime(os.path.join(root, f)) for f in files]) if files else os.path.getmtime(root)
            except Exception:
                mtime = os.path.getmtime(root)
            video_folders.append((root, files, mtime))

    video_folders.sort(key=lambda x: x[2], reverse=True)

    results = []
    seen_names = set()
    for root, files, mtime in video_folders:
        folder_name = os.path.basename(root)
        if folder_name in seen_names or folder_name.lower().startswith("đợt "):
            continue
        seen_names.add(folder_name)

        mp4_files = [f for f in files if f.lower().endswith(".mp4") and not f.lower().endswith("_goc.mp4")]
        if not mp4_files:
            mp4_files = [f for f in files if f.lower().endswith(".mp4")]
        video_name = mp4_files[0] if mp4_files else folder_name

        meta = {}
        if "ai_metadata.json" in files:
            try:
                with open(os.path.join(root, "ai_metadata.json"), "r", encoding="utf-8") as mf:
                    meta = json.load(mf)
            except Exception:
                pass

        title = meta.get("title") or video_name.replace(".mp4", "")

        batch_info = {}
        if "batch_custom_links_info.json" in files:
            try:
                with open(os.path.join(root, "batch_custom_links_info.json"), "r", encoding="utf-8") as bf:
                    batch_info = json.load(bf)
            except Exception:
                pass

        csv_files = [f for f in files if f.lower().endswith(".csv") and "customlink" in f.lower()]
        if not csv_files:
            csv_files = [f for f in files if f.lower().endswith(".csv")]

        csv_url_map = {}
        if csv_files:
            csv_p = os.path.join(root, csv_files[0])
            try:
                with open(csv_p, "r", encoding="utf-8-sig", errors="ignore") as cf:
                    reader = csv.reader(cf)
                    header = None
                    for row in reader:
                        if not row:
                            continue
                        if header is None:
                            header = [c.strip().lower() for c in row]
                            continue
                        row_dict = {}
                        for idx, h in enumerate(header):
                            if idx < len(row):
                                row_dict[h] = row[idx].strip()
                        orig = row_dict.get("liên kết gốc") or row_dict.get("link gốc") or row_dict.get("link gốc shopee") or ""
                        short = row_dict.get("liên kết chuyển đổi") or row_dict.get("link rút gọn affiliate") or row_dict.get("link rút gọn") or ""
                        sub1 = row_dict.get("sub_id1") or ""
                        if orig:
                            if orig not in csv_url_map:
                                csv_url_map[orig] = {"shorts": {}, "primary": short, "all_shorts": []}
                            if short and short not in csv_url_map[orig]["all_shorts"]:
                                csv_url_map[orig]["all_shorts"].append(short)
                            if sub1 and short:
                                csv_url_map[orig]["shorts"][sub1] = short
                            elif short and not csv_url_map[orig]["primary"]:
                                csv_url_map[orig]["primary"] = short
            except Exception:
                pass

        products = []
        if batch_info.get("products"):
            for b_prod in batch_info["products"]:
                orig = b_prod.get("link") or ""
                p_title = b_prod.get("title") or extract_product_name_from_url(orig) or f"Sản phẩm {len(products)+1}"
                saved_p = b_prod.get("saved_path") or ""
                img_url = ""
                if saved_p:
                    base_name = os.path.basename(saved_p)
                    curr_local_p = os.path.join(root, base_name)
                    if os.path.exists(curr_local_p):
                        img_url = f"/api/serve_product_image?path={urllib.parse.quote(curr_local_p)}"
                if not img_url:
                    idx_str = str(b_prod.get("index", len(products) + 1))
                    match_img = [f for f in files if f.lower().startswith(f"product_{idx_str}") and f.lower().endswith((".jpg", ".png", ".jpeg", ".webp"))]
                    if match_img:
                        img_url = f"/api/serve_product_image?path={urllib.parse.quote(os.path.join(root, match_img[0]))}"
                if not img_url and b_prod.get("image_url"):
                    img_url = b_prod.get("image_url")

                csv_entry = csv_url_map.get(orig, {})
                products.append({
                    "name": p_title,
                    "orig_url": orig,
                    "image": img_url,
                    "short_urls": csv_entry.get("shorts", {}),
                    "all_short_urls": csv_entry.get("all_shorts", []),
                    "primary_short_url": csv_entry.get("primary", "")
                })
        else:
            for orig, entry in csv_url_map.items():
                p_title = extract_product_name_from_url(orig) or f"Sản phẩm {len(products)+1}"
                idx_str = str(len(products) + 1)
                match_img = [f for f in files if f.lower().startswith(f"product_{idx_str}") and f.lower().endswith((".jpg", ".png", ".jpeg", ".webp"))]
                img_url = f"/api/serve_product_image?path={urllib.parse.quote(os.path.join(root, match_img[0]))}" if match_img else ""
                products.append({
                    "name": p_title,
                    "orig_url": orig,
                    "image": img_url,
                    "short_urls": entry.get("shorts", {}),
                    "all_short_urls": entry.get("all_shorts", []),
                    "primary_short_url": entry.get("primary", "")
                })

        if not products and meta.get("detected_products"):
            for dp in meta.get("detected_products", []):
                products.append({
                    "name": dp,
                    "orig_url": "",
                    "image": "",
                    "short_urls": {},
                    "all_short_urls": [],
                    "primary_short_url": ""
                })

        pub_time_str = datetime.datetime.fromtimestamp(mtime).strftime("%d/%m/%Y %H:%M")

        results.append({
            "folder": folder_name,
            "rel_dir": os.path.relpath(root, ch_path),
            "video_name": video_name,
            "title": title,
            "mtime": mtime,
            "published_at": pub_time_str,
            "products_count": len(products),
            "products": products
        })
        if len(results) >= limit:
            break

    return results


@app.route("/api/channel_published_videos", methods=["GET"])
def api_channel_published_videos():
    try:
        brand_key = request.args.get("brand_key", "").strip()
        limit = int(request.args.get("limit", 25))
        if not brand_key:
            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400

        brands = load_brands()
        bdata = brands.get(brand_key)
        if not bdata:
            return jsonify({"success": False, "message": f"Không tìm thấy brand {brand_key}"}), 404

        folder = bdata.get("folder") or bdata.get("name")
        videos = get_channel_published_videos(folder, limit=limit)
        return jsonify({
            "success": True,
            "brand_key": brand_key,
            "brand_name": bdata.get("name"),
            "count": len(videos),
            "videos": videos
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


_DOUYIN_DUP_CACHE_LOCK = threading.Lock()


def _extract_douyin_mp4_fingerprint(abs_path: str, size: int) -> dict:
    """Đọc nhanh 1MB đầu + 1MB cuối của file MP4 để rút trích vid Douyin và chữ ký MD5."""
    import hashlib
    h = hashlib.md5()
    h.update(str(size).encode("ascii"))
    head = b""
    tail = b""
    chunk_sz = 1024 * 1024
    with open(abs_path, "rb") as f:
        head = f.read(chunk_sz)
        h.update(head)
        if size > chunk_sz:
            f.seek(max(0, size - chunk_sz))
            tail = f.read(chunk_sz)
            h.update(tail)
        else:
            tail = head
    blob = (head + b"\n" + tail).decode("latin1", errors="ignore")
    mv = re.search(r"vid:(v[0-9a-zA-Z_]+)", blob) or re.search(r"\b(v[0-3][0-9a-zA-Z_]{24,36})\b", blob)
    return {
        "vid": mv.group(1) if mv else "",
        "fast_sig": h.hexdigest(),
    }


def _normalize_douyin_title_keys(filename: str) -> list:
    """Rút trích khóa tiêu đề chuẩn hóa đầy đủ từ tên file Video_douyin (không cắt cụt 40 ký tự gây gom nhầm series cùng tiền tố)."""
    name = re.sub(r"\.mp4$", "", filename or "", flags=re.IGNORECASE).strip()
    name = re.sub(r"^\d{8}_\d+_", "", name)
    name = re.sub(r"^\d+_", "", name)
    low_clean = name.strip().lower()
    if not low_clean or re.match(r"^\d+$", low_clean):
        return []
    # Bỏ qua các tên file chung chung (video dài ghép, video không có tiêu đề...)
    if re.match(r"^video[_\s-]?d[aà]i", low_clean) or low_clean in {"video", "video_douyin", "khong_co_tieu_de"}:
        return []
    candidates = [name]
    m_auth = re.match(r"^[^：:]{1,25}[：:](.+)$", name)
    if m_auth and m_auth.group(1):
        candidates.append(m_auth.group(1))
    blocked = {"rednotedownloadercomvideo", "khongcotieude", "videodouyin", "video"}
    out = []
    for c in candidates:
        for raw_c in (c, re.sub(r"#[^\s#]+", "", c)):
            norm = re.sub(r"[\s\\/:*?\"<>|\r\n\[\]()【】《》「」『』.,!?;:'\"~`@#$%^&+=_\-—…·•！？：；，。、～]+", "", raw_c.lower())
            has_cjk = bool(re.search(r"[\u4e00-\u9fff\u3400-\u4dbf]", norm))
            min_len = 10 if has_cjk else 24
            if len(norm) >= min_len:
                # Giữ toàn bộ tiêu đề chuẩn hóa (tối đa 160 ký tự) thay vì cắt 40 ký tự để tránh 2 tập khác nhau bị gom nhầm
                k = norm[:160]
                if k not in blocked and k not in out:
                    out.append(k)
    return out


def _viet_hoa_split_part_key(rec: dict):
    """Nhận diện các phần cắt liên tiếp (-1, -2, -3...) của CÙNG 1 video Việt hóa trong cùng kênh & cùng đợt để không báo trùng nhầm."""
    if rec.get("source") != "viet_hoa":
        return None
    stem = re.sub(r"\.mp4$", "", rec.get("filename") or "", flags=re.IGNORECASE).strip()
    m = re.match(r"^(.+)-(\d{1,2})$", stem)
    if not m:
        return None
    return (rec["channel"].lower(), rec["batch"].lower(), m.group(1).strip().lower(), int(m.group(2)))


def _batch_sort_key(batch_name: str):
    m = re.search(r"(\d+)", batch_name or "")
    return (0, int(m.group(1)), batch_name) if m else (1, 999999, batch_name or "")


def _find_channel_media_dir(channel_dir: str, kind: str) -> str:
    """Tìm thư mục Video_douyin hoặc Video_việt_hóa (không phân biệt hoa/thường hoặc dấu gạch dưới)."""
    if not os.path.isdir(channel_dir):
        return ""
    targets = (
        {"video_douyin", "video douyin"}
        if kind == "douyin"
        else {"video_việt_hóa", "video việt hóa", "video_viet_hoa"}
    )
    try:
        for entry in os.listdir(channel_dir):
            if entry.lower() in targets:
                cand = os.path.join(channel_dir, entry)
                if os.path.isdir(cand):
                    return cand
    except OSError:
        pass
    return ""


def _is_safe_douyin_video_path(abs_path: str) -> bool:
    """Đảm bảo đường dẫn .mp4 nằm bên trong Video_douyin hoặc Video_việt_hóa của AFFILIATE_ROOT."""
    root_real = os.path.realpath(AFFILIATE_ROOT)
    target_real = os.path.realpath(abs_path)
    if not (target_real == root_real or target_real.startswith(root_real + os.sep)):
        return False
    if not target_real.lower().endswith(".mp4"):
        return False
    rel_parts = [p.lower() for p in os.path.relpath(target_real, root_real).split(os.sep)]
    allowed_roots = {"video_douyin", "video douyin", "video_việt_hóa", "video việt hóa", "video_viet_hoa"}
    return any(p in allowed_roots for p in rel_parts)


def _scan_douyin_duplicates(channel_filter: str = "", scope_filter: str = "all", force_refresh: bool = False, source_filter: str = "douyin") -> dict:
    """Quét và nhóm các video trùng nhau trong Video_douyin và/hoặc Video_việt_hóa (theo MD5, vid: Douyin, và tiêu đề)."""
    from collections import defaultdict
    src_mode = (source_filter or "douyin").strip().lower()
    if src_mode not in ("douyin", "viet_hoa", "both"):
        src_mode = "douyin"
    scan_kinds = ["douyin", "viet_hoa"] if src_mode == "both" else [src_mode]

    cache_file = os.path.join(POST_DIR, "config", "douyin_dedup_cache.json")
    cache_entries = {}
    if not force_refresh and os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as cf:
                cache_entries = (json.load(cf) or {}).get("entries", {})
        except Exception:
            cache_entries = {}

    channel_names = []
    seen_ch_keys = set()
    seen_ch_inodes = set()

    def _add_channel_dir(raw_name):
        cn = (raw_name or "").strip()
        if not cn:
            return
        ch_dir = os.path.join(AFFILIATE_ROOT, cn)
        if not os.path.isdir(ch_dir):
            return
        has_target = any(_find_channel_media_dir(ch_dir, k) for k in scan_kinds)
        if not has_target:
            return
        try:
            st_dir = os.stat(ch_dir)
            ino_key = (st_dir.st_dev, st_dir.st_ino)
        except OSError:
            ino_key = None
        low_key = os.path.normcase(os.path.realpath(ch_dir))
        if (ino_key and ino_key in seen_ch_inodes) or (low_key in seen_ch_keys):
            return
        if ino_key:
            seen_ch_inodes.add(ino_key)
        seen_ch_keys.add(low_key)
        channel_names.append(os.path.basename(os.path.realpath(ch_dir)))

    try:
        for entry in sorted(os.listdir(AFFILIATE_ROOT)):
            if not entry.startswith("_"):
                _add_channel_dir(entry)
    except Exception:
        pass
    try:
        brands = load_brands() or {}
        for _, b_cfg in brands.items():
            if isinstance(b_cfg, dict):
                _add_channel_dir(b_cfg.get("folder") or b_cfg.get("name") or "")
    except Exception:
        pass

    ch_filter_clean = (channel_filter or "").strip()
    if ch_filter_clean.upper() == "ALL":
        ch_filter_clean = ""

    records = []
    seen_file_inodes = set()
    new_cache = dict(cache_entries)
    cache_dirty = False

    def _get_cached_fp(abs_path: str, size: int, mtime: float) -> dict:
        nonlocal cache_dirty
        rel_p = os.path.relpath(abs_path, AFFILIATE_ROOT).replace("\\", "/")
        cached = cache_entries.get(rel_p)
        if not force_refresh and cached and cached.get("size") == size and cached.get("mtime") == mtime:
            return {"vid": cached.get("vid", ""), "fast_sig": cached.get("fast_sig", ""), "rel_p": rel_p}
        fp = _extract_douyin_mp4_fingerprint(abs_path, size)
        new_cache[rel_p] = {"size": size, "mtime": mtime, "vid": fp["vid"], "fast_sig": fp["fast_sig"]}
        cache_dirty = True
        return {"vid": fp["vid"], "fast_sig": fp["fast_sig"], "rel_p": rel_p}

    for ch in channel_names:
        ch_root = os.path.join(AFFILIATE_ROOT, ch)
        for kind in scan_kinds:
            media_root = _find_channel_media_dir(ch_root, kind)
            if not media_root:
                continue
            for root, _, files in os.walk(media_root):
                mp4s = [
                    fn for fn in files
                    if fn.lower().endswith(".mp4")
                    and not fn.startswith("._")
                    and not fn.lower().endswith((".v.mp4", ".a.mp4", ".part.mp4"))
                ]
                if not mp4s:
                    continue

                if kind == "viet_hoa":
                    # Ghép <stem>.mp4 với <stem>_goc.mp4 trong cùng folder để không tự báo trùng với file _goc của chính nó
                    goc_by_stem = {}
                    main_mp4s = []
                    for fn in mp4s:
                        low = fn.lower()
                        if low.endswith("_goc.mp4"):
                            stem = fn[:-8].lower()
                            goc_by_stem[stem] = fn
                        else:
                            main_mp4s.append(fn)
                    target_list = []
                    for fn in main_mp4s:
                        stem = os.path.splitext(fn)[0].lower()
                        target_list.append((fn, goc_by_stem.pop(stem, "")))
                    for orphan_goc in goc_by_stem.values():
                        target_list.append((orphan_goc, ""))
                else:
                    target_list = [(fn, "") for fn in mp4s]

                for fn, companion_goc in target_list:
                    abs_p = os.path.join(root, fn)
                    try:
                        st = os.stat(abs_p)
                    except OSError:
                        continue
                    if st.st_size < 50 * 1024:
                        continue
                    f_ino = (st.st_dev, st.st_ino)
                    if f_ino in seen_file_inodes:
                        continue
                    seen_file_inodes.add(f_ino)

                    fp = _get_cached_fp(abs_p, st.st_size, st.st_mtime)
                    vid = fp["vid"]
                    fast_sig = fp["fast_sig"]
                    rel_p = fp["rel_p"]

                    # Nếu bản Việt hóa đã render mất tag vid:, lấy vid: từ file _goc.mp4 đi kèm trong cùng folder
                    if kind == "viet_hoa" and not vid and companion_goc:
                        goc_abs = os.path.join(root, companion_goc)
                        try:
                            st_g = os.stat(goc_abs)
                            if st_g.st_size >= 50 * 1024:
                                fp_g = _get_cached_fp(goc_abs, st_g.st_size, st_g.st_mtime)
                                vid = fp_g["vid"] or vid
                        except OSError:
                            pass

                    rel_sub = os.path.relpath(root, media_root)
                    if kind == "viet_hoa":
                        parts = [] if rel_sub == "." else rel_sub.replace("\\", "/").split("/")
                        # Thư mục video thường là: Video chưa đăng / đợt 13 / 021_Ten_video -> rút batch gọn là "Video chưa đăng / đợt 13"
                        if len(parts) >= 2 and os.path.splitext(fn)[0].lower() in parts[-1].lower():
                            batch_parts = parts[:-1]
                        else:
                            batch_parts = parts
                        batch_name = "(gốc)" if not batch_parts else " / ".join(batch_parts)
                        loc_key = (ch.lower(), kind, ("" if rel_sub == "." else rel_sub.lower()))
                    else:
                        batch_name = "(gốc)" if rel_sub == "." else rel_sub.replace("\\", "/")
                        loc_key = (ch.lower(), batch_name.lower())

                    records.append({
                        "channel": ch,
                        "source": kind,
                        "batch": batch_name,
                        "loc_key": loc_key,
                        "filename": fn,
                        "rel_path": rel_p,
                        "size_bytes": st.st_size,
                        "size_mb": round(st.st_size / (1024 * 1024), 2),
                        "mtime": st.st_mtime,
                        "mtime_str": datetime.fromtimestamp(st.st_mtime).strftime("%d/%m/%Y %H:%M"),
                        "vid": vid,
                        "fast_sig": fast_sig,
                        "title_keys": _normalize_douyin_title_keys(fn),
                    })

    if cache_dirty:
        try:
            with _DOUYIN_DUP_CACHE_LOCK:
                safe_json_write(cache_file, {"updated_at": time.time(), "entries": new_cache}, indent=None)
        except Exception:
            pass

    # Gom nhóm bằng Union-Find:
    # 1. Trùng MD5 (fast_sig) -> chắc chắn trùng 100%
    # 2. Trùng ID Douyin (vid) -> chắc chắn trùng (trừ các phần cắt -1/-2/-3 của cùng 1 video Việt hóa trong cùng đợt)
    # 3. Trùng tiêu đề đầy đủ -> CHỈ gom nếu KHÔNG có 2 ID Douyin (vid) khác nhau!
    from collections import Counter
    n = len(records)
    parent = list(range(n))
    comp_vids = [({rec["vid"]} if rec["vid"] else set()) for rec in records]

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
            comp_vids[ra].update(comp_vids[rb])

    by_sig = defaultdict(list)
    by_vid = defaultdict(list)
    by_title = defaultdict(list)
    for idx, rec in enumerate(records):
        if rec["fast_sig"]:
            by_sig[(rec["size_bytes"], rec["fast_sig"])].append(idx)
        if rec["vid"]:
            by_vid[rec["vid"]].append(idx)
        for tk in rec["title_keys"]:
            by_title[tk].append(idx)

    # Bước 1: Gom theo MD5 (file giống nhau 100%)
    for grp in by_sig.values():
        if len(grp) > 1:
            base_idx = grp[0]
            for other_idx in grp[1:]:
                union(base_idx, other_idx)

    # Bước 2: Gom theo đúng ID Douyin (vid)
    for grp in by_vid.values():
        if len(grp) > 1:
            for i in range(len(grp)):
                for j in range(i + 1, len(grp)):
                    a, b = grp[i], grp[j]
                    # Nếu cả 2 là các phần cắt liên tiếp (-1, -2, -3...) của CÙNG 1 video Việt hóa trong cùng đợt -> không phải trùng
                    pa = _viet_hoa_split_part_key(records[a])
                    pb = _viet_hoa_split_part_key(records[b])
                    if pa and pb and pa[:3] == pb[:3] and pa[3] != pb[3]:
                        continue
                    union(a, b)

    # Bước 3: Gom theo tiêu đề đầy đủ — TUYỆT ĐỐI KHÔNG gom 2 file đã có 2 ID Douyin (vid) KHÁC NHAU!
    for grp in by_title.values():
        if len(grp) > 1:
            for i in range(len(grp)):
                for j in range(i + 1, len(grp)):
                    a, b = grp[i], grp[j]
                    ra, rb = find(a), find(b)
                    if ra == rb:
                        continue
                    va, vb = comp_vids[ra], comp_vids[rb]
                    # Nếu cả 2 cụm đều đã xác định được vid Douyin mà không có vid nào chung -> chắc chắn là 2 video khác nhau!
                    if va and vb and va.isdisjoint(vb):
                        continue
                    pa = _viet_hoa_split_part_key(records[a])
                    pb = _viet_hoa_split_part_key(records[b])
                    if pa and pb and pa[:3] == pb[:3] and pa[3] != pb[3]:
                        continue
                    union(a, b)

    comp = defaultdict(list)
    for idx in range(n):
        comp[find(idx)].append(idx)

    clusters = []
    redundant_files = 0
    reclaimable_bytes = 0
    intra_count = 0
    cross_count = 0

    for idxs in comp.values():
        if len(idxs) < 2:
            continue
        items = [records[i] for i in idxs]
        # Bỏ qua nếu toàn bộ file nằm trong CÙNG 1 vị trí (cùng đợt đối với Douyin hoặc cùng thư mục video đối với Việt hóa)
        distinct_locs = {it["loc_key"] for it in items}
        if len(distinct_locs) < 2:
            continue
        if ch_filter_clean and not any(it["channel"].lower() == ch_filter_clean.lower() for it in items):
            continue

        distinct_channels = sorted({it["channel"] for it in items})
        is_cross = len(distinct_channels) > 1
        scope = "cross" if is_cross else "intra"
        if scope_filter == "intra" and is_cross:
            continue
        if scope_filter == "cross" and not is_cross:
            continue

        reasons = []
        sig_counts = Counter((it["size_bytes"], it["fast_sig"]) for it in items if it["fast_sig"])
        vid_counts = Counter(it["vid"] for it in items if it["vid"])
        if any(c >= 2 for c in sig_counts.values()):
            reasons.append("Trùng file 100% (MD5)")
        if any(c >= 2 for c in vid_counts.values()):
            reasons.append("Trùng ID Douyin (vid)")
        if not reasons:
            reasons.append("Trùng tiêu đề")

        items.sort(key=lambda x: (_batch_sort_key(x["batch"]), x["mtime"], x["filename"]))
        formatted_items = []
        cluster_reclaim = 0
        for pos, it in enumerate(items):
            if pos > 0:
                cluster_reclaim += it["size_bytes"]
            formatted_items.append({
                "channel": it["channel"],
                "source": it.get("source", "douyin"),
                "batch": it["batch"],
                "filename": it["filename"],
                "rel_path": it["rel_path"],
                "size_bytes": it["size_bytes"],
                "size_mb": it["size_mb"],
                "mtime_str": it["mtime_str"],
                "vid": it["vid"],
                "recommended_keep": (pos == 0),
            })

        if is_cross:
            cross_count += 1
        else:
            intra_count += 1
        redundant_files += len(items) - 1
        reclaimable_bytes += cluster_reclaim
        clusters.append({
            "scope": scope,
            "channels": distinct_channels,
            "reasons": reasons,
            "primary_title": items[0]["filename"],
            "copy_count": len(items),
            "reclaimable_mb": round(cluster_reclaim / (1024 * 1024), 2),
            "items": formatted_items,
        })

    clusters.sort(key=lambda c: (0 if c["scope"] == "intra" else 1, -c["reclaimable_mb"], c["primary_title"]))
    scanned_files_count = sum(1 for r in records if not ch_filter_clean or r["channel"].lower() == ch_filter_clean.lower())
    return {
        "success": True,
        "source": src_mode,
        "channels": channel_names,
        "summary": {
            "total_channels": len(channel_names),
            "total_files": scanned_files_count,
            "total_clusters": len(clusters),
            "intra_clusters": intra_count,
            "cross_clusters": cross_count,
            "redundant_files": redundant_files,
            "reclaimable_mb": round(reclaimable_bytes / (1024 * 1024), 2),
        },
        "clusters": clusters,
        "scanned_at": datetime.now().strftime("%H:%M:%S %d/%m/%Y"),
    }


@app.route("/api/douyin/duplicates", methods=["GET"])
def api_douyin_duplicates():
    try:
        ch = request.args.get("channel", "")
        scope = request.args.get("scope", "all")
        source = request.args.get("source", "douyin")
        refresh = request.args.get("refresh", "0") == "1"
        res = _scan_douyin_duplicates(channel_filter=ch, scope_filter=scope, force_refresh=refresh, source_filter=source)
        return jsonify(res)
    except Exception as e:
        return jsonify({"success": False, "error": str(e), "message": str(e)}), 500


@app.route("/api/douyin/cross-channel-duplicates", methods=["GET"])
def api_douyin_cross_channel_duplicates():
    """Quét riêng toàn bộ trùng video Douyin CHÉO GIỮA CÁC KÊNH, gộp tất cả các đợt (VD: Kênh A đợt 7 ↔ Kênh B đợt 12)."""
    try:
        from collections import defaultdict
        source = request.args.get("source", "douyin")
        refresh = request.args.get("refresh", "0") == "1"
        res = _scan_douyin_duplicates(channel_filter="", scope_filter="cross", force_refresh=refresh, source_filter=source)
        clusters = res.get("clusters") or []

        # Tổng hợp ma trận cặp kênh bị trùng chéo (không phân biệt đợt)
        pair_map = defaultdict(lambda: {"cluster_count": 0, "file_count": 0, "reclaimable_mb": 0.0, "batches": set()})
        for cl in clusters:
            chs = sorted(set(cl.get("channels") or []))
            items = cl.get("items") or []
            for i in range(len(chs)):
                for j in range(i + 1, len(chs)):
                    pk = (chs[i], chs[j])
                    pair_map[pk]["cluster_count"] += 1
                    pair_map[pk]["file_count"] += len(items)
                    pair_map[pk]["reclaimable_mb"] = round(pair_map[pk]["reclaimable_mb"] + float(cl.get("reclaimable_mb") or 0), 2)
                    for it in items:
                        if it.get("channel") in pk and it.get("batch"):
                            pair_map[pk]["batches"].add(f"{it['channel']} ({it['batch']})")

        channel_pairs = [
            {
                "channel_a": pk[0],
                "channel_b": pk[1],
                "cluster_count": info["cluster_count"],
                "file_count": info["file_count"],
                "reclaimable_mb": info["reclaimable_mb"],
                "sample_batches": sorted(info["batches"])[:6],
            }
            for pk, info in sorted(pair_map.items(), key=lambda kv: (-kv[1]["cluster_count"], kv[0]))
        ]
        res["channel_pairs"] = channel_pairs
        res["summary"]["cross_pair_count"] = len(channel_pairs)
        return jsonify(res)
    except Exception as e:
        return jsonify({"success": False, "error": str(e), "message": str(e)}), 500


@app.route("/api/douyin/delete_duplicates", methods=["POST"])
def api_douyin_delete_duplicates():
    try:
        data = request.get_json(silent=True) or {}
        paths = data.get("paths") or []
        if not isinstance(paths, list) or not paths:
            return jsonify({"success": False, "message": "Chưa chọn file nào để xóa."}), 400

        deleted = []
        errors = []
        freed_bytes = 0
        for rel_p in paths:
            rel_clean = str(rel_p or "").strip().lstrip("/\\")
            abs_p = os.path.abspath(os.path.join(AFFILIATE_ROOT, rel_clean))
            if not _is_safe_douyin_video_path(abs_p):
                errors.append(f"Bỏ qua đường dẫn không hợp lệ: {rel_clean}")
                continue
            if not os.path.exists(abs_p):
                continue
            try:
                sz = os.path.getsize(abs_p)
                os.remove(abs_p)
                freed_bytes += sz
                deleted.append(rel_clean)
            except Exception as e_del:
                errors.append(f"Lỗi xóa {rel_clean}: {e_del}")

        return jsonify({
            "success": True,
            "deleted_count": len(deleted),
            "deleted": deleted,
            "freed_mb": round(freed_bytes / (1024 * 1024), 2),
            "errors": errors,
            "message": f"Đã xóa {len(deleted)} video trùng, giải phóng {freed_bytes / (1024 * 1024):.1f} MB!"
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/douyin/preview_video", methods=["GET"])
def api_douyin_preview_video():
    try:
        rel_p = (request.args.get("path") or "").strip().lstrip("/\\")
        abs_p = os.path.abspath(os.path.join(AFFILIATE_ROOT, rel_p))
        if not _is_safe_douyin_video_path(abs_p) or not os.path.exists(abs_p):
            return jsonify({"success": False, "message": "Không tìm thấy video hợp lệ"}), 404
        return send_file(abs_p, mimetype="video/mp4", conditional=True)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


try:
    from douyin_auto_downloader import douyin_auto_bp
    app.register_blueprint(douyin_auto_bp)
except Exception as _e_dy_auto:
    print(f"⚠️ Không nạp được douyin_auto_bp: {_e_dy_auto}")


def _sync_brands_to_windows_if_mounted(brands_data: dict):
    try:
        win_brands = "/Volumes/post1/POST/config/brands.json"
        if os.path.isdir("/Volumes/post1/POST/config"):
            safe_json_write(win_brands, brands_data)
    except Exception:
        pass


def _slugify_brand_key(name: str) -> str:
    import unicodedata
    s = str(name or "").strip().replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-zA-Z0-9]+", "_", s.lower()).strip("_")
    return s or f"kenh_{int(time.time())}"


@app.route("/api/meta/update-all-tokens", methods=["POST"])
def api_meta_update_all_tokens():
    """
    Thay Meta Access Token cho toàn bộ các kênh:
    - Nếu là User Access Token: gọi Graph API me/accounts lấy Page Access Token vĩnh viễn cho từng page_id + instagram_business_account.
    - Nếu chọn force_direct hoặc token là System User/Page Token không qua me/accounts: cập nhật trực tiếp hoặc theo page /me.
    """
    try:
        data = request.get_json(silent=True) or {}
        token = str(data.get("token") or "").strip()
        sync_instagram = bool(data.get("sync_instagram", True))
        only_active = bool(data.get("only_active", True))
        force_direct = bool(data.get("force_direct", False))
        if not token:
            return jsonify({"success": False, "message": "Vui lòng nhập Meta Access Token mới!"}), 400

        brands = load_brands()
        updated_channels = []
        page_map = {}  # page_id -> {access_token, name, ig_id, ig_username}
        name_map = {}

        if not force_direct:
            try:
                next_url = "https://graph.facebook.com/v19.0/me/accounts"
                params = {
                    "fields": "id,name,access_token,instagram_business_account{id,username}",
                    "limit": 100,
                    "access_token": token,
                }
                for _ in range(5):
                    r = requests.get(next_url, params=params, timeout=20)
                    j = r.json() if r.content else {}
                    if "error" in j:
                        err_msg = (j.get("error") or {}).get("message") or str(j.get("error"))
                        # Nếu là Page Token, thử /me?fields=id,name
                        r_me = requests.get("https://graph.facebook.com/v19.0/me", params={"fields": "id,name", "access_token": token}, timeout=15).json()
                        if r_me.get("id") and "error" not in r_me:
                            pid_me = str(r_me["id"])
                            page_map[pid_me] = {
                                "id": pid_me,
                                "name": r_me.get("name") or "",
                                "access_token": token,
                            }
                            break
                        return jsonify({"success": False, "message": f"Meta Graph API báo lỗi: {err_msg}"}), 400
                    for pg in (j.get("data") or []):
                        pid = str(pg.get("id") or "").strip()
                        ptok = str(pg.get("access_token") or "").strip() or token
                        if pid:
                            ig_biz = pg.get("instagram_business_account") or {}
                            info = {
                                "id": pid,
                                "name": str(pg.get("name") or "").strip(),
                                "access_token": ptok,
                                "ig_id": str(ig_biz.get("id") or "").strip(),
                                "ig_username": str(ig_biz.get("username") or "").strip(),
                            }
                            page_map[pid] = info
                            if info["name"]:
                                name_map[_slugify_brand_key(info["name"])] = info
                    nxt = ((j.get("paging") or {}).get("next")) or ""
                    if not nxt:
                        break
                    next_url = nxt
                    params = None
            except Exception as e_api:
                return jsonify({"success": False, "message": f"Lỗi gọi Meta Graph API: {e_api}"}), 500

        matched_pids = set()
        for bk, bcfg in brands.items():
            if not isinstance(bcfg, dict):
                continue
            if only_active and bcfg.get("disabled"):
                continue

            fb_cfg = bcfg.get("facebook") if isinstance(bcfg.get("facebook"), dict) else {}
            ig_cfg = bcfg.get("instagram") if isinstance(bcfg.get("instagram"), dict) else {}
            cur_pid = str(fb_cfg.get("page_id") or "").strip()

            if force_direct:
                fb_cfg["access_token"] = token
                bcfg["facebook"] = fb_cfg
                if sync_instagram and ig_cfg:
                    ig_cfg["access_token"] = token
                    bcfg["instagram"] = ig_cfg
                updated_channels.append({"brand_key": bk, "name": bcfg.get("name", bk), "mode": "direct"})
                continue

            pg_info = page_map.get(cur_pid) if cur_pid else None
            if not pg_info:
                pg_info = name_map.get(_slugify_brand_key(bcfg.get("name") or bk))
            if pg_info:
                matched_pids.add(pg_info["id"])
                fb_cfg["page_id"] = pg_info["id"]
                fb_cfg["access_token"] = pg_info["access_token"]
                bcfg["facebook"] = fb_cfg
                if sync_instagram:
                    if pg_info.get("ig_id"):
                        ig_cfg["ig_user_id"] = pg_info["ig_id"]
                    if pg_info.get("ig_username") and not ig_cfg.get("username"):
                        ig_cfg["username"] = pg_info["ig_username"]
                    if ig_cfg or pg_info.get("ig_id"):
                        ig_cfg["access_token"] = pg_info["access_token"]
                        bcfg["instagram"] = ig_cfg
                updated_channels.append({
                    "brand_key": bk,
                    "name": bcfg.get("name", bk),
                    "page_id": pg_info["id"],
                    "ig_synced": bool(sync_instagram and (ig_cfg or pg_info.get("ig_id"))),
                })

        if not updated_channels:
            return jsonify({
                "success": False,
                "message": "Không khớp được Fanpage nào trong danh sách kênh từ Token này (hoặc bật 'Ghi trực tiếp cho tất cả kênh' nếu dùng System User Token).",
                "found_pages": [{"id": v["id"], "name": v["name"]} for v in page_map.values()],
            }), 400

        save_brands(brands)
        _sync_brands_to_windows_if_mounted(brands)
        unmatched_pages = [
            {"id": v["id"], "name": v["name"], "ig_username": v.get("ig_username", "")}
            for pid, v in page_map.items() if pid not in matched_pids
        ]
        return jsonify({
            "success": True,
            "total_updated": len(updated_channels),
            "updated_channels": updated_channels,
            "unmatched_pages": unmatched_pages,
            "message": f"Đã cập nhật Meta Token mới thành công cho {len(updated_channels)} kênh!",
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/channels/manage", methods=["GET"])
def api_channels_manage_list():
    try:
        brands = load_brands()
        items = []
        for bk, bcfg in brands.items():
            if not isinstance(bcfg, dict):
                continue
            bname = bcfg.get("name") or bk
            fb = bcfg.get("facebook") if isinstance(bcfg.get("facebook"), dict) else {}
            ig = bcfg.get("instagram") if isinstance(bcfg.get("instagram"), dict) else {}
            th = bcfg.get("threads") if isinstance(bcfg.get("threads"), dict) else {}
            yt = bcfg.get("youtube") if isinstance(bcfg.get("youtube"), dict) else {}
            tt = bcfg.get("tiktok") if isinstance(bcfg.get("tiktok"), dict) else {}

            yt_token_rel = str(yt.get("token_file") or f"credentials/youtube_tokens/{bk}.json").strip()
            yt_token_abs = yt_token_rel if os.path.isabs(yt_token_rel) else os.path.join(POST_DIR, yt_token_rel)
            cdir = os.path.join(AFFILIATE_ROOT, bname)

            items.append({
                "brand_key": bk,
                "name": bname,
                "disabled": bool(bcfg.get("disabled", False)),
                "folder_exists": os.path.isdir(cdir),
                "adspower_id": str(bcfg.get("adspower_id") or ""),
                "adspower_platform_profiles": get_brand_adspower_platform_profiles(bcfg),
                "skip_shopee_search": bool(bcfg.get("skip_shopee_search", False)),
                "douyin_topic": str(bcfg.get("douyin_topic") or ""),
                "youtube_tags": list(bcfg.get("youtube_tags") or BRAND_DEFAULT_HASHTAGS.get(bk, [])),
                "platforms": list(bcfg.get("platforms") or ["youtube", "facebook", "instagram", "threads"]),
                "facebook": {
                    "page_id": str(fb.get("page_id") or ""),
                    "has_token": bool(fb.get("access_token")),
                },
                "instagram": {
                    "ig_user_id": str(ig.get("ig_user_id") or ""),
                    "username": str(ig.get("username") or ""),
                    "has_token": bool(ig.get("access_token")),
                },
                "threads": {
                    "user_id": str(th.get("user_id") or ""),
                    "username": str(th.get("username") or ""),
                    "has_token": bool(th.get("access_token")),
                },
                "youtube": {
                    "channel_id": str(yt.get("channel_id") or ""),
                    "handle": str(yt.get("handle") or ""),
                    "token_file": yt_token_rel,
                    "has_token": os.path.exists(yt_token_abs),
                },
                "tiktok": {
                    "username": str(tt.get("username") or ""),
                },
            })
        return jsonify({"success": True, "channels": items})
    except Exception as e:
        return jsonify({"success": False, "channels": [], "message": str(e)}), 500


@app.route("/api/channels/youtube-auth-url", methods=["POST"])
def api_channels_youtube_auth_url():
    try:
        client_secret_file = os.path.join(POST_DIR, "client_secret.json")
        if not os.path.exists(client_secret_file):
            client_secret_file = os.path.join(BASE_DIR, "client_secret.json")
        if not os.path.exists(client_secret_file):
            return jsonify({"success": False, "message": "Không tìm thấy file client_secret.json"}), 404

        from google_auth_oauthlib.flow import Flow
        scopes = [
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube.force-ssl",
            "https://www.googleapis.com/auth/youtube.readonly",
        ]
        flow = Flow.from_client_secrets_file(client_secret_file, scopes=scopes, redirect_uri="http://localhost:8080")
        auth_url, _ = flow.authorization_url(access_type="offline", prompt="select_account consent", include_granted_scopes="true")
        return jsonify({"success": True, "auth_url": auth_url})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/channels/youtube-exchange-code", methods=["POST"])
def api_channels_youtube_exchange_code():
    try:
        data = request.get_json(silent=True) or {}
        callback_url = str(data.get("callback_url") or "").strip()
        brand_key = str(data.get("brand_key") or "").strip()
        channel_name = str(data.get("channel_name") or "").strip()
        if not brand_key and channel_name:
            brand_key = _slugify_brand_key(channel_name)
        if not brand_key:
            return jsonify({"success": False, "message": "Vui lòng nhập Tên kênh trước khi xác thực YouTube!"}), 400
        if not callback_url:
            return jsonify({"success": False, "message": "Vui lòng dán đường link localhost:8080/?code=... sau khi đăng nhập Google!"}), 400

        parsed = urllib.parse.urlparse(callback_url)
        qs = urllib.parse.parse_qs(parsed.query)
        code = (qs.get("code") or [callback_url if callback_url.startswith("4/") else ""])[0]
        if not code:
            return jsonify({"success": False, "message": "Không tìm thấy tham số code= trong đường link đã dán!"}), 400

        client_secret_file = os.path.join(POST_DIR, "client_secret.json")
        if not os.path.exists(client_secret_file):
            client_secret_file = os.path.join(BASE_DIR, "client_secret.json")
        if not os.path.exists(client_secret_file):
            return jsonify({"success": False, "message": "Không tìm thấy client_secret.json"}), 404

        from google_auth_oauthlib.flow import Flow
        from googleapiclient.discovery import build
        scopes = [
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube.force-ssl",
            "https://www.googleapis.com/auth/youtube.readonly",
        ]
        flow = Flow.from_client_secrets_file(client_secret_file, scopes=scopes, redirect_uri="http://localhost:8080")
        flow.fetch_token(code=code)
        creds = flow.credentials

        token_dir = os.path.join(POST_DIR, "credentials", "youtube_tokens")
        os.makedirs(token_dir, exist_ok=True)
        token_abs = os.path.join(token_dir, f"{brand_key}.json")
        with open(token_abs, "w", encoding="utf-8") as f:
            f.write(creds.to_json())

        yt_info = {"channel_id": "", "channel_title": "", "handle": "", "token_file": f"credentials/youtube_tokens/{brand_key}.json"}
        try:
            yt = build("youtube", "v3", credentials=creds)
            resp = yt.channels().list(part="snippet", mine=True).execute()
            items = resp.get("items") or []
            if items:
                sn = items[0].get("snippet") or {}
                yt_info["channel_id"] = items[0].get("id") or ""
                yt_info["channel_title"] = sn.get("title") or ""
                yt_info["handle"] = sn.get("customUrl") or ""
        except Exception:
            pass

        # Nếu kênh đã tồn tại trong brands.json thì cập nhật luôn youtube info
        brands = load_brands()
        if brand_key in brands and isinstance(brands[brand_key], dict):
            yt_cfg = brands[brand_key].get("youtube") if isinstance(brands[brand_key].get("youtube"), dict) else {}
            yt_cfg["token_file"] = yt_info["token_file"]
            if yt_info["channel_id"]:
                yt_cfg["channel_id"] = yt_info["channel_id"]
            if yt_info["channel_title"]:
                yt_cfg["channel_title"] = yt_info["channel_title"]
            if yt_info["handle"]:
                yt_cfg["handle"] = yt_info["handle"]
            brands[brand_key]["youtube"] = yt_cfg
            save_brands(brands)
            _sync_brands_to_windows_if_mounted(brands)

        return jsonify({
            "success": True,
            "brand_key": brand_key,
            **yt_info,
            "message": f"Đã lưu YouTube OAuth token cho '{yt_info['channel_title'] or brand_key}'!",
        })
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi đổi mã OAuth YouTube: {e}"}), 500


@app.route("/api/channels/create", methods=["POST"])
def api_channels_create():
    try:
        data = request.get_json(silent=True) or {}
        name = str(data.get("name") or "").strip()
        if not name:
            return jsonify({"success": False, "message": "Tên kênh không được để trống!"}), 400

        mode = str(data.get("mode") or "create").strip().lower()
        brand_key = str(data.get("brand_key") or "").strip() or _slugify_brand_key(name)
        brand_key = re.sub(r"[^a-zA-Z0-9_]", "_", brand_key).strip("_").lower()
        if not brand_key:
            return jsonify({"success": False, "message": "Key kênh không hợp lệ!"}), 400

        brands = load_brands()
        if mode == "create" and brand_key in brands:
            return jsonify({"success": False, "message": f"Kênh '{brand_key}' đã tồn tại! Hãy dùng tên/key khác hoặc bấm Sửa."}), 400

        existing = dict(brands.get(brand_key) or {}) if mode == "update" else {}

        # Tạo cấu trúc thư mục chuẩn của kênh
        cdir = os.path.join(AFFILIATE_ROOT, name)
        os.makedirs(os.path.join(cdir, "Video_douyin"), exist_ok=True)
        os.makedirs(os.path.join(cdir, "Video_việt_hóa", "video chưa đăng"), exist_ok=True)
        os.makedirs(os.path.join(cdir, "Video_việt_hóa", "video đã đăng"), exist_ok=True)

        # Hashtags & Douyin topic
        raw_tags = data.get("youtube_tags")
        if isinstance(raw_tags, str):
            tags_list = [re.sub(r"^#+", "", t).strip() for t in re.split(r"[,;\s]+", raw_tags) if t.strip()]
        elif isinstance(raw_tags, list):
            tags_list = [re.sub(r"^#+", "", str(t)).strip() for t in raw_tags if str(t).strip()]
        else:
            tags_list = list(existing.get("youtube_tags") or ["shorts", "reels", "review"])

        douyin_topic = str(data.get("douyin_topic") or existing.get("douyin_topic") or "").strip()
        adspower_id = str(data.get("adspower_id") or existing.get("adspower_id") or "").strip()

        platforms = data.get("platforms")
        if not isinstance(platforms, list) or not platforms:
            platforms = existing.get("platforms") or ["youtube", "facebook", "instagram", "threads", "tiktok", "pinterest", "zalo"]

        # Facebook
        fb_old = existing.get("facebook") if isinstance(existing.get("facebook"), dict) else {}
        fb_page_id = str(data.get("fb_page_id") if "fb_page_id" in data else fb_old.get("page_id") or "").strip()
        fb_token = str(data.get("fb_access_token") if data.get("fb_access_token") else fb_old.get("access_token") or "").strip()
        fb_obj = {k: v for k, v in {"page_id": fb_page_id, "access_token": fb_token}.items() if v}

        # Instagram
        ig_old = existing.get("instagram") if isinstance(existing.get("instagram"), dict) else {}
        ig_id = str(data.get("ig_user_id") if "ig_user_id" in data else ig_old.get("ig_user_id") or "").strip()
        ig_user = str(data.get("ig_username") if "ig_username" in data else ig_old.get("username") or "").strip().lstrip("@")
        ig_token = str(data.get("ig_access_token") if data.get("ig_access_token") else (ig_old.get("access_token") or fb_token)).strip()
        ig_obj = {k: v for k, v in {"ig_user_id": ig_id, "username": ig_user, "access_token": ig_token}.items() if v}

        # Threads
        th_old = existing.get("threads") if isinstance(existing.get("threads"), dict) else {}
        th_id = str(data.get("threads_user_id") if "threads_user_id" in data else th_old.get("user_id") or "").strip()
        th_user = str(data.get("threads_username") if "threads_username" in data else th_old.get("username") or "").strip().lstrip("@")
        th_token = str(data.get("threads_access_token") if data.get("threads_access_token") else th_old.get("access_token") or "").strip()
        th_obj = {k: v for k, v in {"user_id": th_id, "username": th_user, "access_token": th_token}.items() if v}

        # YouTube
        yt_old = existing.get("youtube") if isinstance(existing.get("youtube"), dict) else {}
        yt_cid = str(data.get("yt_channel_id") if "yt_channel_id" in data else yt_old.get("channel_id") or "").strip()
        yt_handle = str(data.get("yt_handle") if "yt_handle" in data else yt_old.get("handle") or "").strip()
        yt_tok_file = str(yt_old.get("token_file") or f"credentials/youtube_tokens/{brand_key}.json").strip()
        yt_obj = {"token_file": yt_tok_file}
        if yt_cid:
            yt_obj["channel_id"] = yt_cid
        if yt_handle:
            yt_obj["handle"] = yt_handle if yt_handle.startswith("@") else f"@{yt_handle}"
        yt_obj["channel_title"] = name

        # TikTok
        tt_old = existing.get("tiktok") if isinstance(existing.get("tiktok"), dict) else {}
        tt_user = str(data.get("tiktok_username") if "tiktok_username" in data else tt_old.get("username") or "").strip().lstrip("@")
        tt_obj = {"username": tt_user} if tt_user else {}

        new_cfg = dict(existing)
        new_cfg.update({
            "name": name,
            "folder": name,
            "platforms": platforms,
            "adspower_id": adspower_id,
            "douyin_topic": douyin_topic,
            "youtube_tags": tags_list,
            "youtube": yt_obj,
        })
        new_cfg.pop("disabled", None)
        if fb_obj:
            new_cfg["facebook"] = fb_obj
        if ig_obj:
            new_cfg["instagram"] = ig_obj
        if th_obj:
            new_cfg["threads"] = th_obj
        if tt_obj:
            new_cfg["tiktok"] = tt_obj

        brands[brand_key] = new_cfg
        save_brands(brands)
        _sync_brands_to_windows_if_mounted(brands)

        if tags_list:
            BRAND_DEFAULT_HASHTAGS[brand_key] = tags_list

        return jsonify({
            "success": True,
            "brand_key": brand_key,
            "channel": new_cfg,
            "message": f"Đã {'cập nhật' if mode == 'update' else 'tạo mới'} kênh '{name}' ({brand_key}) và đồng bộ toàn hệ thống!",
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/channels/toggle-disable", methods=["POST"])
def api_channels_toggle_disable():
    try:
        data = request.get_json(silent=True) or {}
        bk = str(data.get("brand_key") or "").strip()
        brands = load_brands()
        if bk not in brands or not isinstance(brands[bk], dict):
            return jsonify({"success": False, "message": f"Không tìm thấy kênh '{bk}'"}), 404
        new_disabled = bool(data.get("disabled", not brands[bk].get("disabled", False)))
        if new_disabled:
            brands[bk]["disabled"] = True
        else:
            brands[bk].pop("disabled", None)
        save_brands(brands)
        _sync_brands_to_windows_if_mounted(brands)
        return jsonify({
            "success": True,
            "brand_key": bk,
            "disabled": new_disabled,
            "message": f"Đã {'ẩn tạm thời' if new_disabled else 'kích hoạt lại'} kênh '{brands[bk].get('name', bk)}'!",
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/channels/delete", methods=["POST"])
def api_channels_delete():
    try:
        data = request.get_json(silent=True) or {}
        bk = str(data.get("brand_key") or "").strip()
        delete_folder = bool(data.get("delete_folder", False))
        brands = load_brands()
        if bk not in brands or not isinstance(brands[bk], dict):
            return jsonify({"success": False, "message": f"Không tìm thấy kênh '{bk}'"}), 404
        bname = brands[bk].get("name") or bk
        brands.pop(bk, None)
        save_brands(brands)
        _sync_brands_to_windows_if_mounted(brands)

        deleted_dir = False
        if delete_folder:
            cdir = os.path.join(AFFILIATE_ROOT, bname)
            if os.path.isdir(cdir) and os.path.abspath(cdir) != os.path.abspath(AFFILIATE_ROOT):
                import shutil
                shutil.rmtree(cdir, ignore_errors=True)
                deleted_dir = True

        return jsonify({
            "success": True,
            "brand_key": bk,
            "deleted_folder": deleted_dir,
            "message": f"Đã xóa kênh '{bname}' ({bk}) khỏi hệ thống!",
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/notifications", methods=["GET"])
def api_list_notifications():
    try:
        from notification_history import list_notifications
        limit = request.args.get("limit", 150, type=int)
        level = request.args.get("level", "all", type=str)
        q = request.args.get("q", "", type=str)
        data = list_notifications(limit=limit, level=level, q=q)
        return jsonify({"success": True, **data})
    except Exception as e:
        return jsonify({"success": False, "items": [], "total": 0, "unread": 0, "error": str(e)}), 500


@app.route("/api/notifications/read-all", methods=["POST"])
def api_mark_all_notifications_read():
    try:
        from notification_history import mark_all_read
        updated = mark_all_read()
        return jsonify({"success": True, "updated": updated})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/notifications/clear", methods=["POST"])
def api_clear_notifications():
    try:
        from notification_history import clear_notifications
        deleted = clear_notifications()
        return jsonify({"success": True, "deleted": deleted})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/notifications/<int:noti_id>", methods=["DELETE"])
def api_delete_notification(noti_id: int):
    try:
        from notification_history import delete_notification
        ok = delete_notification(noti_id)
        return jsonify({"success": ok})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/adspower/profiles_map", methods=["GET"])
def api_adspower_profiles_map():
    """Trả về bản đồ brand_key / adspower_id -> tên instance (Nick X) & tên kênh để hiển thị hover tooltip."""
    try:
        profile_to_inst = {}
        try:
            farm_dir = os.path.join(BASE_DIR, "farm_automation")
            if os.path.exists(farm_dir) and farm_dir not in sys.path:
                sys.path.insert(0, farm_dir)
            from open_all_adspower_profiles import INSTANCES
            for inst in (INSTANCES or []):
                iname = str(inst.get("name") or "").strip()
                for pid in (inst.get("profiles") or []):
                    profile_to_inst[str(pid).strip()] = iname
        except Exception:
            pass
        brands = load_brands()
        items = {}
        for bk, bcfg in (brands or {}).items():
            if not isinstance(bcfg, dict):
                continue
            pid = str(bcfg.get("adspower_id") or bcfg.get("adspower_profile_id") or "").strip()
            pp_map = get_brand_adspower_platform_profiles(bcfg)
            items[bk] = {
                "brand_key": bk,
                "brand_name": str(bcfg.get("name") or bk),
                "adspower_id": pid,
                "instance_name": profile_to_inst.get(pid, ""),
                "adspower_platform_profiles": pp_map,
                "platform_instance_names": {p: profile_to_inst.get(pp_pid, "") for p, pp_pid in pp_map.items()},
                "skip_shopee_search": bool(bcfg.get("skip_shopee_search", False)),
            }
        return jsonify({"success": True, "profiles": items})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/adspower/open_blank_tab", methods=["POST"])
def api_adspower_open_blank_tab():
    """Mở 1 tab trống (chrome://newtab) trong profile AdsPower của 1 kênh hoặc TẤT CẢ các kênh (theo tùy chọn Mac / Windows)."""
    try:
        data = request.get_json(silent=True) or {}
        target = str(data.get("target") or "mac").lower().strip()
        open_all = bool(data.get("open_all", False))
        brand_key = str(data.get("brand_key") or "").strip()
        platform_in = str(data.get("platform") or "").lower().strip()
        adspower_id_in = str(data.get("adspower_id") or "").strip()

        brands = load_brands()
        items = []
        if open_all:
            seen_pids = set()
            for bk, bcfg in (brands or {}).items():
                if not isinstance(bcfg, dict) or bcfg.get("disabled"):
                    continue
                cand_pids = []
                def_pid = str(bcfg.get("adspower_id") or bcfg.get("adspower_profile_id") or "").strip()
                if def_pid:
                    cand_pids.append(def_pid)
                for _pp_pid in get_brand_adspower_platform_profiles(bcfg).values():
                    if _pp_pid not in cand_pids:
                        cand_pids.append(_pp_pid)
                for pid in cand_pids:
                    if not pid or pid in seen_pids:
                        continue
                    seen_pids.add(pid)
                    items.append({
                        "brand_key": bk,
                        "brand_name": str(bcfg.get("name") or bk),
                        "adspower_id": pid,
                        "url": "chrome://newtab",
                    })
        else:
            bcfg = brands.get(brand_key, {}) if brand_key else {}
            pid = adspower_id_in or resolve_brand_adspower_id(bcfg, platform_in)
            bname = str(bcfg.get("name") or brand_key or pid).strip()
            if not pid:
                return jsonify({"success": False, "message": f"Kênh '{bname}' chưa được cấu hình AdsPower ID!"}), 400
            items.append({
                "brand_key": brand_key,
                "brand_name": bname,
                "adspower_id": pid,
                "url": "chrome://newtab",
            })

        if not items:
            return jsonify({"success": False, "message": "Không tìm thấy kênh nào có cấu hình AdsPower ID để mở."}), 400

        from remote_bridge import open_adspower_urls_by_profile, open_adspower_urls_on_windows
        if target == "windows" and sys.platform != "win32":
            res = open_adspower_urls_on_windows(items)
        else:
            res = open_adspower_urls_by_profile(items)
        return jsonify(res)
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi mở AdsPower: {str(e)}"}), 500


@app.route("/api/adspower/sync_profiles", methods=["POST"])
def api_adspower_sync_profiles():
    """Đồng bộ tự động adspower_id vào brands.json theo TÊN PROFILE thực tế trên AdsPower (Mac hoặc Windows)."""
    import unicodedata
    import re as _re_sync

    def _norm(s: str) -> str:
        s = str(s or "").strip().lower()
        return _re_sync.sub(r"\s+", " ", s)

    def _norm_ascii(s: str) -> str:
        s = _norm(s).replace("đ", "d")
        s = unicodedata.normalize("NFKD", s)
        s = "".join(c for c in s if not unicodedata.combining(c))
        return _re_sync.sub(r"[^a-z0-9]+", " ", s).strip()

    try:
        data = request.get_json(silent=True) or {}
        target = str(data.get("target") or "mac").lower().strip()
        from remote_bridge import list_live_adspower_profiles, list_live_adspower_profiles_on_windows
        if target == "windows" and sys.platform != "win32":
            live_res = list_live_adspower_profiles_on_windows()
        else:
            live_res = list_live_adspower_profiles()

        if not live_res or not live_res.get("success"):
            return jsonify({
                "success": False,
                "message": (live_res or {}).get("message") or "Không thể lấy danh sách profile từ AdsPower.",
            }), 400

        live_profiles = live_res.get("profiles") or []
        if not live_profiles:
            return jsonify({
                "success": False,
                "message": f"Không tìm thấy profile AdsPower nào đang mở trên {live_res.get('machine') or target}. Hãy mở AdsPower trước rồi bấm đồng bộ lại!",
            }), 400

        # Index live profiles by normalized name & ascii name
        by_exact = {}
        by_ascii = {}
        for pr in live_profiles:
            uid = str(pr.get("user_id") or "").strip()
            pname = str(pr.get("name") or "").strip()
            if not uid or not pname:
                continue
            by_exact[_norm(pname)] = pr
            ak = _norm_ascii(pname)
            if ak and ak not in by_ascii:
                by_ascii[ak] = pr

        brands_file = os.path.join(POST_DIR, "config", "brands.json")
        with open(brands_file, "r", encoding="utf-8") as f:
            brands_raw = json.load(f)

        updated = []
        cleared = []
        unmatched = []
        claimed_ids = {}  # user_id -> brand_key

        # Bước 1: Chỉ khớp các kênh ĐANG HOẠT ĐỘNG (disabled != True)
        for bk, bcfg in brands_raw.items():
            if not isinstance(bcfg, dict) or bcfg.get("disabled"):
                continue
            bname = str(bcfg.get("name") or bk).strip()
            matched_pr = by_exact.get(_norm(bname)) or by_ascii.get(_norm_ascii(bname))
            if matched_pr:
                new_uid = str(matched_pr["user_id"]).strip()
                old_uid = str(bcfg.get("adspower_id") or "").strip()
                claimed_ids[new_uid] = bk
                bcfg["adspower_profile_name"] = str(matched_pr.get("name") or "").strip()
                bcfg["adspower_instance_name"] = str(matched_pr.get("instance_name") or "").strip()
                if old_uid != new_uid:
                    bcfg["adspower_id"] = new_uid
                    updated.append({
                        "brand_key": bk,
                        "brand_name": bname,
                        "old_id": old_uid,
                        "new_id": new_uid,
                        "instance_name": bcfg["adspower_instance_name"],
                    })
            else:
                unmatched.append({"brand_key": bk, "brand_name": bname, "current_id": str(bcfg.get("adspower_id") or "")})

        # Bước 2: Gỡ ID bị trùng khỏi các kênh cũ/disabled hoặc kênh không còn sở hữu ID đó
        for bk, bcfg in brands_raw.items():
            if not isinstance(bcfg, dict):
                continue
            cur_id = str(bcfg.get("adspower_id") or "").strip()
            if cur_id and cur_id in claimed_ids and claimed_ids[cur_id] != bk:
                old_owner_name = str(bcfg.get("name") or bk)
                new_owner_name = str(brands_raw[claimed_ids[cur_id]].get("name") or claimed_ids[cur_id])
                bcfg["adspower_id"] = ""
                cleared.append({
                    "brand_key": bk,
                    "brand_name": old_owner_name,
                    "removed_id": cur_id,
                    "moved_to": new_owner_name,
                })

        with open(brands_file, "w", encoding="utf-8") as f:
            json.dump(brands_raw, f, ensure_ascii=False, indent=2)

        msg_parts = [f"Đã quét {len(live_profiles)} profile từ {live_res.get('machine') or target}."]
        if updated:
            msg_parts.append(f"Cập nhật {len(updated)} kênh: " + ", ".join(f"{u['brand_name']} ({u['new_id']})" for u in updated[:6]) + ("..." if len(updated) > 6 else ""))
        else:
            msg_parts.append("Tất cả kênh khớp tên đều đã đúng ID.")
        if cleared:
            msg_parts.append(f"Đã gỡ ID trùng khỏi {len(cleared)} kênh cũ: " + ", ".join(f"{c['brand_name']}" for c in cleared))

        return jsonify({
            "success": True,
            "machine": live_res.get("machine") or target,
            "total_live_profiles": len(live_profiles),
            "updated": updated,
            "cleared": cleared,
            "unmatched_channels": unmatched,
            "errors": live_res.get("errors") or [],
            "message": " | ".join(msg_parts),
        })
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi đồng bộ AdsPower: {str(e)}"}), 500


@app.route("/api/adspower/all_known_profiles", methods=["GET"])
def api_adspower_all_known_profiles():
    """Liệt kê toàn bộ adspower_id từ INSTANCES + brands.json (hoạt động tốt cả trên gói Free)."""
    try:
        profile_to_inst = {}
        ordered_ids = []
        try:
            farm_dir = os.path.join(BASE_DIR, "farm_automation")
            if os.path.exists(farm_dir) and farm_dir not in sys.path:
                sys.path.insert(0, farm_dir)
            from open_all_adspower_profiles import INSTANCES
            for inst in (INSTANCES or []):
                iname = str(inst.get("name") or "").strip()
                for pid in (inst.get("profiles") or []):
                    pid_s = str(pid).strip()
                    if pid_s:
                        profile_to_inst[pid_s] = iname
                        if pid_s not in ordered_ids:
                            ordered_ids.append(pid_s)
        except Exception:
            pass

        brands = load_brands()
        owners_by_pid = {}
        for bk, bcfg in (brands or {}).items():
            if not isinstance(bcfg, dict):
                continue
            bname = str(bcfg.get("name") or bk)
            bdis = bool(bcfg.get("disabled"))
            pid_s = str(bcfg.get("adspower_id") or bcfg.get("adspower_profile_id") or "").strip()
            if pid_s:
                if pid_s not in ordered_ids:
                    ordered_ids.append(pid_s)
                owners_by_pid.setdefault(pid_s, []).append({
                    "brand_key": bk,
                    "brand_name": bname,
                    "disabled": bdis,
                    "platforms": [],
                })
            pp_map = get_brand_adspower_platform_profiles(bcfg)
            for _pl, _pp_pid in pp_map.items():
                if _pp_pid not in ordered_ids:
                    ordered_ids.append(_pp_pid)
                _existing_ow = next((o for o in owners_by_pid.get(_pp_pid, []) if o["brand_key"] == bk), None)
                if _existing_ow:
                    _existing_ow["platforms"].append(_pl)
                else:
                    owners_by_pid.setdefault(_pp_pid, []).append({
                        "brand_key": bk,
                        "brand_name": bname,
                        "disabled": bdis,
                        "platforms": [_pl],
                    })

        profiles = []
        for pid_s in ordered_ids:
            ows = owners_by_pid.get(pid_s) or []
            ow = ows[0] if ows else None
            profiles.append({
                "adspower_id": pid_s,
                "instance_name": profile_to_inst.get(pid_s, ""),
                "owner_brand_key": ow["brand_key"] if ow else "",
                "owner_brand_name": ow["brand_name"] if ow else "",
                "owner_disabled": ow["disabled"] if ow else False,
                "owners": ows,
            })
        return jsonify({"success": True, "profiles": profiles})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route("/api/adspower/assign_profile", methods=["POST"])
def api_adspower_assign_profile():
    """Gán nhanh adspower_id mặc định cho 1 kênh. Cho phép dùng chung profile nếu truyền allow_shared=True."""
    try:
        data = request.get_json(silent=True) or {}
        brand_key = str(data.get("brand_key") or "").strip()
        new_pid = str(data.get("adspower_id") or "").strip()
        allow_shared = bool(data.get("allow_shared", False))
        if not brand_key:
            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400

        brands_file = os.path.join(POST_DIR, "config", "brands.json")
        with open(brands_file, "r", encoding="utf-8") as f:
            brands_raw = json.load(f)

        if brand_key not in brands_raw or not isinstance(brands_raw[brand_key], dict):
            return jsonify({"success": False, "message": f"Không tìm thấy kênh '{brand_key}'"}), 404

        target_name = str(brands_raw[brand_key].get("name") or brand_key)
        old_pid = str(brands_raw[brand_key].get("adspower_id") or "").strip()
        cleared = []

        if new_pid and not allow_shared:
            for bk, bcfg in brands_raw.items():
                if bk == brand_key or not isinstance(bcfg, dict):
                    continue
                if str(bcfg.get("adspower_id") or "").strip() == new_pid:
                    # Nếu 2 kênh dùng các nền tảng hoàn toàn không trùng nhau thì giữ nguyên cho phép dùng chung
                    my_plats = set(str(p).lower() for p in (brands_raw[brand_key].get("platforms") or []))
                    other_plats = set(str(p).lower() for p in (bcfg.get("platforms") or []))
                    if my_plats and other_plats and not (my_plats & other_plats):
                        continue
                    bcfg["adspower_id"] = ""
                    cleared.append(str(bcfg.get("name") or bk))

        brands_raw[brand_key]["adspower_id"] = new_pid
        with open(brands_file, "w", encoding="utf-8") as f:
            json.dump(brands_raw, f, ensure_ascii=False, indent=2)

        if new_pid:
            msg = f"Đã gán profile '{new_pid}' cho kênh '{target_name}'"
            if cleared:
                msg += f" (đã gỡ khỏi: {', '.join(cleared)})"
        else:
            msg = f"Đã gỡ profile AdsPower khỏi kênh '{target_name}'"

        return jsonify({
            "success": True,
            "brand_key": brand_key,
            "brand_name": target_name,
            "old_id": old_pid,
            "new_id": new_pid,
            "cleared": cleared,
            "message": msg,
        })
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi gán profile AdsPower: {str(e)}"}), 500


@app.route("/api/adspower/assign_platform_profile", methods=["POST"])
def api_adspower_assign_platform_profile():
    """Gán profile AdsPower riêng cho từng nền tảng của 1 kênh (adspower_id='' để xóa override và dùng mặc định của kênh)."""
    try:
        data = request.get_json(silent=True) or {}
        brand_key = str(data.get("brand_key") or "").strip()
        platform = str(data.get("platform") or "").lower().strip()
        new_pid = str(data.get("adspower_id") or "").strip()
        overrides = data.get("overrides")  # Cho phép lưu hàng loạt dict {platform: pid}

        if not brand_key:
            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400

        brands_file = os.path.join(POST_DIR, "config", "brands.json")
        with brands_lock:
            with open(brands_file, "r", encoding="utf-8") as f:
                brands_raw = json.load(f)

            if brand_key not in brands_raw or not isinstance(brands_raw[brand_key], dict):
                return jsonify({"success": False, "message": f"Không tìm thấy kênh '{brand_key}'"}), 404

            bcfg = brands_raw[brand_key]
            target_name = str(bcfg.get("name") or brand_key)
            pp_map = get_brand_adspower_platform_profiles(bcfg)

            if isinstance(overrides, dict):
                new_pp_map = {}
                for k, v in overrides.items():
                    ks = str(k or "").lower().strip()
                    vs = str(v or "").strip()
                    if ks and vs:
                        new_pp_map[ks] = vs
                pp_map = new_pp_map
            else:
                if not platform:
                    return jsonify({"success": False, "message": "Thiếu platform"}), 400
                if new_pid:
                    pp_map[platform] = new_pid
                else:
                    pp_map.pop(platform, None)

            if pp_map:
                bcfg["adspower_platform_profiles"] = pp_map
            else:
                bcfg.pop("adspower_platform_profiles", None)

            with open(brands_file, "w", encoding="utf-8") as f:
                json.dump(brands_raw, f, ensure_ascii=False, indent=2)

        msg = (
            f"Đã lưu cấu hình Profile AdsPower theo nền tảng cho kênh '{target_name}'!"
            if isinstance(overrides, dict)
            else (
                f"Đã gán {platform.upper()} của '{target_name}' → Profile '{new_pid}'"
                if new_pid
                else f"Đã đặt {platform.upper()} của '{target_name}' về dùng profile mặc định của kênh"
            )
        )
        return jsonify({
            "success": True,
            "brand_key": brand_key,
            "brand_name": target_name,
            "adspower_platform_profiles": pp_map,
            "message": msg,
        })
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi gán profile theo nền tảng: {str(e)}"}), 500


@app.route("/api/channel/skip_shopee_search", methods=["POST"])
def api_channel_skip_shopee_search():
    """Bật/tắt tùy chọn 'Không cần tìm link Shopee Affiliate' cho từng kênh (lưu bền vững trong brands.json)."""
    try:
        data = request.get_json(silent=True) or {}
        brand_key = str(data.get("brand_key") or "").strip()
        enabled = bool(data.get("enabled", False))
        if not brand_key:
            return jsonify({"success": False, "message": "Thiếu brand_key"}), 400

        brands_file = os.path.join(POST_DIR, "config", "brands.json")
        with brands_lock:
            with open(brands_file, "r", encoding="utf-8") as f:
                brands_raw = json.load(f)
            if brand_key not in brands_raw or not isinstance(brands_raw[brand_key], dict):
                return jsonify({"success": False, "message": f"Không tìm thấy kênh '{brand_key}'"}), 404
            brands_raw[brand_key]["skip_shopee_search"] = enabled
            bname = str(brands_raw[brand_key].get("name") or brand_key)
            with open(brands_file, "w", encoding="utf-8") as f:
                json.dump(brands_raw, f, ensure_ascii=False, indent=2)

        msg = (
            f"Đã BẬT 'Bỏ qua tìm link Shopee Affiliate' cho kênh '{bname}'"
            if enabled
            else f"Đã TẮT bỏ qua Shopee — kênh '{bname}' sẽ tự tìm link Shopee Affiliate bình thường"
        )
        return jsonify({
            "success": True,
            "brand_key": brand_key,
            "brand_name": bname,
            "skip_shopee_search": enabled,
            "message": msg,
        })
    except Exception as e:
        return jsonify({"success": False, "message": f"Lỗi cập nhật tùy chọn Shopee: {str(e)}"}), 500


if __name__ == "__main__":















    import argparse















    parser = argparse.ArgumentParser()















    parser.add_argument("--port", type=int, default=5000, help="Port to run server on")















    args = parser.parse_args()































    port = args.port















    templates_dir = os.path.join(BASE_DIR, "templates")















    os.makedirs(templates_dir, exist_ok=True)















    print(f"🚀 Đang khởi động Affiliate Dashboard trên http://localhost:{port} ...")















    print(f"📢 Dashboard hỗ trợ đăng ĐỒNG THỜI cho 10 kênh x 4 nền tảng trên 1 PORT duy nhất!")















    app.run(host="0.0.0.0", port=port, debug=False)















































