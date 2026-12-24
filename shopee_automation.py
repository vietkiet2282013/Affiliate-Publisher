# -*- coding: utf-8 -*-
"""
shopee_automation.py
Module tự động hóa:
1. Tìm kiếm sản phẩm phù hợp trên Shopee qua Google Chrome (lọc 1-3 link sản phẩm bán chạy nhất).
2. Tự động tải file Master Excel lên Shopee Affiliate (Chuyển đổi hàng loạt).
3. Tự động chuyển sang Quản lý xuất dữ liệu (export_management), chờ xuất xong và tải file CSV kết quả về đúng folder Master.

Sử dụng phiên làm việc đã đăng nhập sẵn của Google Chrome trên macOS thông qua AppleScript.
"""

import os
import sys
import re
import time
import json
import base64
import shutil
import urllib.parse
import subprocess
from datetime import datetime
from typing import Optional, List, Dict, Any

HOME_DIR = os.path.expanduser("~")
DOWNLOADS_DIR = os.path.join(HOME_DIR, "Downloads")
SCRATCH_DIR = os.path.join(os.path.dirname(__file__), "scratch")
os.makedirs(SCRATCH_DIR, exist_ok=True)


def _wait_chrome_tab_loaded(target_url_match: str, max_wait: float = 14.0, exclude_match: str = "") -> bool:
    """
    Chờ tab Google Chrome khớp URL tải xong (loading = false) TRƯỚC KHI chạy JavaScript.
    Tuyệt đối tránh gọi `execute t javascript` khi tab đang `loading = true` (gây treo 30s trên macOS Chrome!).
    """
    ex_clause = f'and not ((URL of t) contains "{exclude_match}")' if exclude_match else ""
    as_check = "\n".join([
        'tell application "Google Chrome"',
        '    repeat with w in windows',
        '        repeat with t in tabs of w',
        f'            if (URL of t) contains "{target_url_match}" {ex_clause} then',
        '                return (loading of t as text)',
        '            end if',
        '        end repeat',
        '    end repeat',
        '    return "not_found"',
        'end tell',
    ])
    t0 = time.time()
    while time.time() - t0 < max_wait:
        try:
            res = subprocess.run(["osascript", "-e", as_check], capture_output=True, text=True, timeout=6)
            out = (res.stdout or "").strip().lower()
            if out == "false":
                return True
        except Exception:
            pass
        time.sleep(0.6)
    return False


def _run_chrome_js(js_code: str, target_url_match: str, exclude_match: str = "", timeout: int = 15) -> str:
    """
    Thực thi mã JavaScript trên tab Google Chrome phù hợp thông qua file tạm scratch
    để tránh lỗi escape ký tự đặc biệt của AppleScript.
    Kiểm tra `not (loading of t)` trước khi chạy JS để không bao giờ treo AppleScript 30s.
    """
    scratch_file = os.path.join(SCRATCH_DIR, f"tmp_{int(time.time()*1000)}_{os.getpid()}.js")
    try:
        with open(scratch_file, "w", encoding="utf-8") as f:
            f.write(js_code)

        ex_clause = f'and not ((URL of t) contains "{exclude_match}")' if exclude_match else ""
        as_lines = [
            'tell application "Google Chrome"',
            '    repeat with w in windows',
            '        repeat with t in tabs of w',
            f'            if (URL of t) contains "{target_url_match}" {ex_clause} then',
            '                if (loading of t) is true then return "LOADING"',
            f'                set js to (do shell script "cat \'{scratch_file}\'")',
            '                return (execute t javascript js)',
            '            end if',
            '        end repeat',
            '    end repeat',
            '    return "not_found"',
            'end tell'
        ]
        as_cmd = "\n".join(as_lines)
        res = subprocess.run(["osascript", "-e", as_cmd], capture_output=True, text=True, timeout=timeout)
        if res.returncode != 0 and res.stderr:
            err_txt = res.stderr.strip()
            print(f"⚠️ _run_chrome_js osascript error (rc={res.returncode}): {err_txt}")
            return f"ERR:{err_txt}"
        return res.stdout.strip()
    except Exception as e:
        print(f"⚠️ _run_chrome_js error: {e}")
        return ""
    finally:
        try:
            if os.path.exists(scratch_file):
                os.remove(scratch_file)
        except Exception:
            pass


# =============================================================================
# 1. TÌM KIẾM SẢN PHẨM PHÙ HỢP TRÊN SHOPEE QUA GOOGLE CHROME
# =============================================================================
def _load_category_helpers():
    """Nạp detect_product_category & token helpers từ link_tracker_sync (nếu có)."""
    parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if parent_dir not in sys.path:
        sys.path.append(parent_dir)
    try:
        from link_tracker_sync import (
            detect_product_category,
            clean_accented_tokens,
            clean_match_tokens,
        )
        return detect_product_category, clean_accented_tokens, clean_match_tokens
    except Exception:
        return None, None, None


def clean_shopee_search_query(raw_query: str) -> str:
    """
    Làm sạch từ khóa tìm kiếm: tách dấu '/', loại bỏ ký tự Trung Quốc & từ dư thừa,
    giữ lại các danh từ/tính từ cốt lõi để Shopee tìm kiếm chuẩn xác nhất.
    """
    if not raw_query:
        return ""
    q = str(raw_query).strip()
    # Nếu có dấu '/' (vd: 'Áo sưởi điện / Áo gile sưởi ấm điện') -> ưu tiên vế đầu tiên rõ ràng nhất
    if "/" in q:
        parts = [p.strip() for p in q.split("/") if p.strip()]
        if parts:
            q = parts[0]
    # Bỏ ký tự chữ Hán (CJK) nếu AI trả nhầm tiếng Trung
    q = re.sub(r'[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]+', ' ', q)
    # Loại bỏ ký tự đặc biệt, emoji, dấu câu
    q = re.sub(r'[\#\*\@\$\%\^\&\+\=\<\>\{\}\[\]\(\)\|\:\;\!\?\"\'\~\,\.\-]+', ' ', q)
    stop_words = [
        "bộ sưu tập", "bo suu tap", "sản phẩm", "san pham", "review",
        "gợi ý", "goi y", "top các", "top", "siêu phẩm", "cực phẩm",
        "chia sẻ", "đánh giá", "hướng dẫn", "cách dùng", "dành cho",
        "thích hợp", "phù hợp", "chính hãng", "hot trend", "mẫu mới", "giá rẻ",
        "thương hiệu", "tăng chiều cao", "siêu hot", "cực đỉnh"
    ]
    for sw in stop_words:
        pattern = re.compile(r'\b' + re.escape(sw) + r'\b', re.IGNORECASE)
        q = pattern.sub(' ', q)
    q = ' '.join(q.split())
    words = q.split()
    if len(words) > 6:
        q = ' '.join(words[:6])
    return q


def _build_search_query_variants(raw_query: str, extra_queries: Optional[List[str]] = None) -> List[str]:
    """Tạo danh sách từ khóa thử tuần tự (từ cụ thể -> rút gọn 3-4 từ cốt lõi) nếu query đầu không ra kết quả."""
    variants = []
    seen = set()

    def _add(s: str):
        c = clean_shopee_search_query(s)
        if c and len(c) >= 2 and c.lower() not in seen:
            seen.add(c.lower())
            variants.append(c)

    _add(raw_query)
    # Nếu raw_query có dấu '/', thêm luôn vế thứ 2 làm biến thể dự phòng
    if raw_query and "/" in raw_query:
        for part in raw_query.split("/")[1:]:
            _add(part)
    # Biến thể rút gọn 3-4 từ đầu (tránh từ khóa quá dài kiểu 'Túi 10kg sữa chua nguyên vị thương' không ra SP)
    base_clean = clean_shopee_search_query(raw_query)
    words = base_clean.split()
    if len(words) >= 5:
        _add(" ".join(words[:4]))
    if len(words) >= 4:
        # Bỏ các từ chỉ dung tích/khối lượng kiểu 'túi', '10kg', 'hộp', 'chai' ở đầu nếu có
        trimmed = [w for w in words if not re.match(r'^\d+(kg|g|ml|l|cm|mm|m|pcs|ea)?$', w.lower()) and w.lower() not in {"túi", "hộp", "chai", "gói", "bịch", "lọ", "cặp", "đôi"}]
        if trimmed and " ".join(trimmed).lower() != base_clean.lower():
            _add(" ".join(trimmed[:4]))

    for eq in (extra_queries or []):
        _add(eq)

    return variants[:4]


def compute_relevance_score(query: str, product_title: str) -> float:
    """
    Tính điểm phù hợp (0.0 -> 1.0) giữa từ khóa tìm kiếm và tiêu đề sản phẩm Shopee.
    Áp dụng Category Guard + khớp từ khóa có dấu tiếng Việt để TUYỆT ĐỐI không nhận sản phẩm lạc đề!
    """
    if not query or not product_title:
        return 0.0

    detect_cat, clean_acc_fn, clean_noacc_fn = _load_category_helpers()

    # 1. Category Guard nghiêm ngặt
    q_cat = detect_cat(query) if detect_cat else None
    t_cat = detect_cat(product_title) if detect_cat else None
    if q_cat and t_cat and q_cat != t_cat:
        return 0.0
    # Nếu query thuộc danh mục rõ ràng (vd tai_nghe, flycam_drone) mà sản phẩm Shopee không thuộc danh mục đó -> loại ngay!
    if q_cat and not t_cat:
        return 0.0

    if clean_acc_fn and clean_noacc_fn:
        q_acc = clean_acc_fn(query)
        t_acc = clean_acc_fn(product_title)
        q_noacc = clean_noacc_fn(query)
        t_noacc = clean_noacc_fn(product_title)
    else:
        def _toks(s):
            t = re.sub(r'[^\w\s]', ' ', s.lower(), flags=re.UNICODE)
            sw = {"cho", "và", "các", "những", "của", "được", "trong", "với", "là", "có", "không", "tại", "ở", "mặc", "nhà", "bộ", "nam", "nữ"}
            return set(w for w in t.split() if len(w) > 1 and w not in sw)
        q_acc = _toks(query)
        t_acc = _toks(product_title)
        q_noacc = q_acc
        t_noacc = t_acc

    if not q_noacc:
        return 0.0

    # Mở rộng vài từ đồng nghĩa phổ biến trên Shopee
    syn_pairs = [("pyjama", "pijama"), ("sốt", "xốt"), ("sot", "xot"), ("dép", "sandal")]
    for a, b in syn_pairs:
        if a in q_acc and b in t_acc:
            t_acc = t_acc | {a}
        elif b in q_acc and a in t_acc:
            t_acc = t_acc | {b}
        if a in q_noacc and b in t_noacc:
            t_noacc = t_noacc | {a}
        elif b in q_noacc and a in t_noacc:
            t_noacc = t_noacc | {b}

    q_has_accents = any(ord(c) > 127 for c in query)
    t_has_accents = any(ord(c) > 127 for c in product_title)

    matched_acc = q_acc.intersection(t_acc)
    matched_noacc = q_noacc.intersection(t_noacc)

    # Nếu cả query và title đều có dấu tiếng Việt -> yêu cầu phải trùng ít nhất 1 từ cốt lõi KỂ CẢ DẤU
    if q_has_accents and t_has_accents:
        if not matched_acc:
            return 0.0
        base_score = len(matched_acc) / max(len(q_acc), 1)
    else:
        if not matched_noacc:
            return 0.0
        base_score = len(matched_noacc) / max(len(q_noacc), 1)

    # Nếu cùng danh mục chính xác -> thưởng nhẹ để ưu tiên sản phẩm đúng chủng loại
    if q_cat and t_cat and q_cat == t_cat:
        base_score = min(1.0, max(base_score, 0.55))

    return float(base_score)


def close_shopee_search_tabs_via_chrome(token_match: str = "") -> int:
    """
    Đóng tất cả các tab/cửa sổ tìm kiếm Shopee (offscreen window hoặc tab shopee.vn/search)
    trên Google Chrome sau khi đã tìm và gán link xong. Giữ nguyên tab Shopee Affiliate.
    """
    tok_clause = f'or (u contains "{token_match}")' if token_match else ""
    as_close = f'''
    tell application "Google Chrome"
        set closedCount to 0
        set winList to windows
        repeat with i from (count of winList) to 1 by -1
            set w to item i of winList
            set tabList to tabs of w
            set shouldCloseWin to false
            repeat with j from (count of tabList) to 1 by -1
                set t to item j of tabList
                set u to (URL of t)
                if (u contains "shopee.vn/search" or u contains "shopee.vn" {tok_clause}) and not (u contains "affiliate.shopee.vn") then
                    if (count of tabList) = 1 then
                        set shouldCloseWin to true
                    else
                        close t
                        set closedCount to closedCount + 1
                    end if
                end if
            end repeat
            if shouldCloseWin then
                close w
                set closedCount to closedCount + 1
            end if
        end repeat
        return closedCount
    end tell
    '''
    try:
        res = subprocess.run(["osascript", "-e", as_close], capture_output=True, text=True, timeout=10)
        return int(res.stdout.strip() or 0)
    except Exception as e:
        print(f"⚠️ close_shopee_search_tabs error: {e}")
        return 0


def _search_single_shopee_query_via_chrome(
    clean_q: str,
    max_items: int = 3,
    log=print,
) -> List[Dict[str, Any]]:
    """Thực thi 1 lượt tìm kiếm Shopee chạy ngầm cho từ khóa đã làm sạch."""
    # Đóng mọi tab Shopee tìm kiếm cũ để tránh xung đột DOM
    close_shopee_search_tabs_via_chrome()
    time.sleep(0.25)

    token = f"srch_{int(time.time()*1000)}"
    encoded_q = urllib.parse.quote(clean_q)
    search_url = f"https://shopee.vn/search?keyword={encoded_q}&sortBy=sales&_tok={token}"

    log(f"🔍 Đang tìm sản phẩm trên Shopee (chạy ngầm): '{clean_q}'...")

    # Mở cửa sổ NGẦM đặt ở góc dưới-phải và đẩy xuống dưới cùng (set index to count of windows)
    # để không bao giờ che màn hình người dùng mà Chrome macOS vẫn render React SPA bình thường
    nav_script = f'''
    tell application "Google Chrome"
        set bgWin to make new window with properties {{bounds:{{2000, 1250, 3280, 2150}}}}
        set URL of active tab of bgWin to "{search_url}"
        try
            set index of bgWin to (count of windows)
        end try
    end tell
    '''
    subprocess.run(["osascript", "-e", nav_script], capture_output=True, text=True, timeout=10)

    # CHỜ TAB TẢI XONG (loading = false) TRƯỚC KHI CHẠY JS — CHỐNG TREO 30s!
    _wait_chrome_tab_loaded(token, max_wait=12.0)
    time.sleep(1.0)

    # JavaScript siêu nhẹ trích xuất link, tiêu đề & ảnh (CHỈ dùng textContent/alt, TUYỆT ĐỐI KHÔNG dùng innerText gây layout reflow treo Chrome!)
    js_extract = r'''(function() {
        try {
            var aTags = document.querySelectorAll('a');
            var items = [];
            var seen = {};
            for (var i = 0; i < aTags.length; i++) {
                var h = (aTags[i].href || '').split('?')[0];
                if (h.indexOf('-i.') !== -1 && !seen[h]) {
                    seen[h] = true;
                    var imgs = aTags[i].querySelectorAll('img');
                    var title = '';
                    var imgSrc = '';
                    for (var k = 0; k < imgs.length; k++) {
                        if (!title && imgs[k].alt && imgs[k].alt.trim().length > 3) {
                            title = imgs[k].alt.trim();
                        }
                        var s = imgs[k].src || imgs[k].getAttribute('data-src') || '';
                        if (!imgSrc && s && s.indexOf('susercontent.com') !== -1 && s.indexOf('overlay') === -1 && s.indexOf('frame') === -1) {
                            imgSrc = s;
                        }
                    }
                    if (!title) {
                        title = (aTags[i].textContent || '').replace(/[\r\n\t]+/g, ' ').trim().slice(0, 140);
                    }
                    title = title.replace(/[\r\n\t]+/g, ' ').trim();
                    if (title) {
                        items.push(h + ':::' + title + ':::' + imgSrc);
                    }
                }
                if (items.length >= 12) break;
            }
            return items.join(';;;');
        } catch(e) {
            return 'ERR:' + e.toString();
        }
    })()'''

    # Chờ React render danh sách sản phẩm (tối đa 16s sau khi trang đã load)
    start_poll = time.time()
    candidates = []
    poll_round = 0
    while time.time() - start_poll < 16.0:
        poll_round += 1
        raw_output = _run_chrome_js(js_extract, token, timeout=12)
        if raw_output == "LOADING":
            time.sleep(1.0)
            continue
        if raw_output and raw_output != "not_found" and not raw_output.startswith("ERR:"):
            entries = [e.strip() for e in raw_output.split(";;;") if e.strip()]
            cand_list = []
            for entry in entries:
                if ":::" in entry:
                    parts = entry.split(":::")
                    u = parts[0].strip()
                    t = parts[1].strip() if len(parts) > 1 else clean_q
                    img_u = parts[2].strip() if len(parts) > 2 else ""
                    cand_list.append({"url": u, "title": t, "image_url": img_u})
                elif entry.startswith("http"):
                    cand_list.append({"url": entry.strip(), "title": clean_q, "image_url": ""})

            if len(cand_list) >= max(max_items, 3) or (cand_list and poll_round >= 4):
                candidates = cand_list
                break
            elif cand_list:
                candidates = cand_list
        time.sleep(1.2)

    # Đóng tab/cửa sổ tìm kiếm Shopee ngầm ngay lập tức sau khi cào xong
    close_shopee_search_tabs_via_chrome(token)

    if not candidates:
        log(f"⚠️ Không tải được sản phẩm từ Shopee cho từ khóa '{clean_q}'.")
        return []

    # Đối soát điểm liên quan (Relevance Scoring + Category Guard)
    scored_items = []
    for cand in candidates:
        score = compute_relevance_score(clean_q, cand["title"])
        scored_items.append({
            "url": cand["url"],
            "title": cand["title"],
            "image_url": cand.get("image_url", ""),
            "score": score
        })

    # CHỈ CHẤP NHẬN sản phẩm thực sự khớp (score >= 0.35), TUYỆT ĐỐI không nhận ứng viên lạc đề!
    valid_items = [it for it in scored_items if it["score"] >= 0.35]

    if not valid_items:
        log(f"⚠️ Không có sản phẩm nào khớp chuẩn xác danh mục '{clean_q}' (đã loại toàn bộ {len(scored_items)} kết quả lạc đề).")
        return []

    # Sắp xếp theo điểm liên quan giảm dần và chọn tối đa max_items (<= 3)
    valid_items.sort(key=lambda x: x["score"], reverse=True)
    result_items = valid_items[:max_items]

    try:
        from shopee_image_helper import cache_shopee_product_image, normalize_shopee_image_url
    except ImportError:
        try:
            from post1.shopee_image_helper import cache_shopee_product_image, normalize_shopee_image_url
        except ImportError:
            cache_shopee_product_image = None
            normalize_shopee_image_url = lambda x: x

    for idx, it in enumerate(result_items, 1):
        if it.get("image_url"):
            it["image_url"] = normalize_shopee_image_url(it["image_url"])
            if cache_shopee_product_image:
                cache_shopee_product_image(it["url"], title=it["title"], image_url=it["image_url"])
        log(f"  🛒 #{idx}: '{it['title'][:45]}...' (Khớp: {it['score']*100:.0f}%) -> {it['url']}")

    log(f"✅ Đã chọn được {len(result_items)} sản phẩm chuẩn xác cho '{clean_q}'!")
    return result_items


def search_shopee_products_via_chrome(
    query: str,
    max_items: int = 3,
    log_cb=None,
    fallback_queries: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """
    Tự động tìm kiếm sản phẩm theo tên trên Shopee chạy 100% NGẦM (offscreen window)
    trên Chrome, giới hạn nghiêm ngặt tối đa 3 sản phẩm (max_items <= 3),
    có Category Guard + thử tự động biến thể từ khóa ngắn hơn nếu từ khóa gốc quá dài.
    """
    def log(msg):
        if log_cb:
            log_cb(msg)
        else:
            print(f"[Shopee Search] {msg}")

    max_items = max(1, min(int(max_items or 3), 3))
    variants = _build_search_query_variants(query, extra_queries=fallback_queries)
    if not variants:
        log("⚠️ Từ khóa tìm kiếm rỗng hoặc không hợp lệ (ví dụ toàn ký tự ngoại lai)!")
        return []

    for idx, q_var in enumerate(variants):
        if idx > 0:
            log(f"🔄 Thử biến thể từ khóa dự phòng ({idx + 1}/{len(variants)}): '{q_var}'...")
        items = _search_single_shopee_query_via_chrome(q_var, max_items=max_items, log=log)
        if items:
            return items[:max_items]

    return []


# =============================================================================
# 2. UPLOAD FILE MASTER LÊN SHOPEE AFFILIATE & TẢI CSV VỀ
# =============================================================================
def _extract_task_id_from_url(url: str) -> str:
    m = re.search(r'task_id=(\d+)', str(url or ''))
    return m.group(1) if m else ""


def upload_master_and_download_csv_via_chrome(
    master_xlsx_path: str,
    batch_dir: str,
    log_cb=None
) -> Optional[str]:
    """
    1. Chụp nhanh task_id mới nhất hiện có trên /export_management (CHỐNG TẢI NHẦM FILE CŨ!)
    2. Mở trang https://affiliate.shopee.vn/offer/custom_link & chờ tải xong (loading=false)
    3. Bấm tab 'Đăng tải file Excel để Chuyển đổi Liên kết' và CHỜ ô <input type="file"> render xong
    4. Đẩy file Master_Batch_Custom_Links.xlsx lên hệ thống qua DataTransfer — BẮT BUỘC xác nhận SUCCESS!
    5. Chuyển sang https://affiliate.shopee.vn/export_management
    6. CHỈ tải tác vụ có task_id MỚI HOÀN TOÀN (khác task_id cũ) và đã chuyển trạng thái 'Đã tạo'
    7. Tải trực tiếp nội dung CSV qua phiên Chrome và lưu vào đúng batch_dir
    """
    def log(msg):
        if log_cb:
            log_cb(msg)
        else:
            print(f"[Shopee Affiliate] {msg}")

    if not os.path.exists(master_xlsx_path):
        log(f"❌ Không tìm thấy file Master: {master_xlsx_path}")
        return None

    # Đọc file xlsx sang base64
    with open(master_xlsx_path, "rb") as f:
        file_bytes = f.read()
    b64_content = base64.b64encode(file_bytes).decode("utf-8")
    file_name = os.path.basename(master_xlsx_path)

    log(f"🚀 Bắt đầu tự động chuyển đổi file Master lên Shopee Affiliate...")
    log(f"📁 File Master: {file_name} ({len(file_bytes) / 1024:.1f} KB)")

    def _nav_affiliate_tab(target_url: str):
        as_nav = f'''
        tell application "Google Chrome"
            set foundTab to false
            repeat with w in windows
                repeat with t in tabs of w
                    if (URL of t) contains "affiliate.shopee.vn" then
                        set URL of t to "{target_url}"
                        set foundTab to true
                        exit repeat
                    end if
                end repeat
                if foundTab then exit repeat
            end repeat
            if not foundTab then
                set bgWin to make new window with properties {{bounds:{{2000, 1250, 3280, 2150}}}}
                set URL of active tab of bgWin to "{target_url}"
                try
                    set index of bgWin to (count of windows)
                end try
            end if
        end tell
        '''
        subprocess.run(["osascript", "-e", as_nav], capture_output=True, text=True, timeout=10)

    # Bước 0: Ghi nhận danh sách task_id CŨ trên export_management để TUYỆT ĐỐI không tải nhầm CSV đợt trước!
    prev_task_ids = set()
    prev_top_href = ""
    js_snapshot_tasks = r'''(function() {
        try {
            var links = Array.from(document.querySelectorAll('a[href*="download"]')).map(a => a.href || '').filter(Boolean);
            return JSON.stringify(links.slice(0, 10));
        } catch(e) { return '[]'; }
    })()'''
    _nav_affiliate_tab("https://affiliate.shopee.vn/export_management")
    _wait_chrome_tab_loaded("affiliate.shopee.vn/export_management", max_wait=10.0)
    time.sleep(1.5)
    snap_raw = _run_chrome_js(js_snapshot_tasks, "affiliate.shopee.vn/export_management", timeout=10)
    try:
        prev_links = json.loads(snap_raw) if snap_raw and snap_raw.startswith("[") else []
        if prev_links:
            prev_top_href = prev_links[0]
            for pl in prev_links:
                tid = _extract_task_id_from_url(pl)
                if tid:
                    prev_task_ids.add(tid)
        if prev_task_ids:
            log(f"🔒 [Chống tải nhầm file cũ] Đã ghi nhận task cũ mới nhất: task_id={_extract_task_id_from_url(prev_top_href)} (sẽ chỉ chấp nhận task MỚI hơn!).")
    except Exception:
        pass

    # Bước A: Điều hướng tab Shopee Affiliate tới https://affiliate.shopee.vn/offer/custom_link
    _nav_affiliate_tab("https://affiliate.shopee.vn/offer/custom_link")
    log("⏳ Đang mở trang Tạo Custom Link Shopee Affiliate...")
    _wait_chrome_tab_loaded("affiliate.shopee.vn/offer/custom_link", max_wait=14.0)
    time.sleep(1.8)

    # Bước B1: Click tab "Đăng tải file Excel để Chuyển đổi Liên kết" và CHỜ React render xong input[type="file"]
    js_click_excel_tab = r'''(function() {
        try {
            var candidates = Array.from(document.querySelectorAll('[role="tab"], .ant-tabs-tab, li, div, span, a'));
            for (var i = 0; i < candidates.length; i++) {
                var tx = (candidates[i].innerText || '').trim();
                if (tx === 'Đăng tải file Excel để Chuyển đổi Liên kết' || (tx.indexOf('Đăng tải file Excel') !== -1 && tx.length < 80)) {
                    candidates[i].click();
                    return 'CLICKED:' + tx;
                }
            }
            return 'NO_TAB';
        } catch(e) {
            return 'ERR:' + e.message;
        }
    })()'''

    js_check_input = r'''(function() {
        var inp = document.querySelector('input[type="file"]');
        return inp ? 'HAS_INPUT' : 'NO_INPUT';
    })()'''

    js_upload_file = f'''(function() {{
        try {{
            var inp = document.querySelector('input[type="file"]');
            if (!inp) return 'ERR:no_input_file';

            var b64 = "{b64_content}";
            var binary = atob(b64);
            var bytes = new Uint8Array(binary.length);
            for (var i = 0; i < binary.length; i++) {{
                bytes[i] = binary.charCodeAt(i);
            }}
            var blob = new Blob([bytes], {{ type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }});
            var file = new File([blob], '{file_name}', {{ type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }});

            var dt = new DataTransfer();
            dt.items.add(file);
            inp.files = dt.files;
            inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
            inp.dispatchEvent(new Event('change', {{ bubbles: true }}));
            return 'SUCCESS:uploaded';
        }} catch(e) {{
            return 'ERR:' + e.message;
        }}
    }})()'''

    up_res = ""
    for attempt in range(2):
        tab_click_res = _run_chrome_js(js_click_excel_tab, "affiliate.shopee.vn/offer/custom_link", timeout=12)
        log(f"🖱️ [Lần {attempt + 1}] Chọn tab Excel Shopee Affiliate: {tab_click_res}")

        # Chờ React render <input type="file"> (tối đa 10s, tuyệt đối không gọi ngay lập tức!)
        input_ready = False
        t_inp = time.time()
        while time.time() - t_inp < 10.0:
            time.sleep(0.7)
            chk = _run_chrome_js(js_check_input, "affiliate.shopee.vn/offer/custom_link", timeout=8)
            if chk == "HAS_INPUT":
                input_ready = True
                break

        if not input_ready:
            log(f"⚠️ [Lần {attempt + 1}] Không tìm thấy ô input[type='file'] sau khi bấm tab Excel (có thể chưa đăng nhập Shopee Affiliate hoặc trang đổi giao diện).")
            time.sleep(1.5)
            continue

        up_res = _run_chrome_js(js_upload_file, "affiliate.shopee.vn/offer/custom_link", timeout=15)
        log(f"📤 [Lần {attempt + 1}] Đã gửi file Master lên Shopee Affiliate: {up_res}")
        if up_res.startswith("SUCCESS:"):
            break
        time.sleep(1.5)

    # CHẶN TUYỆT ĐỐI: Nếu upload KHÔNG thành công -> DỪNG NGAY, KHÔNG đi tải file cũ ở export_management!
    if not up_res.startswith("SUCCESS:"):
        log(f"❌ Gửi file Master lên Shopee Affiliate THẤT BẠI ({up_res or 'empty'}). Hủy tải CSV để tránh lấy nhầm file đợt cũ!")
        return None

    # Chờ Shopee tiếp nhận file & tạo tác vụ mới (5 giây)
    time.sleep(5.0)

    # Bước C: Điều hướng tới https://affiliate.shopee.vn/export_management
    log("🔄 Đang chuyển sang màn hình Quản lý xuất dữ liệu (export_management)...")
    _nav_affiliate_tab("https://affiliate.shopee.vn/export_management")
    _wait_chrome_tab_loaded("affiliate.shopee.vn/export_management", max_wait=12.0)
    time.sleep(2.5)

    # Bước D: Polling chờ tác vụ xuất file MỚI hoàn tất (task_id KHÁC hoàn toàn task cũ & status "Đã tạo")
    log("⏳ Đang chờ Shopee Affiliate tạo file CSV kết quả MỚI...")
    download_url = None
    start_poll = time.time()

    js_check_status = r'''(function() {
        try {
            var firstRow = document.querySelector('.export-item') || document.querySelector('[class*="export-item"]') || document.querySelector('tbody tr');
            if (!firstRow) return 'NO_ROW;';
            var rowText = firstRow.innerText || '';
            var isDone = (rowText.indexOf('Đã tạo') !== -1 || rowText.indexOf('100%') !== -1 || rowText.indexOf('Completed') !== -1 || rowText.indexOf('Success') !== -1);
            var a = firstRow.querySelector('a[href*="download"]') || document.querySelector('a[href*="download"]');
            var href = a ? (a.href || '') : '';
            return (isDone ? 'DONE' : 'PENDING') + ';' + href;
        } catch(e) { return 'ERR:' + e.message; }
    })()'''

    reload_count = 0
    while time.time() - start_poll < 90:
        raw_check = _run_chrome_js(js_check_status, "affiliate.shopee.vn/export_management", timeout=10)
        if raw_check and ";" in raw_check:
            parts = raw_check.split(";", 1)
            status = parts[0].strip()
            href = parts[1].strip() if len(parts) > 1 else ""
            cur_tid = _extract_task_id_from_url(href)

            # Kiểm tra chặt xem đây có phải task CŨ từ đợt trước không!
            is_old_task = False
            if href and prev_top_href and href == prev_top_href:
                is_old_task = True
            elif cur_tid and cur_tid in prev_task_ids:
                is_old_task = True

            if is_old_task:
                elapsed = int(time.time() - start_poll)
                log(f"  ⏳ Đang chờ tác vụ MỚI xuất hiện (dòng đầu vẫn là task cũ #{cur_tid}, {elapsed}s)...")
                # Nếu sau 12s chưa thấy dòng mới, tự F5 trang export_management để cập nhật danh sách
                if elapsed >= 12 and reload_count < 3 and (elapsed // 12) > reload_count:
                    reload_count += 1
                    _nav_affiliate_tab("https://affiliate.shopee.vn/export_management")
                    _wait_chrome_tab_loaded("affiliate.shopee.vn/export_management", max_wait=10.0)
            elif status == "DONE" and href.startswith("http"):
                download_url = href
                log(f"⬇️ Shopee đã tạo xong file CSV MỚI! (Task URL: {download_url})")
                break
            elif status == "PENDING":
                log("  ⏳ Shopee đang xử lý file custom link mới... vui lòng chờ...")

        time.sleep(3.5)

    if not download_url:
        log("❌ Hết thời gian chờ (90s) mà KHÔNG thấy file CSV MỚI được tạo trên Shopee Affiliate! Hủy để không tải nhầm link đợt cũ.")
        return None

    # Bước E: Tải nội dung CSV trực tiếp thông qua phiên Chrome (XHR)
    log("📥 Đang tải dữ liệu file CSV trực tiếp từ Shopee...")
    js_fetch_csv = f'''(function() {{
        try {{
            var xhr = new XMLHttpRequest();
            xhr.open('GET', '{download_url}', false);
            xhr.send();
            if (xhr.status >= 200 && xhr.status < 300) {{
                return xhr.responseText;
            }} else {{
                return 'ERR:status_' + xhr.status;
            }}
        }} catch(e) {{ return 'ERR:' + e.message; }}
    }})()'''

    csv_text = _run_chrome_js(js_fetch_csv, "affiliate.shopee.vn/export_management", timeout=20)
    
    if not csv_text or csv_text.startswith("ERR:"):
        log(f"⚠️ Không tải được qua XHR: {csv_text}. Thử phương án click tải về máy...")
        # Fallback: Click thẻ download
        js_click = '''(function() {
            var a = document.querySelector('a[href*="download"]');
            if (a) { a.click(); return 'CLICKED'; }
            return 'NO_A';
        })()'''
        _run_chrome_js(js_click, "affiliate.shopee.vn/export_management", timeout=10)
        time.sleep(3)
        # Quét thư mục Downloads
        candidates = []
        if os.path.exists(DOWNLOADS_DIR):
            for f in os.listdir(DOWNLOADS_DIR):
                if f.startswith("AffiliateBatchCustomLinks") or f.startswith(".com.google.Chrome."):
                    fpath = os.path.join(DOWNLOADS_DIR, f)
                    try:
                        mtime = os.path.getmtime(fpath)
                        if time.time() - mtime < 120:
                            candidates.append((mtime, fpath))
                    except Exception:
                        pass
        if candidates:
            candidates.sort(reverse=True)
            chosen_dl = candidates[0][1]
            dest_name = f"AffiliateBatchCustomLinks_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
            dest_path = os.path.join(batch_dir, dest_name)
            shutil.copy2(chosen_dl, dest_path)
            log(f"✅ Đã lưu file CSV vào folder Master: {dest_path}")
            return dest_path
        return None

    # Lưu nội dung CSV vào đúng batch_dir
    os.makedirs(batch_dir, exist_ok=True)
    csv_file_name = f"AffiliateBatchCustomLinks_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    dest_csv_path = os.path.join(batch_dir, csv_file_name)

    with open(dest_csv_path, "w", encoding="utf-8-sig") as f:
        f.write(csv_text)

    log(f"✅ Đã tải và lưu file CSV thành công vào folder Master:")
    log(f"   📂 {dest_csv_path} ({len(csv_text)} ký tự, {len(csv_text.splitlines())} dòng)")

    return dest_csv_path


def register_shopee_routes(app):
    """Đăng ký các API tự động hóa Shopee qua Chrome vào Flask app."""
    from flask import request, jsonify

    @app.route("/api/auto_search_shopee_product", methods=["POST"])
    def api_auto_search_shopee_product():
        try:
            data = request.get_json(silent=True) or request.json or {}
            brand_key = (data.get("brand_key") or "").strip()
            if brand_key:
                try:
                    _brands_p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "POST", "config", "brands.json")
                    if os.path.exists(_brands_p):
                        with open(_brands_p, "r", encoding="utf-8") as _bf:
                            _bdata = (json.load(_bf) or {}).get(brand_key) or {}
                        if _bdata.get("skip_shopee_search"):
                            return jsonify({
                                "success": True,
                                "skipped": True,
                                "links": [],
                                "items": [],
                                "count": 0,
                                "message": f"Kênh '{brand_key}' đang bật tùy chọn không tìm link Shopee Affiliate.",
                            })
                except Exception:
                    pass
            query = (data.get("query") or "").strip()
            fallback_queries = data.get("fallback_queries") or []
            if not isinstance(fallback_queries, list):
                fallback_queries = []
            # Giới hạn cứng tối đa 3 sản phẩm theo cấu hình hệ thống
            max_items = max(1, min(int(data.get("max_items") or 3), 3))
            if not query:
                return jsonify({"success": False, "message": "Thiếu từ khóa tìm kiếm sản phẩm Shopee!"}), 400
            items = search_shopee_products_via_chrome(
                query,
                max_items=max_items,
                fallback_queries=[str(x).strip() for x in fallback_queries if str(x).strip()],
            )
            links = [it.get("url") for it in (items or []) if isinstance(it, dict) and it.get("url")][:max_items]
            return jsonify({
                "success": len(links) > 0,
                "links": links,
                "items": (items or [])[:max_items],
                "count": len(links),
            })
        except Exception as e:
            return jsonify({"success": False, "message": f"Lỗi tìm kiếm Shopee: {e}"}), 500

    @app.route("/api/close_shopee_search_tab", methods=["POST"])
    def api_close_shopee_search_tab():
        try:
            data = request.get_json(silent=True) or {}
            token_match = (data.get("token_match") or "").strip()
            closed = close_shopee_search_tabs_via_chrome(token_match)
            return jsonify({"success": True, "closed": closed})
        except Exception as e:
            return jsonify({"success": False, "message": f"Lỗi đóng tab Shopee: {e}"}), 500

    @app.route("/api/auto_upload_master_and_get_csv", methods=["POST"])
    def api_auto_upload_master_and_get_csv():
        try:
            data = request.get_json(silent=True) or request.json or {}
            master_path = (data.get("master_path") or "").strip()
            batch_dir = (data.get("batch_dir") or "").strip()
            if not master_path or not os.path.exists(master_path):
                return jsonify({
                    "success": False,
                    "message": f"Không tìm thấy file Master Excel: {master_path}"
                }), 400
            if not batch_dir:
                batch_dir = os.path.dirname(os.path.abspath(master_path))
            csv_path = upload_master_and_download_csv_via_chrome(master_path, batch_dir)
            if not csv_path or not os.path.exists(csv_path):
                return jsonify({
                    "success": False,
                    "message": "Không thể tự động tải file Master lên Shopee Affiliate hoặc xuất CSV từ Chrome. Vui lòng kiểm tra Chrome đã mở và đăng nhập https://affiliate.shopee.vn!"
                }), 500
            return jsonify({
                "success": True,
                "csv_path": csv_path,
                "file_name": os.path.basename(csv_path)
            })
        except Exception as e:
            return jsonify({"success": False, "message": f"Lỗi tự động hóa Shopee Affiliate: {e}"}), 500
