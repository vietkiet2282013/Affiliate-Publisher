# -*- coding: utf-8 -*-
"""
HỆ THỐNG TỰ ĐỘNG TỐI ƯU CỨU FLOP VIDEO (YOUTUBE & FACEBOOK)
==========================================================
Chạy độc lập (Standalone / Scheduled Task), tự động quét và tối ưu siêu dữ liệu
(Tiêu đề, Mô tả, Hashtag) cho video YouTube và Facebook sau 24h đăng nếu bị Flop.

Quy tắc:
- Chỉ áp dụng cho YouTube & Facebook.
- Video đã đăng >= 24h và lượt xem < ngưỡng flop (mặc định 200 views).
- Tối đa 3 lần tối ưu cho mỗi video (Lần 1 -> Lần 2 -> Lần 3).
- Mỗi lần tối ưu cách nhau >= 24h.
- Quá 3 lần mà vẫn flop (> 3 ngày) -> Dừng hẳn, không tối ưu nữa.
- Tự động bảo lưu toàn bộ link Affiliate mua hàng trong phần mô tả.
- Chạy xong tự động đóng tiến trình, giải phóng 100% RAM!
"""

import os
import sys
import json
import re
import time
from datetime import datetime, timedelta

# Thiết lập encoding UTF-8 cho console Windows
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Thiết lập đường dẫn thư mục linh hoạt đa nền tảng (macOS / Windows)
_curr_dir = os.path.dirname(os.path.abspath(__file__))
if os.path.basename(_curr_dir).lower() == "post1":
    BASE_DIR = os.path.dirname(_curr_dir)
elif os.path.exists(os.path.join(_curr_dir, "post1")):
    BASE_DIR = _curr_dir
elif os.path.exists(r"C:\Affiliate"):
    BASE_DIR = r"C:\Affiliate"
else:
    BASE_DIR = _curr_dir
AFFILIATE_ROOT = BASE_DIR
POST_DIR = os.path.join(BASE_DIR, "post1", "POST")
sys.path.insert(0, os.path.join(BASE_DIR, "post1"))
sys.path.insert(0, POST_DIR)

CONFIG_DIR = os.path.join(POST_DIR, "config")
BRANDS_FILE = os.path.join(CONFIG_DIR, "brands.json")
OPTIMIZED_VIDEOS_FILE = os.path.join(CONFIG_DIR, "optimized_flop_videos.json")
SETTINGS_FILE = os.path.join(CONFIG_DIR, "flop_settings.json")
AUTO_FLOP_STATE_FILE = os.path.join(CONFIG_DIR, "auto_flop_state.json")
AUTO_FLOP_LOCK_FILE = os.path.join(CONFIG_DIR, "auto_flop_running.lock")
LOG_DIR = os.path.join(BASE_DIR, "post1", "logs")
LOG_FILE = os.path.join(LOG_DIR, "auto_flop_rescue.log")

os.makedirs(CONFIG_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)


def _push_macos_rescue_notification(title: str, body: str, sound: str = "Glass"):
    """Đẩy thông báo native (macOS Notification Center / Windows Balloon) khi tiến trình hoàn tất và lưu lịch sử."""
    import subprocess
    try:
        from notification_history import record_notification
        record_notification(title, body, source="flop_rescue", sound=sound)
    except Exception:
        pass
    try:
        if sys.platform == "darwin":
            as_code = 'on run argv\ndisplay notification (item 1 of argv) with title (item 2 of argv) sound name (item 3 of argv)\nend run'
            subprocess.Popen(
                ["osascript", "-e", as_code, body[:240], title[:120], sound],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif sys.platform == "win32":
            t_safe = title[:120].replace("'", "''")
            b_safe = body[:240].replace("'", "''")
            ps_cmd = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$n = New-Object System.Windows.Forms.NotifyIcon; "
                "$n.Icon = [System.Drawing.SystemIcons]::Information; "
                "$n.Visible = $true; "
                f"$n.ShowBalloonTip(5000, '{t_safe}', '{b_safe}', [System.Windows.Forms.ToolTipIcon]::Info); "
                "Start-Sleep -Seconds 6; $n.Dispose()"
            )
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
    except Exception:
        pass


def log_message(msg):
    """Ghi log có dấu thời gian ra màn hình và file."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    formatted = f"[{timestamp}] {msg}"
    print(formatted)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(formatted + "\n")
    except Exception as e:
        print(f"⚠️ Lỗi ghi file log: {e}")


def load_settings():
    """Tải cài đặt cứu flop hoặc tạo mặc định."""
    defaults = {
        "enabled": True,
        "view_threshold": 200,      # View < 200 sau 24h = FLOP
        "min_age_hours": 24,        # Đã đăng ít nhất 24 giờ
        "max_age_hours": 96,        # Tối đa trong cửa sổ 4 ngày
        "cooldown_hours": 24,       # Cách lần tối ưu trước ít nhất 24 giờ
        "max_optimizations": 3,     # Tối đa 3 lần
        "batch_size_per_run": 20,
        "cache_max_age_hours": 3,   # Tự làm mới cache nếu cũ hơn 3 giờ để không sửa nhầm video đã lên view
        "scan_limit_per_channel": 25,
        "min_views_rehook_hint": 20,
        "auto_schedule_enabled": True,
        "schedule_hours": ["09:00", "21:00"],
        "platforms": ["youtube", "facebook"],
        "ai_models": ["gemini-flash-lite-latest", "gemini-3-flash-preview", "gemini-flash-latest"]
    }
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                defaults.update(data)
        except Exception as e:
            log_message(f"⚠️ Lỗi đọc settings, dùng mặc định: {e}")
    else:
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(defaults, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
    return defaults


def get_gemini_api_key():
    """Đọc Gemini API key từ file .env hoặc biến môi trường."""
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if api_key:
        return api_key
    env_paths = [
        os.path.join(BASE_DIR, "post1", ".env"),
        os.path.join(BASE_DIR, ".env")
    ]
    for ep in env_paths:
        if os.path.exists(ep):
            try:
                with open(ep, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line.startswith("GEMINI_API_KEY="):
                            return line.split("=", 1)[1].strip().strip('"').strip("'")
            except Exception:
                pass
    return None


def parse_datetime(dt_str):
    """Phân tích chuỗi ngày giờ linh hoạt theo nhiều định dạng."""
    if not dt_str:
        return None
    dt_str = str(dt_str).strip()
    
    # 1. Thử ISO formats (2026-10-23T13:10:55Z, 2026-10-23T12:16:11.069576)
    clean_iso = dt_str.replace("Z", "")
    if "+" in clean_iso:
        clean_iso = clean_iso.split("+")[0]
    for fmt in [
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M"
    ]:
        try:
            return datetime.strptime(clean_iso, fmt)
        except Exception:
            pass
            
    # 2. Thử định dạng VN (HH:MM DD/MM/YYYY)
    try:
        parts = dt_str.split(" ")
        if len(parts) >= 2:
            time_part = parts[0]
            date_part = parts[1]
            d, m, y = date_part.split("/")
            h, mi = time_part.split(":")[:2]
            return datetime(int(y), int(m), int(d), int(h), int(mi))
    except Exception:
        pass

    return None


HISTORY_FILE = os.path.join(POST_DIR, "config", "upload_tasks_history.json")


def extract_affiliate_links(description):
    """Trích xuất tất cả các liên kết (đặc biệt là link Shopee, Lazada, Affiliate)."""
    if not description:
        return []
    url_pattern = r"https?://[^\s<>\"\'\)]+"
    raw_urls = re.findall(url_pattern, description)
    # Lọc chỉ lấy các link mua sắm / affiliate
    aff_urls = []
    seen = set()
    for u in raw_urls:
        u_clean = u.rstrip("/?#&").lower()
        if u_clean not in seen and any(k in u_clean for k in ["shopee.vn", "s.shopee.vn", "shope.ee", "shorten.asia"]):
            seen.add(u_clean)
            aff_urls.append(u)
    return aff_urls if aff_urls else [u for u in raw_urls if "youtu" not in u and "facebook" not in u]


def recover_affiliate_links(video_id, title=None, brand_key=None):
    """
    Truy vấn ngược lịch sử đăng bài và thư mục để tìm lại đúng link Shopee Affiliate của video:
    1. Kiểm tra upload_tasks_history.json (theo video_id hoặc tiêu đề)
    2. Kiểm tra thư mục video trên ổ đĩa
    3. Trả về danh sách link affiliate sạch
    """
    found_links = []
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                history = json.load(f)
            v_id_str = str(video_id or "").strip()
            clean_title = (title or "").strip().lower()

            for tid, t in history.items():
                if not isinstance(t, dict): continue
                t_str = json.dumps(t, ensure_ascii=False)
                is_match = False
                if v_id_str and v_id_str in t_str:
                    is_match = True
                elif clean_title and len(clean_title) > 10:
                    t_title = (t.get("title") or t.get("params", {}).get("title") or "").lower()
                    if clean_title in t_title or t_title in clean_title:
                        is_match = True

                if is_match:
                    prods = t.get("products") or t.get("params", {}).get("products") or []
                    yt_only_links = []
                    fallback_links = []
                    seen_prod_keys_yt = set()
                    seen_prod_keys_fb = set()
                    for p in prods:
                        if isinstance(p, dict):
                            l = (p.get("link") or p.get("link_goc") or "").strip()
                            if not (l and any(k in l for k in ["shopee.vn", "s.shopee.vn", "shope.ee"])):
                                continue
                            # Khóa chống trùng cùng 1 sản phẩm (nhiều link custom khác nền tảng cho cùng 1 SP)
                            pkey = (
                                str(p.get("link_goc") or "").strip().split("?")[0].lower()
                                or str(p.get("sub_id2") or "").strip().lower()
                                or str(p.get("name") or "").strip().lower()
                                or l.split("?")[0].lower()
                            )
                            plat = str(p.get("platform") or p.get("sub_id1") or "").strip().lower()
                            if plat == "youtube":
                                if pkey not in seen_prod_keys_yt:
                                    seen_prod_keys_yt.add(pkey)
                                    yt_only_links.append(l)
                            else:
                                if pkey not in seen_prod_keys_fb:
                                    seen_prod_keys_fb.add(pkey)
                                    fallback_links.append(l)
                    if yt_only_links:
                        found_links.extend(yt_only_links)
                    else:
                        found_links.extend(fallback_links)
                    if not found_links:
                        for l_msg in t.get("logs", []):
                            m = re.search(r'👉\s*Link Shopee:\s*(https?://\S+)', l_msg)
                            if m: found_links.append(m.group(1).strip())
                            m2 = re.findall(r'https?://s\.shopee\.vn/\S+', l_msg)
                            found_links.extend([x.strip() for x in m2])
                    if found_links:
                        break
        except Exception:
            pass

    # Tra cứu động theo brands.json (hỗ trợ đầy đủ tất cả 21 kênh)
    if not found_links and brand_key:
        try:
            bf = None
            if os.path.exists(BRANDS_FILE):
                with open(BRANDS_FILE, "r", encoding="utf-8") as bf_file:
                    b_all = json.load(bf_file)
                b_entry = b_all.get(brand_key, {}) if isinstance(b_all, dict) else {}
                bf = b_entry.get("folder") or b_entry.get("name")
            if bf:
                b_dir = os.path.join(AFFILIATE_ROOT, bf)
                if os.path.exists(b_dir):
                    for root, _, files in os.walk(b_dir):
                        for f in files:
                            fl = f.lower()
                            if ("affiliatebatch" in fl or "custom" in fl) and fl.endswith((".csv", ".xlsx")):
                                fp = os.path.join(root, f)
                                try:
                                    if fl.endswith(".csv"):
                                        import csv as _csv_rec
                                        with open(fp, "r", encoding="utf-8-sig", errors="ignore") as f_csv:
                                            reader = _csv_rec.DictReader(f_csv)
                                            yt_csv_links = []
                                            any_csv_links = []
                                            seen_pk_yt = set()
                                            seen_pk_any = set()
                                            for row in reader:
                                                sub1 = str(row.get("Sub_id1") or row.get("sub_id1") or "").strip().lower()
                                                short_u = str(row.get("Liên kết chuyển đổi") or row.get("short_url") or row.get("link") or "").strip()
                                                if not (short_u and any(k in short_u for k in ["s.shopee.vn", "shope.ee", "shopee.vn"])):
                                                    continue
                                                pk = (
                                                    str(row.get("Liên kết gốc") or "").strip().split("?")[0].lower()
                                                    or str(row.get("Sub_id2") or row.get("sub_id2") or "").strip().lower()
                                                    or str(row.get("Tên sản phẩm") or "").strip().lower()
                                                    or short_u.split("?")[0].lower()
                                                )
                                                if sub1 == "youtube":
                                                    if pk not in seen_pk_yt:
                                                        seen_pk_yt.add(pk)
                                                        yt_csv_links.append(short_u)
                                                else:
                                                    if pk not in seen_pk_any:
                                                        seen_pk_any.add(pk)
                                                        any_csv_links.append(short_u)
                                            picked = yt_csv_links if yt_csv_links else any_csv_links
                                            if picked:
                                                found_links.extend(picked[:3])
                                                break
                                    else:
                                        with open(fp, "r", encoding="utf-8", errors="ignore") as f_txt:
                                            links_in_file = re.findall(r"https?://(?:s\.shopee\.vn|shope\.ee|shopee\.vn)[^\s<>\"',]+", f_txt.read())
                                            if links_in_file:
                                                found_links.extend(links_in_file[:3])
                                                break
                                except Exception:
                                    pass
                        if found_links:
                            break
        except Exception:
            pass

    seen = set()
    unique_links = []
    for l in found_links:
        l_clean = l.rstrip("/?#&").split("?")[0]
        if l_clean not in seen:
            seen.add(l_clean)
            unique_links.append(l)
    return unique_links[:3]


def clean_yt_comment_ctas(text: str) -> str:
    """
    Loại bỏ hoàn toàn các câu kêu gọi xem link ở phần bình luận / comment / bio.
    Riêng đối với YouTube Shorts, link affiliate nằm trực tiếp trong phần Mô Tả (Description),
    nên trong mô tả YouTube tuyệt đối KHÔNG được ghi 'Lấy link dưới phần bình luận' hay 'link dưới comment'.
    """
    if not text:
        return ""
    lines = text.splitlines()
    clean_lines = []
    comment_keywords = [
        "dưới phần bình luận", "dưới bình luận", "ở phần bình luận", "trong phần bình luận",
        "tại phần bình luận", "phần bình luận nha", "phần bình luận nhé", "dưới comment",
        "ghim dưới comment", "dưới bio", "ở bio", "bình luận/bio"
    ]
    for line in lines:
        line_strip = line.strip()
        if not line_strip:
            clean_lines.append("")
            continue
        if any(kw in line_strip.lower() for kw in comment_keywords):
            sub_sentences = re.split(r'([.!?])', line)
            preserved = []
            for idx in range(0, len(sub_sentences), 2):
                sent = sub_sentences[idx]
                punct = sub_sentences[idx+1] if idx+1 < len(sub_sentences) else ""
                sent_full = sent + punct
                if any(kw in sent_full.lower() for kw in comment_keywords):
                    continue
                else:
                    preserved.append(sent_full)
            line_rebuilt = "".join(preserved).strip()
            line_rebuilt = re.sub(r'^[👉📌🛒👇•\-\*]+\s*', '', line_rebuilt).strip()
            line_rebuilt = re.sub(r'\s*[👉📌🛒👇]+$', '', line_rebuilt).strip()
            if line_rebuilt:
                clean_lines.append(line_rebuilt)
        else:
            clean_lines.append(line)
    result = "\n".join(clean_lines)
    result = re.sub(r'\n{3,}', '\n\n', result).strip()
    return result


def generate_flop_metadata_with_ai(api_key, video_info, optimize_round=1, models_to_try=None):
    """
    Sử dụng Gemini AI để tái cấu trúc siêu dữ liệu cứu Flop cho video:
    - Tiêu đề mới (CTR cao, hook mạnh, chuẩn 55-80 ký tự)
    - Mô tả mới (Hook lôi cuốn, bảo lưu 100% link Shopee Affiliate)
    - 7-8 Hashtag ngách mới
    """
    from google import genai

    if models_to_try is None:
        models_to_try = ["gemini-flash-lite-latest", "gemini-3-flash-preview", "gemini-flash-latest"]

    cur_title = video_info.get("title", "")
    cur_desc = video_info.get("description", "")
    brand_name = video_info.get("brand_name", "")
    brand_key = video_info.get("brand_key", "")
    platform = video_info.get("platform", "YouTube Shorts")
    views = video_info.get("views", 0)
    likes = video_info.get("likes", 0)
    comments = video_info.get("comments", 0)
    age_hours = int(video_info.get("age_hours", 24))
    video_id = video_info.get("video_id", "")

    # Kiểm tra kênh Nói Thật Dùng Thật (không để link trong mô tả)
    is_noi_that = (brand_key == "noi_that_dung_that") or ("nói thật" in str(brand_name).lower())

    # Tìm link affiliate: Trước tiên bóc từ mô tả hiện tại, nếu rỗng thì tra cứu ngược từ lịch sử
    existing_links = []
    if not is_noi_that:
        existing_links = extract_affiliate_links(cur_desc)
        if not existing_links:
            existing_links = recover_affiliate_links(video_id, cur_title, brand_key)

    links_text = "\n".join([f"• {link}" for link in existing_links]) if existing_links else "(Không có link cụ thể)"

    # Tùy biến chiến lược theo vòng cứu flop (1, 2, hoặc 3)
    if optimize_round == 1:
        strategy_angle = """• CHIẾN LƯỢC VÒNG 1 (Cứu flop 24h đầu):
  - Khai thác Hook Nghịch lý / Gây tò mò cực độ: 'Tưởng Phí Tiền Hóa Ra Lại Quá Đỉnh...', 'Đừng Mua Nếu Chưa Biết 1 Điều Này...'
  - Đặt lại câu hỏi nhắm thẳng vào sự hoài nghi của người xem."""
    elif optimize_round == 2:
        strategy_angle = """• CHIẾN LƯỢC VÒNG 2 (Cứu flop sau 48h - Vẫn đứng view):
  - Khai thác Hook Cảnh báo / Tránh bẫy / Bóc phốt: 'Ai Đang Dùng Cái Này Thì Bỏ Ngay Đi! ⚠️', 'Sự Thật Đằng Sau...'
  - Sử dụng từ ngữ dứt khoát, tạo cảm giác người xem ĐANG BỎ LỠ điều quan trọng."""
    else:
        strategy_angle = """• CHIẾN LƯỢC VÒNG 3 (Vòng giải cứu cuối cùng sau 72h):
  - Khai thác Hook Giải quyết nỗi đau / Tiết kiệm khẩn cấp: 'Bí Quyết Tránh Mất Tiền Oan Khi Mua...', '3 Lý Do Nên Mua Ngay Trước Khi Hết...'
  - Đưa trực diện lợi ích lớn nhất của sản phẩm lên ngay 3 từ đầu tiên của tiêu đề."""

    prompt = f"""Bạn là Bậc Thầy Tối Ưu Thuật Toán Video Ngắn (YouTube Shorts & Facebook Reels) chuyên giải cứu các video bị FLOP / BỊ BÓP TƯƠNG TÁC / ĐỨNG VIEW sau 24h đăng.

━━━ THÔNG TIN VIDEO CẦN CỨU FLOP (LẦN {optimize_round}/3) ━━━
• Tiêu đề hiện tại : {cur_title if cur_title else '(chưa có)'}
• Mô tả hiện tại   : {cur_desc[:400] if cur_desc else '(chưa có)'}
• Kênh sở hữu      : {brand_name if brand_name else '(kênh affiliate)'}
• Nền tảng         : {platform}
• Thời gian đã đăng: {age_hours} giờ
• Chỉ số hiện tại  : {views} views, {likes} likes, {comments} bình luận (Flop nặng)
• Danh sách link affiliate từ mô tả cũ cần giữ lại:
{links_text}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

{strategy_angle}

YÊU CẦU BẮT BUỘC:
1. TIÊU ĐỀ (Title):
   - Chiều dài: 55 - 80 ký tự (chuẩn mobile, không bị che khuất).
   - BẮT BUỘC giữ lại TÊN SẢN PHẨM hoặc TỪ KHÓA NGÁCH CỐT LÕI từ tiêu đề gốc để giữ traffic tìm kiếm (SEO), KHÔNG viết câu giật tít chung chung làm mất tên sản phẩm.
   - Thêm 1 hashtag ngắn gọn về sản phẩm + #Shorts (nếu YouTube) hoặc #Reels (nếu Facebook).

2. MÔ TẢ (Description):
   - 1-2 câu đầu: Hook tạo tranh cãi hoặc đồng cảm sâu sắc.
   - 2-3 câu tiếp theo: Nêu giải pháp và công năng nổi bật nhất.
   - Lời kêu gọi hành động (CTA): 'Xem chi tiết các sản phẩm chính hãng ngay bên dưới mô tả video nhé! 👇' (TUYỆT ĐỐI KHÔNG ghi 'dưới bình luận' hay 'dưới comment' vì đối với YouTube Shorts link nằm trực tiếp trong phần MÔ TẢ).
   - 3-5 hashtag đuôi.

3. HASHTAGS:
   - 7-8 tags ngách có tính chuyển đổi cao.

4. GIẢI THÍCH CHIẾN LƯỢC (strategy_reason):
   - 1 câu ngắn giải thích vì sao tiêu đề này sẽ giúp kích hoạt lại thuật toán.

Trả về DUY NHẤT một chuỗi JSON hợp lệ:
{{
  "title": "...",
  "description": "...",
  "hashtags": ["tag1", "tag2", "tag3", "tag4", "tag5", "tag6", "tag7", "tag8"],
  "strategy_reason": "..."
}}"""

    client = genai.Client(api_key=api_key)
    result_text = None
    last_err = None

    for m in models_to_try:
        try:
            resp = client.models.generate_content(model=m, contents=prompt)
            if resp and (resp.text or "").strip():
                result_text = resp.text.strip()
                try:
                    from gemini_quota_monitor import record_gemini_usage
                    record_gemini_usage(api_key, m, "Tự động cứu Video Flop")
                except Exception:
                    pass
                break
        except Exception as e:
            last_err = e
            continue

    if not result_text:
        if last_err and ("429" in str(last_err) or "RESOURCE_EXHAUSTED" in str(last_err)):
            try:
                from gemini_quota_monitor import record_gemini_429
                record_gemini_429(api_key, models_to_try[-1], "Tự động cứu Video Flop", str(last_err))
            except Exception:
                pass
        raise RuntimeError(f"Gemini AI không phản hồi (các model đã thử {models_to_try}): {last_err}")

    if result_text.startswith("```"):
        result_text = re.sub(r"^```\w*\n?", "", result_text)
        result_text = re.sub(r"\n?```$", "", result_text.strip())

    try:
        parsed = json.loads(result_text.strip())
    except Exception as je:
        m_json = re.search(r"\{[\s\S]*\}", result_text)
        if m_json:
            parsed = json.loads(m_json.group(0))
        else:
            raise RuntimeError(f"Không thể phân tích kết quả JSON từ Gemini: {je}")

    # BẢO HIỂM AN TOÀN 100% CHO MÔ TẢ:
    new_desc = (parsed.get("description") or "").strip()

    if is_noi_that:
        # Riêng Nói Thật Dùng Thật: Làm sạch hoàn toàn link
        new_desc = re.sub(r"https?://[^\s<>\"\'\)]+", "", new_desc).strip()
        new_desc = re.sub(r"🛒\s*MUA SẢN PHẨM[\s\S]*?(?=(?:\n\s*#[^\n]+)+\s*$|$)", "", new_desc, flags=re.IGNORECASE).strip()
        new_desc = re.sub(r"👉\s*[^\n]*:\s*", "", new_desc).strip()
    else:
        # 9 KÊNH CÒN LẠI: BẮT BUỘC CHÈN ĐẦY ĐỦ KHỐI LINK SHOPEE AFFILIATE
        links_to_use = existing_links or recover_affiliate_links(video_id, cur_title, brand_key)
        if links_to_use:
            # Tách hashtags ở cuối mô tả
            hashtag_match = re.search(r"(\n\s*#[^\n]+)+\s*$", new_desc)
            if hashtag_match:
                body_desc = new_desc[:hashtag_match.start()].strip()
                tag_desc = hashtag_match.group(0).strip()
            else:
                body_desc = new_desc.strip()
                tag_desc = "#Shorts"

            # Làm sạch các URL rác do AI có thể sinh ngẫu nhiên trong phần thân
            body_desc = re.sub(r"https?://[^\s<>\"\'\)]+", "", body_desc).strip()
            body_desc = re.sub(r"🛒\s*MUA SẢN PHẨM[\s\S]*?(?=(?:\n\s*#[^\n]+)+\s*$|$)", "", body_desc, flags=re.IGNORECASE).strip()
            body_desc = clean_yt_comment_ctas(body_desc)

            aff_items = [f"👉 Link mua chính hãng: {lk}" for lk in links_to_use[:3]]
            aff_block = "🛒 MUA SẢN PHẨM CHÍNH HÃNG TẠI ĐÂY:\n\n" + "\n\n".join(aff_items)

            new_desc = f"{body_desc}\n\n{aff_block}\n\n{tag_desc}".strip() if body_desc else f"{aff_block}\n\n{tag_desc}".strip()

    parsed["description"] = new_desc
    return parsed


def _merge_fresh_analytics_into_cache(cached_data, fresh_data):
    """Cập nhật số liệu mới (views, likes, comments, title, description) vào cache mà không làm mất lịch sử video cũ hơn."""
    base_data = {}
    if isinstance(cached_data, dict) and isinstance(cached_data.get("data"), dict):
        base_data = cached_data["data"]
    if not isinstance(fresh_data, dict):
        return base_data
    for b_k, f_brand in fresh_data.items():
        if not isinstance(f_brand, dict):
            continue
        if b_k not in base_data or not isinstance(base_data.get(b_k), dict):
            base_data[b_k] = f_brand
            continue
        b_target = base_data[b_k]
        b_target["name"] = f_brand.get("name", b_target.get("name"))
        f_plats = f_brand.get("platforms", {})
        t_plats = b_target.setdefault("platforms", {})
        for p_k, f_p in f_plats.items():
            if not isinstance(f_p, dict):
                continue
            f_vids = f_p.get("videos", [])
            old_p = t_plats.get(p_k)
            if not isinstance(old_p, dict) or not old_p.get("videos"):
                t_plats[p_k] = f_p
                continue
            old_by_id = {
                str(ov.get("id", "")).strip(): ov
                for ov in old_p.get("videos", [])
                if isinstance(ov, dict) and ov.get("id")
            }
            fresh_by_id = {}
            merged_vids = []
            for v in f_vids:
                if not isinstance(v, dict):
                    continue
                vid_s = str(v.get("id", "")).strip()
                if vid_s:
                    fresh_by_id[vid_s] = v
                    old_v = old_by_id.get(vid_s)
                    if old_v and isinstance(v.get("affiliate_links_health"), dict) and v["affiliate_links_health"].get("status") == "SKIPPED":
                        if old_v.get("affiliate_links_health"):
                            v = dict(v)
                            v["affiliate_links_health"] = old_v["affiliate_links_health"]
                merged_vids.append(v)
            for old_v in old_p.get("videos", []):
                ov_id = str(old_v.get("id", "")).strip() if isinstance(old_v, dict) else ""
                if ov_id and ov_id not in fresh_by_id:
                    merged_vids.append(old_v)
            new_p = dict(f_p)
            new_p["videos"] = merged_vids
            t_plats[p_k] = new_p
    return base_data


def _record_auto_flop_run_state(eligible_total, success_count, fail_count, dry_run=False):
    if dry_run:
        return
    try:
        state = {}
        if os.path.exists(AUTO_FLOP_STATE_FILE):
            with open(AUTO_FLOP_STATE_FILE, "r", encoding="utf-8") as f:
                state = json.load(f) or {}
        now_dt = datetime.now()
        state["last_run_at"] = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        state["last_run_timestamp"] = now_dt.timestamp()
        state["last_run_date"] = now_dt.strftime("%Y-%m-%d")
        state["last_eligible"] = eligible_total
        state["last_success"] = success_count
        state["last_fail"] = fail_count
        with open(AUTO_FLOP_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def run_auto_flop_rescue(dry_run: bool = False, force: bool = False):
    """
    Hàm chính thực thi toàn bộ quy trình:
    1. Đọc cấu hình & danh sách kênh (bỏ qua kênh disabled)
    2. Làm mới số liệu YouTube & Facebook nếu analytics_cache cũ hơn cache_max_age_hours
    3. Lọc video thỏa mãn: đã đăng >= 24h & <= 96h, flop (< 200 views), tối ưu < 3 lần, cách lần trước >= 24h
    4. Gọi Gemini AI viết lại tiêu đề (giữ SEO sản phẩm), mô tả, tags
    5. Cập nhật trực tiếp lên kênh qua API (YouTube kèm tags, Facebook tự bảo lưu link Shopee)
    6. Lưu log, cập nhật bộ nhớ đệm & đẩy thông báo (macOS / Windows)
    """
    start_time = datetime.now()
    log_message("=" * 65)
    mode_tag = " [DRY-RUN]" if dry_run else (" [FORCE]" if force else "")
    log_message(f"🚀 BẮT ĐẦU TIẾN TRÌNH TỰ ĐỘNG CỨU FLOP (YOUTUBE & FACEBOOK){mode_tag}")
    log_message(f"⏰ Thời gian bắt đầu: {start_time.strftime('%Y-%m-%d %H:%M:%S')}")

    settings = load_settings()
    if not settings.get("enabled", True) and not dry_run and not force:
        log_message("⏸️ Cứu Flop tự động đang bị TẮT trong file cài đặt (enabled = false). Dừng tiến trình.")
        return

    # Chống chạy trùng trong cùng khung giờ (vd Windows Task Scheduler + Dashboard cùng kích hoạt 09:00 / 21:00)
    if not dry_run and not force and os.path.exists(AUTO_FLOP_STATE_FILE):
        try:
            with open(AUTO_FLOP_STATE_FILE, "r", encoding="utf-8") as sf:
                st = json.load(sf) or {}
            last_ts = float(st.get("last_run_timestamp") or 0)
            if last_ts > 0 and (time.time() - last_ts) < 1500:
                mins = int((time.time() - last_ts) // 60)
                log_message(f"⏭️ Đã có lượt Cứu Flop định kỳ vừa chạy cách đây {mins} phút. Bỏ qua để tránh chạy trùng!")
                return
        except Exception:
            pass

    lock_fd = None
    if not dry_run:
        if os.path.exists(AUTO_FLOP_LOCK_FILE):
            try:
                lock_age = time.time() - os.path.getmtime(AUTO_FLOP_LOCK_FILE)
                if lock_age < 2400:
                    log_message("⏳ Một tiến trình Cứu Flop khác đang chạy trên máy này. Bỏ qua để tránh xung đột!")
                    return
                os.remove(AUTO_FLOP_LOCK_FILE)
            except Exception:
                pass
        try:
            lock_fd = os.open(AUTO_FLOP_LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(lock_fd, str(os.getpid()).encode("utf-8"))
            os.close(lock_fd)
            lock_fd = None
        except FileExistsError:
            log_message("⏳ Tiến trình Cứu Flop khác vừa giữ lock trước 1 nhịp. Bỏ qua!")
            return
        except Exception:
            if lock_fd is not None:
                try:
                    os.close(lock_fd)
                except Exception:
                    pass
                lock_fd = None

    try:
        _run_auto_flop_rescue_inner(settings, start_time, dry_run=dry_run, force=force)
    finally:
        if not dry_run and os.path.exists(AUTO_FLOP_LOCK_FILE):
            try:
                os.remove(AUTO_FLOP_LOCK_FILE)
            except Exception:
                pass


def _run_auto_flop_rescue_inner(settings, start_time, dry_run: bool = False, force: bool = False):

    api_key = get_gemini_api_key()
    if not api_key and not dry_run:
        log_message("❌ KHÔNG TÌM THẤY GEMINI_API_KEY trong file .env! Dừng tiến trình.")
        return

    # Tải brands cấu hình
    if not os.path.exists(BRANDS_FILE):
        log_message(f"❌ Không tìm thấy file brands.json tại: {BRANDS_FILE}")
        return

    try:
        with open(BRANDS_FILE, "r", encoding="utf-8") as f:
            brands = json.load(f)
    except Exception as e:
        log_message(f"❌ Lỗi đọc brands.json: {e}")
        return

    active_brands = {k: v for k, v in brands.items() if isinstance(v, dict) and not v.get("disabled")}

    from fetch_analytics import (
        _load_optimized_videos,
        record_video_optimization,
        update_youtube_video,
        update_facebook_video,
        load_cached_analytics,
        save_cached_analytics,
        fetch_all_channels_data
    )

    opt_cache = _load_optimized_videos()
    view_threshold = int(settings.get("view_threshold", 200))
    min_age_hours = float(settings.get("min_age_hours", 24))
    max_age_hours = float(settings.get("max_age_hours", 96))      # Sau 3-4 ngày flop thì dừng
    cooldown_hours = float(settings.get("cooldown_hours", 24))
    max_opts = int(settings.get("max_optimizations", 3))
    batch_size = int(settings.get("batch_size_per_run", 20))
    cache_max_age_hours = float(settings.get("cache_max_age_hours", 3))
    scan_limit = int(settings.get("scan_limit_per_channel", 25))
    min_views_rehook = int(settings.get("min_views_rehook_hint", 20))
    allowed_platforms = [str(p).lower().strip() for p in (settings.get("platforms") or ["youtube", "facebook"]) if str(p).lower().strip() in ("youtube", "facebook")]
    if not allowed_platforms:
        allowed_platforms = ["youtube", "facebook"]

    log_message(f"📋 Tiêu chí lọc:")
    log_message(f"   • Nền tảng: {', '.join(p.upper() for p in allowed_platforms)} | Kênh hoạt động: {len(active_brands)}/{len(brands)}")
    log_message(f"   • Thời gian đã đăng: >= {min_age_hours} giờ và <= {max_age_hours} giờ")
    log_message(f"   • Lượt xem flop: < {view_threshold} views")
    log_message(f"   • Số lần tối ưu tối đa: {max_opts} lần (giãn cách >= {cooldown_hours}h giữa các lần)")
    log_message(f"   • Giới hạn xử lý mỗi lượt chạy: Tối đa {batch_size} video (Cache max age: {cache_max_age_hours}h)")

    # Lấy dữ liệu analytics & tự động quét mới nếu cache cũ hơn cache_max_age_hours
    log_message("🔍 Đang kiểm tra độ mới của dữ liệu thống kê...")
    cached_data = load_cached_analytics()
    raw_data = cached_data.get("data", {}) if isinstance(cached_data, dict) else {}

    cache_age_hours = None
    if isinstance(cached_data, dict) and cached_data.get("cached_timestamp"):
        try:
            cache_age_hours = (time.time() - float(cached_data["cached_timestamp"])) / 3600.0
        except Exception:
            cache_age_hours = None

    need_refresh = (not raw_data) or (cache_age_hours is None) or (cache_age_hours > cache_max_age_hours)
    if need_refresh:
        age_txt = f"{cache_age_hours:.1f}h" if cache_age_hours is not None else "không rõ"
        log_message(f"⚡ Cache đã cũ ({age_txt} > {cache_max_age_hours}h), đang quét lại số liệu mới (tối đa {scan_limit} video/kênh)...")
        try:
            t_scan = time.time()
            fresh_data = fetch_all_channels_data(
                active_brands,
                selected_platform=allowed_platforms,
                limit=scan_limit,
                include_inbox=False,
                include_sync=False,
                check_link_health=False
            )
            if fresh_data:
                raw_data = _merge_fresh_analytics_into_cache(cached_data, fresh_data)
                if not dry_run:
                    save_cached_analytics(raw_data, duration_sec=(time.time() - t_scan))
                log_message(f"✅ Đã làm mới số liệu thành công trong {time.time() - t_scan:.1f}s!")
        except Exception as e:
            log_message(f"⚠️ Lỗi quét làm mới số liệu: {e}")

    if not raw_data:
        log_message("⚠️ Không có dữ liệu video nào để kiểm tra. Kết thúc.")
        _record_auto_flop_run_state(0, 0, 0, dry_run=dry_run)
        return

    now = datetime.now()
    all_videos_checked = 0
    flop_videos_found = 0
    exhausted_videos = 0
    cooldown_videos = 0
    eligible_videos = []

    # Duyệt qua các kênh đang hoạt động
    for b_key, b_val in raw_data.items():
        if not isinstance(b_val, dict):
            continue
        brand_cfg = brands.get(b_key, {})
        if brand_cfg.get("disabled"):
            continue
        brand_name = brand_cfg.get("name", b_val.get("name", b_key))
        ch_plats = brand_cfg.get("platforms")
        platforms = b_val.get("platforms", {})

        for p_key in allowed_platforms:
            if isinstance(ch_plats, list) and p_key not in ch_plats:
                continue
            p_val = platforms.get(p_key)
            if not isinstance(p_val, dict):
                continue
            videos = p_val.get("videos", [])

            for vid in videos:
                if not isinstance(vid, dict):
                    continue
                v_id = str(vid.get("id", "")).strip()
                if not v_id:
                    continue

                all_videos_checked += 1
                views = int(vid.get("views", 0) or 0)
                pub_raw = vid.get("published_at_raw") or vid.get("published_at")
                pub_dt = parse_datetime(pub_raw)

                if not pub_dt:
                    continue

                age_hours = (now - pub_dt).total_seconds() / 3600.0

                # Điều kiện 1: Đã đăng đủ 24 giờ
                if age_hours < min_age_hours:
                    continue

                # Điều kiện 1b: Quá 3-4 ngày mà vẫn flop -> Dừng hẳn (không tối ưu nữa)
                if age_hours > max_age_hours:
                    exhausted_videos += 1
                    continue

                # Điều kiện 2: Bị Flop (< view_threshold)
                if views >= view_threshold:
                    continue

                flop_videos_found += 1

                # Kiểm tra lịch sử tối ưu của video này
                opt_rec = opt_cache.get(v_id, {})
                cur_count = int(opt_rec.get("optimize_count", 0))

                # Điều kiện 3: Kiểm tra đã đạt tối đa 3 lần chưa
                if cur_count >= max_opts:
                    exhausted_videos += 1
                    continue

                # Điều kiện 4: Kiểm tra cooldown 24h giữa các lần tối ưu
                if cur_count > 0:
                    last_opt_str = opt_rec.get("last_optimized_at")
                    last_opt_dt = parse_datetime(last_opt_str)
                    if last_opt_dt:
                        hours_since_last = (now - last_opt_dt).total_seconds() / 3600.0
                        if hours_since_last < cooldown_hours:
                            cooldown_videos += 1
                            continue

                # Video thỏa mãn toàn bộ điều kiện -> Đưa vào danh sách giải cứu
                next_round = cur_count + 1
                eligible_videos.append({
                    "brand_key": b_key,
                    "brand_cfg": {**brand_cfg, "key": b_key},
                    "brand_name": brand_name,
                    "platform": p_key,
                    "video_id": v_id,
                    "title": vid.get("title", ""),
                    "description": vid.get("description", ""),
                    "views": views,
                    "likes": vid.get("likes", 0),
                    "comments": vid.get("comments", 0),
                    "age_hours": age_hours,
                    "optimize_round": next_round,
                    "cur_count": cur_count
                })

    # Sắp xếp ưu tiên các video mới nhất (gần mốc 24h/48h/72h nhất)
    eligible_videos.sort(key=lambda x: x["age_hours"])
    total_eligible = len(eligible_videos)
    if total_eligible > batch_size:
        eligible_videos = eligible_videos[:batch_size]

    log_message("-" * 65)
    log_message(f"📊 BÁO CÁO TỔNG QUAN:")
    log_message(f"   • Tổng số video quét: {all_videos_checked}")
    log_message(f"   • Số video bị Flop (sau 24h, view < {view_threshold}): {flop_videos_found}")
    log_message(f"   • Video quá 3 ngày flop hoặc đã tối ưu 3 lần (Dừng hẳn): {exhausted_videos}")
    log_message(f"   • Video đang trong thời gian chờ (chưa đủ 24h kể từ lần sửa trước): {cooldown_videos}")
    log_message(f"   • Video ĐỦ ĐIỀU KIỆN TỐI ƯU: {total_eligible} (Xử lý đợt này: {len(eligible_videos)})")
    log_message("-" * 65)

    if not eligible_videos:
        log_message("✅ Không có video nào cần cứu flop tại thời điểm này. Hệ thống sẽ quét lại ở lần chạy sau.")
        log_message("=" * 65)
        _record_auto_flop_run_state(0, 0, 0, dry_run=dry_run)
        return

    if dry_run:
        for idx, item in enumerate(eligible_videos, 1):
            rehook = " [💡 Gợi ý đổi hook/thumb nếu lần 2+ vẫn <20 view]" if (item["optimize_round"] >= 2 and item["views"] < min_views_rehook) else ""
            log_message(f"[DRY-RUN {idx}/{len(eligible_videos)}] {item['platform'].upper()} | {item['brand_name']} | {item['video_id']} | Lần {item['optimize_round']}/{max_opts} | {item['age_hours']:.1f}h | {item['views']} views | {item['title'][:55]}{rehook}")
        log_message("🏁 KẾT THÚC DRY-RUN (Chưa sửa dữ liệu thật).")
        log_message("=" * 65 + "\n")
        return

    # Tiến hành tối ưu lần lượt từng video
    success_count = 0
    fail_count = 0

    for idx, item in enumerate(eligible_videos, 1):
        v_id = item["video_id"]
        plat = item["platform"]
        b_name = item["brand_name"]
        b_key = item["brand_key"]
        round_num = item["optimize_round"]
        old_title = item["title"]

        log_message(f"\n[{idx}/{len(eligible_videos)}] 🎯 Đang cứu flop cho video: {v_id} ({plat.upper()} - Kênh: {b_name})")
        log_message(f"   • Lần tối ưu: Lần {round_num}/{max_opts}")
        log_message(f"   • Đã đăng: {item['age_hours']:.1f} giờ | Views hiện tại: {item['views']}")
        log_message(f"   • Tiêu đề cũ: {old_title[:65]}...")
        if round_num >= 2 and item["views"] < min_views_rehook:
            log_message(f"   💡 Gợi ý: Video đã qua {item['age_hours']:.0f}h mà vẫn < {min_views_rehook} views — ngoài sửa tiêu đề/tags, nên cân nhắc cắt hook đầu hoặc đổi thumbnail!")

        # 1. Gọi Gemini AI sinh siêu dữ liệu mới
        try:
            log_message(f"   🧠 Đang gọi Gemini AI phân tích và viết lại Tiêu đề, Mô tả, Hashtag...")
            ai_meta = generate_flop_metadata_with_ai(
                api_key=api_key,
                video_info=item,
                optimize_round=round_num,
                models_to_try=settings.get("ai_models")
            )
            new_title = (ai_meta.get("title") or "").strip()
            new_desc = (ai_meta.get("description") or "").strip()
            new_tags = ai_meta.get("hashtags") if isinstance(ai_meta.get("hashtags"), list) else None
            strategy = (ai_meta.get("strategy_reason") or "").strip()

            log_message(f"   ✨ Tiêu đề AI mới: {new_title}")
            log_message(f"   💡 Chiến lược AI : {strategy}")

            if not new_title:
                log_message(f"   ⚠️ Gemini không trả về tiêu đề mới hợp lệ. Bỏ qua video này.")
                fail_count += 1
                continue

        except Exception as e_ai:
            log_message(f"   ❌ Lỗi khi gọi Gemini AI: {e_ai}")
            fail_count += 1
            continue

        # 2. Cập nhật trực tiếp lên kênh qua API tương ứng
        update_res = None
        try:
            if plat == "youtube":
                log_message(f"   📤 Đang gửi cập nhật (Tiêu đề + Mô tả + Tags) lên YouTube qua Data API v3...")
                update_res = update_youtube_video(
                    brand_cfg=item["brand_cfg"],
                    video_id=v_id,
                    title=new_title,
                    description=new_desc,
                    tags=new_tags
                )
            elif plat == "facebook":
                log_message(f"   📤 Đang gửi cập nhật lên Facebook qua Facebook Graph API...")
                update_res = update_facebook_video(
                    brand_cfg=item["brand_cfg"],
                    video_id=v_id,
                    title=new_title,
                    description=new_desc
                )
        except Exception as e_up:
            log_message(f"   ❌ Ngoại lệ khi gọi API cập nhật {plat}: {e_up}")
            fail_count += 1
            continue

        # 3. Kiểm tra kết quả cập nhật
        if isinstance(update_res, dict) and update_res.get("success"):
            log_message(f"   🎉 CẬP NHẬT THÀNH CÔNG lên {plat.upper()}!")

            # 4. Ghi nhận số lần tối ưu vào cơ sở dữ liệu
            try:
                new_opt_count = record_video_optimization(
                    platform=plat,
                    brand_key=b_key,
                    video_id=v_id,
                    new_title=new_title,
                    new_desc=new_desc,
                    strategy_reason=strategy
                )
                log_message(f"   📝 Đã ghi nhận: Video hiện đã tối ưu {new_opt_count}/{max_opts} lần.")
                if new_opt_count >= max_opts:
                    log_message(f"   🛑 Video này đã đạt tối đa {max_opts} lần tối ưu. Từ lần sau sẽ dừng hẳn.")
            except Exception as e_rec:
                log_message(f"   ⚠️ Lỗi ghi record_video_optimization: {e_rec}")

            success_count += 1
        else:
            err_msg = update_res.get("message", "Lỗi không xác định") if isinstance(update_res, dict) else str(update_res)
            log_message(f"   ❌ Cập nhật thất bại lên {plat.upper()}: {err_msg}")
            fail_count += 1

        # Nghỉ an toàn 5 giây giữa các video để không bị rate limit
        if idx < len(eligible_videos):
            time.sleep(5)

    duration = (datetime.now() - start_time).total_seconds()
    log_message("-" * 65)
    log_message(f"🏁 KẾT THÚC TIẾN TRÌNH CỨU FLOP!")
    log_message(f"   • Thành công: {success_count} video")
    log_message(f"   • Thất bại  : {fail_count} video")
    log_message(f"   • Thời gian thực thi: {duration:.1f} giây")
    log_message("=" * 65 + "\n")
    _record_auto_flop_run_state(total_eligible, success_count, fail_count, dry_run=False)
    if success_count > 0 or fail_count > 0:
        _push_macos_rescue_notification(
            f"🎯 Cứu Flop xong: {success_count} OK / {fail_count} lỗi",
            f"Đã tối ưu {success_count}/{len(eligible_videos)} video YouTube & Facebook trong {duration:.0f}s."
        )


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Auto Flop Rescue (YouTube & Facebook)")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ quét và liệt kê video đủ điều kiện, không gọi AI/API sửa thật")
    parser.add_argument("--force", action="store_true", help="Chạy thủ công 1 lần ngay cả khi công tắc tự động đang tắt")
    args = parser.parse_args()
    try:
        run_auto_flop_rescue(dry_run=args.dry_run, force=args.force)
    except Exception as e_main:
        log_message(f"💥 LỖI CHÍNH TOÀN CỤC: {e_main}")
        import traceback
        log_message(traceback.format_exc())
