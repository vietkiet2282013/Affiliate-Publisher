# -*- coding: utf-8 -*-
"""
tiktok_channel_scheduler.py
Hệ thống tự động hóa lên lịch hẹn giờ đăng video lên TikTok Studio cho 2 kênh:
- Nói Thật Dùng Thật (noi_that_dung_that) - AdsPower: k1grxqdq
- Dùng Rồi Mới Nói (dung_roi_moi_noi) - AdsPower: k1gue5tx

Các tính năng:
1. Thread-safe execution và theo dõi trạng thái realtime cho từng kênh.
2. Nút HỦY (🛑 Hủy) dừng tức thời quy trình đang chạy.
3. Tự động quét và lấy đúng số lượng video tiếp theo chưa từng đăng (loại trừ đợt 1, 2, 8, reup, trùng tiktok).
4. Phân bổ khung giờ hẹn giờ chuẩn xác: 08:00, 12:00, 17:30, 21:00 (nối tiếp lịch cũ, không đè slot).
5. Tự động điền tiêu đề và chuẩn hóa tối đa 4 hashtags thương hiệu.
6. Kích hoạt 'Lên lịch', chọn đúng Ngày & Giờ bằng React CDP.
7. Bấm 'Lưu bản nháp' và tự động xử lý popup bản quyền ('Vẫn lưu').
8. Lưu tiến trình vào JSON tương ứng của kênh.
"""

import sys
import os
import re
import csv
import json
import time
import asyncio
import datetime
import threading
import requests
from typing import List, Dict, Any, Optional
import websockets

sys.path.insert(0, r"C:\Affiliate")
from post1.zalo_adspower_uploader import get_adspower_cdp_port

CHANNEL_CONFIGS = {
    "noi_that_dung_that": {
        "name": "Nói Thật Dùng Thật",
        "adspower_id": "k1grxqdq",
        "folder_name": "Nói Thật Dùng Thật",
        "default_tag": "#noithatdungthat",
        "additional_tags": ["#reviewgiadung", "#tienich", "#shopeeaffiliate"],
        "skip_dots": ["đợt 1", "đợt 2", "đợt 8"],
        "progress_file": r"C:\Affiliate\tiktok_ntdt_schedule_progress.json"
    },
    "dung_roi_moi_noi": {
        "name": "Dùng Rồi Mới Nói",
        "adspower_id": "k1gue5tx",
        "folder_name": "Dùng Rồi Mới Nói",
        "default_tag": "#dungroimoinoi",
        "additional_tags": ["#dogiadung", "#reviewthat", "#shopeeaffiliate"],
        "skip_dots": ["đợt 1", "đợt 2"],
        "progress_file": r"C:\Affiliate\tiktok_drmn_schedule_progress.json"
    },
    "review_that_viec_that": {
        "name": "Review Thật Việc Thật",
        "adspower_id": "k1iha8q0",
        "folder_name": "Review Thật Việc Thật",
        "default_tag": "#reviewthatviecthat",
        "additional_tags": ["#giadungthongminh", "#meovatcuocsong", "#shopeeaffiliate"],
        "skip_dots": ["đợt 1"],
        "progress_file": r"C:\Affiliate\tiktok_rtvt_schedule_progress.json"
    }
}

DAILY_TIMES = ["08:00", "12:00", "17:30", "21:00"]

def get_natural_num(s: str) -> int:
    nums = re.findall(r'\d+', s)
    return int(nums[0]) if nums else 999

def clean_text(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r'[^\w\s]', '', s.lower())
    return re.sub(r'\s+', ' ', s).strip()

def is_valid_title(s: str) -> bool:
    if not s or not isinstance(s, str):
        return False
    s_clean = s.strip()
    if len(s_clean) < 10:
        return False
    if s_clean.startswith('http://') or s_clean.startswith('https://'):
        return False
    # Loại bỏ mã slug shortlink (không dấu cách, <= 18 ký tự)
    if ' ' not in s_clean and len(s_clean) <= 18:
        return False
    if s_clean.lower().endswith('.mp4') or s_clean.isdigit():
        return False
    lower_s = s_clean.lower()
    bad_phrases = [
        'link xem và mua hàng',
        'mình để sẵn link',
        'quan tâm thì bấm',
        'bấm trực tiếp vào link',
        'link mua hàng',
        'mua hàng ngay tại đây',
        'mua tại đây',
        'click vào link',
        'link ở bio',
        'link dưới comment'
    ]
    if any(bp in lower_s for bp in bad_phrases):
        return False
    return True

def clean_video_title(title: str) -> str:
    if not title:
        return ""
    # Xóa hashtag
    t = re.sub(r'#\w+', '', title).strip()
    # Loại bỏ mã slug shopee ngẫu nhiên dạng 7ptsHl1ohI hoặc 40hCwODYDH nếu bị lẫn vào tiêu đề
    t = re.sub(r'\b(?=[a-zA-Z0-9]*[A-Z])(?=[a-zA-Z0-9]*[0-9])[a-zA-Z0-9]{8,15}\b', '', t)
    # Loại bỏ tiền tố đánh số dạng 008_ hoặc 014_ ở đầu tiêu đề
    t = re.sub(r'^\d+[\s_-]+', '', t).strip()
    # Thay thế dấu gạch dưới thành khoảng trắng
    t = t.replace('_', ' ')
    # Thu gọn khoảng trắng
    t = re.sub(r'\s+', ' ', t).strip()
    return t

def get_video_root(brand_key: str) -> Optional[str]:
    cfg = CHANNEL_CONFIGS.get(brand_key)
    if not cfg:
        return None
    fname = cfg["folder_name"]
    candidates = [
        os.path.join(r"C:\Affiliate", fname, "Video_việt_hóa", "video đã đăng"),
        os.path.join(r"C:\Affiliate", fname, "video_việt_hóa", "video đã đăng"),
        os.path.join(r"C:\Affiliate", fname, "Video_việt_hóa", "Video đã đăng"),
        os.path.join(r"C:\Affiliate", fname.lower(), "Video_việt_hóa", "video đã đăng"),
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None

def find_unposted_videos(brand_key: str, count: int = 20) -> List[Dict[str, Any]]:
    """Quét các video tiếp theo chưa đăng, loại bỏ reup, đợt cũ, trùng profile tiktok."""
    cfg = CHANNEL_CONFIGS.get(brand_key)
    if not cfg:
        return []

    root_dir = get_video_root(brand_key)
    if not root_dir or not os.path.exists(root_dir):
        return []

    # 0. Load upload_tasks_history.json để lấy tiêu đề chuẩn SEO đã tối ưu
    history_path = r"C:\Affiliate\post1\POST\config\upload_tasks_history.json"
    history_data = {}
    if os.path.exists(history_path):
        try:
            with open(history_path, "r", encoding="utf-8") as f:
                history_data = json.load(f)
        except Exception:
            pass

    channel_kw = cfg["folder_name"].lower()

    # 1. Danh sách đã đăng từ profile TikTok
    scraped_file = r"C:\Affiliate\post1\scratch\tiktok_profile_scraped_videos.json"
    scraped_titles = []
    if os.path.exists(scraped_file):
        try:
            s_data = json.load(open(scraped_file, encoding='utf-8'))
            scraped_titles = [v.get("title", "") for v in s_data.get(brand_key, [])]
        except:
            pass

    # 2. Danh sách đã lên lịch từ các lần trước
    scheduled_paths = set()
    last_tasks_file = r"C:\Affiliate\post1\scratch\tiktok_full_final_tasks.json"
    if os.path.exists(last_tasks_file):
        try:
            lt_data = json.load(open(last_tasks_file, encoding='utf-8'))
            for item in lt_data.get(brand_key, []):
                p = item.get("video_path")
                if p:
                    scheduled_paths.add(os.path.normpath(p).lower())
        except:
            pass

    prog_file = cfg["progress_file"]
    if os.path.exists(prog_file):
        try:
            p_data = json.load(open(prog_file, encoding='utf-8'))
            for item in p_data:
                p = item.get("video_path")
                if p:
                    scheduled_paths.add(os.path.normpath(p).lower())
        except:
            pass

    skip_dots = set(cfg.get("skip_dots", []))
    candidates = []

    dots = sorted([d for d in os.listdir(root_dir) if os.path.isdir(os.path.join(root_dir, d))], key=get_natural_num)

    for dot in dots:
        if dot in skip_dots:
            continue
        dot_path = os.path.join(root_dir, dot)
        subs = sorted([s for s in os.listdir(dot_path) if os.path.isdir(os.path.join(dot_path, s))], key=get_natural_num)

        for sub in subs:
            if "reup" in sub.lower() or "reup" in dot.lower():
                continue

            sub_path = os.path.join(dot_path, sub)
            mp4_files = [f for f in os.listdir(sub_path) if f.lower().endswith('.mp4') and "reup" not in f.lower() and not f.startswith('._')]
            if not mp4_files:
                continue

            # Chọn mp4 chính
            video_file = mp4_files[0]
            for m in mp4_files:
                if not any(k in m.lower() for k in ['zalo', 'crop', 'temp', 'short', 'preview']):
                    video_file = m
                    break

            video_full_path = os.path.join(sub_path, video_file)
            if os.path.normpath(video_full_path).lower() in scheduled_paths:
                continue

            # Lấy thông tin tiêu đề / tên sản phẩm chuẩn SEO
            title = ""
            custom_tags = []

            # 1. Tra cứu upload_tasks_history.json (Ưu tiên cao nhất)
            target_key_win = f"{dot}\\{sub}\\".lower()
            target_key_unix = f"{dot}/{sub}/".lower()
            for tid, t in history_data.items():
                vp = (t.get("video_path") or "").lower()
                if channel_kw in vp and (target_key_win in vp or target_key_unix in vp or (len(sub) > 4 and sub.lower() in vp)):
                    params = t.get("params") or {}
                    cand_title = t.get("title") or params.get("title")
                    if cand_title and is_valid_title(cand_title):
                        title = cand_title.strip()
                        c_tags = t.get("youtube_tags") or params.get("youtube_tags") or t.get("tags") or []
                        if isinstance(c_tags, list) and c_tags:
                            custom_tags = [str(tag).strip() for tag in c_tags if tag and str(tag).strip()]
                        break

            # 2. metadata.json
            if not title:
                meta_path = os.path.join(sub_path, "metadata.json")
                if os.path.exists(meta_path):
                    try:
                        m = json.load(open(meta_path, encoding='utf-8'))
                        cand = m.get("title") or ""
                        if is_valid_title(cand):
                            title = cand.strip()
                            m_tags = m.get("tags") or []
                            if isinstance(m_tags, list) and m_tags:
                                custom_tags = [str(tag).strip() for tag in m_tags if tag and str(tag).strip()]
                    except Exception:
                        pass

            # 3. AffiliateBatchCustomLinks.csv
            if not title:
                csv_path = os.path.join(sub_path, "AffiliateBatchCustomLinks.csv")
                if os.path.exists(csv_path):
                    try:
                        with open(csv_path, encoding='utf-8-sig', errors='replace') as f:
                            rows = list(csv.DictReader(f))
                            if rows:
                                cand = (rows[0].get("Tên sản phẩm") or rows[0].get("Product Name") or "").strip()
                                if is_valid_title(cand):
                                    title = cand
                    except Exception:
                        pass

            # 4. Text files trong thư mục
            if not title:
                for tf in os.listdir(sub_path):
                    if tf.endswith('.txt'):
                        try:
                            lines = open(os.path.join(sub_path, tf), encoding='utf-8', errors='ignore').read().strip().split('\n')
                            for l in lines:
                                l = l.strip()
                                if is_valid_title(l):
                                    title = l
                                    break
                            if title:
                                break
                        except Exception:
                            pass

            # 5. Tên thư mục hoặc tên video nếu có ý nghĩa
            if not title:
                v_name = os.path.splitext(video_file)[0]
                if is_valid_title(v_name):
                    title = v_name
                elif not sub.isdigit() and len(sub) > 5:
                    clean_sub = re.sub(r'^\d+[\s_-]*', '', sub).strip()
                    clean_sub = clean_sub.replace("_", " ").replace("-", " ").strip().title()
                    title = f"{clean_sub} - Review Thực Tế Siêu Hot"
                else:
                    title = f"Review Sản Phẩm Tiện Ích Đời Sống {dot} - Món {sub}"

            # Kiểm tra trùng với profile TikTok đã đăng
            c_title = clean_text(title)
            c_sub = clean_text(sub)
            c_file = clean_text(os.path.splitext(video_file)[0])
            matched = False

            for st in scraped_titles:
                c_st = clean_text(st)
                if not c_st:
                    continue

                if len(c_sub) > 5 and c_sub in c_st:
                    matched = True
                    break

                if len(c_file) > 5 and c_file in c_st:
                    matched = True
                    break

                w_title = [w for w in c_title.split() if len(w) > 2]
                if len(w_title) >= 3:
                    w_match = sum(1 for w in w_title if w in c_st)
                    if w_match >= len(w_title) * 0.6:
                        matched = True
                        break

            if matched:
                continue

            # Tạo nội dung đầy đủ (tiêu đề sạch + đúng 4 hashtags)
            default_tag = cfg["default_tag"]
            add_tags = cfg.get("additional_tags", [])

            # Lọc bỏ hashtag và slug lẫn vào title nếu có
            clean_title_no_tags = clean_video_title(title)
            if not clean_title_no_tags or len(clean_title_no_tags) < 5:
                clean_title_no_tags = f"Review Sản Phẩm Tiện Ích Đời Sống - Món {sub}"

            chosen_tags = [default_tag]
            # Ưu tiên các hashtag tùy chỉnh từ history/metadata
            generic_tags = {'shorts', 'reels', 'viral', 'trending', 'tiktok', 'fyp', 'xuhuong', 'video'}
            for ct in custom_tags:
                ct_clean = '#' + ct.strip().lstrip('#')
                if ct_clean.lower().lstrip('#') not in generic_tags:
                    if len(chosen_tags) < 4 and ct_clean.lower() not in [t.lower() for t in chosen_tags]:
                        chosen_tags.append(ct_clean)

            # Thêm tags mặc định nếu chưa đủ 4
            for t in add_tags:
                t_clean = '#' + t.strip().lstrip('#')
                if len(chosen_tags) < 4 and t_clean.lower() not in [x.lower() for x in chosen_tags]:
                    chosen_tags.append(t_clean)

            full_content = f"{clean_title_no_tags} {' '.join(chosen_tags[:4])}".strip()

            candidates.append({
                "dot": dot,
                "sub": sub,
                "video_file": video_file,
                "video_path": video_full_path,
                "title": clean_title_no_tags,
                "full_content": full_content
            })

            if len(candidates) >= count:
                break

        if len(candidates) >= count:
            break

    return candidates

def get_schedule_slots(brand_key: str, count: int = 20) -> List[Dict[str, Any]]:
    """Sinh danh sách khung giờ hẹn chuẩn xác 4 khung/ngày nối tiếp lịch đã lên trước đó."""
    from datetime import datetime, timedelta

    # Tìm slot cuối cùng đã lên lịch
    last_dt = None
    files_to_check = [
        CHANNEL_CONFIGS[brand_key]["progress_file"],
        r"C:\Affiliate\post1\scratch\tiktok_full_final_tasks.json",
        r"C:\Affiliate\post1\scratch\tiktok_draft_results.json"
    ]
    
    for fpath in files_to_check:
        if os.path.exists(fpath):
            try:
                data = json.load(open(fpath, encoding='utf-8'))
                items = data.get(brand_key, []) if isinstance(data, dict) else data
                for item in items:
                    sched = item.get("schedule")
                    dt_str = sched.get("datetime_str") if isinstance(sched, dict) else (sched if isinstance(sched, str) else "")
                    if dt_str:
                        try:
                            # format: '2026-11-17 12:00'
                            dt = datetime.strptime(dt_str.strip(), "%Y-%m-%d %H:%M")
                            if last_dt is None or dt > last_dt:
                                last_dt = dt
                        except:
                            pass
            except:
                pass

    now = datetime.now()
    # Nếu slot cuối cùng vẫn ở tương lai thì bắt đầu từ slot tiếp theo
    if last_dt and last_dt > now:
        # Xác định slot kế tiếp
        curr_time_str = last_dt.strftime("%H:%M")
        if curr_time_str in DAILY_TIMES:
            idx = DAILY_TIMES.index(curr_time_str)
            if idx + 1 < len(DAILY_TIMES):
                start_date = last_dt.date()
                start_time_idx = idx + 1
            else:
                start_date = last_dt.date() + timedelta(days=1)
                start_time_idx = 0
        else:
            start_date = last_dt.date() + timedelta(days=1)
            start_time_idx = 0
    else:
        # Bắt đầu từ hôm nay hoặc ngày mai
        today_date = now.date()
        start_time_idx = None
        for i, t_str in enumerate(DAILY_TIMES):
            h, m = map(int, t_str.split(':'))
            slot_dt = datetime(today_date.year, today_date.month, today_date.day, h, m)
            if slot_dt > now + timedelta(minutes=45):
                start_time_idx = i
                start_date = today_date
                break
        if start_time_idx is None:
            start_date = today_date + timedelta(days=1)
            start_time_idx = 0

    slots = []
    curr_date = start_date
    time_idx = start_time_idx

    while len(slots) < count:
        time_str = DAILY_TIMES[time_idx]
        date_str = curr_date.strftime("%Y-%m-%d")
        day_num = str(curr_date.day)
        h, mn = time_str.split(':')
        slots.append({
            "datetime_str": f"{date_str} {time_str}",
            "date": date_str,
            "day": day_num,
            "time": time_str,
            "hour": h,
            "minute": mn
        })
        time_idx += 1
        if time_idx >= len(DAILY_TIMES):
            time_idx = 0
            curr_date += timedelta(days=1)

    return slots


class TikTokChannelScheduler:
    """Quản lý tiến trình hẹn giờ TikTok Studio cho một kênh cụ thể."""

    def __init__(self, brand_key: str):
        self.brand_key = brand_key
        self.cfg = CHANNEL_CONFIGS.get(brand_key, {})
        self.status = "IDLE"  # IDLE | RUNNING | STOPPING | CANCELLED | COMPLETED | ERROR
        self.cancel_requested = False
        self.current_idx = 0
        self.total = 0
        self.current_video = ""
        self.current_step = ""
        self.message = ""
        self.logs = []
        self._thread: Optional[threading.Thread] = None
        self._current_tab_id: Optional[str] = None
        self._lock = threading.Lock()

    def log(self, msg: str):
        ts = datetime.datetime.now().strftime('%H:%M:%S')
        print(f"[{ts}] [{self.brand_key}] {msg}", flush=True)
        with self._lock:
            self.logs.append(f"[{ts}] {msg}")
            if len(self.logs) > 100:
                self.logs.pop(0)

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "brand_key": self.brand_key,
                "name": self.cfg.get("name", self.brand_key),
                "status": self.status,
                "is_running": self.status in ["RUNNING", "STOPPING"],
                "cancel_requested": self.cancel_requested,
                "current_idx": self.current_idx,
                "total": self.total,
                "current_video": self.current_video,
                "current_step": self.current_step,
                "message": self.message,
                "logs": self.logs[-25:]
            }

    def start(self, count: int = 20) -> Dict[str, Any]:
        with self._lock:
            if self.status in ["RUNNING", "STOPPING"]:
                return {"success": False, "message": "Tiến trình hẹn giờ TikTok đang chạy!"}

            self.status = "RUNNING"
            self.cancel_requested = False
            self.current_idx = 0
            self.total = count
            self.current_video = ""
            self.current_step = "Đang khởi tạo danh sách video..."
            self.message = "Đang khởi động..."
            self.logs = []

        self._thread = threading.Thread(target=self._run_worker, args=(count,), daemon=True)
        self._thread.start()
        return {"success": True, "message": f"Bắt đầu lên lịch {count} video TikTok cho {self.cfg.get('name')}"}

    def cancel(self) -> Dict[str, Any]:
        with self._lock:
            if self.status != "RUNNING":
                return {"success": False, "message": "Không có tiến trình hẹn giờ TikTok nào đang chạy!"}
            self.cancel_requested = True
            self.status = "STOPPING"
            self.current_step = "Đang dừng an toàn..."
            self.message = "Đang hủy tiến trình..."
        self.log("🛑 Người dùng đã yêu cầu HỦY tiến trình hẹn giờ TikTok!")
        return {"success": True, "message": "Đã gửi lệnh HỦY tiến trình hẹn giờ TikTok"}

    def _run_worker(self, count: int):
        try:
            self.log(f"🎬 Bắt đầu chuẩn bị danh sách {count} video cho kênh {self.cfg.get('name')}")
            
            # 1. Quét video chưa đăng
            candidates = find_unposted_videos(self.brand_key, count)
            if not candidates:
                with self._lock:
                    self.status = "COMPLETED"
                    self.message = "Không tìm thấy video nào chưa đăng phù hợp!"
                    self.current_step = "Hoàn tất."
                self.log("⚠️ Không tìm thấy video mới nào chưa đăng!")
                return

            actual_count = len(candidates)
            with self._lock:
                self.total = actual_count

            # 2. Sinh lịch hẹn giờ
            slots = get_schedule_slots(self.brand_key, actual_count)
            self.log(f"✅ Đã tìm thấy {actual_count} video và xếp lịch hẹn giờ từ {slots[0]['datetime_str']} đến {slots[-1]['datetime_str']}")

            # 3. Kết nối AdsPower
            adspower_id = self.cfg["adspower_id"]
            self.log(f"🔌 Đang kiểm tra cổng CDP AdsPower profile {adspower_id}...")
            port = get_adspower_cdp_port(adspower_id)
            if not port:
                raise Exception(f"Không thể kết nối hoặc khởi động profile AdsPower {adspower_id}")
            self.log(f"✅ AdsPower sẵn sàng tại cổng {port}")

            # 4. Chạy từng video
            asyncio.run(self._process_all_videos(candidates, slots, port))

        except Exception as e:
            self.log(f"❌ LỖI HỆ THỐNG: {e}")
            with self._lock:
                self.status = "ERROR"
                self.message = f"Lỗi: {e}"
                self.current_step = "Đã xảy ra lỗi."
        finally:
            with self._lock:
                if self.status in ["RUNNING", "STOPPING"]:
                    self.status = "CANCELLED" if self.cancel_requested else "COMPLETED"
                    self.message = "Đã hủy theo yêu cầu." if self.cancel_requested else "Hoàn tất lên lịch toàn bộ video."

    async def _process_all_videos(self, candidates: List[Dict[str, Any]], slots: List[Dict[str, Any]], port: int):
        prog_file = self.cfg["progress_file"]
        
        # Load existing progress
        progress_data = []
        if os.path.exists(prog_file):
            try:
                progress_data = json.load(open(prog_file, encoding='utf-8'))
            except:
                progress_data = []

        for idx, (cand, slot) in enumerate(zip(candidates, slots), 1):
            if self.cancel_requested:
                self.log("🛑 Dừng tiến trình theo yêu cầu của người dùng.")
                break

            with self._lock:
                self.current_idx = idx
                self.current_video = cand["title"]
                self.current_step = f"Đang đăng video {idx}/{self.total} (Hẹn: {slot['datetime_str']})..."
                self.message = f"Video {idx}/{self.total}: {cand['title'][:40]}"

            self.log(f"\n=======================================================")
            self.log(f"🚀 VIDEO {idx}/{self.total}: {cand['title']}")
            self.log(f"📅 Khung giờ: {slot['datetime_str']} (Ngày {slot['day']}, Giờ {slot['hour']}:{slot['minute']})")
            self.log(f"📁 File: {cand['video_path']}")
            self.log(f"=======================================================")

            # Xử lý upload video đơn lẻ
            success = await self._upload_single_video(cand, slot, port, idx)

            if success:
                res_entry = {
                    "index": idx,
                    "title": cand["title"],
                    "video_path": cand["video_path"],
                    "schedule": slot["datetime_str"],
                    "timestamp": datetime.datetime.now().isoformat(),
                    "status": "scheduled"
                }
                progress_data.append(res_entry)
                try:
                    with open(prog_file, "w", encoding="utf-8") as pf:
                        json.dump(progress_data, pf, ensure_ascii=False, indent=2)
                except Exception as ef:
                    self.log(f"⚠️ Lỗi lưu progress file: {ef}")
                self.log(f"✅ Hoàn tất thành công video #{idx}/{self.total}")
            else:
                self.log(f"❌ Không hoàn tất được video #{idx}/{self.total}")

            if self.cancel_requested:
                break

            # Nghỉ ngắn giữa các video
            self.log("⏳ Nghỉ 5 giây trước khi sang video tiếp theo...")
            await asyncio.sleep(5)

        with self._lock:
            if self.cancel_requested:
                self.status = "CANCELLED"
                self.current_step = "Đã dừng theo yêu cầu."
                self.message = f"Đã hủy. Đã lên lịch được {self.current_idx - 1}/{self.total} video."
            else:
                self.status = "COMPLETED"
                self.current_step = "Hoàn tất 100%."
                self.message = f"Hoàn tất lên lịch thành công {self.total} video TikTok!"

    async def _upload_single_video(self, cand: Dict[str, Any], slot: Dict[str, Any], port: int, idx: int) -> bool:
        v_path = cand["video_path"]
        full_content = cand["full_content"]
        target_day = slot["day"]
        target_hour = slot["hour"]
        target_minute = slot["minute"]
        dt_str = slot["datetime_str"]

        tab_id = None
        try:
            # 1. Mở tab mới
            url = f"http://127.0.0.1:{port}/json/new?https://www.tiktok.com/tiktokstudio/upload"
            tab = requests.put(url, timeout=12).json()
            tab_id = tab["id"]
            self._current_tab_id = tab_id
            ws_url = tab.get("webSocketDebuggerUrl")

            async with websockets.connect(ws_url, max_size=20_000_000, ping_interval=None) as ws:
                call_id = 0
                async def cdp_call(method, params=None):
                    nonlocal call_id
                    call_id += 1
                    payload = {"id": call_id, "method": method, "params": params or {}}
                    await ws.send(json.dumps(payload))
                    while True:
                        resp = json.loads(await ws.recv())
                        if resp.get("id") == call_id:
                            return resp.get("result", {})

                await cdp_call("DOM.enable")
                await cdp_call("Runtime.enable")
                await asyncio.sleep(3.5)

                if self.cancel_requested:
                    return False

                # 2. Đóng popup bản nháp cũ nếu có
                try:
                    await cdp_call("Runtime.evaluate", {
                        "expression": """(() => {
                            const btns = Array.from(document.querySelectorAll('button'));
                            const discard = btns.find(b => {
                                const t = (b.innerText || '').toLowerCase();
                                return t.includes('hủy bỏ') || t.includes('discard');
                            });
                            if (discard) discard.click();
                        })()""",
                        "returnByValue": True
                    })
                except:
                    pass

                # 3. Nạp file video
                with self._lock:
                    self.current_step = f"[{idx}/{self.total}] Nạp file video vào TikTok Studio..."
                self.log("  📤 Đang nạp file video vào TikTok Studio...")
                doc = await cdp_call("DOM.getDocument", {"depth": -1})
                node = await cdp_call("DOM.querySelector", {
                    "nodeId": doc["root"]["nodeId"],
                    "selector": 'input[type="file"]'
                })
                if not node or not node.get("nodeId"):
                    self.log("  ❌ Không tìm thấy input[type=file]")
                    return False

                await cdp_call("DOM.setFileInputFiles", {
                    "nodeId": node["nodeId"],
                    "files": [os.path.abspath(v_path)]
                })
                self.log("  🎬 Đã nạp file video, chờ trình soạn thảo xuất hiện...")

                # 4. Chờ trình soạn thảo
                with self._lock:
                    self.current_step = f"[{idx}/{self.total}] Chờ video tải lên và hiển thị khung soạn thảo..."
                ready = False
                for _ in range(50):
                    if self.cancel_requested:
                        return False
                    await asyncio.sleep(1)
                    chk = await cdp_call("Runtime.evaluate", {
                        "expression": "!!(document.querySelector('input[value=\"schedule\"]') && document.querySelector('div[contenteditable=\"true\"], .public-DraftEditor-content'))",
                        "returnByValue": True
                    })
                    if chk.get("result", {}).get("value"):
                        ready = True
                        break

                if not ready:
                    self.log("  ⚠️ Quá thời gian chờ khung soạn thảo TikTok!")
                    return False

                if self.cancel_requested:
                    return False

                # 5. Điền Tiêu đề và 4 Hashtags
                with self._lock:
                    self.current_step = f"[{idx}/{self.total}] Nhập tiêu đề & hashtags..."
                self.log("  ✍️ Đang nhập tiêu đề & hashtags...")
                clear_js = """(() => {
                    const ed = document.querySelector('div[contenteditable="true"], .public-DraftEditor-content');
                    if (ed) {
                        ed.focus();
                        document.execCommand('selectAll', false, null);
                        document.execCommand('delete', false, null);
                    }
                })()"""
                await cdp_call("Runtime.evaluate", {"expression": clear_js, "returnByValue": True})
                await asyncio.sleep(0.3)
                await cdp_call("Input.insertText", {"text": full_content})
                await asyncio.sleep(0.8)
                # Đóng dropdown gợi ý
                await cdp_call("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
                await cdp_call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
                await asyncio.sleep(0.5)

                if self.cancel_requested:
                    return False

                # 6. Chọn chế độ Lên lịch (Schedule Radio)
                with self._lock:
                    self.current_step = f"[{idx}/{self.total}] Kích hoạt chế độ hẹn giờ..."
                self.log("  ⏰ Đang kích hoạt tùy chọn 'Lên lịch'...")
                await cdp_call("Runtime.evaluate", {
                    "expression": """(() => {
                        const sched = document.querySelector('input[value="schedule"]');
                        if (sched) {
                            sched.click();
                            const lbl = sched.closest('label');
                            if (lbl) lbl.click();
                        }
                    })()""",
                    "returnByValue": True
                })
                # Chờ input date/time xuất hiện
                for _wait_inp in range(25):
                    res_has = await cdp_call("Runtime.evaluate", {
                        "expression": "Array.from(document.querySelectorAll('input.TUXTextInputCore-input')).some(i => i.value && i.value.includes('-'))",
                        "returnByValue": True
                    })
                    if res_has.get("result", {}).get("value"):
                        break
                    await asyncio.sleep(0.5)
                await asyncio.sleep(0.8)

                if self.cancel_requested:
                    return False

                # 7. Cấu hình Ngày hẹn giờ
                with self._lock:
                    self.current_step = f"[{idx}/{self.total}] Chọn ngày {target_day} trong lịch..."
                self.log(f"  📅 Đang chọn Ngày {target_day} trong lịch...")
                await cdp_call("Runtime.evaluate", {
                    "expression": """(() => {
                        const inputs = Array.from(document.querySelectorAll('input.TUXTextInputCore-input'));
                        const dateInp = inputs.find(i => i.value && i.value.includes('-'));
                        if (dateInp) dateInp.click();
                    })()""",
                    "returnByValue": True
                })
                await asyncio.sleep(0.8)

                select_day_js = f"""(() => {{
                    const popup = document.querySelector('.scheduled-picker');
                    if (!popup) return false;
                    const spanDay = Array.from(popup.querySelectorAll('span.day.valid')).find(s => (s.innerText || '').trim() === '{target_day}');
                    if (!spanDay) return false;
                    const pKey = Object.keys(spanDay).find(k => k.startsWith('__reactProps'));
                    if (spanDay[pKey]?.onClick) {{
                        spanDay[pKey].onClick({{ preventDefault: () => {{}}, stopPropagation: () => {{}} }});
                        return true;
                    }} else {{
                        spanDay.click();
                        return true;
                    }}
                }})()"""
                r_day = await cdp_call("Runtime.evaluate", {"expression": select_day_js, "returnByValue": True})
                self.log(f"     -> Kết quả chọn ngày {target_day}: {r_day.get('result', {}).get('value')}")
                await asyncio.sleep(0.8)

                if self.cancel_requested:
                    return False

                # 8. Cấu hình Giờ & Phút hẹn giờ
                with self._lock:
                    self.current_step = f"[{idx}/{self.total}] Chọn giờ {target_hour}:{target_minute}..."
                self.log(f"  ⏰ Đang chọn Giờ {target_hour}:{target_minute}...")
                await cdp_call("Runtime.evaluate", {
                    "expression": """(() => {
                        const inputs = Array.from(document.querySelectorAll('input.TUXTextInputCore-input'));
                        const timeInp = inputs.find(i => i.value && i.value.includes(':'));
                        if (timeInp) timeInp.click();
                    })()""",
                    "returnByValue": True
                })
                await asyncio.sleep(0.8)

                select_time_js = f"""(() => {{
                    const popup = document.querySelector('.scheduled-picker');
                    if (!popup) return {{ h: false, m: false }};
                    const h = Array.from(popup.querySelectorAll('.tiktok-timepicker-left')).find(el => el.innerText.trim() === '{target_hour}');
                    if (h) {{
                        const k = Object.keys(h).find(x => x.startsWith('__reactProps'));
                        if (h[k]?.onClick) h[k].onClick({{ preventDefault: () => {{}}, stopPropagation: () => {{}} }});
                        else h.click();
                    }}
                    const m = Array.from(popup.querySelectorAll('.tiktok-timepicker-right')).find(el => el.innerText.trim() === '{target_minute}');
                    if (m) {{
                        const k = Object.keys(m).find(x => x.startsWith('__reactProps'));
                        if (m[k]?.onClick) m[k].onClick({{ preventDefault: () => {{}}, stopPropagation: () => {{}} }});
                        else m.click();
                    }}
                    return {{ h: !!h, m: !!m }};
                }})()"""
                r_time = await cdp_call("Runtime.evaluate", {"expression": select_time_js, "returnByValue": True})
                self.log(f"     -> Kết quả chọn giờ: {r_time.get('result', {}).get('value')}")
                await asyncio.sleep(0.5)

                # Đóng time picker bằng Escape
                await cdp_call("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
                await cdp_call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
                await asyncio.sleep(1.0)

                val_check = await cdp_call("Runtime.evaluate", {
                    "expression": "Array.from(document.querySelectorAll('input.TUXTextInputCore-input')).map(i => i.value)",
                    "returnByValue": True
                })
                self.log(f"  🔍 Thời gian hiển thị trên UI: {val_check.get('result', {}).get('value')}")

                if self.cancel_requested:
                    return False

                # 9. Bấm nút 'Lưu bản nháp'
                with self._lock:
                    self.current_step = f"[{idx}/{self.total}] Đang lưu bản nháp hẹn giờ..."
                self.log("  💾 Đang chờ nút 'Lưu bản nháp' sẵn sàng...")
                for _wait in range(50):
                    if self.cancel_requested:
                        return False
                    can_save = await cdp_call("Runtime.evaluate", {
                        "expression": """(() => {
                            const btns = Array.from(document.querySelectorAll("button, div[role='button']"));
                            const draftBtn = btns.find(b => {
                                const t = (b.innerText || "").trim().toLowerCase();
                                return t.includes("lưu bản nháp") || t.includes("lưu nháp") || t.includes("save draft");
                            });
                            if (!draftBtn) return false;
                            return !draftBtn.disabled && draftBtn.getAttribute("aria-disabled") !== "true";
                        })()""",
                        "returnByValue": True
                    })
                    if can_save.get("result", {}).get("value"):
                        break
                    await asyncio.sleep(1)

                self.log("  👉 Đang BẤM NÚT 'Lưu bản nháp'...")
                click_draft = await cdp_call("Runtime.evaluate", {
                    "expression": """(() => {
                        const btns = Array.from(document.querySelectorAll("button, div[role='button']"));
                        const draftBtn = btns.find(b => {
                            const t = (b.innerText || "").trim().toLowerCase();
                            return t.includes("lưu bản nháp") || t.includes("lưu nháp") || t.includes("save draft");
                        });
                        if (draftBtn) {
                            draftBtn.click();
                            return true;
                        }
                        return false;
                    })()""",
                    "returnByValue": True
                })
                self.log(f"     -> Đã bấm 'Lưu bản nháp': {click_draft.get('result', {}).get('value')}")

                # 10. Xử lý popup xác nhận bản quyền ('Vẫn lưu')
                self.log("  🔍 Theo dõi popup xác nhận bản quyền ('Vẫn lưu')...")
                for _step in range(20):
                    await asyncio.sleep(0.5)
                    chk_pop = await cdp_call("Runtime.evaluate", {
                        "expression": """(() => {
                            const btns = Array.from(document.querySelectorAll("button, div[role='button']"));
                            const saveAnyway = btns.find(b => {
                                const t = (b.innerText || "").trim().toLowerCase();
                                return t === "vẫn lưu" || t === "save anyway" || t.includes("vẫn lưu");
                            });
                            if (saveAnyway) {
                                saveAnyway.click();
                                return { clicked: true, text: saveAnyway.innerText };
                            }
                            return { clicked: false };
                        })()""",
                        "returnByValue": True
                    })
                    val = chk_pop.get("result", {}).get("value", {})
                    if val.get("clicked"):
                        self.log(f"     -> Đã bấm '{val.get('text')}' trên popup xác nhận bản quyền!")
                        break

                # Đợi 3 giây để TikTok Studio hoàn tất lưu
                await asyncio.sleep(3)
                self.log(f"  🎉 Video #{idx} đã được lưu hẹn giờ thành công tại slot {dt_str}!")
                return True

        except Exception as e:
            self.log(f"  ❌ Lỗi khi tải video #{idx}: {e}")
            return False
        finally:
            # Luôn đóng tab để tiết kiệm bộ nhớ
            if tab_id:
                try:
                    requests.get(f"http://127.0.0.1:{port}/json/close/{tab_id}", timeout=5)
                except:
                    pass
                self._current_tab_id = None


# Quản lý Singleton cho các kênh
GLOBAL_TIKTOK_SCHEDULERS: Dict[str, TikTokChannelScheduler] = {}

def get_tiktok_scheduler(brand_key: str) -> TikTokChannelScheduler:
    if brand_key not in GLOBAL_TIKTOK_SCHEDULERS:
        GLOBAL_TIKTOK_SCHEDULERS[brand_key] = TikTokChannelScheduler(brand_key)
    return GLOBAL_TIKTOK_SCHEDULERS[brand_key]
