# -*- coding: utf-8 -*-
"""
pinterest_adspower_uploader.py
Tu dong dang video (Video Pin) va gan link affiliate Shopee vao o input "Lien ket" tren Pinterest Web
thong qua trinh duyet AdsPower + Direct CDP WebSocket (ho tro ca Windows AdsPower lan Mac AdsPower).
- Bo qua hoan toan nut "Them san pham" theo yeu cau.
- Mo tab moi, khong lam anh huong cac tab dang nuoi tai khoan.
"""

import os
import re
import sys
import csv
import time
import json
import asyncio
import base64
import requests
import websockets
from typing import Dict, Any, Optional, List, Union

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
AFFILIATE_ROOT = os.path.dirname(BASE_DIR) if os.path.basename(BASE_DIR).lower() == "post1" else BASE_DIR
for _p in (BASE_DIR, AFFILIATE_ROOT):
    if _p and os.path.exists(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from hashtag_utils import sanitize_caption_hashtags, build_clean_hashtags_string
except ImportError:
    try:
        from .hashtag_utils import sanitize_caption_hashtags, build_clean_hashtags_string
    except ImportError:
        def sanitize_caption_hashtags(text: str) -> str:
            return text or ""

        def build_clean_hashtags_string(tags, max_tags=None) -> str:
            return ""

try:
    from threads_adspower_uploader import get_adspower_cdp_port, CDPClient
except ImportError:
    from post1.threads_adspower_uploader import get_adspower_cdp_port, CDPClient


def _extract_first_url(text: Any) -> str:
    if not text:
        return ""
    m = re.search(r"https?://[^\s'\"<>]+", str(text))
    return m.group(0).rstrip(".,;)") if m else ""


def resolve_pinterest_affiliate_link(
    video_path: str = "",
    affiliate_link: str = "",
    comments: Optional[Union[List[str], str]] = None,
    products: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """
    Tim link affiliate uu tien cho Pinterest (Sub_id1 = pinterest) tu:
    1. Tham so `affiliate_link` truyen truc tiep.
    2. Danh sach `products` (uu tien platform == 'pinterest').
    3. Danh sach `comments` (chua URL Shopee).
    4. File CSV / Excel nam ngay trong thu muc chua video.
    """
    direct = _extract_first_url(affiliate_link)
    if direct:
        return direct

    if isinstance(products, list) and products:
        for p in products:
            if not isinstance(p, dict):
                continue
            plat = str(p.get("platform") or "").strip().lower()
            if plat in ("pinterest", "pin"):
                cand = _extract_first_url(p.get("short_url") or p.get("link") or p.get("url"))
                if cand:
                    return cand
        for p in products:
            if not isinstance(p, dict):
                continue
            cand = _extract_first_url(p.get("short_url") or p.get("link") or p.get("url"))
            if cand:
                return cand

    if comments:
        if isinstance(comments, list):
            for c in comments:
                if "pinterest" in str(c).lower():
                    cand = _extract_first_url(c)
                    if cand:
                        return cand
            for c in comments:
                cand = _extract_first_url(c)
                if cand:
                    return cand
        else:
            cand = _extract_first_url(comments)
            if cand:
                return cand

    v_dir = os.path.dirname(os.path.abspath(video_path)) if video_path and os.path.exists(video_path) else ""
    if v_dir and os.path.isdir(v_dir):
        csv_files = sorted([
            f for f in os.listdir(v_dir)
            if f.lower().endswith(".csv")
        ], key=lambda fn: (0 if "batchcustomlinks" in fn.lower() else 1, fn.lower()))
        fallback_url = ""
        for fn in csv_files:
            fp = os.path.join(v_dir, fn)
            try:
                with open(fp, "r", encoding="utf-8-sig", errors="replace") as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        if not isinstance(row, dict):
                            continue
                        sub1 = str(row.get("Sub_id1") or row.get("sub_id1") or row.get("platform") or "").strip().lower()
                        short_u = _extract_first_url(
                            row.get("Liên kết chuyển đổi")
                            or row.get("Lien ket chuyen doi")
                            or row.get("short_link")
                            or row.get("Short Link")
                            or row.get("Liên kết gốc")
                            or row.get("link")
                            or ""
                        )
                        if not short_u:
                            for v in row.values():
                                u = _extract_first_url(v)
                                if u:
                                    short_u = u
                                    break
                        if short_u:
                            if sub1 in ("pinterest", "pin"):
                                return short_u
                            if not fallback_url:
                                fallback_url = short_u
            except Exception:
                continue
        if fallback_url:
            return fallback_url

    return ""


def build_pinterest_title_and_desc(title: str = "", caption: str = "", tags: Optional[List[str]] = None) -> tuple:
    """Chuan hoa Tieu de (<=100 ky tu) va Mo ta (<=480 ky tu) cho Pinterest Video Pin."""
    raw_title = re.sub(r"\s+", " ", (title or "")).strip()
    if len(raw_title) > 100:
        cut = raw_title[:97].rsplit(" ", 1)[0].strip()
        raw_title = (cut or raw_title[:97]).strip() + "..."

    base_desc = sanitize_caption_hashtags(str(caption or "")).strip()
    base_desc = re.sub(
        r"(?i)[^.!?\n]*(?:link|liên kết|chi tiết|mua|xem ngay|sản phẩm)[^.!?\n]*(?:bình luận|comment|cmt)[^.!?\n]*[.!?]?\s*[👇👉⬇️🔗📌]*",
        "",
        base_desc,
    ).strip()
    base_desc = re.sub(r"\n{3,}", "\n\n", base_desc).strip()

    tag_str = build_clean_hashtags_string(tags or [], max_tags=5)
    if tag_str and "#" not in base_desc:
        base_desc = f"{base_desc}\n\n{tag_str}" if base_desc else tag_str

    if not base_desc and raw_title:
        base_desc = raw_title
    if len(base_desc) > 480:
        base_desc = base_desc[:477].rsplit(" ", 1)[0].strip() + "..."
    return raw_title, base_desc


async def _cdp_click_rect(client: CDPClient, rect: dict):
    x = float(rect["x"])
    y = float(rect["y"])
    await client.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    await asyncio.sleep(0.08)
    await client.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
    await asyncio.sleep(0.06)
    await client.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})


async def _cdp_clear_focused_input(client: CDPClient) -> bool:
    is_editable = await client.eval(r'''(() => {
        const el = document.activeElement;
        if (!el) return false;
        const tag = (el.tagName || '').toUpperCase();
        return tag === 'INPUT' || tag === 'TEXTAREA' || !!el.isContentEditable;
    })()''')
    if not is_editable:
        return False
    mod = 4 if sys.platform == "darwin" else 2  # Meta on Mac, Ctrl on Windows/Linux
    await client.call("Input.dispatchKeyEvent", {"type": "keyDown", "modifiers": mod, "key": "a", "code": "KeyA", "windowsVirtualKeyCode": 65})
    await client.call("Input.dispatchKeyEvent", {"type": "keyUp", "modifiers": mod, "key": "a", "code": "KeyA", "windowsVirtualKeyCode": 65})
    await asyncio.sleep(0.05)
    await client.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Backspace", "code": "Backspace", "windowsVirtualKeyCode": 8})
    await client.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Backspace", "code": "Backspace", "windowsVirtualKeyCode": 8})
    await asyncio.sleep(0.05)
    return True


async def _ensure_board_selected(client: CDPClient, log, force_reselect: bool = False):
    """Ensure a Pinterest Board is selected; pick first available board when needed."""
    board_status = await client.eval(r'''(() => {
        const btn = document.querySelector('[data-test-id="board-dropdown-select-button"] button, button[data-test-id="board-dropdown-select-button"], [data-test-id="board-dropdown-select-button"]');
        if (!btn) return { found: false };
        btn.scrollIntoView({ behavior: 'instant', block: 'center' });
        const t = (btn.innerText || '').trim();
        const r = btn.getBoundingClientRect();
        return {
            found: true,
            text: t,
            needsPick: !t || /chọn bảng|chọn một bảng|choose a board|select/i.test(t),
            x: r.x + r.width / 2,
            y: r.y + r.height / 2
        };
    })()''')
    if not isinstance(board_status, dict) or not board_status.get("found"):
        return
    if (board_status.get("needsPick") or force_reselect) and board_status.get("x", 0) > 0:
        if force_reselect:
            log("  🔄 Thử mở lại Bảng (Board) và chọn xác nhận để kích hoạt nút Đăng...")
        else:
            log("  📂 Chưa chọn Bảng (Board) — đang chọn Bảng đầu tiên trên Pinterest...")
        await _cdp_click_rect(client, board_status)
        # Đóng popup giới thiệu Trình quản lý doanh nghiệp nếu có
        await client.eval(r'''(() => {
            const dlg = document.querySelector('[role="dialog"]');
            if (!dlg) return;
            const txt = (dlg.innerText || '').toLowerCase();
            if (txt.includes('trình quản lý doanh nghiệp') || txt.includes('business manager') || txt.includes('business access')) {
                const closeBtn = dlg.querySelector('button[aria-label*="close" i], button[aria-label*="đóng" i], button[aria-label*="dismiss" i], button');
                if (closeBtn) closeBtn.click();
            }
        })()''')
        await asyncio.sleep(1.2)
        picked_board = await client.eval(r'''(() => {
            const rows = Array.from(document.querySelectorAll('[data-test-id*="board-row"], [role="list"] [role="button"], [data-test-id="board-dropdown-menu"] [role="button"], div[role="menuitem"]'));
            const valid = rows.find(el => {
                const r = el.getBoundingClientRect();
                const t = (el.innerText || '').trim().toLowerCase();
                return r.width > 0 && r.height > 0 && t && !t.includes('tạo bảng') && !t.includes('create board') && !t.includes('tìm');
            });
            if (!valid) return null;
            const label = (valid.innerText || '').trim().split('\n')[0];
            valid.click();
            return label;
        })()''')
        if picked_board:
            log(f"  ✓ Đã chọn Bảng: {picked_board}")
            await asyncio.sleep(0.8)
        else:
            log("  ⚠️ Không thấy danh sách Bảng có sẵn — tiếp tục thử bấm Đăng.")
    else:
        log(f"  ✓ Bảng hiện tại đã chọn sẵn: {board_status.get('text')}")


async def _save_debug_screenshot(client: CDPClient, filename: str, log):
    try:
        res = await client.call("Page.captureScreenshot", {"format": "png"})
        b64 = res.get("data")
        if b64:
            scratch_dir = os.path.join(BASE_DIR, "scratch")
            os.makedirs(scratch_dir, exist_ok=True)
            out_p = os.path.join(scratch_dir, filename)
            with open(out_p, "wb") as f:
                f.write(base64.b64decode(b64))
            log(f"  📸 Đã lưu ảnh debug Pinterest tại: {out_p}")
    except Exception:
        pass


async def _blur_via_neutral_click(client: CDPClient):
    """Blur active input safely without ever clicking navigation/business-switcher links."""
    try:
        pt = await client.eval(r'''(() => {
            const ae = document.activeElement;
            if (ae && ae !== document.body) {
                try {
                    ae.dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
                    ae.dispatchEvent(new Event('blur', { bubbles: true }));
                    if (ae.blur) ae.blur();
                } catch (e) {}
            }
            const safeLbl = Array.from(document.querySelectorAll('div, span, label, h1, h2')).find(n => {
                if (n.closest('a, button, [role="button"], [role="link"], nav, header, input, [contenteditable], [tabindex]')) return false;
                const r = n.getBoundingClientRect();
                const t = (n.innerText || '').trim();
                return r.width > 40 && r.height > 12 && r.top >= 60 && r.bottom <= window.innerHeight - 20
                    && (t.startsWith('Đang làm việc trên') || t.startsWith('Working on:') || t === 'Liên kết' || t === 'Link');
            });
            if (!safeLbl) return null;
            const r = safeLbl.getBoundingClientRect();
            const cx = r.x + Math.min(20, r.width / 2);
            const cy = r.y + r.height / 2;
            const hit = document.elementFromPoint(cx, cy);
            if (!hit || hit.closest('a, button, [role="button"], [role="link"], nav, header')) return null;
            return { x: cx, y: cy };
        })()''')
        if isinstance(pt, dict) and pt.get("x", 0) > 0:
            await _cdp_click_rect(client, pt)
            await asyncio.sleep(0.2)
        await client.eval(r'''(() => {
            if (document.activeElement && document.activeElement !== document.body && document.activeElement.blur) {
                document.activeElement.blur();
            }
            const sel = window.getSelection && window.getSelection();
            if (sel && sel.removeAllRanges) sel.removeAllRanges();
        })()''')
    except Exception:
        pass


async def _collect_pin_form_diagnostics(client: CDPClient) -> Dict[str, Any]:
    """Collect current Pin creation form values, validation alerts, and Publish button state."""
    try:
        info = await client.eval('''(() => {
            const titleEl = document.querySelector('#storyboard-selector-title, input[data-test-id="storyboard-selector-title"], input[name="title"]');
            const linkEl = document.querySelector('input[data-codex-pin-link="1"], #storyboard-selector-link, input[data-test-id="storyboard-selector-link"], input[name="link"]');
            const descEl = document.querySelector('#storyboard-selector-description [contenteditable="true"], [data-test-id="storyboard-selector-description"] [contenteditable="true"], div.public-DraftEditor-content[contenteditable="true"], textarea[placeholder*="mô tả" i]');
            const boardEl = document.querySelector('[data-test-id="board-dropdown-select-button"] button, button[data-test-id="board-dropdown-select-button"], [data-test-id="board-dropdown-select-button"]');
            const pubBtns = Array.from(document.querySelectorAll('button, div[role="button"]'))
                .filter(b => /^(đăng|publish|xuất bản)$/i.test((b.innerText || '').trim()))
                .map(b => ({
                    txt: (b.innerText || '').trim(),
                    dis: !!(b.disabled || b.getAttribute('aria-disabled') === 'true' || b.hasAttribute('disabled')),
                    tid: b.getAttribute('data-test-id') || '',
                    parentTid: b.parentElement ? (b.parentElement.getAttribute('data-test-id') || '') : '',
                    bg: getComputedStyle(b).backgroundColor,
                    w: Math.round(b.getBoundingClientRect().width)
                }));
            const btn = document.querySelector('button[data-test-id="storyboard-creation-nav-done"], [data-test-id="storyboard-creation-nav-done"] button')
                || Array.from(document.querySelectorAll('button, div[role="button"]')).find(b => /^(đăng|publish|xuất bản)$/i.test((b.innerText || '').trim()));
            const alerts = Array.from(document.querySelectorAll('[role="alert"], [aria-invalid="true"], [data-test-id*="error" i], [id*="error" i], [class*="error" i]'))
                .map(el => (el.innerText || el.getAttribute('aria-errormessage') || '').trim())
                .filter(Boolean)
                .slice(0, 8);
            const progTexts = Array.from(document.querySelectorAll('[role="progressbar"], [data-test-id*="progress" i], [data-test-id*="upload" i]'))
                .map(el => `${el.getAttribute('aria-valuenow') || ''} ${(el.innerText || '').trim()}`.trim())
                .filter(Boolean)
                .slice(0, 5);
            const videoEls = Array.from(document.querySelectorAll('video')).map(v => ({
                readyState: v.readyState,
                duration: isFinite(v.duration) ? Math.round(v.duration) : null,
                error: v.error ? v.error.code : null,
                src: (v.currentSrc || v.src || '').slice(0, 80)
            }));
            return {
                titleVal: titleEl ? (titleEl.value || '') : null,
                descLen: descEl ? ((descEl.tagName === 'TEXTAREA' ? descEl.value : descEl.innerText) || '').trim().length : null,
                linkVal: linkEl ? (linkEl.value || '') : null,
                boardText: boardEl ? (boardEl.innerText || '').replace(/\\n+/g, ' / ').trim() : null,
                btnFound: !!btn,
                btnText: btn ? (btn.innerText || '').trim() : null,
                btnDisabled: btn ? !!(btn.disabled || btn.getAttribute('aria-disabled') === 'true' || btn.hasAttribute('disabled')) : null,
                btnTestId: btn ? (btn.getAttribute('data-test-id') || '') : null,
                pubBtns,
                alerts,
                progTexts,
                videoEls
            };
        })()''')
        return info if isinstance(info, dict) else {}
    except Exception:
        return {}


async def _async_upload_pinterest_flow(
    video_path: str,
    title: str,
    caption: str,
    affiliate_link: str,
    cdp_port: int,
    log,
    brand_name: Optional[str] = None,
    brand_key: Optional[str] = None,
    state_ref: Optional[dict] = None,
    tags: Optional[List[str]] = None,
) -> Dict[str, Any]:
    pin_create_url = "https://www.pinterest.com/pin-creation-tool/"
    log("  🌐 Đang mở trang Tạo Ghim Pinterest trên tab mới...")

    new_tab = None
    for method in ("PUT", "GET"):
        try:
            r = requests.request(method, f"http://127.0.0.1:{cdp_port}/json/new?{pin_create_url}", timeout=10)
            if r.status_code == 200:
                new_tab = r.json()
                break
        except Exception:
            pass

    if not new_tab or not new_tab.get("webSocketDebuggerUrl"):
        return {"success": False, "error": "Không thể mở tab mới tới Pinterest qua CDP!"}

    page_id = new_tab["id"]
    if isinstance(state_ref, dict):
        state_ref["page_id"] = page_id
    ws_url = new_tab["webSocketDebuggerUrl"]

    async with websockets.connect(ws_url, max_size=50 * 1024 * 1024) as ws:
        client = CDPClient(ws)
        await client.call("DOM.enable")
        await client.call("Runtime.enable")
        await client.call("Page.enable")

        # 1. Chờ trang tải & kiểm tra đăng nhập
        log("  ⏳ Đang tải trang Tạo Ghim Pinterest...")
        not_logged_in = False
        loaded = False
        for _ in range(30):
            st = await client.eval('''(() => ({
                href: window.location.href || '',
                ready: document.readyState,
                hasFileInput: !!document.querySelector('input[type="file"]'),
                hasLoginForm: !!document.querySelector('input[name="id"], input[type="password"], [data-test-id="simple-login-button"]')
            }))()''')
            if isinstance(st, dict):
                href = str(st.get("href") or "").lower()
                if "/login" in href or "accounts.google" in href or (st.get("hasLoginForm") and not st.get("hasFileInput")):
                    not_logged_in = True
                    break
                if "pinterest.com" in href and st.get("hasFileInput"):
                    loaded = True
                    break
            await asyncio.sleep(1.0)

        if not_logged_in:
            await _save_debug_screenshot(client, f"pinterest_login_{brand_key or 'test'}.png", log)
            return {"success": False, "error": "Tài khoản Pinterest chưa đăng nhập trên profile AdsPower này."}

        if not loaded:
            # Nếu đang hiển thị danh sách nháp mà chưa mở khung upload mới, thử bấm nút "Tạo mới"
            await client.eval('''(() => {
                const btn = Array.from(document.querySelectorAll('button, div[role="button"]')).find(b => {
                    const t = (b.innerText || '').trim().toLowerCase();
                    return t === 'tạo mới' || t === 'create new';
                });
                if (btn && !btn.disabled) btn.click();
            })()''')
            await asyncio.sleep(1.5)
            has_fi_now = await client.eval("!!document.querySelector('input[type=\"file\"]')")
            if has_fi_now:
                loaded = True

        if not loaded:
            # Nếu vẫn còn ở màn hình chờ hoặc home, điều hướng lại lần nữa
            await client.eval(f"window.location.href = {json.dumps(pin_create_url)}")
            for _ in range(20):
                has_fi = await client.eval("!!document.querySelector('input[type=\"file\"]')")
                if has_fi:
                    loaded = True
                    break
                await asyncio.sleep(1.0)

        if not loaded:
            await _save_debug_screenshot(client, f"pinterest_no_fileinput_{brand_key or 'test'}.png", log)
            return {"success": False, "error": "Không tìm thấy khung tải video trên trang Pinterest Pin Creation Tool!"}

        # Đóng popup giới thiệu Trình quản lý doanh nghiệp nếu có
        await client.eval(r'''(() => {
            const dlg = document.querySelector('[role="dialog"]');
            if (!dlg) return;
            const txt = (dlg.innerText || '').toLowerCase();
            if (txt.includes('trình quản lý doanh nghiệp') || txt.includes('business manager') || txt.includes('business access')) {
                const closeBtn = dlg.querySelector('button[aria-label*="close" i], button[aria-label*="đóng" i], button[aria-label*="dismiss" i], button');
                if (closeBtn) closeBtn.click();
            }
        })()''')
        await asyncio.sleep(1.2)

        # 2. Đính kèm file video qua CDP DOM.setFileInputFiles
        log(f"  🎬 Đang nạp file video vào Pinterest: {os.path.basename(video_path)}...")
        doc = await client.call("DOM.getDocument", {"depth": -1})
        node = None
        for sel in (
            'input#storyboard-upload-input',
            'input[data-test-id="storyboard-upload-input"]',
            'input[type="file"][accept*="video"]',
            'input[type="file"][accept*="mp4"]',
            'input[type="file"]',
        ):
            try:
                q_res = await client.call("DOM.querySelector", {"nodeId": doc["root"]["nodeId"], "selector": sel})
                if q_res and q_res.get("nodeId", 0) > 0:
                    node = q_res
                    break
            except Exception:
                continue

        if not node or not node.get("nodeId"):
            await _save_debug_screenshot(client, f"pinterest_file_node_missing_{brand_key or 'test'}.png", log)
            return {"success": False, "error": "Không lấy được nodeId input[type='file'] trên Pinterest."}

        await client.call("DOM.setFileInputFiles", {
            "nodeId": node["nodeId"],
            "files": [os.path.abspath(video_path)],
        })
        log("  ✓ Đã gửi file video vào Pinterest! Đang chờ form chi tiết Pin mở ra...")

        # 3. Đợi form Tiêu đề / Mô tả / Liên kết hiện và mở khóa
        form_ready = False
        for _ in range(45):
            r_state = await client.eval('''(() => {
                const titleEl = document.querySelector('#storyboard-selector-title, input[data-test-id*="title"], input[placeholder*="tiêu đề" i], input[placeholder*="title" i], input[aria-label*="tiêu đề" i]');
                const linkEl = document.querySelector('#storyboard-selector-link, input[data-test-id="storyboard-selector-link"], input[placeholder*="liên kết" i], input[placeholder*="add a link" i]');
                const anyVisInput = titleEl || linkEl;
                return {
                    hasAny: !!anyVisInput,
                    disabled: anyVisInput ? (anyVisInput.disabled || anyVisInput.getAttribute('aria-disabled') === 'true') : true
                };
            })()''')
            if isinstance(r_state, dict) and r_state.get("hasAny") and not r_state.get("disabled"):
                form_ready = True
                break
            await asyncio.sleep(1.0)

        if not form_ready:
            log("  ⚠️ Form chi tiết Pinterest mở chậm hơn dự kiến — vẫn tiếp tục kiểm tra các ô nhập...")

        await asyncio.sleep(1.5)
        pin_title, pin_desc = build_pinterest_title_and_desc(title, caption, tags=tags)

        # 4. Điền TIÊU ĐỀ (Title)
        if pin_title:
            title_rect = await client.eval('''(() => {
                const isSearchOrFile = (el) => {
                    const tp = (el.type || '').toLowerCase();
                    const ph = (el.placeholder || '').toLowerCase();
                    const ar = (el.getAttribute('aria-label') || '').toLowerCase();
                    return tp === 'search' || tp === 'file' || tp === 'hidden' || ph.includes('tìm') || ph.includes('search') || ar.includes('tìm') || ar.includes('search');
                };
                let el = document.querySelector('#storyboard-selector-title, input[data-test-id="storyboard-selector-title"], input[name="title"]');
                if (!el) {
                    el = Array.from(document.querySelectorAll('input')).find(i => {
                        if (isSearchOrFile(i)) return false;
                        const s = `${i.id} ${i.placeholder || ''} ${i.getAttribute('aria-label') || ''}`.toLowerCase();
                        return s.includes('tiêu đề') || s.includes('title');
                    });
                }
                if (!el) {
                    const labels = Array.from(document.querySelectorAll('label, span, div')).filter(n => n.children.length === 0 && /^(tiêu đề|title)$/i.test((n.innerText || '').trim()));
                    for (const lb of labels) {
                        const box = lb.closest('div')?.parentElement;
                        const cand = box ? box.querySelector('input:not([type="hidden"]):not([type="file"])') : null;
                        if (cand && !isSearchOrFile(cand)) { el = cand; break; }
                    }
                }
                if (!el) return null;
                el.setAttribute('data-codex-pin-title', '1');
                el.scrollIntoView({ behavior: 'instant', block: 'center' });
                return true;
            })()''')
            if title_rect:
                await asyncio.sleep(0.15)
                t_pt = await client.eval("(() => { const el = document.querySelector('input[data-codex-pin-title=\"1\"]'); if (!el) return null; const r = el.getBoundingClientRect(); return r.width > 0 ? { x: r.x + r.width / 2, y: r.y + r.height / 2 } : null; })()")
                if t_pt:
                    await _cdp_click_rect(client, t_pt)
                await client.eval("(() => { const el = document.querySelector('input[data-codex-pin-title=\"1\"]'); if (el) el.focus(); })()")
                await asyncio.sleep(0.15)
                await _cdp_clear_focused_input(client)
                await client.insert_text(pin_title)
                await asyncio.sleep(0.25)
                cur_t = await client.eval('''(() => {
                    const el = document.activeElement;
                    if (el && el.tagName === 'INPUT') {
                        if (!el.value) {
                            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                            setter.call(el, %s);
                            el.dispatchEvent(new Event('input', { bubbles: true }));
                            el.dispatchEvent(new Event('change', { bubbles: true }));
                        }
                        return el.value;
                    }
                    return '';
                })()''' % json.dumps(pin_title))
                log(f"  ✍️ Đã điền Tiêu đề Pinterest ({len(str(cur_t or ''))} ký tự): {str(cur_t or pin_title)[:60]}")
            else:
                log("  ⚠️ Không tìm thấy ô Tiêu đề trên Pinterest.")

        # 5. Điền MÔ TẢ (Description)
        if pin_desc:
            desc_rect = await client.eval(r'''(() => {
                let el = document.querySelector('#storyboard-selector-description [contenteditable="true"], [data-test-id="storyboard-selector-description"] [contenteditable="true"], div.public-DraftEditor-content[contenteditable="true"], textarea[placeholder*="mô tả" i], textarea[aria-label*="mô tả" i]');
                if (!el) {
                    el = Array.from(document.querySelectorAll('div[role="textbox"][contenteditable="true"], textarea')).find(n => {
                        const s = `${n.id} ${n.placeholder || ''} ${n.getAttribute('aria-label') || ''}`.toLowerCase();
                        return s.includes('mô tả') || s.includes('chi tiết') || s.includes('description') || s.includes('tell everyone');
                    });
                }
                if (!el) {
                    const labels = Array.from(document.querySelectorAll('label, span, div')).filter(n => n.children.length === 0 && /^(mô tả|description)$/i.test((n.innerText || '').trim()));
                    for (const lb of labels) {
                        const box = lb.closest('div')?.parentElement?.parentElement || lb.closest('div')?.parentElement;
                        const cand = box ? box.querySelector('[contenteditable="true"], textarea') : null;
                        if (cand) { el = cand; break; }
                    }
                }
                if (!el) return null;
                el.setAttribute('data-codex-pin-desc', '1');
                el.scrollIntoView({ behavior: 'instant', block: 'center' });
                el.focus();
                const r = el.getBoundingClientRect();
                return r.width > 0 ? { x: r.x + Math.min(80, r.width / 2), y: r.y + Math.min(20, r.height / 2) } : null;
            })()''')
            if desc_rect:
                await _cdp_click_rect(client, desc_rect)
                await asyncio.sleep(0.15)
                await client.eval("(() => { const d = document.querySelector('[data-codex-pin-desc=\"1\"]'); if (d) d.focus(); })()")
                await _cdp_clear_focused_input(client)
                await client.insert_text(pin_desc)
                await asyncio.sleep(0.35)
                # Xác nhận trên CHÍNH ô Mô tả (tránh đọc nhầm document.body) và fallback paste/execCommand nếu DraftJS bỏ qua
                desc_check = await client.eval(r'''((txtVal) => {
                    const el = document.querySelector('[data-codex-pin-desc="1"]');
                    if (!el) return { len: 0, method: 'missing' };
                    el.focus();
                    const readVal = () => (el.tagName === 'TEXTAREA' ? (el.value || '') : (el.innerText || '')).trim();
                    let cur = readVal();
                    const sample = txtVal.slice(0, 12).trim();
                    if (!cur || (sample && !cur.includes(sample))) {
                        if (el.tagName === 'TEXTAREA') {
                            const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
                            setter.call(el, txtVal);
                            el.dispatchEvent(new Event('input', { bubbles: true }));
                            el.dispatchEvent(new Event('change', { bubbles: true }));
                            return { len: readVal().length, method: 'textarea-setter' };
                        }
                        try {
                            document.execCommand('selectAll', false, null);
                            document.execCommand('insertText', false, txtVal);
                        } catch (e) {}
                        cur = readVal();
                        if (!cur || (sample && !cur.includes(sample))) {
                            const dt = new DataTransfer();
                            dt.setData('text/plain', txtVal);
                            el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
                            cur = readVal();
                        }
                        return { len: cur.length, method: 'fallback-insert' };
                    }
                    return { len: cur.length, method: 'cdp-insert' };
                })(%s)''' % json.dumps(pin_desc))
                await _blur_via_neutral_click(client)
                log(f"  📝 Đã điền Mô tả Pinterest ({(desc_check or {}).get('len', 0)} ký tự, {(desc_check or {}).get('method', '')})")
            else:
                log("  ⚠️ Không tìm thấy ô Mô tả trên Pinterest.")

        # 6. Gắn LINK AFFILIATE vào đúng ô input "Liên kết" (BỎ QUA hoàn toàn nút "Thêm sản phẩm")
        if affiliate_link:
            log(f"  🔗 Đang tìm ô input 'Liên kết' để gắn link affiliate (bỏ qua 'Thêm sản phẩm'): {affiliate_link}")
            link_info = await client.eval('''(() => {
                const isBadInput = (el) => {
                    const tp = (el.type || '').toLowerCase();
                    if (['search', 'file', 'hidden', 'checkbox', 'radio', 'submit', 'button'].includes(tp)) return true;
                    const s = `${el.id} ${el.name || ''} ${el.placeholder || ''} ${el.getAttribute('aria-label') || ''}`.toLowerCase();
                    if (s.includes('tìm kiếm') || s.includes('search') || s.includes('chủ đề') || s.includes('topic') || s.includes('bảng') || s.includes('board')) return true;
                    return false;
                };

                let el = document.querySelector('#storyboard-selector-link, input[data-test-id="storyboard-selector-link"], input[name="link"]');
                let strategy = 'id/data-test-id';

                if (!el) {
                    el = Array.from(document.querySelectorAll('input')).find(i => {
                        if (isBadInput(i)) return false;
                        const s = `${i.id} ${i.name || ''} ${i.placeholder || ''} ${i.getAttribute('aria-label') || ''}`.toLowerCase();
                        return s.includes('liên kết') || s.includes('add a link') || s.includes('thêm một liên kết') || (s.includes('link') && !s.includes('linked'));
                    });
                    if (el) strategy = 'placeholder/aria-label';
                }

                if (!el) {
                    // Tìm label có chữ chính xác là "Liên kết" hoặc "Link" (tuyệt đối không bấm nút "Thêm sản phẩm")
                    const labels = Array.from(document.querySelectorAll('label, span, div, h3, p')).filter(n => {
                        if (n.closest('button')) return false;
                        const t = (n.innerText || '').trim().toLowerCase();
                        return t === 'liên kết' || t === 'link' || t === 'thêm liên kết' || t === 'add link';
                    });
                    for (const lb of labels) {
                        let parent = lb.parentElement;
                        for (let hop = 0; hop < 4 && parent; hop++) {
                            const txt = (parent.innerText || '').toLowerCase();
                            if (txt.includes('thêm sản phẩm') && !txt.includes('liên kết')) {
                                parent = parent.parentElement;
                                continue;
                            }
                            const cand = Array.from(parent.querySelectorAll('input')).find(i => !isBadInput(i));
                            if (cand) {
                                el = cand;
                                strategy = 'label-lookup';
                                break;
                            }
                            parent = parent.parentElement;
                        }
                        if (el) break;
                    }
                }

                if (!el) return null;
                el.scrollIntoView({ behavior: 'instant', block: 'center' });
                el.setAttribute('data-codex-pin-link', '1');
                return {
                    strategy,
                    placeholder: el.placeholder || '',
                    aria: el.getAttribute('aria-label') || ''
                };
            })()''')

            await asyncio.sleep(0.15)
            link_rect = await client.eval("(() => { const el = document.querySelector('input[data-codex-pin-link=\"1\"]'); if (!el) return null; const r = el.getBoundingClientRect(); return r.width > 0 ? { x: r.x + r.width / 2, y: r.y + r.height / 2, w: r.width, h: r.height } : null; })()")
            if not link_info or not link_rect or link_rect.get("w", 0) <= 0:
                await _save_debug_screenshot(client, f"pinterest_no_link_input_{brand_key or 'test'}.png", log)
                return {"success": False, "error": "Không tìm thấy ô input 'Liên kết' trên trang tạo Ghim Pinterest!"}

            await _cdp_click_rect(client, link_rect)
            await client.eval("(() => { const el = document.querySelector('input[data-codex-pin-link=\"1\"]'); if (el) el.focus(); })()")
            await asyncio.sleep(0.15)
            await _cdp_clear_focused_input(client)
            await client.insert_text(affiliate_link)
            await asyncio.sleep(0.35)

            verified_link = await client.eval('''(() => {
                const el = document.querySelector('input[data-codex-pin-link="1"]') || document.activeElement;
                if (!el || el.tagName !== 'INPUT') return '';
                if (!el.value || !el.value.includes('http')) {
                    el.focus();
                    try {
                        document.execCommand('selectAll', false, null);
                        document.execCommand('insertText', false, %s);
                    } catch (e) {}
                }
                if (!el.value || !el.value.includes('http')) {
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    setter.call(el, %s);
                    el.dispatchEvent(new InputEvent('input', { bubbles: true, data: %s, inputType: 'insertText' }));
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                }
                el.dispatchEvent(new Event('blur', { bubbles: true }));
                return el.value || '';
            })()''' % (json.dumps(affiliate_link), json.dumps(affiliate_link), json.dumps(affiliate_link)))

            await asyncio.sleep(0.4)
            # Click ra vùng trống tiêu đề để Chromium thoát focus khỏi ô Liên kết và commit state React
            await _blur_via_neutral_click(client)
            await asyncio.sleep(0.3)
            # Xác nhận lại React không xóa mất giá trị
            verified_link2 = await client.eval('''(() => {
                const el = document.querySelector('input[data-codex-pin-link="1"]');
                return el ? (el.value || '') : '';
            })()''')
            final_val = str(verified_link2 or verified_link or "").strip()
            if "http" not in final_val:
                # Nếu trang vừa re-render (VD: Trình quản lý doanh nghiệp đang tải), chờ 3s rồi điền lại 1 lần
                await asyncio.sleep(3.0)
                await client.eval(r'''((urlVal) => {
                    const el = document.querySelector('#storyboard-selector-link, input[data-test-id="storyboard-selector-link"], input[name="link"], input[data-codex-pin-link="1"]');
                    if (!el) return;
                    el.setAttribute('data-codex-pin-link', '1');
                    el.focus();
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    setter.call(el, urlVal);
                    el.dispatchEvent(new InputEvent('input', { bubbles: true, data: urlVal, inputType: 'insertText' }));
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                })(%s)''' % json.dumps(affiliate_link))
                await asyncio.sleep(0.5)
                await _blur_via_neutral_click(client)
                final_val = str(await client.eval("(() => { const el = document.querySelector('input[data-codex-pin-link=\"1\"]'); return el ? (el.value || '') : ''; })()") or "").strip()

            if "http" not in final_val:
                await _save_debug_screenshot(client, f"pinterest_link_not_retained_{brand_key or 'test'}.png", log)
                return {"success": False, "error": "Đã tìm thấy ô 'Liên kết' nhưng Pinterest không giữ giá trị URL vừa điền."}

            log(f"  ✅ Đã gắn link affiliate vào ô 'Liên kết' ({link_info.get('strategy')}): {final_val}")
        else:
            log("  ⚠️ Không có link affiliate cho video này — bỏ qua ô 'Liên kết' (và bỏ qua 'Thêm sản phẩm').")

        # 7. Kiểm tra ô Bảng (Board) — nếu chưa chọn bảng nào thì tự chọn bảng đầu tiên
        await _ensure_board_selected(client, log, force_reselect=False)

        # 8. Chờ video upload & xử lý xong + nút "Đăng" (Publish) sẵn sàng rồi mới bấm
        find_publish_btn_js = r'''(() => {
            const isPublishText = (t) => {
                const s = (t || '').trim().toLowerCase();
                return s === 'đăng' || s === 'publish' || s === 'xuất bản';
            };
            const isVisible = (b) => {
                const r = b.getBoundingClientRect();
                const st = getComputedStyle(b);
                return r.width > 20 && r.height > 20 && st.visibility !== 'hidden' && st.display !== 'none';
            };
            let btn = document.querySelector('button[data-test-id="storyboard-creation-nav-done"], [data-test-id="storyboard-creation-nav-done"] button');
            if (btn && !isVisible(btn)) btn = null;
            if (!btn) {
                const cands = Array.from(document.querySelectorAll('button, div[role="button"]')).filter(b => isVisible(b) && isPublishText(b.innerText));
                cands.sort((a, b) => b.getBoundingClientRect().right - a.getBoundingClientRect().right);
                btn = cands[0] || null;
            }
            if (!btn) return null;
            let r = btn.getBoundingClientRect();
            if (r.top < 10 || r.bottom > window.innerHeight - 10) {
                btn.scrollIntoView({ behavior: 'instant', block: 'nearest' });
                r = btn.getBoundingClientRect();
            }
            const cx = r.x + r.width / 2;
            const cy = r.y + r.height / 2;
            const hit = document.elementFromPoint(cx, cy);
            const hitInside = !!(hit && (hit === btn || btn.contains(hit) || hit.contains(btn)));
            const bg = getComputedStyle(btn).backgroundColor || '';
            const rgbM = bg.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/);
            const isGrayBg = !!(rgbM && Math.abs(Number(rgbM[1]) - Number(rgbM[2])) <= 12 && Math.abs(Number(rgbM[2]) - Number(rgbM[3])) <= 12 && Number(rgbM[1]) >= 170);
            const isDisabled = !!(btn.disabled || btn.getAttribute('aria-disabled') === 'true' || btn.hasAttribute('disabled') || isGrayBg);

            const hasProgressBar = Array.from(document.querySelectorAll('[role="progressbar"], [data-test-id*="upload-progress" i]')).some(el => {
                const pr = el.getBoundingClientRect();
                const st = getComputedStyle(el);
                return pr.width > 0 && pr.height > 0 && st.display !== 'none' && st.visibility !== 'hidden';
            });
            const bodyLower = (document.body ? document.body.innerText : '').toLowerCase();
            const hasUploadingText = /đang tải lên|uploading\.\.\.|đang xử lý video|processing video/.test(bodyLower);
            const vids = Array.from(document.querySelectorAll('video'));
            const hasVideoReady = vids.some(v => v.readyState >= 1 || (v.currentSrc && (v.currentSrc.startsWith('blob:') || v.currentSrc.startsWith('http'))) || (v.src && (v.src.startsWith('blob:') || v.src.startsWith('http'))));

            return {
                text: (btn.innerText || '').trim(),
                disabled: isDisabled,
                isGrayBg,
                hasProgressBar,
                hasUploadingText,
                hasVideoReady,
                videoCount: vids.length,
                testId: btn.getAttribute('data-test-id') || '',
                bg,
                hitInside,
                hitTag: hit ? hit.tagName : '',
                x: cx,
                y: cy
            };
        })()'''

        click_publish_js = r'''(() => {
            let btn = document.querySelector('button[data-test-id="storyboard-creation-nav-done"], [data-test-id="storyboard-creation-nav-done"] button');
            if (!btn) {
                const cands = Array.from(document.querySelectorAll('button, div[role="button"]')).filter(b => {
                    const r = b.getBoundingClientRect();
                    const s = (b.innerText || '').trim().toLowerCase();
                    return r.width > 20 && r.height > 20 && (s === 'đăng' || s === 'publish' || s === 'xuất bản');
                });
                cands.sort((a, b) => b.getBoundingClientRect().right - a.getBoundingClientRect().right);
                btn = cands[0] || null;
            }
            if (!btn || btn.disabled || btn.getAttribute('aria-disabled') === 'true') return false;
            btn.focus();
            btn.click();
            return true;
        })()'''

        log("  🚀 Đang chờ video upload xong và bấm nút 'Đăng' trên Pinterest...")
        publish_clicked = False
        draft_count_before = None
        existing_pin_hrefs = []
        max_wait_secs = 120 if os.path.getsize(video_path) < 30 * 1024 * 1024 else 240
        for sec in range(max_wait_secs):
            pub_info = await client.eval(find_publish_btn_js)
            btn_ready = isinstance(pub_info, dict) and not pub_info.get("disabled") and pub_info.get("x", 0) > 0
            upload_busy = isinstance(pub_info, dict) and (pub_info.get("hasProgressBar") or pub_info.get("hasUploadingText"))
            video_ok = isinstance(pub_info, dict) and (pub_info.get("hasVideoReady") or sec >= 25)
            if btn_ready and not upload_busy and video_ok:
                # Xác nhận lần cuối các trường vừa điền (Tiêu đề & Liên kết) không bị re-render xóa mất trước khi bấm Đăng
                diag_pre = await _collect_pin_form_diagnostics(client)
                if affiliate_link and "http" not in str(diag_pre.get("linkVal") or ""):
                    log("  🔄 Phát hiện ô 'Liên kết' bị trống khi video vừa tải xong — đang điền lại trước khi Đăng...")
                    await client.eval(r'''((urlVal) => {
                        const el = document.querySelector('input[data-codex-pin-link="1"], #storyboard-selector-link, input[data-test-id="storyboard-selector-link"], input[name="link"]');
                        if (!el) return;
                        el.focus();
                        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                        setter.call(el, urlVal);
                        el.dispatchEvent(new InputEvent('input', { bubbles: true, data: urlVal, inputType: 'insertText' }));
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                    })(%s)''' % json.dumps(affiliate_link))
                    await asyncio.sleep(0.5)
                    await _blur_via_neutral_click(client)
                    await asyncio.sleep(0.5)

                existing_pin_hrefs = await client.eval(r"Array.from(document.querySelectorAll('a[href*=\"/pin/\"]')).map(a => a.href)") or []
                draft_hdr = await client.eval(r"(() => { const h = Array.from(document.querySelectorAll('h1,h2,h3,div,span')).find(n => /Bản nháp Ghim \(\d+\)|Pin drafts \(\d+\)/i.test((n.innerText||'').trim())); return h ? (h.innerText||'').trim() : ''; })()")
                m_cnt = re.search(r"\((\d+)\)", str(draft_hdr or ""))
                draft_count_before = int(m_cnt.group(1)) if m_cnt else None
                log(f"  🎯 Video đã sẵn sàng & nút '{pub_info.get('text')}' đã sáng ({pub_info.get('bg')}, videoReady={pub_info.get('hasVideoReady')}, testId='{pub_info.get('testId')}', x={int(pub_info['x'])}, y={int(pub_info['y'])})")
                await asyncio.sleep(0.8)
                await _cdp_click_rect(client, pub_info)
                await asyncio.sleep(0.8)
                still_ready = await client.eval(find_publish_btn_js)
                if isinstance(still_ready, dict) and not still_ready.get("disabled"):
                    await client.eval(click_publish_js)
                    await asyncio.sleep(0.5)
                publish_clicked = True
                log(f"  ✓ Đã bấm nút '{pub_info.get('text', 'Đăng')}' trên Pinterest!")
                break
            elif sec in (4, 15, 45, 90, 180):
                diag = await _collect_pin_form_diagnostics(client)
                log(f"  🔍 [Diag {sec}s] {json.dumps(diag, ensure_ascii=False)}")
                if sec == 15:
                    await _blur_via_neutral_click(client)
                    await _ensure_board_selected(client, log, force_reselect=True)
            elif (isinstance(pub_info, dict) and (pub_info.get("disabled") or upload_busy or not video_ok)) and sec % 10 == 0:
                log(f"  ⏳ Video đang upload/xử lý trên Pinterest ({sec}s, progress={pub_info.get('hasProgressBar')}, videoReady={pub_info.get('hasVideoReady')})...")
            await asyncio.sleep(1.0)

        if not publish_clicked:
            diag_end = await _collect_pin_form_diagnostics(client)
            log(f"  🔍 [Diag Final] {json.dumps(diag_end, ensure_ascii=False)}")
            await _save_debug_screenshot(client, f"pinterest_no_publish_btn_{brand_key or 'test'}.png", log)
            # Cuộn lên đầu form (Tiêu đề / Mô tả / Khung video) để chụp thêm ảnh top
            await client.eval('''(() => {
                const topEl = document.querySelector('#storyboard-selector-title, input[data-test-id="storyboard-selector-title"], [data-test-id="storyboard-video-player"], video');
                if (topEl) topEl.scrollIntoView({ behavior: 'instant', block: 'center' });
            })()''')
            await asyncio.sleep(0.4)
            await _save_debug_screenshot(client, f"pinterest_no_publish_btn_top_{brand_key or 'test'}.png", log)
            return {"success": False, "error": "Không tìm thấy hoặc nút 'Đăng' Pinterest bị vô hiệu hóa quá lâu!"}

        # 9. Chờ Pinterest xác nhận đã xuất bản Ghim thành công
        log("  ⏳ Đang chờ Pinterest xác nhận xuất bản Video Pin...")
        is_published = False
        pin_url = "https://www.pinterest.com/"
        confirm_err = ""

        existing_pin_set = set(existing_pin_hrefs or [])
        for sec in range(65):
            await asyncio.sleep(1.5)
            check = await client.eval(r'''((existingUrls) => {
                const existingSet = new Set(existingUrls || []);
                const href = window.location.href || '';
                const bodyTxt = (document.body ? document.body.innerText : '') || '';
                const lower = bodyTxt.toLowerCase();

                // Nếu hiện modal xác nhận phụ -> bấm Đăng ngay / Publish
                const confirmBtn = Array.from(document.querySelectorAll('[role="dialog"] button')).find(b => {
                    const t = (b.innerText || '').trim().toLowerCase();
                    return t === 'đăng ngay' || t === 'publish' || t === 'đăng' || t === 'xác nhận';
                });
                if (confirmBtn && !confirmBtn.disabled) {
                    confirmBtn.click();
                }

                // Chỉ lấy link /pin/<id> MỚI xuất hiện trong toast/dialog hoặc mới thêm sau khi bấm Đăng (tránh nhầm link cũ trên sidebar)
                const toastLinks = Array.from(document.querySelectorAll('[role="alert"] a[href*="/pin/"], [role="status"] a[href*="/pin/"], [role="dialog"] a[href*="/pin/"]'));
                const newToastLink = toastLinks.find(a => /\/pin\/\d+/.test(a.href || '') && !existingSet.has(a.href));
                const anyNewPinLink = Array.from(document.querySelectorAll('a[href*="/pin/"]')).find(a => /\/pin\/\d+/.test(a.href || '') && !existingSet.has(a.href));
                const pinLinkEl = newToastLink || anyNewPinLink || null;
                const pinHref = pinLinkEl ? pinLinkEl.href : '';
                const hasPinUrl = /\/pin\/\d+/.test(pinHref);

                const donePhrases = [
                    'đã xuất bản ghim',
                    'ghim của bạn đã được xuất bản',
                    'xem ghim',
                    'your pin has been published',
                    'your pin was created',
                    'see your pin',
                    'see it now'
                ];
                const matchedDone = donePhrases.find(p => lower.includes(p)) || '';
                const redirectedPin = /\/pin\/\d+/.test(href);
                const titleNow = document.querySelector('#storyboard-selector-title, input[data-test-id="storyboard-selector-title"]');
                const uploadInputNow = document.querySelector('input#storyboard-upload-input, input[type="file"]');
                const formReset = !titleNow && !!uploadInputNow;

                const dm = bodyTxt.match(/(?:Bản nháp Ghim|Pin drafts)\s*\((\d+)\)/i);
                const draftCountNow = dm ? parseInt(dm[1], 10) : null;

                const errPhrases = [
                    'không thể xuất bản',
                    'đã xảy ra lỗi',
                    'something went wrong',
                    "couldn't publish",
                    'failed to upload'
                ];
                const matchedErr = errPhrases.find(p => lower.includes(p)) || '';

                return { href, pinHref, hasPinUrl, matchedDone, redirectedPin, formReset, draftCountNow, matchedErr };
            })(%s)''' % json.dumps(list(existing_pin_set)))

            if isinstance(check, dict):
                if check.get("matchedErr"):
                    confirm_err = f"Pinterest báo lỗi khi đăng: {check['matchedErr']}"
                    break
                draft_dropped = (
                    draft_count_before is not None
                    and check.get("draftCountNow") is not None
                    and check.get("draftCountNow") < draft_count_before
                )
                if check.get("matchedDone") or check.get("redirectedPin") or check.get("hasPinUrl") or (sec >= 6 and draft_dropped and check.get("formReset")):
                    is_published = True
                    if check.get("pinHref") and "/pin/" in check["pinHref"]:
                        pin_url = check["pinHref"]
                    elif "/pin/" in str(check.get("href") or ""):
                        pin_url = check["href"]
                    elif check.get("href"):
                        pin_url = check["href"]
                    log(f"  🎉 Pinterest xác nhận đã xuất bản xong! ({check.get('matchedDone') or ('draft_dropped' if draft_dropped else ('form_reset' if check.get('formReset') else pin_url))})")
                    break
            # Nếu sau 3s hoặc 9s nút Đăng vẫn chưa chuyển sang "Đang đăng" -> thử bấm lại qua JS/CDP
            if sec in (2, 6):
                pub_retry = await client.eval(find_publish_btn_js)
                if (
                    isinstance(pub_retry, dict)
                    and not pub_retry.get("disabled")
                    and pub_retry.get("x", 0) > 0
                    and str(pub_retry.get("text") or "").strip().lower() in ("đăng", "publish", "xuất bản")
                ):
                    log(f"  🔁 Nút '{pub_retry.get('text')}' vẫn chưa gửi — thử bấm lại (hitInside={pub_retry.get('hitInside')}, testId='{pub_retry.get('testId')}')...")
                    await client.eval(click_publish_js)
                    await asyncio.sleep(0.3)
                    await _cdp_click_rect(client, pub_retry)
            if sec % 8 == 0:
                log(f"  ⏳ Đang xử lý xuất bản Ghim Pinterest ({int(sec * 1.5)}s)...")

        if not is_published:
            diag_pub = await _collect_pin_form_diagnostics(client)
            log(f"  🔍 [Diag Unconfirmed] {json.dumps(diag_pub, ensure_ascii=False)}")
            await _save_debug_screenshot(client, f"pinterest_publish_unconfirmed_{brand_key or 'test'}.png", log)
            return {
                "success": False,
                "error": confirm_err or "Đã bấm Đăng nhưng quá 90s chưa nhận được xác nhận xuất bản từ Pinterest (kiểm tra ảnh debug trong scratch/).",
            }

        # Chỉ đóng tab Pinterest khi CHẮC CHẮN đã xuất bản 100% và KHÔNG còn loading/đang đăng
        try:
            await asyncio.sleep(2.0)
            still_loading_pin = False
            try:
                still_loading_pin = bool(await client.eval('''(() => {
                    const txt = (document.body.innerText || '').toLowerCase();
                    const hasSpin = !!document.querySelector('[role="progressbar"], [aria-label*="Loading" i], [aria-label*="Đang tải" i]');
                    const hasPub = txt.includes('đang xuất bản') || txt.includes('publishing') || txt.includes('đang tải lên');
                    return hasSpin || hasPub;
                })()'''))
            except Exception:
                still_loading_pin = False

            if still_loading_pin:
                log("  ⚠️ Phát hiện tab Pinterest vẫn còn đang tải/loading → giữ nguyên tab, KHÔNG đóng!")
            else:
                pages_now = [t for t in requests.get(f"http://127.0.0.1:{cdp_port}/json/list", timeout=3).json() if t.get("type") == "page"]
                if len(pages_now) > 1 and page_id:
                    requests.get(f"http://127.0.0.1:{cdp_port}/json/close/{page_id}", timeout=3)
                    log("  ✅ Đã xác nhận xuất bản Pinterest 100% → đã tự động đóng tab Pinterest an toàn!")
                else:
                    log("  ✅ Đã xác nhận xuất bản Pinterest 100% (giữ lại tab cuối để profile AdsPower không tắt).")
        except Exception:
            pass

        return {
            "success": True,
            "pin_url": pin_url,
            "affiliate_link": affiliate_link,
            "message": f"Đã đăng Video Pin lên Pinterest kèm link affiliate: {affiliate_link or '(không có link)'}",
        }


def upload_pinterest_info_adspower(
    video_path: str,
    title: str = "",
    caption: str = "",
    affiliate_link: str = "",
    comments: Optional[Union[List[str], str]] = None,
    products: Optional[List[Dict[str, Any]]] = None,
    tags: Optional[List[str]] = None,
    adspower_id: Optional[str] = None,
    brand_key: Optional[str] = None,
    brand_name: Optional[str] = None,
    log_cb=None,
) -> Dict[str, Any]:
    """Entry-point đồng bộ gọi từ Flask/Windows Worker để đăng Video Pin lên Pinterest qua AdsPower CDP."""
    def log(msg: str):
        if log_cb:
            log_cb(msg)
        else:
            print(msg, flush=True)

    if not video_path or not os.path.exists(video_path):
        return {"success": False, "error": f"Không tìm thấy file video: {video_path}"}

    final_link = resolve_pinterest_affiliate_link(
        video_path=video_path,
        affiliate_link=affiliate_link,
        comments=comments,
        products=products,
    )
    if final_link:
        log(f"  🔗 Link Affiliate Pinterest sẽ gắn vào ô 'Liên kết': {final_link}")
    else:
        log("  ⚠️ Không tìm thấy link Affiliate trong CSV/tham số — sẽ đăng Video Pin không gắn link.")

    cdp_port = get_adspower_cdp_port(adspower_id=adspower_id, log_cb=log)
    if not cdp_port:
        return {
            "success": False,
            "error": f"Không kết nối được profile AdsPower ({adspower_id or 'mặc định'})! Hãy đảm bảo AdsPower đang bật.",
        }

    state_ref = {"page_id": None}

    async def _runner():
        return await _async_upload_pinterest_flow(
            video_path=video_path,
            title=title,
            caption=caption,
            affiliate_link=final_link,
            cdp_port=int(cdp_port),
            log=log,
            brand_name=brand_name,
            brand_key=brand_key,
            state_ref=state_ref,
            tags=tags,
        )

    try:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(lambda: asyncio.run(_runner())).result()
        return asyncio.run(_runner())
    except Exception as exc:
        return {"success": False, "error": f"Lỗi Pinterest AdsPower: {exc}"}
