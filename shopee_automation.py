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


def _run_chrome_js(js_code: str, target_url_match: str, exclude_match: str = "") -> str:
    """
    Thực thi mã JavaScript trên tab Google Chrome phù hợp thông qua file tạm scratch
    để tránh lỗi escape ký tự đặc biệt của AppleScript.
    """
    scratch_file = os.path.join(SCRATCH_DIR, f"tmp_{int(time.time()*1000)}.js")
    try:
        with open(scratch_file, "w", encoding="utf-8") as f:
            f.write(js_code)

        ex_clause = f'and not ((URL of t) contains "{exclude_match}")' if exclude_match else ""
        as_lines = [
            'tell application "Google Chrome"',
            '    repeat with w in windows',
            '        repeat with t in tabs of w',
            f'            if (URL of t) contains "{target_url_match}" {ex_clause} then',
            f'                set js to (do shell script "cat \'{scratch_file}\'")',
            '                return (execute t javascript js)',
            '            end if',
            '        end repeat',
            '    end repeat',
            '    return "not_found"',
            'end tell'
        ]
        as_cmd = "\n".join(as_lines)
        res = subprocess.run(["osascript", "-e", as_cmd], capture_output=True, text=True, timeout=30)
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
def clean_shopee_search_query(raw_query: str) -> str:
    """
    Làm sạch từ khóa tìm kiếm: loại bỏ các từ dư thừa như 'bộ sưu tập', 'review', 'sản phẩm', ...
    giữ lại các danh từ/tính từ cốt lõi để Shopee tìm kiếm chuẩn xác nhất.
    """
    if not raw_query:
        return ""
    q = raw_query.strip()
    # Loại bỏ ký tự đặc biệt, emoji, dấu câu
    q = re.sub(r'[\#\*\@\$\%\^\&\+\=\<\>\{\}\[\]\(\)\|\:\;\!\?\"\'\~\,\.\-]+', ' ', q)
    stop_words = [
        "bộ sưu tập", "bo suu tap", "sản phẩm", "san pham", "review",
        "gợi ý", "goi y", "top các", "top", "siêu phẩm", "cực phẩm",
        "chia sẻ", "đánh giá", "hướng dẫn", "cách dùng", "dành cho",
        "thích hợp", "phù hợp", "chính hãng", "hot trend", "mẫu mới", "giá rẻ"
    ]
    for sw in stop_words:
        pattern = re.compile(r'\b' + re.escape(sw) + r'\b', re.IGNORECASE)
        q = pattern.sub(' ', q)
    q = ' '.join(q.split())
    words = q.split()
    if len(words) > 7:
        q = ' '.join(words[:7])
    return q


def compute_relevance_score(query: str, product_title: str) -> float:
    """
    Tính điểm phù hợp (0.0 -> 1.0) giữa từ khóa tìm kiếm và tiêu đề sản phẩm được cào về.
    Nếu không có từ khóa nào khớp (ví dụ tìm đồ ngủ mà ra máy lọc không khí), điểm = 0.
    """
    if not query or not product_title:
        return 0.0

    def normalize_text(text: str) -> List[str]:
        t = text.lower()
        t = re.sub(r'[^\w\s]', ' ', t)
        return [w for w in t.split() if len(w) > 1]

    q_words = set(normalize_text(query))
    t_words = set(normalize_text(product_title))

    common_stopwords = {"cho", "và", "các", "những", "của", "được", "trong", "với", "là", "có", "mặc", "nhà"}
    q_meaningful = q_words - common_stopwords
    if not q_meaningful:
        q_meaningful = q_words

    matched = set()
    for qw in q_meaningful:
        if qw in t_words:
            matched.add(qw)
        elif qw == 'pyjama' and any('pijama' in tw for tw in t_words):
            matched.add(qw)
        elif qw == 'pijama' and any('pyjama' in tw for tw in t_words):
            matched.add(qw)
        elif qw == 'đồ' and any('bộ' in tw for tw in t_words):
            matched.add(qw)

    score = len(matched) / len(q_meaningful) if q_meaningful else 0.0
    return score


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


def search_shopee_products_via_chrome(
    query: str,
    max_items: int = 3,
    log_cb=None
) -> List[Dict[str, Any]]:
    """
    Tự động tìm kiếm sản phẩm theo tên trên Shopee chạy 100% NGẦM (offscreen window)
    trên Chrome, không bao giờ chiếm màn hình, không mở tab trên cửa sổ người dùng đang xem (YouTube, v.v.),
    sắp xếp theo lượt bán (sortBy=sales) và trích xuất tối đa max_items sản phẩm phù hợp.
    Có đối soát điểm liên quan (relevance score) để chống nhầm lẫn danh mục sản phẩm.
    """
    def log(msg):
        if log_cb:
            log_cb(msg)
        else:
            print(f"[Shopee Search] {msg}")

    # Đóng mọi tab Shopee tìm kiếm cũ để tránh xung đột DOM
    close_shopee_search_tabs_via_chrome()
    time.sleep(0.3)

    clean_q = clean_shopee_search_query(query)
    if not clean_q:
        log("⚠️ Từ khóa tìm kiếm rỗng!")
        return []

    token = f"srch_{int(time.time()*1000)}"
    encoded_q = urllib.parse.quote(clean_q)
    search_url = f"https://shopee.vn/search?keyword={encoded_q}&sortBy=sales&_tok={token}"

    log(f"🔍 Đang tìm sản phẩm trên Shopee (chạy ngầm): '{clean_q}'...")

    # Mở cửa sổ NGẦM (offscreen bounds 4000, 4000) trên Google Chrome để không chiếm màn hình và không làm phiền người dùng
    nav_script = f'''
    tell application "Google Chrome"
        set bgWin to make new window with properties {{bounds:{{4000, 4000, 4800, 4800}}}}
        set URL of active tab of bgWin to "{search_url}"
    end tell
    '''
    subprocess.run(["osascript", "-e", nav_script], capture_output=True, text=True)

    # JavaScript trích xuất danh sách link, tiêu đề & ảnh sản phẩm từ DOM
    js_extract = r'''(function() {
        try {
            var aTags = document.querySelectorAll('a');
            var items = [];
            var seen = {};
            for (var i = 0; i < aTags.length; i++) {
                var h = (aTags[i].href || '').split('?')[0];
                if (h.indexOf('-i.') !== -1 && !seen[h]) {
                    seen[h] = true;
                    var img = aTags[i].querySelector('img');
                    var title = (img && img.alt) ? img.alt : '';
                    if (!title) {
                        var innerDiv = aTags[i].querySelector('div');
                        title = innerDiv ? (innerDiv.innerText || '') : '';
                    }
                    title = title.replace(/[\r\n\t]+/g, ' ').trim();
                    var imgSrc = '';
                    if (img) {
                        imgSrc = img.src || img.getAttribute('data-src') || '';
                    }
                    if (!imgSrc) {
                        var parentImgs = aTags[i].querySelectorAll('img');
                        for (var k = 0; k < parentImgs.length; k++) {
                            var s = parentImgs[k].src || parentImgs[k].getAttribute('data-src') || '';
                            if (s && s.indexOf('susercontent.com') !== -1 && s.indexOf('overlay') === -1 && s.indexOf('frame') === -1) {
                                imgSrc = s;
                                break;
                            }
                        }
                    }
                    if (title) {
                        items.push(h + ':::' + title + ':::' + imgSrc);
                    }
                }
                if (items.length >= 10) break;
            }
            return items.join(';;;');
        } catch(e) {
            return 'ERR:' + e.toString();
        }
    })()'''

    # Chờ Shopee tải trang và render danh sách sản phẩm với polling tối đa 14s
    start_poll = time.time()
    candidates = []
    while time.time() - start_poll < 14:
        raw_output = _run_chrome_js(js_extract, token)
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

            if cand_list:
                candidates = cand_list
                break
        time.sleep(1.2)

    # Đóng tab/cửa sổ tìm kiếm Shopee ngầm ngay lập tức sau khi cào xong
    close_shopee_search_tabs_via_chrome(token)

    if not candidates:
        log(f"⚠️ Không tải được sản phẩm từ Shopee cho từ khóa '{clean_q}'.")
        return []

    # Đối soát điểm liên quan (Relevance Scoring)
    scored_items = []
    for cand in candidates:
        score = compute_relevance_score(clean_q, cand["title"])
        scored_items.append({
            "url": cand["url"],
            "title": cand["title"],
            "image_url": cand.get("image_url", ""),
            "score": score
        })

    # Lọc những sản phẩm thực sự phù hợp (score >= 0.12 hoặc score > 0 nếu ít từ khóa)
    valid_items = [it for it in scored_items if it["score"] >= 0.12]
    if not valid_items:
        valid_items = [it for it in scored_items if it["score"] > 0.0]

    if not valid_items:
        log(f"⚠️ Không có sản phẩm nào khớp danh mục '{clean_q}'. Bỏ qua ứng viên sai khác hoàn toàn (score = 0).")
        return []

    # Sắp xếp theo điểm liên quan giảm dần và chọn tối đa max_items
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



# =============================================================================
# 2. UPLOAD FILE MASTER LÊN SHOPEE AFFILIATE & TẢI CSV VỀ
# =============================================================================
def upload_master_and_download_csv_via_chrome(
    master_xlsx_path: str,
    batch_dir: str,
    log_cb=None
) -> Optional[str]:
    """
    1. Mở trang https://affiliate.shopee.vn/offer/custom_link
    2. Bấm tab 'Đăng tải file Excel để Chuyển đổi Liên kết'
    3. Đẩy file Master_Batch_Custom_Links.xlsx lên hệ thống qua DataTransfer
    4. Chuyển sang https://affiliate.shopee.vn/export_management
    5. Chờ hoàn tất xuất bản (status "Đã tạo") và lấy URL download
    6. Tải trực tiếp nội dung CSV qua phiên Chrome và lưu vào đúng batch_dir
    7. Trả về đường dẫn file CSV hoàn chỉnh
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

    # Bước A: Điều hướng tab Shopee Affiliate tới https://affiliate.shopee.vn/offer/custom_link
    nav_custom_link = '''
    tell application "Google Chrome"
        set foundTab to false
        repeat with w in windows
            repeat with t in tabs of w
                if (URL of t) contains "affiliate.shopee.vn" then
                    set URL of t to "https://affiliate.shopee.vn/offer/custom_link"
                    set foundTab to true
                    exit repeat
                end if
            end repeat
            if foundTab then exit repeat
        end repeat
        if not foundTab then
            set bgWin to make new window with properties {bounds:{4000, 4000, 4800, 4800}}
            set URL of active tab of bgWin to "https://affiliate.shopee.vn/offer/custom_link"
        end if
    end tell
    '''
    subprocess.run(["osascript", "-e", nav_custom_link], capture_output=True, text=True)
    log("⏳ Đang mở trang Tạo Custom Link Shopee Affiliate...")
    time.sleep(3.5)

    # Bước B: Click tab "Đăng tải file Excel để Chuyển đổi Liên kết" và upload file
    js_upload = f'''(function() {{
        try {{
            var tabs = Array.from(document.querySelectorAll('li, div, span'));
            var tabFound = false;
            for (var i = 0; i < tabs.length; i++) {{
                if ((tabs[i].innerText || '').trim() === 'Đăng tải file Excel để Chuyển đổi Liên kết') {{
                    tabs[i].click();
                    tabFound = true;
                    break;
                }}
            }}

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

            var inp = document.querySelector('input[type="file"]');
            if (!inp) return 'ERR:no_input_file';

            inp.files = dt.files;
            inp.dispatchEvent(new Event('change', {{ bubbles: true }}));
            return 'SUCCESS:uploaded';
        }} catch(e) {{
            return 'ERR:' + e.message;
        }}
    }})()'''

    up_res = _run_chrome_js(js_upload, "affiliate.shopee.vn/offer/custom_link")
    log(f"📤 Đã gửi file Master lên Shopee Affiliate: {up_res}")

    # Chờ Shopee nhận file (4 giây)
    time.sleep(4)

    # Bước C: Điều hướng tới https://affiliate.shopee.vn/export_management
    log("🔄 Đang chuyển sang màn hình Quản lý xuất dữ liệu (export_management)...")
    nav_export = '''
    tell application "Google Chrome"
        repeat with w in windows
            repeat with t in tabs of w
                if (URL of t) contains "affiliate.shopee.vn" then
                    set URL of t to "https://affiliate.shopee.vn/export_management"
                    exit repeat
                end if
            end repeat
        end repeat
    end tell
    '''
    subprocess.run(["osascript", "-e", nav_export], capture_output=True, text=True)
    time.sleep(3.5)

    # Bước D: Polling chờ tác vụ xuất file hoàn tất (status "Đã tạo" và có link download)
    log("⏳ Đang chờ Shopee Affiliate tạo file CSV kết quả...")
    download_url = None
    start_poll = time.time()

    js_check_status = '''(function() {
        try {
            var firstRow = document.querySelector('.export-item') || document.querySelector('[class*="export-item"]');
            if (!firstRow) return 'NO_ROW';
            var rowText = firstRow.innerText || '';
            var isDone = (rowText.indexOf('Đã tạo') !== -1 || rowText.indexOf('100%') !== -1);
            var a = firstRow.querySelector('a[href*="download"]') || document.querySelector('a[href*="download"]');
            var href = a ? a.href : '';
            return (isDone ? 'DONE' : 'PENDING') + ';' + href;
        } catch(e) { return 'ERR:' + e.message; }
    })()'''

    while time.time() - start_poll < 90:
        raw_check = _run_chrome_js(js_check_status, "affiliate.shopee.vn/export_management")
        if raw_check and ";" in raw_check:
            parts = raw_check.split(";", 1)
            status = parts[0].strip()
            href = parts[1].strip() if len(parts) > 1 else ""
            if status == "DONE" and href.startswith("http"):
                download_url = href
                log(f"⬇️ Shopee đã tạo xong file CSV! (Task URL: {download_url})")
                break
            elif status == "PENDING":
                log("  ⏳ Shopee đang xử lý file custom link... vui lòng chờ...")
        
        time.sleep(3.5)

    if not download_url:
        log("⚠️ Hết thời gian chờ hoặc không tìm thấy URL tải CSV từ Shopee.")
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

    csv_text = _run_chrome_js(js_fetch_csv, "affiliate.shopee.vn/export_management")
    
    if not csv_text or csv_text.startswith("ERR:"):
        log(f"⚠️ Không tải được qua XHR: {csv_text}. Thử phương án click tải về máy...")
        # Fallback: Click thẻ download
        js_click = '''(function() {
            var a = document.querySelector('a[href*="download"]');
            if (a) { a.click(); return 'CLICKED'; }
            return 'NO_A';
        })()'''
        _run_chrome_js(js_click, "affiliate.shopee.vn/export_management")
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
            query = (data.get("query") or "").strip()
            max_items = int(data.get("max_items") or 3)
            if not query:
                return jsonify({"success": False, "message": "Thiếu từ khóa tìm kiếm sản phẩm Shopee!"}), 400
            items = search_shopee_products_via_chrome(query, max_items=max_items)
            links = [it.get("url") for it in (items or []) if isinstance(it, dict) and it.get("url")]
            return jsonify({
                "success": len(links) > 0,
                "links": links,
                "items": items or [],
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
