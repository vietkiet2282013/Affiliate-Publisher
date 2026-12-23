# -*- coding: utf-8 -*-
"""
gemini_web_image_gen.py
Tự động hóa luồng tạo ảnh Affiliate chất lượng cao (0đ API) & đăng YouTube Community:
1. Quét link Shopee Affiliate có sẵn ngay trên máy theo từng kênh (CSV danh sách link + thư mục video_việt_hóa / Link customed), chống trùng sản phẩm đã đăng.
2. Tải ảnh sản phẩm gốc Shopee vào <thư_mục_video>/_article_images/<slug>/raw/.
3. Kết nối trực tiếp vào trình duyệt Google Chrome đang mở trên máy Mac -> mở cuộc trò chuyện mới tại https://gemini.google.com/app?hl=vi -> bật chế độ "Tạo hình ảnh" (Nano Banana) -> upload bộ ảnh sản phẩm qua DataTransfer -> gửi prompt chuẩn affiliate (không bịa giá) -> tải ảnh kết quả HD về <thư_mục_video>/_article_images/<slug>/generated.png.
4. Hỗ trợ đăng bài ảnh + caption + link affiliate trực tiếp lên YouTube Tab Cộng đồng (https://www.youtube.com/@handle/community) ngay trên Chrome đang mở (giữ nguyên tab, không đóng).
"""

import os
import re
import csv
import sys
import time
import json
import glob
import random
import base64
import tempfile
import subprocess
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
AFFILIATE_ROOT = os.path.dirname(BASE_DIR)

if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


def _slugify(text: str, max_len: int = 42) -> str:
    s = re.sub(r"[^\w\s-]", "", str(text or "").strip().lower())
    s = re.sub(r"[-\s]+", "_", s).strip("_")
    return (s[:max_len] or f"sp_{int(time.time())}")


def _run_osascript(script: str, args: Optional[List[str]] = None, timeout: int = 35) -> Dict[str, Any]:
    cmd = ["osascript", "-e", script] + list(args or [])
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return {"rc": p.returncode, "out": (p.stdout or "").strip(), "err": (p.stderr or "").strip()}


class _MacChromeTab:
    """Điều khiển 1 tab trong chính cửa sổ Google Chrome đang chạy trên macOS qua AppleScript JS."""

    def __init__(self, url_keyword: str, open_url: str, reuse_existing: bool = True, new_window: bool = False):
        self.url_keyword = url_keyword
        self.open_url = open_url
        self.reuse_existing = reuse_existing
        self.new_window = new_window
        self.window_id: Optional[str] = None
        self.tab_index: Optional[int] = None

    def close_window(self):
        """Đóng riêng cửa sổ mới do _MacChromeTab tạo ra (không chạm vào cửa sổ làm việc chính của người dùng)."""
        if not self.window_id:
            return
        sc = '''
on run argv
    set wIdStr to item 1 of argv
    tell application "Google Chrome"
        repeat with i from (count of windows) to 1 by -1
            set w to item i of windows
            if (id of w as text) = wIdStr then
                close w
                exit repeat
            end if
        end repeat
    end tell
end run
'''
        try:
            _run_osascript(sc, [str(self.window_id)], timeout=10)
        except Exception:
            pass

    def attach(self, navigate_fresh: bool = False) -> Dict[str, Any]:
        script = '''
on run argv
    set kw to item 1 of argv
    set targetUrl to item 2 of argv
    set wantReuse to (item 3 of argv) is "1"
    set wantFresh to (item 4 of argv) is "1"
    set wantNewWin to (item 5 of argv) is "1"
    tell application "Google Chrome"
        if wantNewWin then
            set newWin to make new window with properties {bounds:{2000, 1250, 3280, 2150}}
            set URL of active tab of newWin to targetUrl
            try
                set index of newWin to (count of windows)
            end try
            return (id of newWin as text) & "|1|" & targetUrl
        end if
        activate
        if (count of windows) = 0 then
            make new window
            set URL of active tab of front window to targetUrl
            return (id of front window as text) & "|" & (active tab index of front window as text) & "|" & (URL of active tab of front window)
        end if
        if wantReuse then
            repeat with w in windows
                set tIdx to 0
                repeat with t in tabs of w
                    set tIdx to tIdx + 1
                    if (URL of t) contains kw then
                        set foundWId to (id of w as text)
                        set foundUrl to (URL of t)
                        if wantFresh then
                            set URL of t to targetUrl
                            set foundUrl to targetUrl
                        end if
                        set active tab index of w to tIdx
                        set index of w to 1
                        return foundWId & "|" & (tIdx as text) & "|" & foundUrl
                    end if
                end repeat
            end repeat
        end if
        tell front window
            set newTab to make new tab at end of tabs with properties {URL:targetUrl}
            set tIdx to count of tabs
            set active tab index to tIdx
            set fWId to (id as text)
            return fWId & "|" & (tIdx as text) & "|" & targetUrl
        end tell
    end tell
end run
'''
        res = _run_osascript(
            script,
            [
                self.url_keyword,
                self.open_url,
                "1" if self.reuse_existing else "0",
                "1" if navigate_fresh else "0",
                "1" if self.new_window else "0",
            ],
            timeout=25,
        )
        if res["rc"] != 0 or "|" not in res["out"]:
            raise RuntimeError(f"Không kết nối được Google Chrome đang mở: {res['err'] or res['out']}")
        parts = res["out"].split("|", 2)
        self.window_id = parts[0]
        self.tab_index = int(parts[1])
        return {"window_id": self.window_id, "tab_index": self.tab_index, "url": parts[2] if len(parts) > 2 else ""}

    def eval_js(self, js_code: str, parse_json: bool = False, timeout: int = 35) -> Any:
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write(js_code)
            js_path = tf.name
        try:
            script = '''
on run argv
    set wIdStr to item 1 of argv
    set tIdx to (item 2 of argv) as integer
    set jsFile to item 3 of argv
    set kw to item 4 of argv
    set jsCode to read POSIX file jsFile as «class utf8»
    tell application "Google Chrome"
        repeat with w in windows
            if (id of w as text) = wIdStr then
                if tIdx <= (count of tabs of w) then
                    return execute tab tIdx of w javascript jsCode
                end if
            end if
        end repeat
        repeat with w in windows
            repeat with t in tabs of w
                if (URL of t) contains kw then
                    return execute t javascript jsCode
                end if
            end repeat
        end repeat
    end tell
    return "__TAB_NOT_FOUND__"
end run
'''
            res = _run_osascript(script, [str(self.window_id), str(self.tab_index), js_path, self.url_keyword], timeout=timeout)
            if res["rc"] != 0:
                err_msg = res["err"] or res["out"]
                if "Apple Events" in err_msg or "JavaScript" in err_msg:
                    raise RuntimeError(
                        "Chrome chưa bật 'Allow JavaScript from Apple Events' "
                        "(Vào Chrome -> View -> Developer -> Allow JavaScript from Apple Events)."
                    )
                raise RuntimeError(f"Lỗi chạy JS trên Chrome: {err_msg}")
            out = res["out"]
            if parse_json:
                if not out or out in ("missing value", "null", "undefined", "__TAB_NOT_FOUND__"):
                    return None
                return json.loads(out)
            return out
        finally:
            try:
                os.unlink(js_path)
            except Exception:
                pass


def _resolve_brand_root(brand_key: str, brand_cfg: Optional[dict] = None) -> Optional[str]:
    try:
        from POST.daily_photo_poster import load_brands, resolve_brand_folder_path
        if brand_cfg is None:
            brand_cfg = load_brands().get(brand_key, {})
        p = resolve_brand_folder_path(brand_cfg or {})
        if p and os.path.isdir(p):
            return p
    except Exception:
        pass
    bname = (brand_cfg or {}).get("name") or brand_key
    cand = os.path.join(AFFILIATE_ROOT, bname)
    return cand if os.path.isdir(cand) else None


def scan_local_affiliate_products(brand_key: str, brand_cfg: Optional[dict] = None) -> List[Dict[str, Any]]:
    """Quét nhanh toàn bộ link Shopee Affiliate có sẵn trong máy cho kênh (CSV + thư mục video + Link customed)."""
    root_dir = _resolve_brand_root(brand_key, brand_cfg)
    if not root_dir or not os.path.isdir(root_dir):
        return []

    found: List[Dict[str, Any]] = []
    seen_links = set()

    def _add(name: str, link: str, link_goc: str = "", video_folder: str = "", source: str = "local"):
        lk = str(link or "").strip().rstrip(".,;)")
        if not lk or ("shopee.vn" not in lk.lower() and "shp.ee" not in lk.lower()):
            return
        if lk in seen_links:
            return
        seen_links.add(lk)
        clean_name = re.sub(r"\s+", " ", str(name or "").strip())
        if not clean_name or clean_name.startswith("http"):
            clean_name = "Sản phẩm Shopee nổi bật"
        found.append({
            "name": clean_name,
            "link": lk,
            "link_goc": str(link_goc or "").strip(),
            "video_folder": video_folder,
            "source": source,
        })

    # 1. Quét các file CSV DANH_SACH_LINK_GOC_VA_RUT_GON_*.csv trong thư mục kênh (có đủ tên SP + link gốc + link rút gọn!)
    for csv_path in sorted(glob.glob(os.path.join(root_dir, "*.csv"))):
        try:
            with open(csv_path, "r", encoding="utf-8-sig", errors="ignore") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    short_link = ""
                    orig_link = ""
                    prod_name = ""
                    for k, v in (row or {}).items():
                        kl = str(k or "").strip().lower()
                        val = str(v or "").strip()
                        if not val:
                            continue
                        if "tên sản phẩm" in kl or kl == "name":
                            prod_name = val
                        elif "link rút gọn đại diện" in kl or ("rút gọn" in kl and not short_link):
                            m = re.search(r"https?://(?:s\.shopee\.vn|shp\.ee)/[^\s,\"']+", val)
                            if m:
                                short_link = m.group(0)
                        elif "link gốc" in kl:
                            m = re.search(r"https?://[^\s,\"']+", val)
                            if m:
                                orig_link = m.group(0)
                    if short_link:
                        _add(prod_name, short_link, link_goc=orig_link, video_folder="", source="local_csv")
        except Exception:
            pass

    # 2. Quét các thư mục con trong video_việt_hóa (ưu tiên gắn đúng video_folder chứa link đó!)
    vh_dir = None
    for dname in ("video_việt_hóa", "Video_việt_hóa"):
        cand = os.path.join(root_dir, dname)
        if os.path.isdir(cand):
            vh_dir = cand
            break

    if vh_dir:
        for cur_root, dirs, files in os.walk(vh_dir):
            # Bỏ qua thư mục _article_images để không tự quét lại chính mình
            dirs[:] = [d for d in dirs if not d.startswith("_article_images")]
            for fn in files:
                if not fn.lower().endswith(".txt"):
                    continue
                fpath = os.path.join(cur_root, fn)
                try:
                    txt = open(fpath, "r", encoding="utf-8", errors="ignore").read()
                    for line in txt.splitlines():
                        m = re.search(r"https?://(?:s\.shopee\.vn|shp\.ee|shopee\.vn)/[^\s\"'<>]+", line)
                        if m:
                            lnk = m.group(0)
                            label = line.replace(lnk, "").strip(" :-–—•👉🔗\t")
                            if not label:
                                label = os.path.basename(cur_root)
                            _add(label, lnk, video_folder=cur_root, source="video_folder_txt")
                except Exception:
                    pass

    # 3. Quét thêm thư mục Link customed nếu có
    lc_dir = os.path.join(root_dir, "Link customed")
    if os.path.isdir(lc_dir):
        for cur_root, _, files in os.walk(lc_dir):
            for fn in files:
                if not fn.lower().endswith(".txt"):
                    continue
                try:
                    txt = open(os.path.join(cur_root, fn), "r", encoding="utf-8", errors="ignore").read()
                    for line in txt.splitlines():
                        m = re.search(r"https?://(?:s\.shopee\.vn|shp\.ee)/[^\s\"'<>]+", line)
                        if m:
                            lnk = m.group(0)
                            label = line.replace(lnk, "").strip(" :-–—•👉🔗\t") or os.path.splitext(fn)[0]
                            _add(label, lnk, video_folder="", source="link_customed")
                except Exception:
                    pass

    # Lọc ưu tiên sản phẩm chưa đăng trong lịch sử gần đây
    recent_links = set()
    try:
        from POST.daily_photo_poster import load_photo_history
        for item in load_photo_history()[-80:]:
            if item.get("brand_key") == brand_key and item.get("product_link"):
                recent_links.add(str(item["product_link"]).strip())
    except Exception:
        pass

    fresh = [x for x in found if x["link"] not in recent_links]
    used = [x for x in found if x["link"] in recent_links]
    random.shuffle(fresh)
    random.shuffle(used)
    return fresh + used


def _pick_target_article_dir(brand_key: str, brand_cfg: dict, product_name: str, video_folder: str = "") -> str:
    """Lưu ảnh bài viết vào <folder_chứa_video>/_article_images/<slug>/ để gọn gàng và không đụng pipeline video."""
    base_video_dir = video_folder if (video_folder and os.path.isdir(video_folder)) else ""
    if not base_video_dir:
        root_dir = _resolve_brand_root(brand_key, brand_cfg)
        if root_dir:
            for dname in ("video_việt_hóa", "Video_việt_hóa"):
                cand = os.path.join(root_dir, dname)
                if os.path.isdir(cand):
                    base_video_dir = cand
                    break
            if not base_video_dir:
                base_video_dir = root_dir
    if not base_video_dir:
        base_video_dir = os.path.join(BASE_DIR, "scratch")
    slug = f"{_slugify(product_name)}_{int(time.time()) % 100000}"
    out_dir = os.path.join(base_video_dir, "_article_images", slug)
    os.makedirs(os.path.join(out_dir, "raw"), exist_ok=True)
    return out_dir


def _clean_product_name(name: str) -> str:
    """Làm sạch tên sản phẩm mà KHÔNG cắt mất nội dung khi tên bị bọc trong ngoặc đơn/ngoặc vuông."""
    s = re.sub(r"[\s\t\n]+", " ", str(name or "")).strip()
    while s.startswith("(") and s.endswith(")") and len(s) > 4:
        inner = s[1:-1].strip()
        if inner.count("(") == inner.count(")"):
            s = inner
        else:
            break
    return s.strip() or "Sản phẩm Shopee nổi bật"


class ShopeeProductUnavailableError(Exception):
    """Sản phẩm Shopee không tồn tại, đã ngừng kinh doanh, bị khóa hoặc đã hết hàng."""
    pass


def _download_shopee_gallery_via_chrome_bg(
    target_url: str,
    raw_dir: str,
    max_images: int = 10,
    log_cb=None,
) -> Tuple[str, List[str]]:
    """
    Mở link sản phẩm Shopee trong 1 TAB CHẠY NGẦM của Google Chrome thật (đúng tài khoản Shopee đang đăng nhập,
    KHÔNG bật cửa sổ mới, KHÔNG nhảy tab làm việc), bấm mở Lightbox bộ ảnh sản phẩm để lấy TOÀN BỘ ảnh HD
    (đúng ảnh sản phẩm trong gallery, không lấy ảnh rác/Bing), tải hết vào raw_dir rồi đóng đúng tab đó.
    """
    log = log_cb or print
    if sys.platform != "darwin" or not target_url:
        return "", []

    # 1. Mở 1 tab chạy ngầm ở cuối cửa sổ Chrome đang mở (không kích hoạt, trả lại active tab ngay)
    open_sc = '''
on run argv
    set targetUrl to item 1 of argv
    tell application "Google Chrome"
        if (count of windows) = 0 then return "__NO_WIN__"
        set targetWinId to ""
        repeat with w in windows
            repeat with t in tabs of w
                if (URL of t) contains "localhost:5001" or (URL of t) contains "shopee.vn" then
                    set targetWinId to (id of w as text)
                    exit repeat
                end if
            end repeat
            if targetWinId is not "" then exit repeat
        end repeat
        if targetWinId is "" then set targetWinId to (id of front window as text)
        repeat with w in windows
            if (id of w as text) = targetWinId then
                set prevIdx to active tab index of w
                set nt to make new tab at end of tabs of w with properties {URL:targetUrl}
                set active tab index of w to prevIdx
                return targetWinId & "|" & (id of nt as text)
            end if
        end repeat
    end tell
    return "__ERR__"
end run
'''
    res_open = _run_osascript(open_sc, [target_url], timeout=20)
    if res_open["rc"] != 0 or "|" not in res_open["out"]:
        return "", []
    _, tab_id = res_open["out"].split("|", 1)

    def _exec_tab(js_code: str, parse_json: bool = False):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write(js_code)
            jp = tf.name
        try:
            sc = '''
on run argv
    set tIdStr to item 1 of argv
    set jsFile to item 2 of argv
    set jsCode to read POSIX file jsFile as «class utf8»
    tell application "Google Chrome"
        repeat with w in windows
            repeat with t in tabs of w
                if (id of t as text) = tIdStr then
                    return execute t javascript jsCode
                end if
            end repeat
        end repeat
    end tell
    return "__GONE__"
end run
'''
            r = _run_osascript(sc, [tab_id, jp], timeout=25)
            out = r["out"]
            if parse_json:
                if not out or out in ("missing value", "null", "undefined", "__GONE__"):
                    return None
                return json.loads(out)
            return out
        finally:
            try:
                os.unlink(jp)
            except Exception:
                pass

    def _close_tab():
        sc = '''
on run argv
    set tIdStr to item 1 of argv
    tell application "Google Chrome"
        repeat with w in windows
            repeat with t in tabs of w
                if (id of t as text) = tIdStr then
                    close t
                    return "CLOSED"
                end if
            end repeat
        end repeat
    end tell
end run
'''
        try:
            _run_osascript(sc, [tab_id], timeout=10)
        except Exception:
            pass

    detected_title = ""
    img_urls: List[str] = []
    unavailable_reason = ""
    try:
        log("  🛍️ Đang mở trang Shopee ở tab nền Chrome để kiểm tra tình trạng & lấy trọn bộ ảnh sản phẩm gốc...")
        # Chờ trang Shopee chuyển hướng xong từ s.shopee.vn -> shopee.vn, đồng thời kiểm tra ngay SP còn hoạt động & còn hàng không
        for _ in range(16):
            time.sleep(1.1)
            st = _exec_tab('''(() => {
                const host = String(location.hostname || '').toLowerCase();
                if (host === 's.shopee.vn' || host.includes('shope.ee')) {
                    return JSON.stringify({ ready: false, redirecting: true });
                }
                const bodyText = (document.body ? (document.body.innerText || '') : '').toLowerCase();
                const deadPatterns = [
                    'sản phẩm này không tồn tại',
                    'sản phẩm không tồn tại',
                    'sản phẩm đã bị xóa',
                    'sản phẩm không khả dụng',
                    'ngừng kinh doanh',
                    'sản phẩm tạm khóa',
                    'cửa hàng đang tạm nghỉ',
                    'shop đang tạm nghỉ',
                    "product doesn't exist",
                    'item not found'
                ];
                for (const p of deadPatterns) {
                    if (bodyText.includes(p)) {
                        return JSON.stringify({ ready: true, unavailable: true, reason: p });
                    }
                }
                const imgs = Array.from(document.querySelectorAll('img')).filter(i => {
                    const s = i.src || i.getAttribute('data-src') || '';
                    return s.includes('susercontent.com/file/') && i.naturalWidth >= 150;
                });
                const isReady = imgs.length >= 2 && document.readyState === 'complete';
                if (isReady) {
                    const briefing = document.querySelector('section.product-briefing, [class*="product-briefing"], main') || document.body;
                    const bTxt = (briefing ? (briefing.innerText || '') : '').toLowerCase();
                    const oosPatterns = ['hết hàng', 'đã bán hết', 'tạm hết hàng', '0 sản phẩm có sẵn', 'sold out', 'out of stock'];
                    // Kiểm tra nút Mua Ngay / Thêm Vào Giỏ Hàng
                    const buyBtns = Array.from(briefing.querySelectorAll('button')).filter(b => {
                        const t = (b.innerText || '').toLowerCase();
                        return t.includes('mua ngay') || t.includes('buy now') || t.includes('thêm vào giỏ');
                    });
                    const allBuyDisabled = buyBtns.length > 0 && buyBtns.every(b => b.disabled || b.getAttribute('aria-disabled') === 'true' || (b.className || '').toLowerCase().includes('disabled'));
                    if (allBuyDisabled) {
                        return JSON.stringify({ ready: true, unavailable: true, reason: 'nút mua hàng bị khóa / hết hàng' });
                    }
                    // Chỉ báo hết hàng nếu không có nút mua hoạt động hoặc cụm '0 sản phẩm có sẵn' / 'đã bán hết' xuất hiện rõ trong khung sản phẩm
                    for (const op of oosPatterns) {
                        if (bTxt.includes(op) && (buyBtns.length === 0 || op === '0 sản phẩm có sẵn' || op === 'đã bán hết')) {
                            return JSON.stringify({ ready: true, unavailable: true, reason: op });
                        }
                    }
                }
                return JSON.stringify({ ready: isReady, cnt: imgs.length, unavailable: false });
            })()''', parse_json=True) or {}
            if st.get("unavailable"):
                unavailable_reason = st.get("reason") or "Sản phẩm không hoạt động hoặc hết hàng"
                break
            if st.get("ready"):
                break

        if unavailable_reason:
            raise ShopeeProductUnavailableError(unavailable_reason)

        # Bấm vào ảnh chính sản phẩm để mở Lightbox Gallery hiển thị TOÀN BỘ 10-15 ảnh sản phẩm
        _exec_tab('''(() => {
            const briefing = document.querySelector('section.product-briefing, [class*="product-briefing"], main') || document;
            const mainImg = Array.from(briefing.querySelectorAll('img')).find(i => {
                const s = i.src || '';
                const r = i.getBoundingClientRect();
                return s.includes('susercontent.com/file/') && r.width >= 260 && r.height >= 260;
            });
            if (mainImg) {
                mainImg.click();
                if (mainImg.parentElement) mainImg.parentElement.click();
                return 'CLICKED_MAIN';
            }
            return 'NO_MAIN';
        })()''')
        time.sleep(1.8)

        # Trích xuất TẤT CẢ ảnh sản phẩm từ Lightbox Modal (ưu tiên số 1) hoặc khu vực product-briefing gallery
        extracted = _exec_tab('''(() => {
            function normUrl(u) {
                if (!u || !u.includes('susercontent.com/file/')) return '';
                let clean = u.split(' ')[0].trim();
                clean = clean.replace(/@resize_w\\d+.*$/i, '').replace(/_tn(\\?.*)?$/i, '');
                if (clean.startsWith('//')) clean = 'https:' + clean;
                return clean;
            }
            function fileKey(u) {
                const m = u.match(/\\/file\\/([^@?\\/#]+)/);
                return m ? m[1].replace(/_tn$/i, '') : u;
            }
            function isBad(u, el) {
                const low = u.toLowerCase();
                if (low.includes('avatar') || low.includes('icon') || low.includes('badge') || low.includes('frame') || low.includes('overlay') || low.includes('mall')) return true;
                // Bỏ qua thumbnail của video (thường có chữ 00:xx hoặc icon play bên cạnh)
                const par = el ? el.closest('div') : null;
                if (par) {
                    const txt = (par.innerText || '').trim();
                    if (/^\\d{1,2}:\\d{2}$/.test(txt)) return true;
                    if (par.querySelector('svg[class*="play"], [class*="video-icon"], [class*="play-icon"]')) return true;
                }
                return false;
            }

            const seenKeys = new Set();
            const out = [];
            function collectFrom(container, minDim) {
                if (!container) return;
                const imgs = Array.from(container.querySelectorAll('img, source'));
                for (const el of imgs) {
                    const raw = el.src || el.getAttribute('data-src') || (el.srcset ? el.srcset.split(',')[0].trim().split(' ')[0] : '');
                    const u = normUrl(raw);
                    if (!u) continue;
                    if (isBad(u, el)) continue;
                    if (el.tagName === 'IMG') {
                        const w = el.naturalWidth || el.getBoundingClientRect().width || 0;
                        const h = el.naturalHeight || el.getBoundingClientRect().height || 0;
                        if (w < (minDim || 40) || h < (minDim || 40)) continue;
                    }
                    const fk = fileKey(u);
                    if (!seenKeys.has(fk)) {
                        seenKeys.add(fk);
                        out.push(u);
                    }
                }
            }

            // 1. Ưu tiên Lightbox Gallery Modal (nơi Shopee liệt kê toàn bộ 10-15 ảnh sản phẩm!)
            const modal = document.querySelector('#modal, [role="dialog"], .shopee-modal__container, .modal');
            if (modal && modal.querySelectorAll('img[src*="susercontent.com/file/"]').length >= 2) {
                collectFrom(modal, 40);
            }

            // 2. Bổ sung thêm từ khu vực product-briefing (strip thumbnail bên dưới ảnh chính)
            if (out.length < 4) {
                const briefing = document.querySelector('section.product-briefing, [class*="product-briefing"]');
                if (briefing) {
                    // Chỉ lấy ảnh ở nửa trái (gallery), bỏ phần shop avatar / phân loại quá nhỏ (<55px)
                    const leftCol = briefing.firstElementChild || briefing;
                    collectFrom(leftCol, 55);
                }
            }

            // 3. Fallback: tất cả ảnh sản phẩm lớn ở phần đầu trang (y < 900)
            if (out.length === 0) {
                const allTop = Array.from(document.querySelectorAll('img')).filter(i => {
                    const r = i.getBoundingClientRect();
                    return r.top >= 0 && r.top < 900 && r.width >= 60 && r.height >= 60;
                });
                for (const el of allTop) {
                    const u = normUrl(el.src || el.getAttribute('data-src') || '');
                    if (!u || isBad(u, el)) continue;
                    const fk = fileKey(u);
                    if (!seenKeys.has(fk)) { seenKeys.add(fk); out.push(u); }
                }
            }

            const h1 = document.querySelector('h1');
            let title = h1 ? (h1.innerText || '').trim() : (document.title || '').replace(/\\|\\s*Shopee.*$/i, '').trim();
            return JSON.stringify({ title, urls: out });
        })()''', parse_json=True) or {}

        detected_title = _clean_product_name(extracted.get("title") or "") if extracted.get("title") else ""
        img_urls = extracted.get("urls") or []
    finally:
        _close_tab()

    saved_imgs: List[str] = []
    if img_urls:
        import requests
        os.makedirs(raw_dir, exist_ok=True)
        for idx_u, iu in enumerate(img_urls[:max_images], 1):
            try:
                rr = requests.get(
                    iu,
                    headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36", "Referer": "https://shopee.vn/"},
                    timeout=15,
                )
                if rr.status_code == 200 and len(rr.content) > 6000:
                    ext = ".png" if rr.content[:4] == b"\x89PNG" else ".jpg"
                    out_p = os.path.join(raw_dir, f"shopee_gallery_{idx_u:02d}{ext}")
                    with open(out_p, "wb") as wf:
                        wf.write(rr.content)
                    saved_imgs.append(out_p)
            except Exception:
                pass
        log(f"  ✅ [Shopee Chrome Gallery] Đã tải {len(saved_imgs)}/{len(img_urls)} ảnh sản phẩm gốc HD vào raw/!")

    return detected_title, saved_imgs


def download_shopee_gallery(
    product_link: str,
    raw_dir: str,
    link_goc: str = "",
    product_name: str = "",
    max_images: int = 10,
    log_cb=None,
) -> Tuple[str, List[str]]:
    """Tải TOÀN BỘ ảnh sản phẩm gốc Shopee vào raw_dir (ưu tiên lấy đủ gallery trực tiếp trên Chrome thật)."""
    log = log_cb or print
    os.makedirs(raw_dir, exist_ok=True)
    saved_imgs: List[str] = []
    detected_title = _clean_product_name(product_name) if product_name else ""

    urls_to_try = [u for u in [link_goc, product_link] if u and str(u).strip()]

    # 1. ƯU TIÊN SỐ 1: Lấy TRỌN BỘ ảnh gallery thật trực tiếp từ trang Shopee qua tab nền Chrome đang đăng nhập!
    if urls_to_try:
        try:
            t_ch, ch_imgs = _download_shopee_gallery_via_chrome_bg(
                target_url=urls_to_try[0],
                raw_dir=raw_dir,
                max_images=max_images,
                log_cb=log,
            )
            if t_ch and (not detected_title or detected_title == "Sản phẩm Shopee nổi bật"):
                detected_title = t_ch
            for p in ch_imgs:
                if p and os.path.exists(p) and os.path.getsize(p) > 4000 and p not in saved_imgs:
                    saved_imgs.append(p)
        except ShopeeProductUnavailableError:
            # TUYỆT ĐỐI KHÔNG fallback sang ảnh cache khi sản phẩm đã chết / hết hàng -> ném thẳng để chuyển sang SP khác!
            raise
        except Exception as e_ch:
            log(f"  ⚠️ Shopee Chrome Gallery: {e_ch}")

    # 2. Fallback nếu Chrome không mở được hoặc lấy < 2 ảnh: thử fetch_shopee_product_images
    if len(saved_imgs) < 2:
        try:
            from POST.daily_photo_poster import fetch_shopee_product_images
            for u in urls_to_try:
                t_got, imgs = fetch_shopee_product_images(u, output_dir=raw_dir, max_images=max_images)
                if t_got and (not detected_title or detected_title == "Sản phẩm Shopee nổi bật"):
                    detected_title = _clean_product_name(t_got)
                for p in (imgs or []):
                    if p and os.path.exists(p) and os.path.getsize(p) > 4000 and p not in saved_imgs:
                        saved_imgs.append(p)
                if len(saved_imgs) >= 2:
                    break
        except Exception as e1:
            log(f"  ⚠️ fetch_shopee_product_images: {e1}")

    # 3. Fallback cuối: shopee_image_helper
    if len(saved_imgs) == 0:
        try:
            from shopee_image_helper import fetch_shopee_image_with_fallbacks
            for u in urls_to_try:
                res = fetch_shopee_image_with_fallbacks(u, save_dir=raw_dir, file_prefix="shopee_raw")
                if isinstance(res, dict):
                    p = res.get("saved_path") or res.get("local_path") or ""
                    if res.get("title") and (not detected_title or detected_title == "Sản phẩm Shopee nổi bật"):
                        detected_title = _clean_product_name(res["title"])
                    if p and os.path.exists(p) and os.path.getsize(p) > 4000 and p not in saved_imgs:
                        saved_imgs.append(p)
                        break
        except Exception as e2:
            log(f"  ⚠️ shopee_image_helper: {e2}")

    return detected_title, saved_imgs[:max_images]


ANGLE_PROMPTS_VI = [
    "góc chụp chính diện thương mại cao cấp (hero lifestyle shot) với ánh sáng tự nhiên sắc nét, bối cảnh đời thực hiện đại gọn gàng",
    "góc chụp trải nghiệm thực tế đang sử dụng sản phẩm trong đời sống hằng ngày, tạo cảm giác chân thật và tiện lợi rõ rệt",
    "góc chụp cận cảnh chi tiết (macro close-up) làm nổi bật chất liệu, đường nét hoàn thiện cao cấp và điểm đáng tiền của sản phẩm",
    "góc chụp flatlay thẩm mỹ từ trên xuống theo phong cách Pinterest tối giản, bố trí hài hòa cùng vài phụ kiện đồng điệu",
    "góc chụp trình bày công dụng / tính năng nổi bật trực quan của sản phẩm trong không gian sáng sủa ấm cúng",
    "góc chụp phối cảnh góc phòng / bàn làm việc thực tế với sản phẩm đặt làm điểm nhấn nổi bật",
    "góc chụp nghiêng 45 độ chuyên nghiệp chuẩn lookbook e-commerce, ánh sáng mềm mịn nổi khối sản phẩm",
    "góc chụp so sánh gọn gàng / sắp xếp khoa học cho thấy hiệu quả thực tế khi sử dụng sản phẩm",
    "góc chụp cầm trên tay hoặc đặt trong túi/kệ để người xem hình dung rõ kích thước nhỏ gọn tiện dụng",
    "góc chụp tổng thể bộ sản phẩm và phụ kiện đi kèm sắc nét, phông nền trung tính sang trọng",
]


def _normalize_article_caption(text: str) -> str:
    """Loại bỏ câu CTA 'Link săn sale chính hãng...', bỏ hoàn toàn #shopeehaul và ép toàn bộ hashtag sang chữ thường."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    cleaned_lines = []
    for ln in raw.splitlines():
        low = ln.lower()
        if (
            "link săn sale chính hãng" in low
            or "để ngay dưới bình luận" in low
            or "link mua mình để dưới bình luận" in low
            or "link sản phẩm mình để dưới bình luận" in low
        ):
            continue
        cleaned_lines.append(ln)
    out = "\n".join(cleaned_lines).strip()
    # Ép 100% hashtag sang chữ thường không viết hoa
    out = re.sub(r"#([^\s#]+)", lambda m: "#" + m.group(1).lower(), out)
    # Loại bỏ tuyệt đối #shopeehaul
    out = re.sub(r"(?i)(?:^|(?<=\s))#shopeehaul\b[ \t]*", "", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out


def _extract_product_specific_hashtags(product_name: str, brand_tag: str = "", max_tags: int = 6) -> List[str]:
    """Tạo danh sách hashtag sát sản phẩm từ tên sản phẩm (100% chữ thường không dấu, không chứa #shopeehaul)."""
    import unicodedata
    txt = str(product_name or "").strip().lower()
    txt = unicodedata.normalize("NFD", txt)
    txt = "".join(ch for ch in txt if unicodedata.category(ch) != "Mn")
    txt = txt.replace("đ", "d")
    words = re.findall(r"[a-z0-9]+", txt)
    stop = {
        "bo", "cai", "chiec", "loai", "hang", "san", "pham", "chinh", "hang", "cao", "cap",
        "gia", "re", "sieu", "dep", "xinh", "hot", "moi", "nhat", "cho", "cua", "va", "voi",
        "co", "khong", "da", "nang", "tien", "loi", "thong", "minh", "dung", "cu", "thiet", "bi",
        "full", "size", "combo", "set", "sale", "freeship", "shopee", "shopeehaul", "mall",
        "chuyennoithatt", "chuyen", "shop", "store", "official", "vn", "2024", "2025", "2026"
    }
    meaningful = [w for w in words if len(w) >= 2 and w not in stop]
    tags: List[str] = []
    # Ghép cụm 2 từ liên tiếp tạo hashtag cụ thể (vd: naoraucu, luoidaoinox)
    for i in range(len(meaningful) - 1):
        cand = f"{meaningful[i]}{meaningful[i+1]}"
        if 5 <= len(cand) <= 22 and cand not in tags and cand != "shopeehaul":
            tags.append(cand)
        if len(tags) >= max_tags - 1:
            break
    # Bổ sung cụm 3 từ nếu còn ít
    if len(tags) < 3 and len(meaningful) >= 3:
        cand3 = f"{meaningful[0]}{meaningful[1]}{meaningful[2]}"
        if 6 <= len(cand3) <= 24 and cand3 not in tags:
            tags.insert(0, cand3)
    bt = re.sub(r"[^a-z0-9]", "", str(brand_tag or "").lower())
    if bt and bt != "shopeehaul" and bt not in tags:
        tags.append(bt)
    return [f"#{t}" for t in tags[:max_tags]]


def generate_article_caption_with_gemini(
    brand_key: str,
    product_name: str,
    image_count: int = 1,
    brand_cfg: Optional[dict] = None,
) -> Dict[str, Any]:
    """
    Dùng Gemini API Key (tự xoay vòng trong kho gemini_quota_monitor) tạo caption bài viết Affiliate chuẩn:
    - KHÔNG có dòng '👉 Link săn sale chính hãng mình để ngay dưới bình luận nha cả nhà 👇'
    - Hashtag BÁM SÁT CHÍNH XÁC sản phẩm đang đăng (tên loại, công dụng, chất liệu), KHÔNG chung chung
    - TUYỆT ĐỐI KHÔNG dùng #shopeehaul
    - Toàn bộ hashtag viết CHỮ THƯỜNG 100% (không viết hoa)
    """
    from POST.daily_photo_poster import load_brands, BRAND_DEFAULT_HASHTAGS, BRAND_HOOK_TEMPLATES

    if brand_cfg is None:
        brand_cfg = load_brands().get(brand_key, {})
    brand_name = (brand_cfg or {}).get("name") or brand_key
    clean_name = _clean_product_name(product_name)

    base_tags = [
        str(t).replace(" ", "").lower()
        for t in BRAND_DEFAULT_HASHTAGS.get(brand_key, [brand_key.replace("_", "")])
        if str(t).replace(" ", "").lower() != "shopeehaul"
    ]
    brand_tag = base_tags[0] if base_tags else re.sub(r"[^a-z0-9]", "", brand_key.lower())

    prompt = f"""Bạn là chuyên gia viết nội dung review Affiliate mạng xã hội (Facebook, Instagram, Threads, YouTube Cộng đồng, TikTok Photo, Pinterest) cho kênh "{brand_name}".

Sản phẩm cần viết bài: "{clean_name}"
Số lượng ảnh đăng kèm: {max(1, int(image_count or 1))} ảnh.

Hãy viết 1 caption bài đăng tiếng Việt thật tự nhiên, cuốn hút, gần gũi, tạo cảm giác muốn tìm hiểu và mua hàng:
1. Dòng 1: 1 câu Hook ngắn gọn bắt mắt (kèm 1-2 emoji phù hợp).
2. Đoạn giữa: 3-4 gạch đầu dòng (•) nêu điểm nổi bật, trải nghiệm thực tế, lý do đáng mua của sản phẩm (tuyệt đối KHÔNG bịa giá tiền cụ thể hay phần trăm giảm giá).
3. Dòng cuối cùng: 5-6 hashtag CHUYÊN SÂU, BÁM SÁT CHÍNH XÁC sản phẩm "{clean_name}" (gồm 4-5 hashtag mô tả đúng tên loại sản phẩm, công dụng, chất liệu, đối tượng dùng — ví dụ nếu là dụng cụ nạo rau củ inox thì dùng #naoraucu #dungcunaoraucu #baoraucudanang #luoidaoinox304 #dungcunhabep — và kèm đúng 1 hashtag tên kênh #{brand_tag}).

QUY TẮC BẮT BUỘC:
- ĐỘ DÀI GỌN GÀNG: Tổng toàn bộ caption (bao gồm cả dòng hashtag cuối) giữ trong khoảng 320-450 ký tự để hiển thị trọn vẹn 100% không bị cắt chữ trên Threads và Pinterest.
- TUYỆT ĐỐI KHÔNG viết câu "Link săn sale chính hãng mình để ngay dưới bình luận nha cả nhà" hay bất kỳ câu kêu gọi xem link dưới bình luận nào.
- HASHTAG PHẢI SÁT VỚI SẢN PHẨM ĐANG ĐĂNG: KHÔNG dùng các hashtag chung chung vô nghĩa không liên quan trực tiếp đến sản phẩm (như #meovatcuocsong, #tienichgiadinh, #affiliatemarketing, #trending).
- TUYỆT ĐỐI CẤM dùng hashtag #shopeehaul (không được xuất hiện dưới bất kỳ hình thức nào).
- TẤT CẢ HASHTAG BẮT BUỘC VIẾT CHỮ THƯỜNG 100%, viết liền không dấu, KHÔNG viết hoa bất kỳ chữ cái nào (ví dụ đúng: #naoraucu #dungcunaoraucu #{brand_tag}; sai: #NaoRauCu #ShopeeHaul).
- Trả về đúng nội dung bài đăng hoàn chỉnh, không thêm lời giải thích mở đầu hay dấu ngoặc kép bao quanh."""

    api_key = ""
    try:
        from gemini_quota_monitor import get_active_gemini_key, record_gemini_usage, record_gemini_429
        api_key = get_active_gemini_key("gemini-flash-lite-latest")
    except Exception:
        record_gemini_usage = None
        record_gemini_429 = None
        api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""

    if api_key:
        try:
            from google import genai
            models_to_try = ["gemini-flash-lite-latest", "gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-flash-latest"]
            tried_keys = set()
            cur_key = api_key
            for _ in range(4):
                if not cur_key or cur_key in tried_keys:
                    break
                tried_keys.add(cur_key)
                client = genai.Client(api_key=cur_key)
                last_429_err = ""
                last_429_model = ""
                for m_name in models_to_try:
                    try:
                        resp = client.models.generate_content(model=m_name, contents=prompt)
                        txt = (resp.text or "").strip() if resp else ""
                        if txt:
                            if record_gemini_usage:
                                try:
                                    record_gemini_usage(cur_key, m_name, f"Viết caption bài viết ({brand_name})")
                                except Exception:
                                    pass
                            # Gỡ markdown code fence nếu có
                            txt = re.sub(r"^```[a-zA-Z]*\s*", "", txt)
                            txt = re.sub(r"\s*```$", "", txt)
                            final_cap = _normalize_article_caption(txt)
                            if final_cap:
                                return {"success": True, "caption": final_cap, "source": "gemini_api", "model": m_name}
                    except Exception as e_m:
                        es = str(e_m)
                        if "429" in es or "RESOURCE_EXHAUSTED" in es:
                            last_429_err = es
                            last_429_model = m_name
                if last_429_err and record_gemini_429:
                    r429 = record_gemini_429(cur_key, last_429_model or "gemini-flash-lite-latest", f"Viết caption bài viết ({brand_name})", last_429_err)
                    rot = r429.get("rotated_key")
                    if rot and rot not in tried_keys:
                        cur_key = rot
                        continue
                break
        except Exception:
            pass

    # Fallback sạch (không có dòng CTA cũ, hashtag 100% chữ thường)
    hook_list = BRAND_HOOK_TEMPLATES.get(brand_key, [
        "Món đồ siêu ưng ý mà mình muốn chia sẻ ngay cho cả nhà nè! ✨",
        "Đúng là chân ái, vừa đẹp vừa tiện dùng hằng ngày luôn á 💖",
        "Review chân thực cho ai đang phân vân có nên rước em này về không nha 🔥",
    ])
    hook = random.choice(hook_list)
    highlights = [
        f"• Sản phẩm: {clean_name}",
        "• Thiết kế gọn đẹp, dễ sử dụng và tối ưu trải nghiệm hằng ngày",
        "• Chất liệu hoàn thiện chắc chắn, đáng tiền so với tầm giá",
        "• Phù hợp dùng cá nhân hoặc làm quà tặng đều rất xịn xò",
    ]
    prod_tags = _extract_product_specific_hashtags(clean_name, brand_tag=brand_tag, max_tags=6)
    fb_tags_str = " ".join(prod_tags) if prod_tags else f"#{brand_tag}"
    fb_cap = _normalize_article_caption(f"{hook}\n\n" + "\n".join(highlights) + f"\n\n{fb_tags_str}")
    return {"success": True, "caption": fb_cap, "source": "fallback", "model": ""}


def generate_affiliate_images_via_gemini_api(
    raw_images: List[str],
    product_name: str,
    output_dir: str,
    image_count: int = 1,
    log_cb=None,
) -> Dict[str, Any]:
    """
    Tạo N ảnh Affiliate mới bằng Gemini Image API (tự động xoay vòng key trong gemini_quota_monitor)
    dựa trên bộ ảnh sản phẩm gốc Shopee.
    """
    log = log_cb or print
    valid_imgs = [p for p in (raw_images or []) if p and os.path.exists(p) and os.path.getsize(p) > 2000][:10]
    if not valid_imgs:
        return {"success": False, "error": "Không có ảnh sản phẩm đầu vào để gửi lên Gemini API."}

    n_target = max(1, min(10, int(image_count or 1)))
    os.makedirs(output_dir, exist_ok=True)

    try:
        from PIL import Image as _PILImage
        from io import BytesIO
    except Exception as e_pil:
        return {"success": False, "error": f"Thiếu thư viện Pillow (PIL): {e_pil}"}

    try:
        from google import genai
        from google.genai import types
    except Exception as e_g:
        return {"success": False, "error": f"Thiếu thư viện google-genai: {e_g}"}

    try:
        from gemini_quota_monitor import get_active_gemini_key, record_gemini_usage, record_gemini_429
    except Exception:
        get_active_gemini_key = None
        record_gemini_usage = None
        record_gemini_429 = None

    pil_refs = []
    for rp in valid_imgs:
        try:
            pil_refs.append(_PILImage.open(rp).convert("RGB"))
        except Exception:
            pass
    if not pil_refs:
        return {"success": False, "error": "Không đọc được ảnh gốc Shopee để gửi Gemini API."}

    img_models = ["gemini-2.5-flash-image", "gemini-3.1-flash-image", "gemini-3.1-flash-lite-image", "gemini-3-pro-image"]
    generated_paths: List[str] = []
    last_err_msg = ""
    had_429 = False

    for idx in range(1, n_target + 1):
        angle = ANGLE_PROMPTS_VI[(idx - 1) % len(ANGLE_PROMPTS_VI)]
        prompt_text = (
            f"Based on these reference product photos ({product_name}), generate 1 brand-new high-resolution 4:5 affiliate marketing photograph "
            f"(variation #{idx} of {n_target}): {angle}. "
            f"Preserve the exact product design, shape, color, and authentic branding from the reference photos. "
            f"Make the scene realistic, crisp, bright, and social-media ready. "
            f"Do NOT include any price numbers, discount percentages, watermarks, or store logos."
        )
        log(f"🔑 [Gemini API] Đang tạo ảnh {idx}/{n_target} ({angle[:45]}...)...")

        cur_key = get_active_gemini_key("gemini-2.5-flash-image") if get_active_gemini_key else (os.environ.get("GEMINI_API_KEY") or "")
        if not cur_key:
            return {"success": False, "error": "Chưa có Gemini API Key nào trong kho."}

        tried_keys = set()
        img_saved_this = False
        for _ in range(4):
            if not cur_key or cur_key in tried_keys:
                break
            tried_keys.add(cur_key)
            client = genai.Client(api_key=cur_key)
            key_429_err = ""
            key_429_model = ""
            for m_name in img_models:
                try:
                    resp = client.models.generate_content(
                        model=m_name,
                        contents=[*pil_refs, prompt_text],
                        config=types.GenerateContentConfig(response_modalities=["IMAGE"]),
                    )
                    parts = getattr(resp, "parts", None) or []
                    if not parts and getattr(resp, "candidates", None):
                        cand0 = resp.candidates[0]
                        parts = getattr(getattr(cand0, "content", None), "parts", None) or []
                    for part in parts:
                        inline = getattr(part, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            out_p = os.path.join(output_dir, f"generated_{idx}.jpg")
                            try:
                                im_out = _PILImage.open(BytesIO(inline.data)).convert("RGB")
                                im_out.save(out_p, "JPEG", quality=93)
                            except Exception:
                                with open(out_p, "wb") as wf:
                                    wf.write(inline.data)
                            if os.path.exists(out_p) and os.path.getsize(out_p) > 5000:
                                generated_paths.append(out_p)
                                img_saved_this = True
                                if record_gemini_usage:
                                    try:
                                        record_gemini_usage(cur_key, m_name, f"Gen ảnh bài viết API ({idx}/{n_target})")
                                    except Exception:
                                        pass
                                log(f"  ✅ [Gemini API] Đã tạo xong ảnh {idx}/{n_target} bằng {m_name} ({round(os.path.getsize(out_p)/1024, 1)} KB)")
                                break
                    if img_saved_this:
                        break
                except Exception as e_m:
                    es = str(e_m)
                    last_err_msg = es[:260]
                    if "429" in es or "RESOURCE_EXHAUSTED" in es:
                        had_429 = True
                        key_429_err = es
                        key_429_model = m_name
            if img_saved_this:
                break
            if key_429_err and record_gemini_429:
                r429 = record_gemini_429(cur_key, key_429_model or "gemini-2.5-flash-image", "Gen ảnh bài viết API", key_429_err, notify=False)
                rot = r429.get("rotated_key")
                if rot and rot not in tried_keys:
                    cur_key = rot
                    continue
            break

        if not img_saved_this and not generated_paths:
            if had_429:
                return {
                    "success": False,
                    "error": (
                        "⚠️ Các Gemini API Key hiện tại (Free Tier) đang không có hạn mức tạo ảnh (429 RESOURCE_EXHAUSTED trên model tạo ảnh). "
                        "Hãy dùng API Key đã bật Billing hoặc đổi tùy chọn sang '🌐 Chrome Gemini Web' để gen ảnh miễn phí 0đ!"
                    ),
                }
            return {"success": False, "error": f"Không tạo được ảnh bằng Gemini API: {last_err_msg or 'Không có dữ liệu ảnh trả về'}"}

    if not generated_paths:
        return {"success": False, "error": f"Không tạo được ảnh nào bằng Gemini API ({last_err_msg})"}

    return {"success": True, "image_paths": generated_paths, "image_path": generated_paths[0]}


def _is_visually_identical_to_refs(candidate_path: str, ref_paths: List[str], mae_threshold: float = 9.0) -> Optional[str]:
    """
    Kiểm tra ảnh tải về có trùng (giống y hệt hoặc chỉ thêm viền trắng) với bất kỳ ảnh Shopee gốc
    hoặc ảnh đã gen trước đó không. Trả về đường dẫn ảnh trùng nếu phát hiện.
    """
    if not candidate_path or not os.path.exists(candidate_path):
        return None
    try:
        from PIL import Image, ImageChops, ImageStat
        import hashlib

        def _md5(fp):
            h = hashlib.md5()
            with open(fp, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            return h.hexdigest()

        cand_md5 = _md5(candidate_path)

        def _trim_white_bars(im):
            # Cắt bỏ viền trắng hai bên (trường hợp Shopee/canvas pad 1:1) trước khi so sánh MAE
            bg = Image.new(im.mode, im.size, (255, 255, 255))
            diff = ImageChops.difference(im, bg)
            bbox = diff.getbbox()
            return im.crop(bbox) if bbox else im

        with Image.open(candidate_path) as cim:
            cim_rgb = cim.convert("RGB")
            cand_32 = cim_rgb.resize((32, 32), Image.Resampling.BILINEAR)
            cand_trim_32 = _trim_white_bars(cim_rgb).resize((32, 32), Image.Resampling.BILINEAR)

        for rp in (ref_paths or []):
            if not rp or not os.path.exists(rp):
                continue
            try:
                if _md5(rp) == cand_md5:
                    return rp
                with Image.open(rp) as rim:
                    rim_rgb = rim.convert("RGB")
                    ref_32 = rim_rgb.resize((32, 32), Image.Resampling.BILINEAR)
                    ref_trim_32 = _trim_white_bars(rim_rgb).resize((32, 32), Image.Resampling.BILINEAR)
                for a, b in ((cand_32, ref_32), (cand_trim_32, ref_trim_32)):
                    stat = ImageStat.Stat(ImageChops.difference(a, b))
                    mean_mae = sum(stat.mean) / max(len(stat.mean), 1)
                    if mean_mae < mae_threshold:
                        return rp
            except Exception:
                continue
    except Exception:
        return None
    return None


def generate_affiliate_image_via_gemini_web(
    raw_images: List[str],
    product_name: str,
    output_path: str,
    log_cb=None,
    angle_instruction: str = "",
    reuse_tab: Optional[_MacChromeTab] = None,
    navigate_reuse_fresh: bool = True,
    blocked_ref_paths: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Mở cuộc trò chuyện mới trên Gemini Web (trong cửa sổ Chrome mới riêng biệt),
    bật chế độ 'Tạo hình ảnh' (Nano Banana), upload ảnh sản phẩm qua DataTransfer,
    gửi prompt chuẩn affiliate (không ghi cứng giá tiền), CHỜ KHI NÀO GEMINI GEN XONG 100%
    (có nút tải xuống trong `model-response`) rồi mới trích xuất ảnh AI về output_path.
    """
    log = log_cb or print
    # Chỉ gửi tối đa 4 ảnh sản phẩm gốc nét nhất (đủ góc nhìn, upload nhanh và không bị Gemini Web từ chối/treo upload)
    valid_imgs = [p for p in (raw_images or []) if p and os.path.exists(p) and os.path.getsize(p) > 2000]
    valid_imgs = sorted(valid_imgs, key=lambda p: os.path.getsize(p), reverse=True)[:4]
    if not valid_imgs:
        return {"success": False, "error": "Không có ảnh sản phẩm đầu vào để gửi lên Gemini."}

    owns_tab = reuse_tab is None
    tab = reuse_tab
    try:
        if tab is None:
            log("🤖 [Gemini Web] Đang mở cuộc trò chuyện mới trên cửa sổ Chrome riêng...")
            tab = _MacChromeTab("gemini.google.com", "https://gemini.google.com/app?hl=vi", reuse_existing=False, new_window=True)
            tab.attach(navigate_fresh=True)
        elif navigate_reuse_fresh:
            log("🤖 [Gemini Web] Đang mở cuộc trò chuyện mới trên cửa sổ Chrome Gemini...")
            tab.eval_js("location.href = 'https://gemini.google.com/app?hl=vi'; 'OK';")
            time.sleep(2.0)

        # Chờ ô nhập prompt sẵn sàng
        ready = False
        for _ in range(25):
            time.sleep(1.2)
            st = tab.eval_js('''(() => {
                const ed = document.querySelector('rich-textarea .ql-editor, rich-textarea [contenteditable="true"], [contenteditable="true"][role="textbox"]');
                const hasSignIn = !!Array.from(document.querySelectorAll('a, button')).find(el => /^(đăng nhập|sign in)$/i.test((el.innerText || '').trim()));
                return JSON.stringify({ ready: !!ed, hasSignIn });
            })()''', parse_json=True) or {}
            if st.get("hasSignIn") and not st.get("ready"):
                return {"success": False, "error": "Google Chrome chưa đăng nhập Gemini! Vui lòng đăng nhập tại https://gemini.google.com."}
            if st.get("ready"):
                ready = True
                break

        if not ready:
            return {"success": False, "error": "Không tải được khung nhập prompt trên Gemini Web."}

        # 1. Bật công cụ "Tạo hình ảnh" (Nano Banana) nếu chưa bật — và luôn đóng menu overlay nếu mở để không chặn nút Gửi!
        log("🍌 [Gemini Web] Đang bật chế độ 'Tạo hình ảnh'...")
        plus_res = tab.eval_js('''(() => {
            const chips = Array.from(document.querySelectorAll('button, [role="button"]'));
            if (chips.some(b => /^(hình ảnh|image)$/i.test((b.innerText || '').trim()))) return 'ALREADY_ON';
            const plusBtn = chips.find(b => {
                const ar = (b.getAttribute('aria-label') || '').toLowerCase();
                return ar.includes('nội dung tải lên và công cụ') || ar.includes('upload') || ar.includes('công cụ') || ar.includes('tools');
            });
            if (plusBtn) { plusBtn.click(); return 'CLICKED_PLUS'; }
            return 'NO_PLUS';
        })()''')
        if plus_res == "CLICKED_PLUS":
            time.sleep(1.0)
            tool_res = tab.eval_js('''(() => {
                const items = Array.from(document.querySelectorAll('button, [role="menuitem"], [role="option"], mat-list-item, div[role="button"]'));
                const imgTool = items.find(el => {
                    const t = (el.innerText || '').trim().toLowerCase();
                    return t === 'tạo hình ảnh' || t.startsWith('tạo hình ảnh') || t === 'create image' || t.startsWith('create images');
                });
                if (imgTool) { imgTool.click(); return 'SELECTED_IMAGE_TOOL'; }
                // Đóng ngay menu overlay/backdrop để không bao giờ chặn nút Gửi!
                const bd = document.querySelector('.cdk-overlay-backdrop');
                if (bd) bd.click();
                document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', keyCode: 27, bubbles: true }));
                return 'CLOSED_MENU';
            })()''')
            time.sleep(0.8)

        # 2. Nạp bộ ảnh sản phẩm Shopee vào Gemini qua DataTransfer (paste + drop)
        log(f"📤 [Gemini Web] Đang tải {len(valid_imgs)} ảnh sản phẩm lên khung chat Gemini...")
        tab.eval_js("window.__gemRawFiles = []; 'OK';")
        for idx_i, img_p in enumerate(valid_imgs, 1):
            with open(img_p, "rb") as rf:
                b64 = base64.b64encode(rf.read()).decode("ascii")
            ext = os.path.splitext(img_p)[1].lower()
            mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
            fname = f"product_{idx_i}{ext or '.jpg'}"
            tab.eval_js(
                f'window.__gemRawFiles.push({{name:{json.dumps(fname)}, mime:{json.dumps(mime)}, b64:{json.dumps(b64)}}}); "OK";',
                timeout=30,
            )

        attach_res = tab.eval_js('''(() => {
            try {
                const items = window.__gemRawFiles || [];
                const dt = new DataTransfer();
                for (const it of items) {
                    const bin = atob(it.b64);
                    const arr = new Uint8Array(bin.length);
                    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
                    dt.items.add(new File([arr], it.name, { type: it.mime, lastModified: Date.now() }));
                }
                window.__gemRawFiles = [];
                const ed = document.querySelector('rich-textarea .ql-editor, rich-textarea [contenteditable="true"], [contenteditable="true"][role="textbox"]');
                const fileInp = document.querySelector('input[type="file"][accept*="image"]') || document.querySelector('input[type="file"]');
                let usedInput = false;
                if (fileInp) {
                    fileInp.files = dt.files;
                    fileInp.dispatchEvent(new Event('input', { bubbles: true }));
                    fileInp.dispatchEvent(new Event('change', { bubbles: true }));
                    usedInput = true;
                } else if (ed) {
                    ed.focus();
                    const pe = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true });
                    ed.dispatchEvent(pe);
                }
                return JSON.stringify({ ok: true, count: dt.files.length, usedInput });
            } catch (e) {
                window.__gemRawFiles = [];
                return JSON.stringify({ ok: false, error: String(e) });
            }
        })()''', parse_json=True, timeout=45) or {}

        if not attach_res.get("ok"):
            return {"success": False, "error": f"Không nạp được ảnh sản phẩm vào Gemini Web: {attach_res.get('error')}"}

        # Đợi TẤT CẢ ảnh sản phẩm upload xong trong khung nhập (tránh bấm Gửi sớm khi mới lên 1/4 ảnh!)
        n_expected_imgs = len(valid_imgs)
        for _ in range(14):
            time.sleep(1.5)
            up_st = tab.eval_js('''(() => {
                const spinners = Array.from(document.querySelectorAll('mat-progress-spinner, [role="progressbar"], .loading-spinner')).filter(el => el.offsetParent !== null);
                const preImgs = document.querySelectorAll('uploader-file-preview img, .file-preview img, input-area-v2 img[src^="blob:"], .input-area img[src^="blob:"]').length;
                const anyBlob = document.querySelectorAll('img[src^="blob:"]').length;
                return JSON.stringify({ spinners: spinners.length, preImgs: Math.max(preImgs, anyBlob) });
            })()''', parse_json=True) or {}
            if up_st.get("preImgs", 0) >= n_expected_imgs and up_st.get("spinners", 0) == 0:
                break
        time.sleep(1.5)

        # Ghi nhận số model-response hiện có và danh sách img src hiện có TRƯỚC KHI bấm Gửi
        pre_state = tab.eval_js('''(() => {
            const respCount = document.querySelectorAll('model-response').length;
            const srcs = Array.from(document.querySelectorAll('img')).map(i => i.src || '').filter(Boolean);
            return JSON.stringify({ respCount, srcs });
        })()''', parse_json=True) or {}
        prev_resp_count = int(pre_state.get("respCount") or 0)
        prev_src_set = set(pre_state.get("srcs") or [])

        # 3. Điền Prompt chuẩn Affiliate (không ghi cứng giá, tỷ lệ 1:1 / 4:5 sắc nét)
        angle_part = f" Phong cách góc chụp: {angle_instruction}." if angle_instruction else ""
        prompt_text = (
            f"Dựa trên những hình ảnh sản phẩm này ({product_name}), hãy gen ra 1 hình ảnh khác tỷ lệ 4:5 (hoặc 1:1) "
            f"thật đẹp, sắc nét, bối cảnh đời thực chuyên nghiệp phù hợp để đăng lên các nền tảng mạng xã hội để tôi có thể làm affiliate.{angle_part} "
            f"Giữ đúng kiểu dáng, màu sắc và nhãn sản phẩm thật. "
            f"Tuyệt đối KHÔNG ghi giá tiền cụ thể, KHÔNG ghi phần trăm giảm giá và KHÔNG ghi chữ Cửa hàng chính hãng."
        )
        log("✍️ [Gemini Web] Đang gửi câu lệnh tạo ảnh Affiliate...")
        tab.eval_js(f'''(() => {{
            const ed = document.querySelector('rich-textarea .ql-editor, rich-textarea [contenteditable="true"], [contenteditable="true"][role="textbox"]');
            if (!ed) return 'NO_ED';
            ed.focus();
            document.execCommand('insertText', false, {json.dumps(prompt_text)});
            ed.dispatchEvent(new InputEvent('input', {{ bubbles: true, inputType: 'insertText', data: {json.dumps(prompt_text)} }}));
            return 'TYPED';
        }})()''')
        time.sleep(1.2)

        # Bấm nút Gửi và XÁC NHẬN tin nhắn thực sự đã gửi (tránh trường hợp bấm sớm lúc ảnh đang upload khiến resp=0!)
        sent_confirmed = False
        for _send_try in range(4):
            sent = tab.eval_js('''(() => {
                const exactSend = document.querySelector('button[aria-label="Gửi tin nhắn"], button[aria-label="Send message"]');
                const btns = Array.from(document.querySelectorAll('button, [role="button"]'));
                const sendBtn = (exactSend && !exactSend.disabled && exactSend.getAttribute('aria-disabled') !== 'true') ? exactSend : btns.find(b => {
                    const ar = (b.getAttribute('aria-label') || '').toLowerCase();
                    const cls = String(b.className || '').toLowerCase();
                    return (ar.includes('gửi tin') || ar.includes('send message') || cls.includes('send-button')) && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
                });
                if (sendBtn) { sendBtn.click(); return 'SENT'; }
                const ed = document.querySelector('rich-textarea .ql-editor, rich-textarea [contenteditable="true"], [contenteditable="true"][role="textbox"]');
                if (ed) {
                    ed.focus();
                    ed.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
                    return 'ENTER_KEY';
                }
                return 'NO_SEND';
            })()''')
            time.sleep(3.0)
            chk_sent = tab.eval_js(f'''(() => {{
                const resps = document.querySelectorAll('model-response').length;
                const uqs = document.querySelectorAll('user-query').length;
                const ed = document.querySelector('rich-textarea .ql-editor, rich-textarea [contenteditable="true"], [contenteditable="true"][role="textbox"]');
                const edLen = ed ? (ed.innerText || '').trim().length : 0;
                return JSON.stringify({{ resps, uqs, edLen }});
            }})()''', parse_json=True) or {}
            if int(chk_sent.get("resps") or 0) > prev_resp_count or int(chk_sent.get("uqs") or 0) > 0 or int(chk_sent.get("edLen") or 0) == 0:
                sent_confirmed = True
                break
            log(f"  🔄 [Lần {_send_try + 1}] Tin nhắn chưa rời khung nhập (resps={chk_sent.get('resps')}, edLen={chk_sent.get('edLen')}) — chờ ảnh upload xong và bấm Gửi lại...")
            time.sleep(2.5)
        if not sent_confirmed:
            return {"success": False, "error": "Không gửi được câu lệnh tạo ảnh trên Gemini Web (nút Gửi chưa kích hoạt)."}

        # 4. CHỜ TUYỆT ĐỐI TỚI KHI GEMINI GEN XONG 100% TRONG `model-response` MỚI (KHÔNG BAO GIỜ LẤY ẢNH BONG BÓNG USER!)
        log("⏳ [Gemini Web] Đang chờ Gemini tạo xong 100% hình ảnh mới (thường mất 20-60 giây)...")
        gen_src = ""
        start_t = time.time()
        last_log_t = start_t
        text_only_rounds = 0
        last_msg_txt = ""
        while time.time() - start_t < 150:
            time.sleep(3.0)
            probe = tab.eval_js(f'''(() => {{
                const resps = Array.from(document.querySelectorAll('model-response'));
                if (resps.length <= {prev_resp_count}) {{
                    return JSON.stringify({{ waiting: true, respCount: resps.length, hasDlBtn: false, imgs: [], respTxt: '', msgTxt: '' }});
                }}
                const latestResp = resps[resps.length - 1];
                const isGenerating = !!document.querySelector(
                    'button[aria-label*="Dừng"], button[aria-label*="Stop"], .stop-icon, mat-progress-bar'
                ) || Array.from(latestResp.querySelectorAll('mat-progress-spinner, [role="progressbar"]')).some(el => el.offsetParent !== null);
                const dlBtns = Array.from(latestResp.querySelectorAll('button[aria-label*="Tải hình ảnh"], button[aria-label*="Download full size"], button[aria-label*="Download image"]'));
                const imgs = Array.from(latestResp.querySelectorAll('img'))
                    .filter(i => {{
                        if (!i.complete || i.naturalWidth < 500 || i.naturalHeight < 500) return false;
                        if (i.closest('user-query, .user-query-container, rich-textarea')) return false;
                        const s = i.src || '';
                        return s.startsWith('blob:') || s.includes('googleusercontent.com');
                    }})
                    .map(i => ({{ src: i.src, w: i.naturalWidth, h: i.naturalHeight }}));
                const respTxt = (latestResp.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 140);
                // Chỉ lấy nội dung trả lời thực sự (message-content / .markdown), KHÔNG tính tiêu đề suy nghĩ (model-thoughts)
                const msgEl = latestResp.querySelector('message-content .markdown, message-content');
                const msgTxt = msgEl ? (msgEl.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 180) : '';
                return JSON.stringify({{ waiting: false, respCount: resps.length, isGenerating, hasDlBtn: dlBtns.length > 0, imgs, respTxt, msgTxt }});
            }})()''', parse_json=True) or {}
            imgs_now = probe.get("imgs") or []
            new_imgs = [im for im in imgs_now if im.get("src") not in prev_src_set]
            # BẮT BUỘC phải có nút Tải hình ảnh (hasDlBtn === true) trong model-response mới (chứng tỏ Gemini đã vẽ xong!)
            if new_imgs and probe.get("hasDlBtn"):
                gen_src = new_imgs[-1]["src"]
                log(f"  🎨 Gemini đã vẽ xong hoàn toàn ({new_imgs[-1]['w']}x{new_imgs[-1]['h']}) — đang tải ảnh về máy...")
                time.sleep(1.5)
                break
            # Chỉ thoát sớm nếu Gemini đã trả lời xong bằng chữ thực sự (message-content đứng yên >= 15s, không còn đang nghĩ/vẽ)
            r_txt = probe.get("respTxt") or ""
            m_txt = probe.get("msgTxt") or ""
            r_low = (r_txt + " " + m_txt).lower()
            is_still_making = probe.get("isGenerating") or ("đang tạo hình ảnh" in r_low) or ("generating" in r_low) or ("nano banana" in r_low) or ("tạo hình ảnh" in r_low and len(m_txt) < 40)
            if not probe.get("waiting") and not is_still_making and not new_imgs and not probe.get("hasDlBtn") and len(m_txt) > 50:
                if m_txt == last_msg_txt:
                    text_only_rounds += 1
                else:
                    last_msg_txt = m_txt
                    text_only_rounds = 1
                if text_only_rounds >= 5:
                    log(f"  ⚠️ Gemini trả lời bằng chữ thay vì tạo ảnh: {m_txt[:90]}...")
                    break
            else:
                text_only_rounds = 0
                last_msg_txt = m_txt
            if time.time() - last_log_t >= 15:
                last_log_t = time.time()
                log(f"  ⏳ ({int(time.time()-start_t)}s) resp={probe.get('respCount')}, hasDlBtn={probe.get('hasDlBtn')}, imgs={len(new_imgs)} | {r_txt[:70]}")

        if not gen_src:
            return {"success": False, "error": "Gemini Web không trả về hình ảnh mới sau khi chờ (hết thời gian hoặc trả lời bằng văn bản)."}

        # 5. CHỈ TRÍCH XUẤT TỪ `model-response` CUỐI CÙNG (TUYỆT ĐỐI KHÔNG QUÉT NHẦM ẢNH USER!)
        saved_ok = False
        try:
            c_info = tab.eval_js(f'''(() => {{
                try {{
                    const resps = Array.from(document.querySelectorAll('model-response'));
                    const latestResp = resps[resps.length - 1];
                    if (!latestResp) return JSON.stringify({{ ok: false, err: 'no_model_response' }});
                    const imgs = Array.from(latestResp.querySelectorAll('img')).filter(i => i.complete && i.naturalWidth >= 500 && i.src === {json.dumps(gen_src)});
                    const img = imgs[imgs.length - 1];
                    if (!img) return JSON.stringify({{ ok: false, err: 'no_gen_img_in_model_response' }});
                    const c = document.createElement('canvas');
                    c.width = img.naturalWidth;
                    c.height = img.naturalHeight;
                    c.getContext('2d').drawImage(img, 0, 0);
                    window.__gemCanvasData = c.toDataURL('image/jpeg', 0.94);
                    return JSON.stringify({{ ok: true, w: c.width, h: c.height, len: window.__gemCanvasData.length }});
                }} catch (e) {{
                    return JSON.stringify({{ ok: false, err: String(e) }});
                }}
            }})()''', parse_json=True, timeout=30) or {}
            if c_info.get("ok") and int(c_info.get("len") or 0) > 500:
                total_len = int(c_info["len"])
                parts = []
                pos = 0
                while pos < total_len:
                    parts.append(tab.eval_js(f"window.__gemCanvasData.slice({pos}, {pos + 500000})"))
                    pos += 500000
                tab.eval_js('window.__gemCanvasData = ""; "OK";')
                data_url = "".join(parts)
                if "," in data_url:
                    _, b64_img = data_url.split(",", 1)
                    img_bytes = base64.b64decode(b64_img)
                    if len(img_bytes) > 10000:
                        os.makedirs(os.path.dirname(output_path), exist_ok=True)
                        with open(output_path, "wb") as wf:
                            wf.write(img_bytes)
                        saved_ok = True
        except Exception as e_cv:
            log(f"  ⚠️ Canvas extract fallback: {e_cv}")

        # Fallback: bấm nút Tải xuống bên trong `model-response` cuối cùng -> lấy file từ ~/Downloads
        downloads_dir = os.path.expanduser("~/Downloads")
        if not saved_ok and os.path.isdir(downloads_dir):
            before_dl = set(os.listdir(downloads_dir))
            clicked_dl = tab.eval_js('''(() => {
                const resps = Array.from(document.querySelectorAll('model-response'));
                const latestResp = resps[resps.length - 1];
                if (!latestResp) return 'NO_RESP';
                const btns = Array.from(latestResp.querySelectorAll('button[aria-label*="Tải hình ảnh"], button[aria-label*="Download full size"], button[aria-label*="Download image"]'));
                if (btns.length > 0) {
                    btns[btns.length - 1].click();
                    return 'CLICKED_DL';
                }
                return 'NO_DL_BTN';
            })()''')
            if clicked_dl == "CLICKED_DL":
                dl_start = time.time()
                while time.time() - dl_start < 20:
                    time.sleep(0.8)
                    cur_files = set(os.listdir(downloads_dir)) - before_dl
                    ready_imgs = [
                        os.path.join(downloads_dir, fn)
                        for fn in cur_files
                        if not fn.endswith(".crdownload") and not fn.startswith(".")
                        and os.path.splitext(fn)[1].lower() in (".png", ".jpg", ".jpeg", ".webp")
                        and os.path.isfile(os.path.join(downloads_dir, fn))
                        and os.path.getsize(os.path.join(downloads_dir, fn)) > 10000
                    ]
                    if ready_imgs:
                        newest_fp = max(ready_imgs, key=lambda x: os.path.getmtime(x))
                        os.makedirs(os.path.dirname(output_path), exist_ok=True)
                        import shutil
                        shutil.move(newest_fp, output_path)
                        saved_ok = True
                        break

        if not saved_ok or not os.path.exists(output_path):
            return {"success": False, "error": "Không tải được file ảnh kết quả từ Gemini Web về máy."}

        # 6. KIỂM TRA CHỐNG TRÙNG ẢNH SHOPEE GỐC / TRÙNG LẶP
        refs_to_check = list(valid_imgs) + list(blocked_ref_paths or [])
        matched_ref = _is_visually_identical_to_refs(output_path, refs_to_check, mae_threshold=9.0)
        if matched_ref:
            try:
                os.remove(output_path)
            except Exception:
                pass
            return {
                "success": False,
                "error": f"Phát hiện ảnh tải về trùng với ảnh đã có ({os.path.basename(matched_ref)}) — đã chặn không đưa ảnh gốc Shopee vào bài viết!",
            }

        f_size = os.path.getsize(output_path)
        log(f"✅ [Gemini Web] Đã lưu ảnh Affiliate AI HD ({round(f_size/1024, 1)} KB): {output_path}")
        return {"success": True, "image_path": output_path, "bytes": f_size}

    except Exception as e:
        return {"success": False, "error": f"Lỗi Gemini Web Image Gen: {str(e)}"}
    finally:
        if owns_tab and tab is not None:
            tab.close_window()


def generate_affiliate_images_via_gemini_web(
    raw_images: List[str],
    product_name: str,
    output_dir: str,
    image_count: int = 1,
    log_cb=None,
) -> Dict[str, Any]:
    """Tạo N ảnh Affiliate mới (1..10 ảnh với góc chụp khác nhau) trên 1 cửa sổ Chrome riêng và đóng khi xong."""
    log = log_cb or print
    n_target = max(1, min(10, int(image_count or 1)))
    os.makedirs(output_dir, exist_ok=True)

    # Dọn ảnh generated cũ (nếu có) trước khi gen lô mới để tránh lẫn ảnh cũ
    for old_f in os.listdir(output_dir):
        if old_f.startswith("generated_") and old_f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            try:
                os.remove(os.path.join(output_dir, old_f))
            except Exception:
                pass

    generated_paths: List[str] = []
    last_err = ""
    shared_tab: Optional[_MacChromeTab] = None
    try:
        log("🤖 [Gemini Web] Đang mở 1 cửa sổ Chrome riêng để tạo trọn bộ ảnh Affiliate...")
        shared_tab = _MacChromeTab("gemini.google.com", "https://gemini.google.com/app?hl=vi", reuse_existing=False, new_window=True)
        shared_tab.attach(navigate_fresh=True)

        for idx in range(1, n_target + 1):
            angle = ANGLE_PROMPTS_VI[(idx - 1) % len(ANGLE_PROMPTS_VI)]
            out_jpg = os.path.join(output_dir, f"generated_{idx}.jpg")
            log(f"🌐 [Gemini Web] Đang tạo ảnh {idx}/{n_target} ({angle[:48]}...)...")
            res = {}
            for _attempt in range(2):
                res = generate_affiliate_image_via_gemini_web(
                    raw_images=raw_images,
                    product_name=product_name,
                    output_path=out_jpg,
                    log_cb=log,
                    angle_instruction=angle,
                    reuse_tab=shared_tab,
                    navigate_reuse_fresh=(idx > 1 or _attempt > 0),
                    blocked_ref_paths=generated_paths,
                )
                if res.get("success") and res.get("image_path") and os.path.exists(res["image_path"]):
                    break
                log(f"  🔄 Thử tạo lại ảnh {idx}/{n_target} ({res.get('error', '')})...")
                time.sleep(2.0)

            if res.get("success") and res.get("image_path") and os.path.exists(res["image_path"]):
                generated_paths.append(res["image_path"])
            else:
                last_err = res.get("error") or "Lỗi tạo ảnh bằng Gemini Web"
                if not generated_paths:
                    return {"success": False, "error": last_err}
                log(f"  ⚠️ Ảnh {idx}/{n_target} gặp lỗi ({last_err}), giữ lại {len(generated_paths)} ảnh đã tạo thành công.")
                break
    except Exception as e_batch:
        last_err = str(e_batch)
        if not generated_paths:
            return {"success": False, "error": f"Lỗi mở cửa sổ Gemini Web: {last_err}"}
    finally:
        if shared_tab is not None:
            shared_tab.close_window()

    return {
        "success": len(generated_paths) > 0,
        "image_paths": generated_paths,
        "image_path": generated_paths[0] if generated_paths else "",
        "error": "" if generated_paths else last_err,
    }


def prepare_channel_article_image(
    brand_key: str,
    product_name: str = "",
    product_link: str = "",
    image_source: str = "chrome",
    image_count: int = 1,
    log_cb=None,
) -> Dict[str, Any]:
    """
    Quy trình hoàn chỉnh cho nút 'Tạo Bài Viết' của 1 kênh ở tab Đăng Bài Viết:
    1. Random 1 link Shopee Affiliate từ kho local trong máy của kênh (nếu chưa nhập sẵn).
    2. Tải bộ ảnh sản phẩm Shopee vào <thư_mục_video>/_article_images/<slug>/raw/.
    3. Gen N ảnh Affiliate mới theo nguồn đã chọn ('chrome' = Gemini Web trên Chrome, 'api' = Gemini API Key).
    4. Gọi Gemini API Key tạo sẵn caption chuẩn (KHÔNG có dòng CTA link dưới bình luận cũ, hashtag 100% chữ thường).
    """
    log = log_cb or print
    from POST.daily_photo_poster import load_brands

    brands = load_brands()
    brand_cfg = brands.get(brand_key)
    if not brand_cfg:
        return {"success": False, "error": f"Không tìm thấy kênh: {brand_key}"}

    brand_name = brand_cfg.get("name") or brand_key
    src_mode = "api" if str(image_source or "chrome").strip().lower() in ("api", "gemini_api", "key") else "chrome"
    n_images = max(1, min(10, int(image_count or 1)))

    if product_link and str(product_link).strip():
        selected = {
            "name": (product_name or "").strip() or "Sản phẩm Shopee nổi bật",
            "link": str(product_link).strip(),
            "link_goc": "",
            "video_folder": "",
        }
        # Kèm theo danh sách sản phẩm dự phòng của kênh để tự động chuyển sang SP khác nếu link hiện tại không hoạt động / hết hàng!
        local_cands = scan_local_affiliate_products(brand_key, brand_cfg)
        seen_links = {selected["link"].strip().lower()}
        candidates = [selected] + [
            c for c in local_cands
            if (c.get("link") or "").strip().lower() not in seen_links
        ]
    else:
        candidates = scan_local_affiliate_products(brand_key, brand_cfg)
        if not candidates:
            return {"success": False, "error": f"Không tìm thấy link Shopee Affiliate nào trong thư mục của kênh {brand_name}."}

    chosen_prod = None
    raw_images: List[str] = []
    article_dir = ""
    skipped_unavailable = 0

    for cand in candidates[:15]:
        log(f"🔎 [{brand_name}] Đang kiểm tra & tải ảnh sản phẩm: {cand['name'][:70]} | {cand['link']}")
        tmp_dir = _pick_target_article_dir(brand_key, brand_cfg, cand["name"], cand.get("video_folder", ""))
        raw_dir = os.path.join(tmp_dir, "raw")
        try:
            det_title, imgs = download_shopee_gallery(
                product_link=cand["link"],
                raw_dir=raw_dir,
                link_goc=cand.get("link_goc", ""),
                product_name=cand["name"],
                max_images=10,
                log_cb=log,
            )
        except ShopeeProductUnavailableError as e_unavail:
            skipped_unavailable += 1
            log(f"  🚫 [{brand_name}] Sản phẩm KHÔNG HOẠT ĐỘNG / HẾT HÀNG ({e_unavail}): {cand['name'][:55]} → Tự động chuyển sang sản phẩm khác!")
            try:
                if os.path.isdir(tmp_dir) and not os.listdir(raw_dir if os.path.isdir(raw_dir) else tmp_dir):
                    shutil.rmtree(tmp_dir, ignore_errors=True)
            except Exception:
                pass
            continue

        if imgs:
            chosen_prod = dict(cand)
            chosen_prod["name"] = det_title or cand["name"]
            raw_images = imgs
            article_dir = tmp_dir
            log(f"  ✅ Đã tải {len(raw_images)} ảnh gốc Shopee vào: {raw_dir}")
            break

    if not chosen_prod or not raw_images:
        msg_err = (
            f"Đã kiểm tra {skipped_unavailable} sản phẩm của kênh {brand_name} nhưng đều ngừng bán / hết hàng trên Shopee!"
            if skipped_unavailable > 0
            else f"Không tải được ảnh sản phẩm Shopee cho kênh {brand_name}."
        )
        return {"success": False, "error": msg_err}

    # Tạo caption bằng Gemini API Key (hashtag chữ thường, bỏ dòng CTA cũ)
    cap_res = generate_article_caption_with_gemini(
        brand_key=brand_key,
        product_name=chosen_prod["name"],
        image_count=n_images,
        brand_cfg=brand_cfg,
    )
    caption = cap_res.get("caption") or ""

    if src_mode == "api":
        gen_res = generate_affiliate_images_via_gemini_api(
            raw_images=raw_images,
            product_name=chosen_prod["name"],
            output_dir=article_dir,
            image_count=n_images,
            log_cb=log,
        )
    else:
        gen_res = generate_affiliate_images_via_gemini_web(
            raw_images=raw_images,
            product_name=chosen_prod["name"],
            output_dir=article_dir,
            image_count=n_images,
            log_cb=log,
        )

    if not gen_res.get("success"):
        return {
            "success": False,
            "error": gen_res.get("error") or f"Lỗi tạo ảnh bằng {'Gemini API Key' if src_mode == 'api' else 'Chrome Gemini Web'}",
            "product_name": chosen_prod["name"],
            "product_link": chosen_prod["link"],
            "caption": caption,
            "caption_source": cap_res.get("source", ""),
            "raw_images": raw_images,
            "image_source": src_mode,
        }

    gen_paths = gen_res.get("image_paths") or ([gen_res["image_path"]] if gen_res.get("image_path") else [])
    return {
        "success": True,
        "brand_key": brand_key,
        "brand_name": brand_name,
        "product_name": chosen_prod["name"],
        "product_link": chosen_prod["link"],
        "image_path": gen_paths[0] if gen_paths else "",
        "image_paths": gen_paths,
        "image_count": len(gen_paths),
        "image_source": src_mode,
        "raw_images": raw_images,
        "raw_count": len(raw_images),
        "caption": caption,
        "caption_source": cap_res.get("source", "gemini_api"),
        "article_dir": article_dir,
    }


def post_youtube_community_chrome(
    yt_handle: str,
    image_path: str,
    caption_with_link: str,
    log_cb=None,
) -> Dict[str, Any]:
    """
    Đăng bài viết hình ảnh + caption kèm link affiliate lên YouTube Tab Cộng đồng
    (https://www.youtube.com/@handle/community) trên chính trình duyệt Chrome đang mở (KHÔNG đóng tab).
    """
    log = log_cb or print
    if not yt_handle:
        return {"success": False, "error": "Kênh chưa cấu hình YouTube handle (@...)."}
    handle_clean = yt_handle if yt_handle.startswith("@") else f"@{yt_handle}"
    comm_url = f"https://www.youtube.com/{handle_clean}/community"

    if not image_path or not os.path.exists(image_path):
        return {"success": False, "error": f"Không tìm thấy file ảnh để đăng YouTube Community: {image_path}"}

    try:
        log(f"🔴 [YouTube Community] Đang mở {comm_url} trên Chrome...")
        tab = _MacChromeTab(f"youtube.com/{handle_clean}", comm_url, reuse_existing=True)
        tab.attach(navigate_fresh=True)

        # Chờ khung soạn bài cộng đồng xuất hiện
        composer_ok = False
        for _ in range(18):
            time.sleep(1.5)
            st = tab.eval_js('''(() => {
                const box = document.querySelector('ytd-backstage-post-dialog-renderer #contenteditable-root, #contenteditable-root[contenteditable="true"], [aria-label*="nội dung cập nhật" i], [aria-label*="Share an update" i]');
                return box ? 'READY' : 'WAIT';
            })()''')
            if st == "READY":
                composer_ok = True
                break

        if not composer_ok:
            return {
                "success": False,
                "post_url": comm_url,
                "error": f"Không tìm thấy khung đăng bài Cộng đồng tại {comm_url} (kiểm tra đã chuyển đúng tài khoản kênh {handle_clean} trên Chrome chưa).",
            }

        # 1. Bấm nút Hình ảnh để hiện input[type="file"]
        tab.eval_js('''(() => {
            const btns = Array.from(document.querySelectorAll('ytd-backstage-post-dialog-renderer button, ytd-backstage-post-dialog-renderer yt-button-renderer, button, [role="button"]'));
            const imgBtn = btns.find(b => {
                const t = (b.innerText || '').trim().toLowerCase();
                const ar = (b.getAttribute('aria-label') || '').toLowerCase();
                return t === 'hình ảnh' || t === 'image' || ar.includes('hình ảnh') || ar.includes('add image');
            });
            if (imgBtn) { imgBtn.click(); return 'CLICKED_IMG'; }
            return 'NO_IMG_BTN';
        })()''')
        time.sleep(1.5)

        # 2. Nạp ảnh vào input[type="file"] qua DataTransfer
        with open(image_path, "rb") as rf:
            b64 = base64.b64encode(rf.read()).decode("ascii")
        ext = os.path.splitext(image_path)[1].lower()
        mime = "image/png" if ext == ".png" else "image/jpeg"
        fname = os.path.basename(image_path)

        tab.eval_js(f'window.__ytImgB64 = {json.dumps(b64)}; "OK";', timeout=30)
        up_yt = tab.eval_js(f'''(() => {{
            try {{
                const bin = atob(window.__ytImgB64 || '');
                window.__ytImgB64 = '';
                const arr = new Uint8Array(bin.length);
                for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
                const dt = new DataTransfer();
                dt.items.add(new File([arr], {json.dumps(fname)}, {{ type: {json.dumps(mime)}, lastModified: Date.now() }}));
                const inp = document.querySelector('ytd-backstage-post-dialog-renderer input[type="file"], input[type="file"][accept*="image"], input[type="file"]');
                if (!inp) return JSON.stringify({{ ok: false, error: 'Không thấy input[type=file] trên YouTube Community' }});
                inp.files = dt.files;
                inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
                inp.dispatchEvent(new Event('change', {{ bubbles: true }}));
                return JSON.stringify({{ ok: true, count: inp.files.length }});
            }} catch (e) {{
                window.__ytImgB64 = '';
                return JSON.stringify({{ ok: false, error: String(e) }});
            }}
        }})()''', parse_json=True, timeout=30) or {}

        if not up_yt.get("ok"):
            return {"success": False, "post_url": comm_url, "error": up_yt.get("error") or "Lỗi upload ảnh YouTube Community"}

        # Chờ ảnh preview tải lên xong
        log("  ⏳ Đang chờ YouTube xử lý ảnh tải lên...")
        time.sleep(4.5)

        # 3. Điền caption kèm link Shopee Affiliate
        tab.eval_js(f'''(() => {{
            const box = document.querySelector('ytd-backstage-post-dialog-renderer #contenteditable-root, #contenteditable-root[contenteditable="true"]');
            if (!box) return 'NO_BOX';
            box.focus();
            document.execCommand('selectAll', false, null);
            document.execCommand('insertText', false, {json.dumps(caption_with_link)});
            box.dispatchEvent(new InputEvent('input', {{ bubbles: true, inputType: 'insertText', data: {json.dumps(caption_with_link)} }}));
            return 'FILLED';
        }})()''')
        time.sleep(1.5)

        # 4. Bấm nút Đăng / Post (chỉ bấm trong hộp thoại cộng đồng)
        clicked_post = tab.eval_js('''(() => {
            const dlg = document.querySelector('ytd-backstage-post-dialog-renderer') || document;
            const btns = Array.from(dlg.querySelectorAll('#submit-button button, button, [role="button"]'));
            const postBtn = btns.find(b => {
                const t = (b.innerText || '').trim().toLowerCase();
                const r = b.getBoundingClientRect();
                return (t === 'đăng' || t === 'post') && r.width > 0 && r.height > 0 && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
            });
            if (postBtn) { postBtn.click(); return 'POSTED'; }
            return 'NO_POST_BTN';
        })()''')

        if clicked_post != "POSTED":
            return {"success": False, "post_url": comm_url, "error": "Không bấm được nút 'Đăng' trên YouTube Tab Cộng đồng (giữ nguyên tab để kiểm tra)."}

        time.sleep(4.0)
        log(f"✅ [YouTube Community] Đã đăng bài viết ảnh + link affiliate lên {comm_url} (giữ nguyên tab)!")
        return {"success": True, "post_url": comm_url, "message": f"Đã đăng bài ảnh kèm link affiliate lên YouTube Community ({handle_clean})!"}
    except Exception as e:
        return {"success": False, "post_url": comm_url, "error": f"Lỗi YouTube Community: {str(e)}"}
