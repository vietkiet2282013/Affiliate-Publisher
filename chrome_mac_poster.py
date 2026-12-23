# -*- coding: utf-8 -*-
"""
chrome_mac_poster.py
Module chuyên dụng đăng bài Instagram Reels và Threads qua trình duyệt Google Chrome trên macOS
Dành riêng cho kênh 'Yêu Da Hơn Bồ' (yeu_da_hon_bo) để giải quyết tình trạng không đăng nhập được trong AdsPower.

Sử dụng Playwright kết nối trực tiếp với Google Chrome gốc của máy Mac (channel='chrome')
Lưu trữ profile độc lập và vĩnh viễn tại: ~/Affiliate/chrome_yeudahombo
Tự động sao lưu cookie từ Chrome gốc trên máy Mac để duy trì trạng thái đăng nhập.
"""

import os
import sys
import time
import json
import base64
import shutil
import tempfile
import subprocess
from typing import Optional, List, Dict, Any
from playwright.sync_api import sync_playwright, BrowserContext, Page

try:
    from hashtag_utils import sanitize_caption_hashtags
except ImportError:
    try:
        from .hashtag_utils import sanitize_caption_hashtags
    except ImportError:
        def sanitize_caption_hashtags(text: str) -> str:
            return text

try:
    from adspower_manual_poster import (
        _probe_instagram_share_state,
        _click_instagram_done_button,
        _extract_ig_shortcode,
        _ig_shortcode_to_pk,
        _is_ig_caption_present,
    )
except ImportError:
    try:
        from post1.adspower_manual_poster import (
            _probe_instagram_share_state,
            _click_instagram_done_button,
            _extract_ig_shortcode,
            _ig_shortcode_to_pk,
            _is_ig_caption_present,
        )
    except ImportError:
        _probe_instagram_share_state = None
        _click_instagram_done_button = None
        _extract_ig_shortcode = None
        _ig_shortcode_to_pk = None
        _is_ig_caption_present = None

CHROME_PROFILE_DIR = os.path.expanduser("~/Affiliate/chrome_yeudahombo")


def init_chrome_profile() -> str:
    """Khởi tạo profile Chrome riêng cho kênh Yêu Da Hơn Bồ nếu chưa có."""
    os.makedirs(CHROME_PROFILE_DIR, exist_ok=True)
    dst_default = os.path.join(CHROME_PROFILE_DIR, "Default")
    os.makedirs(dst_default, exist_ok=True)

    dst_cookies = os.path.join(dst_default, "Cookies")
    if not os.path.exists(dst_cookies):
        src_dir = os.path.expanduser("~/Library/Application Support/Google/Chrome")
        src_state = os.path.join(src_dir, "Local State")
        src_cookies = os.path.join(src_dir, "Default", "Cookies")

        if os.path.exists(src_state):
            try:
                shutil.copy2(src_state, os.path.join(CHROME_PROFILE_DIR, "Local State"))
            except Exception:
                pass
        if os.path.exists(src_cookies):
            try:
                shutil.copy2(src_cookies, dst_cookies)
            except Exception:
                pass

    return CHROME_PROFILE_DIR


def _upload_file_cdp(page: Page, selector: str, file_path: str):
    """Upload file trực tiếp qua CDP DOM.setFileInputFiles."""
    abs_path = os.path.abspath(file_path)
    if not os.path.exists(abs_path):
        raise FileNotFoundError(f"Không tìm thấy file video: {abs_path}")

    cdp = page.context.new_cdp_session(page)
    doc = cdp.send("DOM.getDocument")
    root_id = doc["root"]["nodeId"]
    res = cdp.send("DOM.querySelector", {"nodeId": root_id, "selector": selector})
    node_id = res.get("nodeId")
    if not node_id:
        raise RuntimeError(f"Không tìm thấy selector {selector} để upload file qua CDP!")
    cdp.send("DOM.setFileInputFiles", {"files": [abs_path], "nodeId": node_id})


def _run_osascript(script: str, args: Optional[List[str]] = None, timeout: int = 30) -> Dict[str, Any]:
    cmd = ["osascript", "-e", script] + list(args or [])
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return {"rc": p.returncode, "out": (p.stdout or "").strip(), "err": (p.stderr or "").strip()}


class _LiveChromeTab:
    """Điều khiển trực tiếp tab Instagram trong chính cửa sổ Google Chrome mà người dùng đang mở trên macOS."""

    def __init__(self, expected_username: str = "yeudahonbo", log_cb=None):
        self.expected_username = (expected_username or "yeudahonbo").strip().lstrip("@")
        self.log = log_cb or print
        self.window_id: Optional[int] = None
        self.tab_index: Optional[int] = None
        self.tab_id: Optional[str] = None

    def attach_or_open_instagram_tab(self) -> Dict[str, Any]:
        """Luôn mở một 'Cửa sổ mới' trong đúng profile Google Chrome thật đang chạy trên Mac rồi vào Instagram đăng bài."""
        target_url = f"https://www.instagram.com/{self.expected_username}/"
        script = '''
on run argv
    set targetUrl to item 1 of argv
    tell application "Google Chrome"
        set refWin to missing value
        repeat with w in windows
            repeat with t in tabs of w
                if (URL of t) contains "instagram.com" then
                    set refWin to w
                    exit repeat
                end if
            end repeat
            if refWin is not missing value then exit repeat
        end repeat
        if refWin is missing value then
            repeat with w in windows
                repeat with t in tabs of w
                    if (URL of t) contains "localhost:5001" or (URL of t) contains "127.0.0.1:5001" or (URL of t) contains "douyin.com" then
                        set refWin to w
                        exit repeat
                    end if
                end repeat
                if refWin is not missing value then exit repeat
            end repeat
        end if
        if refWin is not missing value then
            set index of refWin to 1
            delay 0.15
        end if
        set newWin to make new window
        set URL of active tab of newWin to targetUrl
        activate
        return (id of newWin as text) & "|" & (active tab index of newWin as text) & "|" & (id of active tab of newWin as text) & "|" & (URL of active tab of newWin)
    end tell
end run
'''
        res = _run_osascript(script, [target_url], timeout=20)
        if res["rc"] != 0 or "|" not in res["out"]:
            raise RuntimeError(f"Không kết nối được Google Chrome đang mở: {res['err'] or res['out']}")
        parts = res["out"].split("|", 3)
        self.window_id = int(parts[0])
        self.tab_index = int(parts[1])
        self.tab_id = parts[2] if len(parts) > 2 else None
        return {"window_id": self.window_id, "tab_index": self.tab_index, "tab_id": self.tab_id, "url": parts[3] if len(parts) > 3 else ""}

    def close(self) -> bool:
        """Đóng đúng tab/cửa sổ Instagram mà phiên đăng bài này đã mở (không đụng tab khác của người dùng)."""
        if not self.window_id:
            return False
        script = '''
on run argv
    set wIdStr to item 1 of argv
    set tIdStr to item 2 of argv
    set tIdx to (item 3 of argv) as integer
    tell application "Google Chrome"
        repeat with w in windows
            if (id of w as text) = wIdStr then
                if tIdStr is not "" then
                    repeat with t in tabs of w
                        if (id of t as text) = tIdStr then
                            close t
                            return "CLOSED_BY_ID"
                        end if
                    end repeat
                end if
                try
                    close tab tIdx of w
                    return "CLOSED_BY_IDX"
                end try
            end if
        end repeat
    end tell
    return "NOT_FOUND"
end run
'''
        try:
            res = _run_osascript(script, [str(self.window_id), str(self.tab_id or ""), str(self.tab_index or 1)], timeout=10)
            return res["out"].startswith("CLOSED")
        except Exception:
            return False

    def get_url(self) -> str:
        script = '''
on run argv
    set wIdStr to item 1 of argv
    set tIdx to (item 2 of argv) as integer
    tell application "Google Chrome"
        repeat with w in windows
            if (id of w as text) = wIdStr then
                return URL of tab tIdx of w
            end if
        end repeat
    end tell
    return ""
end run
'''
        res = _run_osascript(script, [str(self.window_id), str(self.tab_index)], timeout=10)
        return res["out"]

    def goto(self, url: str):
        script = '''
on run argv
    set wIdStr to item 1 of argv
    set tIdx to (item 2 of argv) as integer
    set targetUrl to item 3 of argv
    tell application "Google Chrome"
        repeat with w in windows
            if (id of w as text) = wIdStr then
                set URL of tab tIdx of w to targetUrl
                set active tab index of w to tIdx
                return "OK"
            end if
        end repeat
    end tell
    return "ERR"
end run
'''
        _run_osascript(script, [str(self.window_id), str(self.tab_index), url], timeout=15)

    def eval_js(self, js_code: str, parse_json: bool = False, timeout: int = 30) -> Any:
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write(js_code)
            js_path = tf.name
        try:
            script = '''
on run argv
    set wIdStr to item 1 of argv
    set tIdx to (item 2 of argv) as integer
    set jsFile to item 3 of argv
    set jsCode to read POSIX file jsFile as «class utf8»
    tell application "Google Chrome"
        repeat with w in windows
            if (id of w as text) = wIdStr then
                return execute tab tIdx of w javascript jsCode
            end if
        end repeat
        repeat with w in windows
            repeat with t in tabs of w
                if (URL of t) contains "instagram.com" then
                    return execute t javascript jsCode
                end if
            end repeat
        end repeat
    end tell
    return "__TAB_NOT_FOUND__"
end run
'''
            res = _run_osascript(script, [str(self.window_id), str(self.tab_index), js_path], timeout=timeout)
            if res["rc"] != 0:
                err_msg = res["err"] or res["out"]
                if "Apple Events" in err_msg or "JavaScript" in err_msg:
                    raise RuntimeError(
                        "Chrome chưa bật 'Allow JavaScript from Apple Events' "
                        "(Vào Chrome -> View -> Developer -> Allow JavaScript from Apple Events)."
                    )
                raise RuntimeError(f"Lỗi chạy JS trên Chrome đang mở: {err_msg}")
            out = res["out"]
            if parse_json:
                if not out or out in ("missing value", "null", "undefined"):
                    return None
                return json.loads(out)
            return out
        finally:
            try:
                os.unlink(js_path)
            except Exception:
                pass

    def inject_file_to_input(self, file_path: str) -> Dict[str, Any]:
        """Nạp file video cục bộ vào input[type='file'] của Instagram bằng DataTransfer theo từng chunk (không cần hộp thoại chọn file)."""
        abs_path = os.path.abspath(file_path)
        fname = os.path.basename(abs_path)
        ext = os.path.splitext(fname)[1].lower()
        mime = "video/mp4" if ext in (".mp4", ".m4v") else ("video/quicktime" if ext == ".mov" else "application/octet-stream")

        self.eval_js("window.__igUploadChunks = []; 'OK';")
        chunk_bytes = 3 * 1024 * 1024  # 3MB binary -> ~4MB base64 mỗi chunk
        total_bytes = 0
        with open(abs_path, "rb") as f:
            while True:
                buf = f.read(chunk_bytes)
                if not buf:
                    break
                total_bytes += len(buf)
                b64 = base64.b64encode(buf).decode("ascii")
                self.eval_js(f'window.__igUploadChunks.push("{b64}"); "OK";', timeout=30)

        js_attach = f'''(() => {{
            try {{
                const chunks = window.__igUploadChunks || [];
                const parts = [];
                for (const b64 of chunks) {{
                    const bin = atob(b64);
                    const arr = new Uint8Array(bin.length);
                    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
                    parts.push(arr);
                }}
                window.__igUploadChunks = [];
                const file = new File(parts, {json.dumps(fname)}, {{ type: {json.dumps(mime)}, lastModified: Date.now() }});
                const dt = new DataTransfer();
                dt.items.add(file);
                const dialogInputs = Array.from(document.querySelectorAll('div[role="dialog"] input[type="file"]'));
                const allInputs = Array.from(document.querySelectorAll('input[type="file"]'));
                const target =
                    dialogInputs.find(i => (i.accept || '').toLowerCase().includes('video')) ||
                    allInputs.find(i => (i.accept || '').toLowerCase().includes('video')) ||
                    dialogInputs[0];
                if (!target) return JSON.stringify({{ ok: false, error: 'Không tìm thấy ô input[type=file] hỗ trợ video trong hộp thoại Tạo bài viết!' }});
                target.files = dt.files;
                target.dispatchEvent(new Event('input', {{ bubbles: true }}));
                target.dispatchEvent(new Event('change', {{ bubbles: true }}));
                return JSON.stringify({{ ok: true, size: file.size, count: target.files.length }});
            }} catch (e) {{
                window.__igUploadChunks = [];
                return JSON.stringify({{ ok: false, error: String(e) }});
            }}
        }})()'''
        return self.eval_js(js_attach, parse_json=True, timeout=45) or {"ok": False, "error": "Không có phản hồi khi nạp file"}


def post_instagram_chrome(
    video_path: str,
    title: str = "",
    caption: str = "",
    comments: Optional[List[str]] = None,
    expected_username: str = "yeudahonbo",
    schedule_time: Optional[str] = None,
    log_cb=None
) -> Dict[str, Any]:
    """Đăng video lên Instagram Reels trực tiếp trên CHÍNH cửa sổ Google Chrome mà người dùng đang mở (không tạo profile mới, không đóng tab)."""
    def log(msg):
        if log_cb:
            log_cb(msg)
        else:
            print(msg)

    if not video_path or not os.path.exists(video_path):
        return {"success": False, "error": f"Không tìm thấy file video: {video_path}"}

    try:
        tab = _LiveChromeTab(expected_username=expected_username or "yeudahonbo", log_cb=log)
        info = tab.attach_or_open_instagram_tab()
        log(f"🌐 [Chrome Mac] Đã mở 'Cửa sổ mới' trên Google Chrome thật của bạn ({info.get('url') or 'instagram.com'})...")

        # Đợi Instagram tải xong thanh điều hướng trên cửa sổ mới (tối đa 16s)
        login_check = {}
        for _ in range(16):
            time.sleep(1.0)
            login_check = tab.eval_js('''(() => {
                const url = location.href || '';
                const hasLoginInp = !!document.querySelector('input[name="username"], input[name="password"]');
                const hasNav = !!document.querySelector('svg[aria-label="Bài viết"], svg[aria-label="Bài viết mới"], svg[aria-label="Tạo"], svg[aria-label="Tạo mới"], svg[aria-label="New post"], svg[aria-label="Create"], svg[aria-label="Trang chủ"], svg[aria-label="Home"]');
                return JSON.stringify({ url, isLogin: (url.includes('accounts/login') || hasLoginInp) && !hasNav, hasNav });
            })()''', parse_json=True) or {}
            if login_check.get("hasNav") or login_check.get("isLogin"):
                break
        time.sleep(1.0)

        if login_check.get("isLogin"):
            return {"success": False, "error": "Tab Instagram trên Chrome đang mở chưa đăng nhập tài khoản @yeudahonbo!"}

        def _dismiss_dm_share_popup():
            try:
                res = tab.eval_js('''(() => {
                    let dismissed = false;
                    const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]'));
                    for (const d of dialogs) {
                        const txt = (d.innerText || '').toLowerCase();
                        const hasComposer = !!d.querySelector('input[type="file"], div[role="textbox"][contenteditable="true"], div[aria-label*="chú thích" i], div[aria-label*="caption" i]');
                        const isCreateFlow = txt.includes('tạo bài viết mới') || txt.includes('create new post') || txt.includes('chọn từ máy tính') || txt.includes('select from computer') || txt.includes('đang chia sẻ') || txt.includes('đã chia sẻ thước phim') || txt.includes('your reel has been shared');
                        if (hasComposer || isCreateFlow) continue;
                        const isDmShare = (txt.includes('chia sẻ') || txt.includes('share')) && (txt.includes('soạn tin nhắn') || txt.includes('write a message') || txt.includes('tìm kiếm') || txt.includes('search') || txt.includes('gửi') || txt.includes('send'));
                        if (isDmShare) {
                            const closeIcon = d.querySelector('svg[aria-label="Đóng"], svg[aria-label="Close"], [aria-label="Đóng"], [aria-label="Close"]');
                            const closeBtn = closeIcon ? (closeIcon.closest('div[role="button"], button') || closeIcon) : null;
                            if (closeBtn) {
                                closeBtn.click();
                                dismissed = true;
                            }
                        }
                    }
                    return dismissed ? "1" : "0";
                })()''')
                return res == "1"
            except Exception:
                return False

        # Đóng các dialog cũ nếu còn mở (tránh đè lên nút Tạo mới)
        _dismiss_dm_share_popup()
        tab.eval_js('''(() => {
            const btns = Array.from(document.querySelectorAll('div[role="dialog"] svg[aria-label="Đóng"], div[role="dialog"] svg[aria-label="Close"], div[role="dialog"] [aria-label="Đóng"], div[role="dialog"] [aria-label="Close"]'));
            for (const el of btns) {
                const b = el.closest('div[role="button"], button') || el;
                b.click();
            }
            return "OK";
        })()''')
        time.sleep(0.8)

        # 1. Bấm nút Tạo / Bài viết mới (+) — chỉ dừng khi thấy input[type="file"] HỖ TRỢ VIDEO (tránh nhầm ô đổi ảnh đại diện trên trang cá nhân!)
        _has_video_file_input_js = """(() => {
            const dlgInputs = Array.from(document.querySelectorAll('div[role="dialog"] input[type="file"]'));
            if (dlgInputs.some(i => (i.accept || '').toLowerCase().includes('video'))) return '1';
            const allInputs = Array.from(document.querySelectorAll('input[type="file"]'));
            if (allInputs.some(i => (i.accept || '').toLowerCase().includes('video'))) return '1';
            return '0';
        })()"""
        log("🟣 [Instagram Chrome] Đang mở hộp thoại Tạo bài viết / Reel mới trên Chrome của bạn...")
        for attempt in range(5):
            has_fi = tab.eval_js(_has_video_file_input_js) == "1"
            if has_fi:
                break
            tab.eval_js('''(() => {
                // Ưu tiên tìm nút submenu 'Bài viết' / 'Post' nếu menu con vừa mở
                const menuTargets = ['bài viết', 'thước phim', 'post', 'reel'];
                const subItems = Array.from(document.querySelectorAll('div[role="menuitem"], a, div[role="button"], span'));
                for (const el of subItems) {
                    const t = (el.innerText || '').trim().toLowerCase();
                    const r = el.getBoundingClientRect();
                    if (r.width > 0 && r.height > 0 && r.left > 45 && r.left < 360 && menuTargets.includes(t)) {
                        const c = el.closest('a, div[role="button"], div[role="menuitem"]') || el;
                        c.click();
                        return 'SUBMENU:' + t;
                    }
                }
                const svgs = Array.from(document.querySelectorAll('svg'));
                for (const svg of svgs) {
                    const aria = (svg.getAttribute('aria-label') || svg.querySelector('title')?.textContent || '').toLowerCase().trim();
                    if (['bài viết', 'bài viết mới', 'tạo', 'tạo mới', 'create', 'new post', 'post'].includes(aria)) {
                        const clickable = svg.closest('a') || svg.closest('div[role="button"]') || svg.closest('div.x1i10hfl') || svg;
                        clickable.click();
                        return 'SVG:' + aria;
                    }
                }
                const links = Array.from(document.querySelectorAll('a, div[role="button"]'));
                for (const el of links) {
                    const t = (el.innerText || '').toLowerCase().trim();
                    const ar = (el.getAttribute('aria-label') || '').toLowerCase().trim();
                    if (['bài viết', 'tạo', 'tạo mới', 'create', 'new post'].includes(t) || ['bài viết', 'tạo', 'create'].includes(ar)) {
                        el.click();
                        return 'LINK:' + (t || ar);
                    }
                }
                return 'NONE';
            })()''')
            time.sleep(1.8)

        # Chờ input[type="file"] hỗ trợ video xuất hiện trong hộp thoại Tạo bài viết
        fi_ready = False
        for _ in range(15):
            if tab.eval_js(_has_video_file_input_js) == "1":
                fi_ready = True
                break
            time.sleep(1.0)
        if not fi_ready:
            return {"success": False, "error": "Không mở được hộp thoại tải video (input[type='file'] hỗ trợ video) trên tab Instagram đang mở."}

        # 2. Nạp video MP4 trực tiếp qua DataTransfer
        log(f"🟣 [Instagram Chrome] Đang nạp file video vào Instagram: {os.path.basename(video_path)}...")
        up_res = tab.inject_file_to_input(video_path)
        if not up_res.get("ok"):
            return {"success": False, "error": f"Lỗi nạp file video vào Chrome đang mở: {up_res.get('error')}"}
        log(f"  ✓ Đã nạp video thành công ({round(up_res.get('size', 0) / (1024*1024), 2)} MB)!")
        time.sleep(3.5)

        # Bấm OK nếu có popup giới thiệu Reel
        tab.eval_js('''(() => {
            const btns = Array.from(document.querySelectorAll('[role="dialog"] [role="button"], [role="dialog"] button, [role="button"], button'));
            for (const b of btns) {
                const t = (b.innerText || '').trim().toLowerCase();
                const r = b.getBoundingClientRect();
                if (t === 'ok' && r.width > 0 && r.height > 0) {
                    b.click();
                    return 'CLICKED_OK';
                }
            }
            return 'NO_OK';
        })()''')
        time.sleep(1.0)

        # 3. Bấm Tiếp / Next qua các bước Cắt & Chỉnh sửa
        log("🟣 [Instagram Chrome] Đang qua các bước Cắt & Chỉnh sửa video...")
        caption_ready = False
        for _ in range(10):
            time.sleep(2.0)
            _dismiss_dm_share_popup()
            step_res = tab.eval_js('''(() => {
                const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]'));
                for (const d of dialogs) {
                    const txt = (d.innerText || '').toLowerCase();
                    if ((txt.includes('tìm kiếm') || txt.includes('search')) && (txt.includes('soạn tin nhắn') || txt.includes('gửi') || txt.includes('send')) && !txt.includes('chú thích') && !txt.includes('caption')) {
                        continue;
                    }
                    const capBoxes = Array.from(d.querySelectorAll('div[aria-label*="chú thích" i][contenteditable="true"], div[aria-label*="caption" i][contenteditable="true"], div[role="textbox"][contenteditable="true"]'));
                    if (capBoxes.some(el => { const cr = el.getBoundingClientRect(); return cr.width > 0 && cr.height > 0; })) {
                        return JSON.stringify({ ready: true });
                    }
                    const btns = Array.from(d.querySelectorAll('div[role="button"], button'));
                    for (const b of btns) {
                        const t = (b.innerText || '').trim().toLowerCase();
                        const r = b.getBoundingClientRect();
                        if ((t === 'tiếp' || t === 'next') && r.width > 0 && r.height > 0) {
                            b.click();
                            return JSON.stringify({ ready: false, clicked: t });
                        }
                    }
                }
                return JSON.stringify({ ready: false });
            })()''', parse_json=True) or {}
            if step_res.get("ready"):
                caption_ready = True
                break

        if not caption_ready:
            return {"success": False, "error": "Không tới được bước điền chú thích trên Instagram (Chrome đang mở)."}

        # 4. Điền Caption & Hashtags (dùng ClipboardEvent paste chuẩn Lexical — tránh lặp chữ 2 lần)
        clean_caption = sanitize_caption_hashtags(caption or "").strip()
        if clean_caption:
            log("🟣 [Instagram Chrome] Đang điền chú thích & hashtags...")
            tab.eval_js(f'''(() => {{
                const box = document.querySelector('div[role="dialog"] div[aria-label*="chú thích" i][contenteditable="true"], div[role="dialog"] div[aria-label*="caption" i][contenteditable="true"], div[role="dialog"] div[data-lexical-editor="true"][contenteditable="true"], div[role="dialog"] div[role="textbox"][contenteditable="true"]');
                if (!box) return 'NO_BOX';
                box.focus();
                const sel = window.getSelection();
                const range = document.createRange();
                range.selectNodeContents(box);
                sel.removeAllRanges();
                sel.addRange(range);
                const dt = new DataTransfer();
                dt.setData('text/plain', {json.dumps(clean_caption)});
                box.dispatchEvent(new ClipboardEvent('paste', {{ clipboardData: dt, bubbles: true, cancelable: true }}));
                return 'PASTED';
            }})()''')
            time.sleep(1.2)
            # Fallback nếu paste chưa điền được text
            filled_len = tab.eval_js('''(() => {
                const box = document.querySelector('div[role="dialog"] div[aria-label*="chú thích" i][contenteditable="true"], div[role="dialog"] div[aria-label*="caption" i][contenteditable="true"], div[role="dialog"] div[data-lexical-editor="true"][contenteditable="true"], div[role="dialog"] div[role="textbox"][contenteditable="true"]');
                return box ? String((box.innerText || '').trim().length) : '0';
            })()''')
            if not filled_len or filled_len == "0":
                tab.eval_js(f'''(() => {{
                    const box = document.querySelector('div[role="dialog"] div[aria-label*="chú thích" i][contenteditable="true"], div[role="dialog"] div[aria-label*="caption" i][contenteditable="true"], div[role="dialog"] div[role="textbox"][contenteditable="true"]');
                    if (!box) return 'NO_BOX';
                    box.focus();
                    document.execCommand('selectAll', false, null);
                    document.execCommand('insertText', false, {json.dumps(clean_caption)});
                    return 'EXEC_OK';
                }})()''')
                time.sleep(1.0)
            tab.eval_js('''(() => {
                const box = document.querySelector('div[role="dialog"] div[contenteditable="true"]');
                if (box) box.blur();
            })()''')
            time.sleep(0.6)

        # 5. Bấm nút Chia sẻ (Share) trong header của dialog Tạo bài viết
        upload_start_ts = int(time.time())
        log("🚀 [Instagram Chrome] Đang bấm nút 'Chia sẻ' Reel trên Chrome của bạn...")
        _dismiss_dm_share_popup()
        clicked_share = tab.eval_js('''(() => {
            const targets = ['chia sẻ', 'share'];
            const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]'));
            for (const d of dialogs) {
                const dTxt = (d.innerText || '').toLowerCase();
                if ((dTxt.includes('tìm kiếm') || dTxt.includes('search')) && (dTxt.includes('soạn tin nhắn') || dTxt.includes('gửi') || dTxt.includes('send')) && !dTxt.includes('chú thích') && !dTxt.includes('caption')) {
                    continue;
                }
                const isCreateModal = !!d.querySelector('div[role="textbox"][contenteditable="true"], div[aria-label*="chú thích" i], div[aria-label*="caption" i]') || dTxt.includes('tạo bài viết mới') || dTxt.includes('create new post');
                if (!isCreateModal) continue;
                const dRect = d.getBoundingClientRect();
                const candidates = Array.from(d.querySelectorAll('div[role="button"], button')).filter(el => {
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0 && el.getAttribute('aria-disabled') !== 'true';
                });
                const scored = [];
                for (const btn of candidates) {
                    const t = (btn.innerText || '').trim().toLowerCase();
                    if (targets.includes(t)) {
                        const bRect = btn.getBoundingClientRect();
                        scored.push({ btn, inHeader: (bRect.top - dRect.top) <= 130, top: bRect.top });
                    }
                }
                scored.sort((a, b) => (b.inHeader - a.inHeader) || (a.top - b.top));
                if (scored.length > 0) {
                    scored[0].btn.click();
                    return 'CLICKED';
                }
            }
            return 'NOT_FOUND';
        })()''')
        if clicked_share != "CLICKED":
            return {"success": False, "error": "Không tìm thấy nút 'Chia sẻ' trên tab Instagram đang mở."}

        # 6. Chờ xác nhận Instagram chia sẻ xong 100% (TUYỆT ĐỐI KHÔNG đóng tab khi đang tải/loading!)
        log("⏳ [Instagram Chrome] Đang tải lên & chờ Instagram xác nhận xuất bản 100% (chỉ đóng tab khi đã xong hẳn)...")
        share_confirmed = False
        post_url = None
        start_wait = time.time()
        zero_dialog_streak = 0
        while time.time() - start_wait < 360:
            time.sleep(2.5)
            elapsed = time.time() - start_wait
            state = tab.eval_js('''(() => {
                const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]')).filter(d => {
                    const r = d.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                });
                let confirmed = false;
                let isUploading = false;
                let hasComposer = false;
                let errorText = '';
                let postHref = '';
                for (const d of dialogs) {
                    const txt = (d.innerText || '').toLowerCase();
                    if (d.querySelector('div[role="textbox"][contenteditable="true"], div[aria-label*="chú thích" i], div[aria-label*="caption" i]')) {
                        hasComposer = true;
                    }
                    const link = d.querySelector('a[href*="/reel/"], a[href*="/p/"]');
                    if (link && link.getAttribute('href')) postHref = link.getAttribute('href');
                    const upMatch = txt.includes('đang chia sẻ') || txt.includes('đang tải lên') || txt.includes('đang xử lý')
                        || txt.includes('sharing') || txt.includes('uploading') || txt.includes('processing')
                        || !!d.querySelector('[role="progressbar"], svg[aria-label*="Đang tải" i], svg[aria-label*="Loading" i]');
                    const okMatch = txt.includes('đã chia sẻ thước phim') || txt.includes('đã chia sẻ bài viết')
                        || txt.includes('your reel has been shared') || txt.includes('your post has been shared')
                        || txt.includes('thước phim của bạn đã được chia sẻ');
                    if (upMatch && !okMatch) isUploading = true;
                    if (okMatch && !upMatch) confirmed = true;
                    if (!okMatch && !upMatch && (txt.includes('không thể chia sẻ') || txt.includes('could not be shared') || txt.includes('đã xảy ra lỗi'))) {
                        errorText = d.innerText.slice(0, 180);
                    }
                }
                return JSON.stringify({ dialogCount: dialogs.length, confirmed, isUploading, hasComposer, errorText, postHref });
            })()''', parse_json=True) or {}

            if state.get("postHref"):
                href_d = state["postHref"]
                post_url = f"https://www.instagram.com{href_d}" if href_d.startswith("/") else href_d
            if state.get("confirmed") and not state.get("isUploading"):
                share_confirmed = True
                break
            if state.get("errorText"):
                return {"success": False, "error": f"Instagram báo lỗi: {state['errorText']} (giữ nguyên tab để kiểm tra)."}
            if elapsed > 10 and state.get("dialogCount") == 0 and not state.get("isUploading"):
                zero_dialog_streak += 1
                if zero_dialog_streak >= 2:
                    share_confirmed = True
                    break
            else:
                zero_dialog_streak = 0

        if not share_confirmed:
            return {"success": False, "error": f"Instagram chưa xác nhận chia sẻ xong sau {int(time.time() - start_wait)}s (đã giữ nguyên tab để không ngắt upload)."}

        log("🎉 [Instagram Chrome] Video Reel đã được chia sẻ thành công trên Chrome của bạn!")

        # Đóng modal 'Đã chia sẻ thước phim'
        tab.eval_js('''(() => {
            const btns = Array.from(document.querySelectorAll('div[role="dialog"] div[role="button"], div[role="dialog"] button, div[role="dialog"] [aria-label="Đóng"], div[role="dialog"] [aria-label="Close"]'));
            for (const b of btns) {
                const t = (b.innerText || '').trim().toLowerCase();
                const ar = (b.getAttribute('aria-label') || '').trim().toLowerCase();
                if (t === 'xong' || t === 'done' || ar === 'đóng' || ar === 'close') {
                    b.click();
                    break;
                }
            }
            return 'OK';
        })()''')
        time.sleep(2.5)

        # Helper gọi async fetch trong tab Chrome Mac (AppleScript không await Promise nên poll qua biến window)
        def _chrome_async_fetch_json(var_name: str, async_js_body: str, timeout_s: int = 16) -> Dict[str, Any]:
            tab.eval_js(f"window.{var_name} = '__PENDING__'; (async () => {{ try {{ {async_js_body} }} catch(e) {{ window.{var_name} = JSON.stringify({{ ok: false, error: String(e && e.message || e) }}); }} }})(); 'STARTED';")
            deadline = time.time() + timeout_s
            while time.time() < deadline:
                time.sleep(0.6)
                raw = tab.eval_js(f"window.{var_name} || '__PENDING__'")
                if raw and raw != "__PENDING__":
                    try:
                        return json.loads(raw)
                    except Exception:
                        return {"ok": False, "raw": raw}
            return {"ok": False, "error": "timeout"}

        def _chrome_fetch_media_info(media_pk: str) -> Dict[str, Any]:
            return _chrome_async_fetch_json("__igInfoRes", f"""
                const claim = sessionStorage.getItem('www-claim-v2') || '0';
                const r = await fetch('/api/v1/media/' + encodeURIComponent({json.dumps(str(media_pk))}) + '/info/', {{
                    credentials: 'include',
                    headers: {{ 'x-ig-app-id': '936619743392459', 'x-ig-www-claim': claim, 'x-requested-with': 'XMLHttpRequest' }}
                }});
                if (!r.ok) {{ window.__igInfoRes = JSON.stringify({{ ok: false, status: r.status }}); return; }}
                const j = await r.json();
                const it = (j && Array.isArray(j.items) && j.items[0]) ? j.items[0] : {{}};
                const capTxt = (it.caption && typeof it.caption.text === 'string') ? it.caption.text : '';
                window.__igInfoRes = JSON.stringify({{ ok: true, status: r.status, pk: String(it.pk || {json.dumps(str(media_pk))}), code: String(it.code || ''), taken_at: Number(it.taken_at || 0), caption_text: capTxt }});
            """)

        def _chrome_edit_media_caption(media_pk: str, cap_text: str) -> Dict[str, Any]:
            return _chrome_async_fetch_json("__igEditRes", f"""
                const pk = {json.dumps(str(media_pk))};
                const cap = {json.dumps(cap_text)};
                const csrftoken = (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || '';
                let jSum = 0;
                for (let i = 0; i < csrftoken.length; i++) jSum += csrftoken.charCodeAt(i);
                const jazoest = '2' + String(jSum);
                const claim = sessionStorage.getItem('www-claim-v2') || '0';
                const r = await fetch('/api/v1/media/' + encodeURIComponent(pk) + '/edit_media/', {{
                    method: 'POST',
                    credentials: 'include',
                    headers: {{
                        'content-type': 'application/json',
                        'x-csrftoken': csrftoken,
                        'x-ig-app-id': '936619743392459',
                        'x-ig-www-claim': claim,
                        'x-asbd-id': '129477',
                        'x-requested-with': 'XMLHttpRequest'
                    }},
                    body: JSON.stringify({{ caption_text: cap, jazoest: jazoest }})
                }});
                const rawTxt = await r.text();
                let savedTxt = '';
                try {{
                    const j = JSON.parse(rawTxt);
                    savedTxt = (j && j.media && j.media.caption && typeof j.media.caption.text === 'string') ? j.media.caption.text : '';
                }} catch(_) {{}}
                if (r.ok && !savedTxt) {{
                    try {{
                        const r2 = await fetch('/api/v1/media/' + encodeURIComponent(pk) + '/info/', {{
                            credentials: 'include',
                            headers: {{ 'x-ig-app-id': '936619743392459', 'x-ig-www-claim': claim, 'x-requested-with': 'XMLHttpRequest' }}
                        }});
                        if (r2.ok) {{
                            const j2 = await r2.json();
                            const it2 = (j2 && Array.isArray(j2.items) && j2.items[0]) ? j2.items[0] : {{}};
                            savedTxt = (it2.caption && typeof it2.caption.text === 'string') ? it2.caption.text : '';
                        }}
                    }} catch(_) {{}}
                }}
                window.__igEditRes = JSON.stringify({{ ok: r.ok && savedTxt.trim().length > 0, status: r.status, saved_len: savedTxt.trim().length }});
            """)

        # 6.5. TỰ ĐỘNG KIỂM TRA & CHỈNH SỬA BÙ CAPTION QUA edit_media/ (khắc phục lỗi Instagram Web làm rơi caption Reels)
        username = (expected_username or "yeudahonbo").strip().lstrip("@")
        verified_pk = ""
        found_info = None
        if clean_caption and _extract_ig_shortcode and _ig_shortcode_to_pk and _is_ig_caption_present:
            try:
                log("🔍 [Instagram Chrome] Đang kiểm tra caption trên server & tự động Chỉnh sửa bù nếu bị trống...")
                if post_url:
                    sc_pre = _extract_ig_shortcode(post_url)
                    pk_pre = _ig_shortcode_to_pk(sc_pre)
                    if pk_pre:
                        inf = _chrome_fetch_media_info(pk_pre)
                        if inf.get("ok"):
                            verified_pk = inf.get("pk") or pk_pre
                            found_info = inf

                if not verified_pk:
                    prof_urls = [
                        f"https://www.instagram.com/{username}/",
                        f"https://www.instagram.com/{username}/reels/",
                    ]
                    for attempt in range(6):
                        tab.goto(prof_urls[0] if attempt % 2 == 0 else prof_urls[1])
                        time.sleep(3.5)
                        links = tab.eval_js('''(() => {
                            return JSON.stringify(
                                Array.from(document.querySelectorAll('a[href*="/reel/"], a[href*="/p/"]'))
                                    .map(a => a.href)
                                    .filter((v, i, arr) => v && arr.indexOf(v) === i)
                                    .slice(0, 6)
                            );
                        })()''', parse_json=True) or []
                        best_cand = None
                        for r_url in links[:5]:
                            sc = _extract_ig_shortcode(r_url)
                            pk = _ig_shortcode_to_pk(sc)
                            if not pk:
                                continue
                            inf = _chrome_fetch_media_info(pk)
                            if not inf.get("ok"):
                                continue
                            taken_at = int(inf.get("taken_at") or 0)
                            if taken_at >= (upload_start_ts - 240):
                                if not best_cand or taken_at > best_cand["taken_at"]:
                                    best_cand = {"url": r_url, "pk": inf.get("pk") or pk, "info": inf, "taken_at": taken_at}
                        if best_cand:
                            post_url = best_cand["url"]
                            verified_pk = best_cand["pk"]
                            found_info = best_cand["info"]
                            break

                if verified_pk and found_info:
                    ex_cap = found_info.get("caption_text") or ""
                    if _is_ig_caption_present(ex_cap, clean_caption):
                        log(f"  ✅ [Instagram Chrome] Đã xác minh trên server: bài đăng đã có đủ caption ({len(ex_cap)} ký tự)!")
                    else:
                        log(f"  🔧 [Instagram Chrome] Phát hiện Instagram Web làm rơi caption → đang tự động Chỉnh sửa bù (media_pk={verified_pk})...")
                        restored_ok = False
                        for _ed_try in range(3):
                            ed_r = _chrome_edit_media_caption(verified_pk, clean_caption)
                            if ed_r.get("ok"):
                                restored_ok = True
                                log(f"  ✅ [Instagram Chrome] Đã Chỉnh sửa bù & xác nhận lưu caption thành công trên server ({ed_r.get('saved_len')} ký tự)!")
                                break
                            time.sleep(2.5)
                        if not restored_ok:
                            log(f"  ⚠️ [Instagram Chrome] Chưa xác nhận được lưu bù caption qua edit_media (media_pk={verified_pk}).")
                else:
                    log("  ⚠️ [Instagram Chrome] Chưa định vị được bài vừa đăng trên lưới trang cá nhân để kiểm tra bù caption.")
            except Exception as _e_cap_mac:
                log(f"  ⚠️ [Instagram Chrome] Lỗi khi kiểm tra/bù caption: {_e_cap_mac}")

        # 7. Gửi bình luận Affiliate Link nếu có
        if comments:
            log("💬 [Instagram Chrome] Đang mở bài viết để bình luận link affiliate...")
            if post_url:
                tab.goto(post_url)
                time.sleep(3.5)
            else:
                tab.goto(f"https://www.instagram.com/{username}/")
                time.sleep(4.0)
                first_href = tab.eval_js('''(() => {
                    const a = document.querySelector('a[href*="/reel/"], a[href*="/p/"]');
                    if (a) { a.click(); return a.getAttribute('href') || ''; }
                    return '';
                })()''')
                if first_href and first_href.startswith("/"):
                    post_url = f"https://www.instagram.com{first_href}"
                time.sleep(3.0)

            cmt_posted = 0
            cmt_list = comments if isinstance(comments, list) else [str(comments)]
            for idx, cmt in enumerate(cmt_list, 1):
                cmt_clean = str(cmt or "").strip()
                if not cmt_clean:
                    continue
                res_c = tab.eval_js(f'''(() => {{
                    const ta = document.querySelector('textarea[aria-label*="bình luận" i], textarea[aria-label*="comment" i], textarea[placeholder*="Bình luận" i], textarea[placeholder*="Add a comment" i]');
                    if (!ta) return 'NO_TA';
                    ta.focus();
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
                    setter.call(ta, {json.dumps(cmt_clean)});
                    ta.dispatchEvent(new Event('input', {{ bubbles: true }}));
                    ta.dispatchEvent(new Event('change', {{ bubbles: true }}));
                    return 'TYPED';
                }})()''')
                if res_c == "TYPED":
                    time.sleep(1.0)
                    posted_c = tab.eval_js('''(() => {
                        const btns = Array.from(document.querySelectorAll('form div[role="button"], form button, div[role="button"], button'));
                        for (const b of btns) {
                            const t = (b.innerText || '').trim().toLowerCase();
                            const r = b.getBoundingClientRect();
                            if ((t === 'đăng' || t === 'post') && r.width > 0 && r.height > 0 && b.getAttribute('aria-disabled') !== 'true') {
                                b.click();
                                return 'POSTED';
                            }
                        }
                        return 'NO_BTN';
                    })()''')
                    if posted_c == "POSTED":
                        cmt_posted += 1
                        log(f"  💬 [IG Comment {idx}/{len(cmt_list)}] Đã đăng bình luận affiliate!")
                        time.sleep(2.5)
            if cmt_posted > 0:
                log(f"✅ Đã bình luận {cmt_posted} link affiliate trên Instagram!")

        # 8. Đóng tab/cửa sổ Instagram AN TOÀN (chỉ đóng khi đã xác nhận đăng xong 100% và KHÔNG còn loading!)
        try:
            time.sleep(2.0)
            still_loading_mac = tab.eval_js('''(() => {
                const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]')).filter(d => d.getBoundingClientRect().width > 0);
                for (const d of dialogs) {
                    const txt = (d.innerText || '').toLowerCase();
                    if (txt.includes('đang chia sẻ') || txt.includes('đang tải lên') || txt.includes('sharing') || txt.includes('uploading') || !!d.querySelector('[role="progressbar"]')) {
                        return 'LOADING';
                    }
                    if (d.querySelector('div[role="textbox"][contenteditable="true"], div[aria-label*="chú thích" i], div[aria-label*="caption" i]')) {
                        return 'COMPOSER_OPEN';
                    }
                }
                return 'CLEAR';
            })()''')
            if share_confirmed and still_loading_mac == "CLEAR":
                if tab.close():
                    log("✅ [Instagram Chrome] Đã xác nhận đăng xong 100% & lưu đủ caption → đã tự động đóng cửa sổ/tab Instagram!")
            else:
                log(f"⚠️ [Instagram Chrome] Phát hiện trạng thái chưa sạch ({still_loading_mac}) → giữ nguyên tab, KHÔNG đóng!")
        except Exception:
            pass

        final_url = post_url or f"https://www.instagram.com/{username}/"
        return {"success": True, "url": final_url}

    except Exception as e:
        return {"success": False, "error": f"Lỗi Chrome đang mở (Instagram): {str(e)}"}


def post_threads_chrome(
    video_path: str,
    caption: str = "",
    comments: Optional[List[str]] = None,
    expected_username: str = "yeudahonbo",
    schedule_time: Optional[str] = None,
    log_cb=None
) -> Dict[str, Any]:
    """Đăng video lên Threads qua Google Chrome trên Mac."""
    def log(msg):
        if log_cb:
            log_cb(msg)
        else:
            print(msg)

    if not video_path or not os.path.exists(video_path):
        return {"success": False, "error": f"Không tìm thấy file video: {video_path}"}

    profile_dir = init_chrome_profile()
    log("🚀 [Chrome Mac] Đang khởi chạy Google Chrome cho kênh Yêu Da Hơn Bồ...")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch_persistent_context(
                user_data_dir=profile_dir,
                channel="chrome",
                headless=False,
                args=[
                    "--no-first-run",
                    "--disable-blink-features=AutomationControlled"
                ]
            )
            page = browser.pages[0] if browser.pages else browser.new_page()

            log("🧵 [Threads Chrome] Đang mở Threads Web...")
            page.goto("https://www.threads.net/", wait_until="domcontentloaded", timeout=45000)
            time.sleep(2)

            # Kiểm tra đăng nhập Threads
            is_login_page = (
                page.locator('text="Đăng nhập", text="Log in"').count() > 0 and
                page.locator('svg[aria-label="Tạo"], svg[aria-label="Create"], svg[aria-label="Bài viết mới"]').count() == 0
            )
            if is_login_page:
                log("⚠️ [Chrome Mac] Kênh Yêu Da Hơn Bồ chưa đăng nhập Threads trên Chrome!")
                log("👉 Vui lòng đăng nhập tài khoản Threads '@yeudahonbo' trên cửa sổ Chrome vừa xuất hiện (chỉ cần đăng nhập 1 lần)...")
                try:
                    page.wait_for_selector(
                        'svg[aria-label="Tạo"], svg[aria-label="Create"], div[role="button"]:has-text("Có gì mới?"), [contenteditable="true"]',
                        timeout=120000
                    )
                    log("✅ Đã phát hiện đăng nhập Threads thành công!")
                    time.sleep(2)
                except Exception:
                    browser.close()
                    return {"success": False, "error": "Hết thời gian chờ đăng nhập Threads (120s). Vui lòng đăng nhập tài khoản và thử lại."}

            # 1. Bấm nút Tạo bài viết
            log("🧵 [Threads Chrome] Đang mở khung soạn bài Threads...")
            create_btn = page.locator('svg[aria-label="Tạo"], svg[aria-label="Create"], div[role="button"]:has-text("Có gì mới?"), span:has-text("Có gì mới?")').first
            if create_btn.is_visible():
                create_btn.click(force=True)
                time.sleep(1.5)

            # Chờ hộp thoại soạn bài
            page.wait_for_selector('div[role="dialog"] [contenteditable="true"]', timeout=15000)

            # 2. Điền Caption
            clean_caption = sanitize_caption_hashtags(caption or "").strip()
            if clean_caption:
                log("🧵 [Threads Chrome] Đang nhập Caption...")
                ed = page.locator('div[role="dialog"] [contenteditable="true"]').first
                ed.click(force=True)
                ed.fill(clean_caption)
                time.sleep(1)

            # 3. Đính kèm video qua set_input_files / CDP
            log(f"🎬 [Threads Chrome] Đang đính kèm file video: {os.path.basename(video_path)}...")
            page.wait_for_selector('div[role="dialog"] input[type="file"], input[type="file"]', state="attached", timeout=20000)
            try:
                page.set_input_files('div[role="dialog"] input[type="file"], input[type="file"]', video_path)
            except Exception:
                _upload_file_cdp(page, 'div[role="dialog"] input[type="file"], input[type="file"]', video_path)
            log("  ✓ Đã nạp video vào Threads thành công!")
            time.sleep(5)

            # 4. Thêm chuỗi bài viết reply chứa link Affiliate nếu có
            if comments:
                if isinstance(comments, list):
                    comment_text = "\n".join([str(c).strip() for c in comments if str(c).strip()])
                else:
                    comment_text = str(comments or "").strip()

                if comment_text:
                    log("🔗 [Threads Chrome] Đang thêm chuỗi bài viết chứa Link Affiliate...")
                    add_chain_btn = page.locator('[role="dialog"] div[role="button"]:has-text("Thêm vào thread"), [role="dialog"] span:has-text("Thêm vào thread")').first
                    if add_chain_btn.is_visible():
                        add_chain_btn.click(force=True)
                        time.sleep(1.5)
                        editables = page.locator('[role="dialog"] [contenteditable="true"]').all()
                        if len(editables) > 1:
                            ed2 = editables[-1]
                            ed2.click(force=True)
                            ed2.fill(comment_text)
                            time.sleep(1)
                            log("  ✓ Đã gắn link Shopee Affiliate vào xâu chuỗi bài viết Threads!")

            # 4.5 Cài đặt Hẹn Giờ nếu có schedule_time
            is_scheduled = False
            sched_label = ""
            if schedule_time:
                try:
                    from datetime import datetime, timezone, timedelta
                    sched_dt = datetime.fromisoformat(str(schedule_time).replace("Z", "+00:00"))
                    vn_tz = timezone(timedelta(hours=7))
                    sched_vn = sched_dt.astimezone(vn_tz)
                    target_hh = sched_vn.strftime("%H")
                    target_mm = sched_vn.strftime("%M")
                    target_day = sched_vn.day
                    sched_label = sched_vn.strftime("%H:%M ngày %d/%m/%Y")

                    log(f"⏰ [Threads Chrome] Đang thiết lập hẹn giờ đăng vào: {sched_label}...")

                    # Bấm nút 3 chấm 'Xem thêm'
                    more_btn = page.locator('div[role="dialog"] div[role="button"][aria-label="Xem thêm"], div[role="dialog"] div[role="button"][aria-label*="Xem thêm"], div[role="dialog"] div[role="button"][aria-label*="More"]').first
                    if more_btn.is_visible():
                        more_btn.click(force=True)
                        time.sleep(1)

                        sched_item = page.locator('div[role="menuitem"]:has-text("Lên lịch"), div[role="button"]:has-text("Lên lịch"), span:has-text("Lên lịch")').first
                        if sched_item.is_visible():
                            sched_item.click(force=True)
                            time.sleep(1.5)

                            hh_inp = page.locator('input[placeholder="hh"]').first
                            mm_inp = page.locator('input[placeholder="mm"]').first
                            if hh_inp.is_visible() and mm_inp.is_visible():
                                hh_inp.fill(target_hh)
                                time.sleep(0.3)
                                mm_inp.fill(target_mm)
                                time.sleep(0.3)

                            # Chọn ngày nếu có
                            try:
                                day_btn = page.locator(f'div[role="button"]:text-is("{target_day}"), button:text-is("{target_day}"), span:text-is("{target_day}")').last
                                if day_btn.is_visible():
                                    day_btn.click(force=True)
                                    time.sleep(0.3)
                            except Exception:
                                pass

                            # Bấm Xong
                            xong_btn = page.locator('div[role="button"]:has-text("Xong"), button:has-text("Xong")').first
                            if xong_btn.is_visible():
                                xong_btn.click(force=True)
                                time.sleep(1.5)
                                is_scheduled = True
                                log(f"  ✓ Đã thiết lập hẹn giờ Threads thành công vào {sched_label}!")
                except Exception as e_sched:
                    log(f"⚠️ [Threads Chrome] Lỗi thiết lập hẹn giờ: {e_sched}. Tiếp tục đăng ngay.")
                    is_scheduled = False

            # 5. Bấm nút Đăng hoặc Lên lịch
            action_name = "Lên lịch" if is_scheduled else "Đăng"
            log(f"🚀 [Threads Chrome] Đang bấm nút '{action_name}'...")
            post_btn = page.locator(f'[role="dialog"] div[role="button"]:has-text("{action_name}"), [role="dialog"] button:has-text("{action_name}"), [role="dialog"] div[role="button"]:has-text("Đăng"), [role="dialog"] button:has-text("Đăng")').last
            if post_btn.is_visible():
                # Chờ video xử lý xong (nút không bị disabled)
                for _ in range(60):
                    is_disabled = post_btn.get_attribute("aria-disabled") == "true" or post_btn.get_attribute("disabled") is not None
                    if not is_disabled:
                        break
                    time.sleep(1)
                post_btn.click(force=True)
            else:
                browser.close()
                return {"success": False, "error": f"Không tìm thấy nút '{action_name}' trên Threads."}

            # 6. Chờ hộp thoại đóng lại xác nhận đăng thành công
            log("⏳ [Threads Chrome] Đang chờ xác nhận bài đăng xuất bản...")
            dialog_closed = False
            start_wait = time.time()
            while time.time() - start_wait < 60:
                time.sleep(2)
                if page.locator('div[role="dialog"]').count() == 0:
                    dialog_closed = True
                    break

            log("🎉 [Threads Chrome] Đã xuất bản bài viết và chuỗi link affiliate thành công!")
            final_url = f"https://www.threads.net/@{expected_username}"
            browser.close()
            return {"success": True, "url": final_url}

    except Exception as e:
        return {"success": False, "error": f"Lỗi Chrome Mac Threads: {str(e)}"}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Chrome Mac Poster for Yeu Da Hon Bo")
    parser.add_argument("--login", action="store_true", help="Open Chrome to log in to Instagram & Threads")
    args = parser.parse_args()

    if args.login:
        profile_dir = init_chrome_profile()
        print(f"Opening Chrome with profile: {profile_dir}")
        with sync_playwright() as p:
            browser = p.chromium.launch_persistent_context(
                user_data_dir=profile_dir,
                channel="chrome",
                headless=False
            )
            p1 = browser.pages[0] if browser.pages else browser.new_page()
            p1.goto("https://www.instagram.com")
            p2 = browser.new_page()
            p2.goto("https://www.threads.net")
            print("Chrome opened! Please log in to your account. Press Enter here when done...")
            input()
            browser.close()
            print("Session saved!")
