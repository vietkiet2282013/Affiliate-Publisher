# -*- coding: utf-8 -*-
"""
zalo_channel_scheduler.py
Hệ thống tự động hóa lên lịch hẹn giờ đăng video lên Zalo Video (20 video tiếp theo từ 'video đã đăng').
Hỗ trợ 3 kênh chính:
- noi_that_dung_that (Nói Thật Dùng Thật - AdsPower: k1grxqdq)
- dung_roi_moi_noi (Dùng Rồi Mới Nói - AdsPower: k1gue5tx)
- review_that_viec_that (Review Thật Việc Thật - AdsPower: k1iha8q0)

Các tính năng:
1. Thread-safe execution và theo dõi trạng thái realtime cho từng kênh.
2. Nút HỦY (🛑 Hủy) dừng tức thời quy trình đang chạy.
3. Tự động đồng bộ sản phẩm vào Trang thông tin Zalo Shop (kèm ảnh HD / fallback frame video).
4. Tải video lên, kiểm tra 100% upload hoàn tất.
5. Điền tiêu đề chuẩn SEO + tối đa 4 hashtag.
6. Gắn nhãn 'Trang sản phẩm' (Hard assertion kiểm tra badge UI).
7. Tắt switch 'Nội dung do AI tạo' (luôn luôn OFF).
8. Hẹn giờ 4 khung giờ mỗi ngày: 08:00, 12:00, 18:00, 21:00.
9. Tự động lưu tiến trình vào JSON tương ứng của kênh.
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
import subprocess
import urllib.parse
import requests
from typing import List, Dict, Any, Optional

import websockets

AFFILIATE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if AFFILIATE_ROOT not in sys.path:
    sys.path.insert(0, AFFILIATE_ROOT)
from post1.zalo_adspower_uploader import get_adspower_cdp_port, CDPClient, get_or_create_page, upload_zalo_native_browser, CHANNEL_NATIVE_BROWSERS

CHANNEL_CONFIGS = {
    "noi_that_dung_that": {
        "name": "Nói Thật Dùng Thật",
        "adspower_id": "k1grxqdq",
        "folder_name": "Nói thật dùng thật",
        "progress_file": os.path.join(AFFILIATE_ROOT, "zalo_schedule_progress.json"),
        "plan_file": os.path.join(AFFILIATE_ROOT, "zalo_schedule_final_plan.json"),
        "default_tags": ["noithatdungthat", "dogiadungthongminh", "reviewthat", "shopeeaffiliate"],
        "skip_dots": ["đợt 1", "đợt 6", "đợt 8"]
    },
    "dung_roi_moi_noi": {
        "name": "Dùng Rồi Mới Nói",
        "adspower_id": "k1gue5tx",
        "folder_name": "Dùng rồi mới nói",
        "progress_file": os.path.join(AFFILIATE_ROOT, "zalo_drmn_schedule_progress.json"),
        "plan_file": os.path.join(AFFILIATE_ROOT, "zalo_drmn_schedule_plan.json"),
        "default_tags": ["dungroimoinoi", "dogiadungthongminh", "reviewgiadung", "meohay"],
        "skip_dots": ["đợt 1", "đợt 2"]
    },
    "review_that_viec_that": {
        "name": "Review Thật Việc Thật",
        "adspower_id": "k1iha8q0",
        "folder_name": "Review thật việc thật",
        "progress_file": os.path.join(AFFILIATE_ROOT, "zalo_rtvt_schedule_progress.json"),
        "plan_file": os.path.join(AFFILIATE_ROOT, "zalo_rtvt_schedule_plan.json"),
        "default_tags": ["reviewthatviecthat", "giadungthongminh", "meovatcuocsong", "shopeeaffiliate"],
        "skip_dots": ["đợt 1"]
    }
}

TIME_SLOTS = [(8, 0), (12, 0), (18, 0), (21, 0)]


def get_video_da_dang_root(brand_key: str) -> Optional[str]:
    cfg = CHANNEL_CONFIGS.get(brand_key)
    if not cfg:
        return None
    fname = cfg["folder_name"]
    candidates = [
        os.path.join(AFFILIATE_ROOT, fname, "Video_việt_hóa", "video đã đăng"),
        os.path.join(AFFILIATE_ROOT, fname, "video_việt_hóa", "video đã đăng"),
        os.path.join(AFFILIATE_ROOT, fname, "Video_việt_hóa", "Video đã đăng"),
        os.path.join(AFFILIATE_ROOT, fname, "video_việt_hóa", "Video đã đăng"),
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


def extract_products_unified(csv_path: str, video_path: str, max_prods: int = 4) -> List[Dict[str, str]]:
    """Trích xuất sản phẩm từ CSV, hỗ trợ Format A (Sub_id1) và Format B (Link Shopee)."""
    if not csv_path or not os.path.exists(csv_path):
        return []
    
    folder = os.path.dirname(video_path)
    products = []
    seen_links = set()
    
    try:
        with open(csv_path, "r", encoding="utf-8-sig", errors="replace") as f:
            reader = list(csv.DictReader(f))
            if not reader:
                return []
                
            first_row = reader[0]
            # Case A: Có cột Sub_id1
            has_sub1 = "Sub_id1" in first_row
            has_zalovideo = any((r.get("Sub_id1") or "").strip().lower() == "zalovideo" for r in reader) if has_sub1 else False

            if has_sub1 and has_zalovideo:
                for row in reader:
                    sub1 = (row.get("Sub_id1") or "").strip().lower()
                    if sub1 == "zalovideo":
                        orig_url = (row.get("Liên kết gốc") or "").strip()
                        zalo_link = (row.get("Liên kết chuyển đổi") or row.get("Link Shopee") or orig_url).strip()
                        if not zalo_link or zalo_link in seen_links:
                            continue
                        seen_links.add(zalo_link)
                        
                        p_name = (row.get("Tên sản phẩm") or row.get("Product Name") or "").strip()
                        if not p_name or len(p_name) < 5:
                            if orig_url:
                                try:
                                    p_path = urllib.parse.urlparse(orig_url).path.strip('/')
                                    slug = p_path.split('-i.')[0] if '-i.' in p_path else p_path.split('/')[-1]
                                    slug_clean = urllib.parse.unquote(slug).replace('-', ' ').strip()
                                    if len(slug_clean) > 5 and not slug_clean.startswith('product'):
                                        p_name = slug_clean
                                except Exception:
                                    pass
                        if not p_name or len(p_name) < 4:
                            p_name = f"Sản phẩm tiện ích {len(products)+1}"
                            
                        products.append({
                            "orig_url": orig_url,
                            "zalo_link": zalo_link,
                            "title": p_name[:120],
                            "folder": folder,
                            "video_path": video_path,
                            "index": len(products) + 1
                        })
                        if len(products) >= max_prods:
                            break
            else:
                # Case B: Không có Sub_id1 hoặc Format B (Link Shopee / Liên kết)
                name_col = "Tên sản phẩm" if "Tên sản phẩm" in first_row else ("Product Name" if "Product Name" in first_row else None)

                for row in reader:
                    raw_link = (row.get("Liên kết chuyển đổi") or row.get("Link Shopee") or row.get("Liên kết gốc") or row.get("Link") or row.get("Liên kết") or "").strip()
                    if not raw_link:
                        for v in row.values():
                            if isinstance(v, str) and v.strip().startswith("http"):
                                raw_link = v.strip()
                                break
                    if not raw_link or raw_link in seen_links:
                        continue
                    if "shopee" not in raw_link.lower() and not raw_link.startswith("http"):
                        continue
                    seen_links.add(raw_link)
                    
                    orig_url = (row.get("Liên kết gốc") or raw_link).strip()
                    p_name = (row.get(name_col) or "").strip() if name_col else ""
                    
                    # Ưu tiên bóc tách tên sản phẩm từ URL gốc nếu có hoặc loại bỏ slug
                    if not p_name or not is_valid_title(p_name):
                        if orig_url:
                            try:
                                p_path = urllib.parse.urlparse(orig_url).path.strip('/')
                                slug = p_path.split('-i.')[0] if '-i.' in p_path else p_path.split('/')[-1]
                                slug_clean = urllib.parse.unquote(slug).replace('-', ' ').strip()
                                if len(slug_clean) > 5 and not slug_clean.startswith('product') and ' ' in slug_clean:
                                    p_name = slug_clean
                            except Exception:
                                pass

                    if not p_name or not is_valid_title(p_name):
                        v_base = os.path.splitext(os.path.basename(video_path))[0]
                        if not v_base.isdigit() and len(v_base) > 4:
                            p_name = v_base.replace('_', ' ').replace('-', ' ').title()
                        else:
                            p_name = f"Sản phẩm gia dụng tiện ích {len(products)+1}"
                        
                    products.append({
                        "orig_url": orig_url,
                        "zalo_link": raw_link,
                        "title": p_name[:120],
                        "folder": folder,
                        "video_path": video_path,
                        "index": len(products) + 1
                    })
                    if len(products) >= max_prods:
                        break
    except Exception as e:
        print(f"      ⚠️ Lỗi đọc CSV {csv_path}: {e}")
        
    return products


async def fetch_shopee_hd_via_cdp(cdp_port: int, shopee_url: str, out_path: str, log_fn=print) -> bool:
    """Tải ảnh HD sản phẩm bằng cách mở link Shopee trên AdsPower profile."""
    if not shopee_url or not cdp_port:
        return False
    try:
        encoded_url = urllib.request.quote(shopee_url, safe=':/?=&')
        req = urllib.request.Request(f"http://127.0.0.1:{cdp_port}/json/new?{encoded_url}", method="PUT")
        tab = json.loads(urllib.request.urlopen(req, timeout=5).read())
        tab_id = tab.get("id")
        ws_url = tab.get("webSocketDebuggerUrl")
        if not ws_url or not tab_id:
            return False

        try:
            async with websockets.connect(ws_url, max_size=25*1024*1024, ping_interval=None, ping_timeout=None) as ws:
                js = """
                (() => {
                    const imgs = Array.from(document.querySelectorAll('img'))
                        .map(i => i.src)
                        .filter(s => s && s.includes('susercontent.com') && !s.includes('overlay') && !s.includes('frame') && !s.includes('icon') && !s.includes('mukloys8urrbd2') && !s.includes('avatar'))
                        .map(s => s.replace(/_tn$/, '').replace(/_tn\\?.*$/, '').replace(/@.*$/, ''));
                    return Array.from(new Set(imgs));
                })()
                """
                chosen_img = ""
                for _ in range(12):
                    await asyncio.sleep(0.7)
                    await ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": js, "returnByValue": True}}))
                    res = json.loads(await ws.recv())
                    imgs = res.get("result", {}).get("result", {}).get("value", [])
                    if imgs:
                        chosen_img = imgs[0]
                        break

                if chosen_img:
                    req_dl = urllib.request.Request(chosen_img, headers={'User-Agent': 'Mozilla/5.0'})
                    os.makedirs(os.path.dirname(out_path), exist_ok=True)
                    with urllib.request.urlopen(req_dl, timeout=12) as resp, open(out_path, 'wb') as f:
                        f.write(resp.read())
                    if os.path.exists(out_path) and os.path.getsize(out_path) > 5000:
                        log_fn(f"      📸 Tải thành công ảnh HD Shopee trực tiếp: {os.path.basename(out_path)} ({os.path.getsize(out_path)} bytes)")
                        return True
        finally:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/close/{tab_id}", timeout=3).read()
            except Exception:
                pass
    except Exception as e:
        log_fn(f"      ⚠️ Lỗi tải ảnh Shopee qua link: {e}")
    return False


async def search_shopee_image_via_cdp(cdp_port: int, keyword: str, out_path: str, log_fn=print) -> bool:
    """Nếu link Shopee hỏng/hết hạn, tìm kiếm theo tên sản phẩm trên Shopee để lấy ảnh thật."""
    if not keyword or not cdp_port:
        return False
    try:
        clean_kw = re.sub(r'[\?!#🤔🔥⚠️❌🩴]', '', keyword).strip()
        encoded = urllib.request.quote(clean_kw)
        req = urllib.request.Request(f"http://127.0.0.1:{cdp_port}/json/new?https://shopee.vn/search?keyword={encoded}", method="PUT")
        tab = json.loads(urllib.request.urlopen(req, timeout=5).read())
        tab_id = tab.get("id")
        ws_url = tab.get("webSocketDebuggerUrl")
        if not ws_url or not tab_id:
            return False

        try:
            async with websockets.connect(ws_url, max_size=25*1024*1024, ping_interval=None, ping_timeout=None) as ws:
                js = """
                (() => {
                    const imgs = Array.from(document.querySelectorAll('img'))
                        .map(i => i.src)
                        .filter(s => s && s.includes('susercontent.com') && !s.includes('overlay') && !s.includes('frame') && !s.includes('icon') && !s.includes('mukloys8urrbd2') && !s.includes('avatar'))
                        .map(s => s.replace(/_tn$/, '').replace(/_tn\\?.*$/, '').replace(/@.*$/, ''));
                    return Array.from(new Set(imgs));
                })()
                """
                chosen_img = ""
                for _ in range(12):
                    await asyncio.sleep(0.7)
                    await ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": js, "returnByValue": True}}))
                    res = json.loads(await ws.recv())
                    imgs = res.get("result", {}).get("result", {}).get("value", [])
                    if imgs:
                        chosen_img = imgs[0]
                        break

                if chosen_img:
                    req_dl = urllib.request.Request(chosen_img, headers={'User-Agent': 'Mozilla/5.0'})
                    os.makedirs(os.path.dirname(out_path), exist_ok=True)
                    with urllib.request.urlopen(req_dl, timeout=12) as resp, open(out_path, 'wb') as f:
                        f.write(resp.read())
                    if os.path.exists(out_path) and os.path.getsize(out_path) > 5000:
                        log_fn(f"      📸 Tải thành công ảnh Shopee từ tìm kiếm từ khóa '{clean_kw[:25]}': {os.path.basename(out_path)}")
                        return True
        finally:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/close/{tab_id}", timeout=3).read()
            except Exception:
                pass
    except Exception as e:
        log_fn(f"      ⚠️ Lỗi tìm ảnh Shopee qua từ khóa: {e}")
    return False


async def ensure_shopee_hd_image(prod: Dict[str, str], cdp_port: Optional[int] = None, log_fn=print) -> str:
    """
    ƯU TIÊN 1: Lấy ảnh Shopee có sẵn trong thư mục sản phẩm (product_{idx}_*.jpg, product_{idx}.jpg).
    ƯU TIÊN 2: Tải trực tiếp từ URL Shopee bằng AdsPower CDP.
    ƯU TIÊN 3: Tìm kiếm theo tên sản phẩm trên Shopee bằng AdsPower CDP.
    TUYỆT ĐỐI KHÔNG trích xuất frame từ video làm ảnh sản phẩm.
    """
    folder = prod.get("folder") or ""
    idx = prod.get("index", 1)
    orig_url = prod.get("orig_url") or prod.get("zalo_link") or ""
    prod_title = prod.get("title") or ""

    # 1. Tìm ảnh Shopee có sẵn trong thư mục
    if os.path.exists(folder):
        candidates = []
        for f in os.listdir(folder):
            fl = f.lower()
            if fl.endswith(('.jpg', '.jpeg', '.png', '.webp')):
                if fl.endswith('_hd.jpg'):  # Bỏ qua các file _hd.jpg từng bị ffmpeg sinh ra
                    continue
                # Ưu tiên theo tên file
                if f.startswith(f"product_{idx}_") or f == f"product_{idx}.jpg" or f == f"product_{idx}.png":
                    candidates.append((1, os.path.join(folder, f)))
                elif f.startswith(f"shopee_product_{idx}"):
                    candidates.append((2, os.path.join(folder, f)))
                elif f.startswith("product_") and not fl.endswith('_hd.jpg'):
                    candidates.append((3, os.path.join(folder, f)))

        candidates.sort(key=lambda x: x[0])
        for _, img_path in candidates:
            if os.path.exists(img_path) and os.path.getsize(img_path) > 3000:
                log_fn(f"      📸 Sử dụng ảnh Shopee chuẩn có sẵn trong thư mục: {os.path.basename(img_path)}")
                return img_path

    # 2. Tải trực tiếp qua Shopee URL bằng AdsPower CDP
    target_img = os.path.join(folder, f"product_{idx}_shopee.jpg")
    if cdp_port and orig_url:
        ok = await fetch_shopee_hd_via_cdp(cdp_port, orig_url, target_img, log_fn=log_fn)
        if ok and os.path.exists(target_img):
            return target_img

    # 3. Tìm kiếm tên sản phẩm trên Shopee qua AdsPower CDP
    if cdp_port and prod_title:
        ok_search = await search_shopee_image_via_cdp(cdp_port, prod_title, target_img, log_fn=log_fn)
        if ok_search and os.path.exists(target_img):
            return target_img

    return ""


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
    t = re.sub(r'#\w+', '', title).strip()
    t = re.sub(r'\b(?=[a-zA-Z0-9]*[A-Z])(?=[a-zA-Z0-9]*[0-9])[a-zA-Z0-9]{8,15}\b', '', t)
    # Loại bỏ tiền tố đánh số dạng 008_ hoặc 014_ ở đầu tiêu đề
    t = re.sub(r'^\d+[\s_-]+', '', t).strip()
    # Thay thế dấu gạch dưới thành khoảng trắng
    t = t.replace('_', ' ')
    t = re.sub(r'\s+', ' ', t).strip()
    return t


def find_metadata_for_video(video_path: str, folder_name: str, csv_path: str, default_tags: List[str]) -> (str, List[str]):
    """Tìm tiêu đề SEO và hashtag từ upload_tasks_history.json, metadata.json, CSV hoặc tên thư mục."""
    norm_vpath = os.path.normpath(video_path).lower()
    fdir = os.path.dirname(video_path)
    sub = os.path.basename(fdir)
    dot = os.path.basename(os.path.dirname(fdir))

    channel_kw = ""
    for ch in ["nói thật dùng thật", "dùng rồi mới nói", "review thật việc thật"]:
        if ch in norm_vpath:
            channel_kw = ch
            break

    # 1. Tra cứu upload_tasks_history.json (Ưu tiên cao nhất)
    history_path = os.path.join(AFFILIATE_ROOT, "post1", "POST", "config", "upload_tasks_history.json")
    if os.path.exists(history_path):
        try:
            with open(history_path, "r", encoding="utf-8") as f:
                history = json.load(f)
            target_key_win = f"{dot}\\{sub}\\".lower()
            target_key_unix = f"{dot}/{sub}/".lower()
            for tid, t in history.items():
                vp = os.path.normpath(t.get("video_path") or "").lower()
                if (not channel_kw or channel_kw in vp) and (target_key_win in vp or target_key_unix in vp or (len(sub) > 4 and sub.lower() in vp)):
                    params = t.get("params") or {}
                    cand_title = t.get("title") or params.get("title")
                    if cand_title and is_valid_title(cand_title):
                        c_tags = t.get("youtube_tags") or params.get("youtube_tags") or t.get("tags") or []
                        clean_tags = []
                        generic_tags = {'shorts', 'reels', 'viral', 'trending', 'tiktok', 'fyp', 'xuhuong', 'video'}
                        if isinstance(c_tags, list):
                            for tag in c_tags:
                                t_str = str(tag).strip().lstrip('#')
                                if t_str and t_str.lower() not in generic_tags:
                                    tag_h = '#' + t_str
                                    if len(clean_tags) < 4 and tag_h.lower() not in [x.lower() for x in clean_tags]:
                                        clean_tags.append(tag_h)
                        for dt in default_tags:
                            dt_h = '#' + dt.strip().lstrip('#')
                            if len(clean_tags) < 4 and dt_h.lower() not in [x.lower() for x in clean_tags]:
                                clean_tags.append(dt_h)
                        return clean_video_title(cand_title), clean_tags
        except Exception:
            pass

    # 2. Tra cứu metadata.json cùng thư mục
    meta_json = os.path.join(fdir, "metadata.json")
    if os.path.exists(meta_json):
        try:
            with open(meta_json, "r", encoding="utf-8") as f:
                mdata = json.load(f)
            title = mdata.get("title")
            tags = mdata.get("tags") or []
            if title and is_valid_title(title):
                clean_tags = ['#' + str(t).strip().lstrip('#') for t in tags[:4] if str(t).strip()] or ['#' + t for t in default_tags[:4]]
                return clean_video_title(title), clean_tags
        except Exception:
            pass

    # 3. Tra cứu từ file CSV (cột 'Tên sản phẩm')
    if csv_path and os.path.exists(csv_path):
        try:
            with open(csv_path, "r", encoding="utf-8-sig", errors="replace") as f:
                reader = list(csv.DictReader(f))
                if reader:
                    name = (reader[0].get("Tên sản phẩm") or reader[0].get("Product Name") or "").strip()
                    if is_valid_title(name):
                        clean_tags = ['#' + t for t in default_tags[:4]]
                        return clean_video_title(name), clean_tags
        except Exception:
            pass

    # 4. Text files trong thư mục
    for tf in os.listdir(fdir):
        if tf.endswith('.txt'):
            try:
                lines = open(os.path.join(fdir, tf), encoding='utf-8', errors='ignore').read().strip().split('\n')
                for l in lines:
                    l = l.strip()
                    if is_valid_title(l):
                        clean_tags = ['#' + t for t in default_tags[:4]]
                        return clean_video_title(l), clean_tags
            except Exception:
                pass

    # 5. Tên file video nếu có ý nghĩa
    v_base = os.path.splitext(os.path.basename(video_path))[0]
    if v_base and not v_base.isdigit() and len(v_base) > 3:
        clean_vname = re.sub(r'^\d+[\s_-]*', '', v_base).strip()
        clean_vname = clean_vname.replace("_", " ").replace("-", " ").strip().title()
        title = f"{clean_vname} - Review Chi Tiết Chất Lượng Thực Tế 🔥"
        clean_tags = ['#' + t for t in default_tags[:4]]
        return title, clean_tags

    # 6. Fallback từ tên thư mục
    clean_name = re.sub(r'^\d+[\s_-]*', '', folder_name).strip()
    if not clean_name.isdigit() and len(clean_name) > 3:
        clean_name = clean_name.replace("_", " ").replace("-", " ").strip().title()
        title = f"{clean_name} - Review Chi Tiết Chất Lượng Thực Tế 🔥"
    else:
        title = f"Review Sản Phẩm Tiện Ích Đời Sống {dot} - Món {sub} 🔥"
    clean_tags = ['#' + t for t in default_tags[:4]]
    return title, clean_tags


def calculate_schedule_slots(start_from_dt: Optional[datetime.datetime], count: int = 20) -> List[Dict[str, str]]:
    """Tính toán lịch hẹn giờ (4 khung giờ mỗi ngày: 08:00, 12:00, 18:00, 21:00)."""
    now = datetime.datetime.now()
    if start_from_dt and start_from_dt > now:
        cur_dt = start_from_dt
        cur_slot_idx = None
        for idx, (h, m) in enumerate(TIME_SLOTS):
            if cur_dt.hour == h and cur_dt.minute == m:
                cur_slot_idx = idx
                break
        if cur_slot_idx is not None:
            cur_slot_idx += 1
            if cur_slot_idx >= len(TIME_SLOTS):
                cur_slot_idx = 0
                cur_date = cur_dt.date() + datetime.timedelta(days=1)
            else:
                cur_date = cur_dt.date()
        else:
            cur_date = cur_dt.date() + datetime.timedelta(days=1)
            cur_slot_idx = 0
    else:
        # Bắt đầu từ ngày hôm nay (khung giờ tiếp theo sau ít nhất 60 phút)
        today = now.date()
        cur_slot_idx = None
        for idx, (h, m) in enumerate(TIME_SLOTS):
            slot_time = datetime.datetime.combine(today, datetime.time(h, m))
            if slot_time >= now + datetime.timedelta(minutes=60):
                cur_slot_idx = idx
                cur_date = today
                break
        if cur_slot_idx is None:
            cur_date = today + datetime.timedelta(days=1)
            cur_slot_idx = 0

    slots = []
    for _ in range(count):
        h, m = TIME_SLOTS[cur_slot_idx]
        dt = datetime.datetime.combine(cur_date, datetime.time(h, m))
        slots.append({
            "date_str": dt.strftime("%Y-%m-%d"),
            "hour": f"{h:02d}",
            "minute": f"{m:02d}",
            "display": dt.strftime("%d/%m/%Y %H:%M")
        })
        cur_slot_idx += 1
        if cur_slot_idx >= len(TIME_SLOTS):
            cur_slot_idx = 0
            cur_date += datetime.timedelta(days=1)
    return slots


class ZaloChannelScheduler:
    """Quản lý tiến trình hẹn giờ Zalo cho một kênh cụ thể."""
    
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
        self._lock = threading.Lock()

    def log(self, msg: str):
        print(f"[{self.brand_key}] {msg}", flush=True)
        with self._lock:
            self.logs.append(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {msg}")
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
                "logs": self.logs[-20:]
            }

    def start(self, count: int = 20) -> Dict[str, Any]:
        with self._lock:
            if self.status in ["RUNNING", "STOPPING"]:
                return {"success": False, "message": "Tiến trình hẹn giờ đang chạy!"}
            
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
        return {"success": True, "message": f"Bắt đầu lên lịch {count} video Zalo cho {self.cfg.get('name')}"}

    def cancel(self) -> Dict[str, Any]:
        with self._lock:
            if self.status != "RUNNING":
                return {"success": False, "message": "Không có tiến trình nào đang chạy để hủy."}
            self.cancel_requested = True
            self.status = "STOPPING"
            self.current_step = "Đang dừng tiến trình theo yêu cầu..."
            self.message = "Đang dừng..."
        self.log("🛑 Nhận được yêu cầu HỦY từ người dùng. Đang dừng an toàn...")
        return {"success": True, "message": "Đã gửi lệnh hủy tiến trình hẹn giờ."}

    def _run_worker(self, count: int):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._async_scheduler(count))
        except Exception as e:
            self.log(f"❌ Lỗi ngoại lệ trong worker: {e}")
            with self._lock:
                self.status = "ERROR"
                self.message = f"Lỗi: {str(e)}"
        finally:
            loop.close()

    async def _async_scheduler(self, count: int):
        brand_key = self.brand_key
        cfg = self.cfg
        adspower_id = cfg["adspower_id"]
        progress_file = cfg["progress_file"]
        plan_file = cfg["plan_file"]
        default_tags = cfg["default_tags"]

        self.log(f"🚀 Bắt đầu tiến trình hẹn giờ Zalo cho '{cfg['name']}' (AdsPower: {adspower_id})")

        # 1. Đọc tiến trình đã đăng trước đó
        progress = {}
        if os.path.exists(progress_file):
            try:
                with open(progress_file, "r", encoding="utf-8") as f:
                    progress = json.load(f)
            except Exception:
                progress = {}

        # 2. Quét danh sách video trong 'video đã đăng'
        root_dir = get_video_da_dang_root(brand_key)
        if not root_dir or not os.path.exists(root_dir):
            with self._lock:
                self.status = "ERROR"
                self.message = f"Không tìm thấy thư mục 'video đã đăng' của kênh {brand_key}"
            self.log(f"❌ Thư mục không tồn tại: {root_dir}")
            return

        self.log(f"📂 Quét thư mục: {root_dir}")
        def get_natural_num(s):
            n = re.findall(r'\d+', s)
            return int(n[0]) if n else 999

        # Tải danh sách video đã đăng thực tế trên Zalo để đối soát loại bỏ
        zalo_scraped_titles = []
        zalo_scraped_file = os.path.join(AFFILIATE_ROOT, "post1", "scratch", "zalo_all_scraped_videos.json")
        if os.path.exists(zalo_scraped_file):
            try:
                with open(zalo_scraped_file, "r", encoding="utf-8") as zf:
                    z_data = json.load(zf)
                    for zd in z_data:
                        lines = zd.get("lines", [])
                        for l in lines:
                            if any(h in l for h in ['#', '!', '?', 'Đừng', 'Sự Thật', 'Review', 'Test', 'Khám Phá', 'Cực Tiện', 'Cân', 'Củ Sạc', 'Gọn Gàng', 'Miếng Lót', 'Máy sấy', 'Đánh Giá', 'Giá Đỡ', 'Lược', 'Bình Cặn', 'Áo', 'Dây']):
                                zalo_scraped_titles.append(l.lower())
                                break
            except Exception as ez:
                self.log(f"⚠️ Lỗi đọc zalo_all_scraped_videos: {ez}")

        skip_dots = set(cfg.get("skip_dots", []))
        dots = sorted([d for d in os.listdir(root_dir) if os.path.isdir(os.path.join(root_dir, d))], key=get_natural_num)

        candidate_videos = []
        for dot in dots:
            if dot in skip_dots:
                continue
            dot_path = os.path.join(root_dir, dot)
            subs = sorted([s for s in os.listdir(dot_path) if os.path.isdir(os.path.join(dot_path, s))], key=get_natural_num)
            for sub in subs:
                if "reup" in sub.lower() or "reup" in dot.lower():
                    continue

                item_key = f"{dot}_{sub}"
                if progress.get(item_key) == "SUCCESS":
                    continue

                sub_path = os.path.join(dot_path, sub)
                mp4s = [f for f in os.listdir(sub_path) if f.lower().endswith(".mp4") and "reup" not in f.lower() and not f.startswith("._")]
                if not mp4s:
                    continue
                # Ưu tiên _zalo.mp4 nếu có
                zalo_mp4 = next((f for f in mp4s if "_zalo.mp4" in f.lower()), None)
                chosen_mp4 = zalo_mp4 or mp4s[0]
                video_file = os.path.join(sub_path, chosen_mp4)

                csvs = [f for f in os.listdir(sub_path) if f.lower().endswith(".csv")]
                if not csvs:
                    continue
                csv_file = os.path.join(sub_path, csvs[0])

                # Đọc tên sản phẩm từ CSV để đối soát trùng Zalo
                csv_prod_name = ""
                try:
                    lines = open(csv_file, encoding="utf-8-sig", errors="replace").readlines()
                    if len(lines) > 1:
                        cols = lines[1].split(',')
                        if len(cols) >= 9:
                            csv_prod_name = cols[8].strip()
                except Exception:
                    pass

                # Đối soát với danh sách video đã đăng thực tế trên Zalo
                is_duplicate = False
                clean_sub = re.sub(r'[^\w\s]', '', sub.lower()).strip()
                clean_prod = re.sub(r'[^\w\s]', '', csv_prod_name.lower()).strip()
                
                for zt in zalo_scraped_titles:
                    if len(clean_sub) > 6 and clean_sub in zt:
                        is_duplicate = True
                        break
                    if clean_prod and len(clean_prod) > 6 and clean_prod in zt:
                        is_duplicate = True
                        break
                    words_sub = [w for w in clean_sub.split() if len(w) > 3]
                    if len(words_sub) >= 3 and sum(1 for w in words_sub if w in zt) >= len(words_sub) * 0.7:
                        is_duplicate = True
                        break

                if is_duplicate:
                    continue

                candidate_videos.append({
                    "dot": dot,
                    "folder": sub,
                    "item_key": item_key,
                    "video_path": video_file,
                    "csv_path": csv_file,
                    "product_name": csv_prod_name
                })

                if len(candidate_videos) >= count:
                    break
            if len(candidate_videos) >= count:
                break

        if not candidate_videos:
            with self._lock:
                self.status = "COMPLETED"
                self.message = "Không còn video nào chưa lên lịch Zalo trong 'video đã đăng'!"
            self.log("ℹ️ Đã hẹn giờ hết tất cả video trong thư mục. Không còn video mới.")
            return

        # Lấy tối đa `count` video
        selected_videos = candidate_videos[:count]
        with self._lock:
            self.total = len(selected_videos)
        self.log(f"📋 Chọn được {len(selected_videos)} video để lên lịch hẹn giờ.")

        # 3. Tính toán các khung giờ tiếp theo
        last_dt = None
        if os.path.exists(plan_file):
            try:
                with open(plan_file, "r", encoding="utf-8") as f:
                    old_plan = json.load(f)
                if old_plan:
                    for p in reversed(old_plan):
                        try:
                            sdt = datetime.datetime.strptime(f"{p['schedule_date']} {p['schedule_hour']}:{p['schedule_minute']}", "%Y-%m-%d %H:%M")
                            if last_dt is None or sdt > last_dt:
                                last_dt = sdt
                        except Exception:
                            pass
            except Exception:
                pass

        slots = calculate_schedule_slots(last_dt, len(selected_videos))
        for idx, item in enumerate(selected_videos):
            slot = slots[idx]
            item["order"] = idx + 1
            item["schedule_date"] = slot["date_str"]
            item["schedule_hour"] = slot["hour"]
            item["schedule_minute"] = slot["minute"]
            item["schedule_display"] = slot["display"]

        # 4. Phân luồng: Trình duyệt native (Chrome/Safari/Edge) hoặc CDP AdsPower
        if self.cancel_requested:
            with self._lock:
                self.status = "CANCELLED"
                self.message = "Đã dừng trước khi kết nối trình duyệt."
            return

        native_browser = CHANNEL_NATIVE_BROWSERS.get(self.brand_key) if sys.platform == "darwin" else None
        if native_browser:
            self.log(f"🌐 Kênh '{self.brand_key}' -> Chạy tự động bằng trình duyệt native '{native_browser}' (Chạy ngầm hoàn toàn, không chiếm màn hình Chrome)...")
            for i, item in enumerate(selected_videos, 1):
                if self.cancel_requested:
                    self.log(f"🛑 Đã nhận lệnh HỦY trước video {i}/{len(selected_videos)}. Dừng ngay!")
                    with self._lock:
                        self.status = "CANCELLED"
                        self.message = f"Đã dừng tại video {i-1}/{len(selected_videos)}"
                    return

                with self._lock:
                    self.current_idx = i
                    self.current_video = item["folder"]
                    self.current_step = f"Đang chuẩn bị sản phẩm cho video [{i}/{len(selected_videos)}]..."
                    self.message = f"Đang lên lịch video {i}/{len(selected_videos)}: {item['folder']}"

                self.log(f"\n🎬 [{i}/{len(selected_videos)}] {item['dot']} / {item['folder']}")
                self.log(f"   📅 Lịch đăng: {item['schedule_display']}")

                csv_path = item["csv_path"]
                v_path = item["video_path"]
                title, tags = find_metadata_for_video(v_path, item["folder"], csv_path, default_tags)
                item["title"] = title
                item["tags"] = tags
                self.log(f"   📝 Tiêu đề: {title[:65]}...")

                products = extract_products_unified(csv_path, v_path)
                for p in products:
                    if p.get("title", "").startswith("Sản phẩm gia dụng tiện ích") and title:
                        p["title"] = clean_video_title(title)[:120]

                self.log(f"   📦 Có {len(products)} sản phẩm hợp lệ trong CSV.")
                sched_time_str = f"{item['schedule_date']} {item['schedule_hour']:02d}:{item['schedule_minute']:02d}"

                with self._lock:
                    self.current_step = f"Đang tải video & hẹn giờ ({item['schedule_display']})..."

                res = upload_zalo_native_browser(
                    video_path=v_path,
                    title=title,
                    caption="",
                    tags=tags,
                    brand_key=self.brand_key,
                    browser_name=native_browser,
                    log_cb=self.log,
                    auto_publish=True,
                    schedule_time=sched_time_str,
                    products=products
                )

                if res.get("success"):
                    progress[item["item_key"]] = "SUCCESS"
                    try:
                        with open(progress_file, "w", encoding="utf-8") as pf:
                            json.dump(progress, pf, ensure_ascii=False, indent=2)
                    except Exception as pe:
                        self.log(f"   ⚠️ Lỗi lưu progress: {pe}")
                    
                    try:
                        current_plan = []
                        if os.path.exists(plan_file):
                            with open(plan_file, "r", encoding="utf-8") as f:
                                current_plan = json.load(f)
                        current_plan.append(item)
                        with open(plan_file, "w", encoding="utf-8") as f:
                            json.dump(current_plan, f, ensure_ascii=False, indent=2)
                    except Exception:
                        pass

                    self.log(f"   ✅ HOÀN TẤT HẸN GIỜ: {item['folder']} -> {item['schedule_display']}")
                else:
                    self.log(f"   ❌ Hẹn giờ thất bại: {item['folder']} - {res.get('error')}")

                # Nghỉ ngắn giữa các video
                for _ in range(3):
                    if self.cancel_requested:
                        break
                    await asyncio.sleep(1.0)

            with self._lock:
                self.status = "COMPLETED"
                self.current_step = "Đã hoàn tất tất cả video!"
                self.message = f"Đã hoàn thành hẹn giờ {len(selected_videos)}/{len(selected_videos)} video Zalo!"
            return

        # 4. Kết nối CDP của AdsPower (Fallback)
        with self._lock:
            self.current_step = f"Đang kết nối AdsPower profile {adspower_id}..."
        cdp_port = get_adspower_cdp_port(adspower_id, log_cb=self.log)
        if not cdp_port:
            with self._lock:
                self.status = "ERROR"
                self.message = f"Không tìm thấy cổng CDP của AdsPower Profile: {adspower_id}. Hãy mở AdsPower!"
            self.log(f"❌ Không tìm thấy cổng CDP profile: {adspower_id}")
            return

        self.log(f"📌 Profile {adspower_id} kết nối thành công qua CDP port {cdp_port}")

        try:
            for i, item in enumerate(selected_videos, 1):
                if self.cancel_requested:
                    self.log(f"🛑 Đã nhận lệnh HỦY trước video {i}/{len(selected_videos)}. Dừng ngay!")
                    with self._lock:
                        self.status = "CANCELLED"
                        self.message = f"Đã dừng tại video {i-1}/{len(selected_videos)}"
                    return

                with self._lock:
                    self.current_idx = i
                    self.current_video = item["folder"]
                    self.current_step = f"Đang chuẩn bị sản phẩm cho video [{i}/{len(selected_videos)}]..."
                    self.message = f"Đang lên lịch video {i}/{len(selected_videos)}: {item['folder']}"

                self.log(f"\n🎬 [{i}/{len(selected_videos)}] {item['dot']} / {item['folder']}")
                self.log(f"   📅 Lịch đăng: {item['schedule_display']}")

                # Bước A: Lấy Title & Tags chuẩn SEO trước
                csv_path = item["csv_path"]
                v_path = item["video_path"]
                title, tags = find_metadata_for_video(v_path, item["folder"], csv_path, default_tags)
                item["title"] = title
                item["tags"] = tags
                self.log(f"   📝 Tiêu đề: {title[:65]}...")

                # Bước B: Lấy danh sách sản phẩm & ảnh HD (chạy trước khi kết nối WebSocket)
                products = extract_products_unified(csv_path, v_path)
                for p in products:
                    if p.get("title", "").startswith("Sản phẩm gia dụng tiện ích") and title:
                        clean_p_title = clean_video_title(title)
                        p["title"] = clean_p_title[:120]

                self.log(f"   📦 Có {len(products)} sản phẩm hợp lệ trong CSV.")

                for p in products:
                    if self.cancel_requested:
                        raise asyncio.CancelledError()
                    p["image_path"] = await ensure_shopee_hd_image(p, cdp_port=cdp_port, log_fn=self.log)

                # Chuẩn bị 2 tab với WebSocket riêng từng video (tắt ping timeout hoàn toàn)
                tab_sp = get_or_create_page(cdp_port, "trang-thong-tin", "https://video.zalo.me/creator/trang-thong-tin")
                tab_vid = get_or_create_page(cdp_port, "creator/video", "https://video.zalo.me/creator/video")

                async with websockets.connect(tab_sp["webSocketDebuggerUrl"], max_size=25*1024*1024, ping_interval=None, ping_timeout=None) as ws_sp, \
                           websockets.connect(tab_vid["webSocketDebuggerUrl"], max_size=25*1024*1024, ping_interval=None, ping_timeout=None) as ws_vid:
                    c_sp = CDPClient(ws_sp)
                    c_vid = CDPClient(ws_vid)
                    await asyncio.sleep(0.5)

                    # Bước C: Đồng bộ sản phẩm vào Zalo Shop
                    if self.cancel_requested:
                        raise asyncio.CancelledError()
                    with self._lock:
                        self.current_step = f"Đang đồng bộ {len(products)} sản phẩm vào Zalo Shop..."
                    await self._sync_products_to_shop(c_sp, products)

                    # Bước D: Tải video, gắn nhãn sản phẩm, tắt AI, hẹn giờ
                    if self.cancel_requested:
                        raise asyncio.CancelledError()
                    with self._lock:
                        self.current_step = f"Đang tải video & hẹn giờ ({item['schedule_display']})..."
                    
                    success = await self._schedule_video_on_zalo(
                        c_vid=c_vid,
                        video_path=v_path,
                        title=title,
                        tags=tags,
                        products=products,
                        schedule_date=item["schedule_date"],
                        schedule_hour=item["schedule_hour"],
                        schedule_minute=item["schedule_minute"]
                    )

                    if success:
                        progress[item["item_key"]] = "SUCCESS"
                        try:
                            with open(progress_file, "w", encoding="utf-8") as pf:
                                json.dump(progress, pf, ensure_ascii=False, indent=2)
                        except Exception as pe:
                            self.log(f"   ⚠️ Lỗi lưu progress: {pe}")
                        
                        # Cập nhật plan file
                        try:
                            current_plan = []
                            if os.path.exists(plan_file):
                                with open(plan_file, "r", encoding="utf-8") as f:
                                    current_plan = json.load(f)
                            current_plan.append(item)
                            with open(plan_file, "w", encoding="utf-8") as f:
                                json.dump(current_plan, f, ensure_ascii=False, indent=2)
                        except Exception:
                            pass

                        self.log(f"   ✅ HOÀN TẤT HẸN GIỜ: {item['folder']} -> {item['schedule_display']}")
                    else:
                        self.log(f"   ❌ Hẹn giờ thất bại: {item['folder']}")

                # Nghỉ ngắn giữa các video
                for _ in range(3):
                    if self.cancel_requested:
                        raise asyncio.CancelledError()
                    await asyncio.sleep(1.0)

            # Hoàn tất vòng lặp
            with self._lock:
                self.status = "COMPLETED"
                self.current_step = "Đã hoàn tất tất cả video!"
                self.message = f"Đã hoàn thành hẹn giờ {len(selected_videos)}/{len(selected_videos)} video Zalo!"
            self.log(f"🎉 HOÀN THÀNH TOÀN BỘ {len(selected_videos)} VIDEO LÊN ZALO CHO '{cfg['name']}'!")

        except asyncio.CancelledError:
            self.log("🛑 Tiến trình đã dừng theo yêu cầu của người dùng.")
            with self._lock:
                self.status = "CANCELLED"
                self.message = f"Đã hủy tiến trình tại video {self.current_idx}/{self.total}."
        except Exception as e:
            self.log(f"❌ Lỗi trong phiên CDP: {e}")
            with self._lock:
                self.status = "ERROR"
                self.message = f"Lỗi: {str(e)}"

    async def _sync_products_to_shop(self, c_sp: CDPClient, products: List[Dict[str, str]]):
        """Đồng bộ các sản phẩm vào Zalo Shop (trang-thong-tin)."""
        for prod in products:
            if self.cancel_requested:
                raise asyncio.CancelledError()
            p_name = prod["title"].strip()
            z_link = prod["zalo_link"].strip()
            p_img = prod.get("image_path") or ""

            snippet = p_name[:20].strip().lower()
            exists = await c_sp.eval(f"""
            (() => {{
                const rows = Array.from(document.querySelectorAll('tr, .ant-table-row'));
                return rows.some(r => (r.innerText||'').toLowerCase().includes({json.dumps(snippet)}));
            }})()
            """)
            if exists:
                self.log(f"   ℹ️ Sản phẩm '{p_name[:35]}...' đã có trong Zalo Shop.")
                continue

            self.log(f"   ➕ Thêm mới vào Zalo Shop: '{p_name[:35]}...'")
            await c_sp.eval("""
            (() => {
                const btn = Array.from(document.querySelectorAll('button')).find(b => (b.innerText||'').trim() === 'Thêm mới' || (b.innerText||'').includes('Thêm mới'));
                if (btn) btn.click();
            })()
            """)
            
            # Chờ modal Thêm mới mở ra (tối đa 6 giây, retry click nếu cần)
            modal_ready = False
            for attempt in range(12):
                await asyncio.sleep(0.5)
                has_modal = await c_sp.eval("!!document.querySelector('.ant-modal, .ant-modal-content, input[type=\"file\"]')")
                if has_modal:
                    modal_ready = True
                    break
                if attempt in (4, 8):
                    await c_sp.eval("""
                    (() => {
                        const btn = Array.from(document.querySelectorAll('button')).find(b => (b.innerText||'').trim() === 'Thêm mới' || (b.innerText||'').includes('Thêm mới'));
                        if (btn) btn.click();
                    })()
                    """)

            if p_img and os.path.exists(p_img):
                try:
                    await c_sp.set_file(".ant-modal input[type='file'], input[type='file'][accept*='image'], input[type='file']", [p_img], timeout=8.0)
                    await c_sp.eval("""
                    (() => {
                        const inp = document.querySelector(".ant-modal input[type='file'], input[type='file'][accept*='image'], input[type='file']");
                        if (inp) inp.dispatchEvent(new Event('change', { bubbles: true }));
                    })()
                    """)
                    await asyncio.sleep(1.2)
                except Exception as _img_err:
                    self.log(f"   ⚠️ Nạp ảnh sản phẩm lỗi ({_img_err}), tiếp tục điền thông tin...")

            fill_js = f"""
            (() => {{
                function setInput(el, val) {{
                    if (!el) return false;
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    setter.call(el, val);
                    el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                    el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                    return true;
                }}
                const modal = document.querySelector('.ant-modal');
                if (!modal) return false;
                setInput(modal.querySelector('input[name="name"]'), {json.dumps(p_name)});
                
                const radios = Array.from(modal.querySelectorAll('.ant-radio-wrapper'));
                const outRadio = radios.find(r => r.innerText.includes('ngoài nền tảng'));
                if (outRadio && !outRadio.classList.contains('ant-radio-wrapper-checked')) {{
                    outRadio.click();
                }}
                setInput(modal.querySelector('input[name="link"]'), {json.dumps(z_link)});
                return true;
            }})()
            """
            await c_sp.eval(fill_js)
            await asyncio.sleep(0.8)

            await c_sp.eval("""
            (() => {
                const modal = document.querySelector('.ant-modal');
                if (!modal) return;
                const btn = Array.from(modal.querySelectorAll('button')).find(b => (b.innerText||'').includes('Hoàn tất'));
                if (btn) btn.click();
            })()
            """)
            await asyncio.sleep(2.0)
            self.log(f"   ✅ Đã lưu sản phẩm vào Zalo Shop: '{p_name[:35]}...'")

    async def _schedule_video_on_zalo(
        self,
        c_vid: CDPClient,
        video_path: str,
        title: str,
        tags: List[str],
        products: List[Dict[str, str]],
        schedule_date: str,
        schedule_hour: str,
        schedule_minute: str
    ) -> bool:
        """Tải video lên Zalo Creator, gắn sản phẩm, tắt switch AI, hẹn giờ và nhấn Đăng."""
        await asyncio.sleep(0.8)

        # 1. Reset trang sạch
        await c_vid.eval("window.location.href = 'https://video.zalo.me/creator/video'")
        await asyncio.sleep(2.5)

        if self.cancel_requested:
            raise asyncio.CancelledError()

        # Mở giao diện nạp video
        self.log(f"   📤 Mở giao diện nạp video: {os.path.basename(video_path)}...")
        await c_vid.eval("""
        (() => {
            const btn = document.querySelector('button.w-full') || Array.from(document.querySelectorAll('button')).find(b => (b.innerText||'').trim() === 'Đăng video');
            if (btn) btn.click();
        })()
        """)
        await asyncio.sleep(1.5)

        # Nạp file video
        await c_vid.set_file("input[type='file'][accept*='video'], input[name='file']", [video_path])
        await c_vid.eval("""
        (() => {
            const inp = document.querySelector("input[type='file'][accept*='video'], input[name='file']");
            if (inp) inp.dispatchEvent(new Event('change', { bubbles: true }));
        })()
        """)
        await asyncio.sleep(2.0)

        # 2. CHỜ 100% VIDEO UPLOAD XONG
        self.log("   ⏳ Đang chờ video tải lên 100%...")
        for sec in range(120):
            if self.cancel_requested:
                raise asyncio.CancelledError()
            up_match = await c_vid.eval("document.body.innerText.match(/Đang đăng tải\\s*\\d+%/)")
            if up_match:
                if sec % 6 == 0:
                    self.log(f"      {up_match[0]} (đã đợi {sec}s)...")
            else:
                ready = await c_vid.eval("!!document.querySelector('.input-conteneditable, [contenteditable=\"true\"]')")
                if ready and sec >= 3:
                    self.log("      🎉 Video đã upload 100% hoàn tất!")
                    break
            await asyncio.sleep(1.0)

        await asyncio.sleep(1.5)

        # 3. Điền Tiêu đề + tối đa 4 hashtag
        clean_tags = []
        for t in tags[:4]:
            t_clean = t.strip()
            if not t_clean.startswith('#'):
                t_clean = '#' + t_clean
            clean_tags.append(t_clean)
            
        tag_str = " ".join(clean_tags)
        full_content = f"{title.strip()} {tag_str}".strip()
        self.log(f"   ✍️ Điền mô tả: {full_content[:70]}...")

        await c_vid.eval(f"""
        (() => {{
            const el = document.querySelector('.input-conteneditable, [contenteditable=\"true\"]');
            if (el) {{
                el.focus();
                document.execCommand('selectAll', false, null);
                document.execCommand('delete', false, null);
                document.execCommand('insertText', false, {json.dumps(full_content)});
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
            }}
        }})()
        """)
        await asyncio.sleep(1.0)

        # 4. GẮN NHÃN SẢN PHẨM (NẾU CÓ SẢN PHẨM)
        if products and len(products) > 0:
            self.log(f"   🏷️ Đang gắn {len(products)} nhãn sản phẩm vào video...")
            prod_titles = [p["title"][:25].strip() for p in products]
            
            attached_success = False
            for attempt in range(3):
                if self.cancel_requested:
                    raise asyncio.CancelledError()

                # Bước 4.1: Click "Thêm nhãn"
                target_info = await c_vid.eval("""
                (() => {
                    const el = document.querySelector('a.ant-dropdown-trigger');
                    if (!el) return null;
                    el.scrollIntoView({ block: 'center' });
                    const rect = el.getBoundingClientRect();
                    return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
                })()
                """)
                if target_info:
                    await c_vid.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": target_info["x"], "y": target_info["y"]})
                    await asyncio.sleep(0.1)
                    await c_vid.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": target_info["x"], "y": target_info["y"], "button": "left", "clickCount": 1})
                    await asyncio.sleep(0.1)
                    await c_vid.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": target_info["x"], "y": target_info["y"], "button": "left", "clickCount": 1})
                    await asyncio.sleep(0.8)

                # Bước 4.2: Click "Trang sản phẩm" trong menu dropdown
                item_info = await c_vid.eval("""
                (() => {
                    const dd = document.querySelector('.ant-dropdown:not(.ant-dropdown-hidden)');
                    if (!dd) return null;
                    const btns = Array.from(dd.querySelectorAll('button, li, div, span, a')).filter(el => (el.innerText||'').trim() === 'Trang sản phẩm');
                    if (btns.length === 0) return null;
                    const target = btns.find(b => b.tagName === 'BUTTON') || btns[0];
                    const rect = target.getBoundingClientRect();
                    return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
                })()
                """)
                if item_info:
                    await c_vid.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": item_info["x"], "y": item_info["y"]})
                    await asyncio.sleep(0.1)
                    await c_vid.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": item_info["x"], "y": item_info["y"], "button": "left", "clickCount": 1})
                    await asyncio.sleep(0.1)
                    await c_vid.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": item_info["x"], "y": item_info["y"], "button": "left", "clickCount": 1})
                    await asyncio.sleep(1.5)

                # Bước 4.3: Chọn sản phẩm trong modal
                sel_res = await c_vid.eval(f"""
                (() => {{
                    const modal = Array.from(document.querySelectorAll('.ant-modal')).find(m => m.offsetParent !== null && m.innerText.includes('Chọn nội dung trưng bày'));
                    if (!modal) return null;
                    
                    const cards = Array.from(modal.querySelectorAll('div')).filter(d => d.className && typeof d.className === 'string' && d.className.includes('w-[140px]'));
                    const keys = {json.dumps(prod_titles)};
                    let checkedCount = 0;
                    
                    cards.forEach(card => {{
                        const text = (card.innerText || '').normalize('NFC').toLowerCase();
                        const match = keys.some(k => text.includes(k.normalize('NFC').toLowerCase()));
                        const isChecked = !!(card.querySelector('.ant-checkbox-checked') || card.querySelector('input:checked'));
                        if (match) {{
                            if (!isChecked) {{
                                const cb = card.querySelector('.ant-checkbox') || card;
                                cb.click();
                            }}
                            checkedCount++;
                        }} else {{
                            if (isChecked) {{
                                const cb = card.querySelector('.ant-checkbox') || card;
                                cb.click();
                            }}
                        }}
                    }});
                    return {{ modalFound: true, checkedCount }};
                }})()
                """)

                if sel_res and sel_res.get("modalFound"):
                    await asyncio.sleep(0.8)
                    await c_vid.eval("""
                    (() => {
                        const modal = Array.from(document.querySelectorAll('.ant-modal')).find(m => m.offsetParent !== null && m.innerText.includes('Chọn nội dung trưng bày'));
                        if (!modal) return;
                        const btn = Array.from(modal.querySelectorAll('button')).find(b => (b.innerText||'').trim() === 'Chọn');
                        if (btn) btn.click();
                    })()
                    """)
                    await asyncio.sleep(1.8)

                    # Bước 4.4: HARD ASSERTION kiểm tra pill nhãn trên giao diện
                    tag_status = await c_vid.eval("""
                    (() => {
                        const pill = Array.from(document.querySelectorAll('*')).find(e => (e.innerText||'').includes('Trang sản phẩm ('));
                        return pill ? pill.innerText.replace(/\\n+/g, ' ') : null;
                    })()
                    """)
                    if tag_status:
                        self.log(f"      ✅ Đã xác nhận nhãn trên video: {tag_status}")
                        attached_success = True
                        break
                    else:
                        self.log(f"      ⚠️ Lần {attempt+1}: Chưa thấy pill 'Trang sản phẩm (' trên giao diện, thử lại...")
                        await asyncio.sleep(1.0)

            if not attached_success:
                self.log("   ❌ LỖI NGHIÊM TRỌNG: Không thể gắn nhãn sản phẩm lên video! Dừng video này.")
                return False

        # 5. ĐẢM BẢO 'Nội dung do AI tạo' LUÔN LUÔN LÀ OFF 100%
        ai_status = await c_vid.eval("""
        (() => {
            const sw = document.querySelector('.ant-switch');
            if (!sw) return 'no switch';
            const checked = sw.getAttribute('aria-checked');
            if (checked === 'true') {
                sw.click();
                return 'toggled to false';
            }
            return checked;
        })()
        """)
        self.log(f"   🛡️ Trạng thái nút 'Nội dung do AI tạo': {ai_status}")
        await asyncio.sleep(0.5)

        # 6. HẸN GIỜ ĐĂNG VIDEO
        self.log(f"   ⏰ Hẹn giờ đăng: {schedule_date} {schedule_hour}:{schedule_minute}...")
        await c_vid.eval("document.querySelector('input[placeholder=\"Chọn thời điểm\"]').click()")
        await asyncio.sleep(1.0)

        await c_vid.eval(f"""
        (() => {{
            const dd = document.querySelector('.ant-picker-dropdown');
            if (!dd) return;
            
            let dateCell = dd.querySelector('.ant-picker-cell[title=\"{schedule_date}\"]');
            if (!dateCell) {{
                for (let step = 0; step < 12; step++) {{
                    const nextBtn = dd.querySelector('.ant-picker-header-next-btn, button[class*=\"header-next\"]');
                    if (nextBtn) nextBtn.click();
                    dateCell = dd.querySelector('.ant-picker-cell[title=\"{schedule_date}\"]');
                    if (dateCell) break;
                }}
            }}
            if (dateCell) dateCell.click();

            const timeCols = dd.querySelectorAll('.ant-picker-time-panel-column');
            if (timeCols.length >= 2) {{
                const hourCell = Array.from(timeCols[0].querySelectorAll('.ant-picker-time-panel-cell')).find(c => c.innerText.trim() === '{schedule_hour}');
                if (hourCell) {{
                    hourCell.click();
                    hourCell.scrollIntoView({{ block: 'center' }});
                }}
                const minCell = Array.from(timeCols[1].querySelectorAll('.ant-picker-time-panel-cell')).find(c => c.innerText.trim() === '{schedule_minute}');
                if (minCell) {{
                    minCell.click();
                    minCell.scrollIntoView({{ block: 'center' }});
                }}
            }}

            const okBtn = dd.querySelector('.ant-picker-ok button, .ant-picker-footer button, button.ant-btn-primary');
            if (okBtn) okBtn.click();
        }})()
        """)
        await asyncio.sleep(1.5)

        # 7. Nhấn Đăng video (Hẹn giờ)
        self.log("   🚀 Nhấn 'Đăng video'...")
        await c_vid.eval("""
        (() => {
            const submitBtn = document.querySelector('button.bg-color-5.mt-6, button.ant-btn-primary.mt-6');
            if (submitBtn) submitBtn.click();
        })()
        """)

        # Chờ chuyển về bảng video
        for _ in range(35):
            if self.cancel_requested:
                raise asyncio.CancelledError()
            await asyncio.sleep(1.0)
            res = await c_vid.eval("""
            (() => {
                const hasEditor = !!document.querySelector('.input-conteneditable, [contenteditable=\"true\"]');
                const hasTable = !!document.querySelector('table tbody tr');
                const toast = document.querySelector('.ant-message, .ant-notification')?.innerText || '';
                return { hasEditor, hasTable, toast };
            })()
            """)
            if res.get("toast") and "thất bại" in res.get("toast").lower():
                self.log(f"   ❌ Toast lỗi: {res.get('toast')}")
                return False
            if not res.get("hasEditor") and res.get("hasTable"):
                self.log("   🎉 ĐÃ LÊN LỊCH THÀNH CÔNG VỀ BẢNG VIDEO!")
                return True

        self.log("   ⚠️ Không quay về bảng video sau 35 giây.")
        return False


# Global manager registry for singletons per brand
GLOBAL_SCHEDULERS: Dict[str, ZaloChannelScheduler] = {}

def get_zalo_scheduler(brand_key: str) -> ZaloChannelScheduler:
    if brand_key not in GLOBAL_SCHEDULERS:
        GLOBAL_SCHEDULERS[brand_key] = ZaloChannelScheduler(brand_key)
    return GLOBAL_SCHEDULERS[brand_key]
