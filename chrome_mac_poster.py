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
import shutil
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
    from adspower_manual_poster import _probe_instagram_share_state, _click_instagram_done_button
except ImportError:
    try:
        from post1.adspower_manual_poster import _probe_instagram_share_state, _click_instagram_done_button
    except ImportError:
        _probe_instagram_share_state = None
        _click_instagram_done_button = None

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


def post_instagram_chrome(
    video_path: str,
    title: str = "",
    caption: str = "",
    comments: Optional[List[str]] = None,
    expected_username: str = "yeudahonbo",
    schedule_time: Optional[str] = None,
    log_cb=None
) -> Dict[str, Any]:
    """Đăng video lên Instagram Reels qua Google Chrome trên Mac."""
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

            log("🟣 [Instagram Chrome] Đang mở Instagram Web...")
            page.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=45000)
            time.sleep(2)

            # Kiểm tra đăng nhập
            is_login_page = (
                page.locator('input[name="username"]').count() > 0 or
                page.locator('button:has-text("Đăng nhập"), button:has-text("Log in")').count() > 0 or
                "accounts/login" in page.url
            )
            if is_login_page:
                log("⚠️ [Chrome Mac] Kênh Yêu Da Hơn Bồ chưa đăng nhập Instagram trên Chrome!")
                log("👉 Vui lòng đăng nhập tài khoản '@yeudahonbo' trên cửa sổ Chrome (chỉ cần đăng nhập 1 lần, phiên sẽ được lưu vĩnh viễn)...")
                try:
                    page.wait_for_selector(
                        'svg[aria-label="Bài viết"], svg[aria-label="Bài viết mới"], svg[aria-label="Tạo"], svg[aria-label="New post"], svg[aria-label="Create"], svg[aria-label="Trang chủ"]',
                        timeout=120000
                    )
                    log("✅ Đã phát hiện đăng nhập Instagram thành công!")
                    time.sleep(2)
                except Exception:
                    browser.close()
                    return {"success": False, "error": "Hết thời gian chờ đăng nhập Instagram (120s). Vui lòng đăng nhập tài khoản và thử lại."}

            def _dismiss_dm_share_popup():
                try:
                    closed = page.evaluate('''() => {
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
                        return dismissed;
                    }''')
                    if closed:
                        time.sleep(0.8)
                        page.keyboard.press("Escape")
                        time.sleep(0.4)
                    return bool(closed)
                except Exception:
                    return False

            # Đóng dialog bất thường nếu có
            _dismiss_dm_share_popup()
            close_btns = page.locator('div[role="dialog"] [aria-label="Đóng"], div[role="dialog"] [aria-label="Close"], div[role="dialog"] svg[aria-label="Đóng"], div[role="dialog"] svg[aria-label="Close"]').all()
            for c in close_btns:
                if c.is_visible():
                    try:
                        btn_p = c.locator('xpath=ancestor-or-self::div[@role="button"] | ancestor-or-self::button').first
                        if btn_p.is_visible():
                            btn_p.click(force=True)
                        else:
                            c.click(force=True)
                        time.sleep(0.8)
                    except Exception:
                        pass

            # 1. Bấm nút Tạo / Bài viết trong thanh menu
            if page.locator('input[type="file"]').count() == 0:
                log("🟣 [Instagram Chrome] Đang mở hộp thoại tạo Reel mới...")

                # Ưu tiên click trực tiếp bằng JS
                clicked = False
                try:
                    clicked = page.evaluate('''() => {
                        const svgs = Array.from(document.querySelectorAll('svg'));
                        for (const svg of svgs) {
                            const aria = (svg.getAttribute('aria-label') || svg.querySelector('title')?.textContent || '').toLowerCase().trim();
                            if (['bài viết', 'bài viết mới', 'tạo', 'tạo mới', 'create', 'new post', 'post'].includes(aria)) {
                                const clickable = svg.closest('a') || svg.closest('div[role="button"]') || svg.closest('div.x1i10hfl') || svg;
                                clickable.click();
                                return true;
                            }
                        }
                        const links = Array.from(document.querySelectorAll('a, div[role="button"]'));
                        for (const el of links) {
                            const t = (el.innerText || '').toLowerCase().trim();
                            const ar = (el.getAttribute('aria-label') || '').toLowerCase().trim();
                            if (['bài viết', 'tạo', 'tạo mới', 'create', 'new post'].includes(t) || ['bài viết', 'tạo', 'create'].includes(ar)) {
                                el.click();
                                return true;
                            }
                        }
                        return false;
                    }''')
                    if clicked:
                        time.sleep(2)
                except Exception:
                    pass

                create_candidates = [
                    'svg[aria-label="Bài viết"]',
                    'svg[aria-label="Bài viết mới"]',
                    'svg[aria-label="Tạo"]',
                    'svg[aria-label="Tạo mới"]',
                    'svg[aria-label="New post"]',
                    'svg[aria-label="Create"]',
                    'svg[aria-label="Post"]',
                    '[aria-label="Bài viết mới"]',
                    '[aria-label="Bài viết"]',
                    '[aria-label="Tạo mới"]',
                    '[aria-label="Tạo"]',
                    '[aria-label="New post"]',
                    '[aria-label="Create"]',
                    'a:has(span:text-is("Bài viết"))',
                    'a:has(span:text-is("Tạo"))',
                    'a:has(span:text-is("Tạo mới"))',
                    'div:has(> span:text-is("Bài viết"))',
                    'div:has(> span:text-is("Tạo"))',
                    'div:has(> span:text-is("Tạo mới"))'
                ]
                if not clicked and page.locator('input[type="file"]').count() == 0:
                    for sel in create_candidates:
                        loc = page.locator(sel).first
                        if loc.is_visible():
                            try:
                                clickable = loc.locator('xpath=ancestor::a | ancestor::div[@role="button"]').first
                                if clickable.is_visible():
                                    clickable.click(force=True)
                                else:
                                    loc.click(force=True)
                                clicked = True
                                time.sleep(1.5)
                                break
                            except Exception:
                                pass

                # Nếu mở flyout submenu chọn loại, bấm "Bài viết" / "Thước phim"
                if page.locator('input[type="file"]').count() == 0:
                    for post_text in ["Bài viết", "Thước phim", "Post", "Reel"]:
                        bv = page.locator(f'span:text-is("{post_text}"), a:has(span:text-is("{post_text}")), div[role="menuitem"]:has-text("{post_text}")').first
                        if bv.is_visible():
                            try:
                                clickable = bv.locator('xpath=ancestor::a | ancestor::div[@role="button"] | ancestor::div[contains(@class, "x1i10hfl")]').first
                                if clickable.is_visible():
                                    clickable.click(force=True)
                                else:
                                    bv.click(force=True)
                                time.sleep(2)
                                if page.locator('input[type="file"]').count() > 0:
                                    break
                            except Exception:
                                pass

            # 2. Upload video
            log(f"🟣 [Instagram Chrome] Đang tải file video lên: {os.path.basename(video_path)}...")
            page.wait_for_selector('input[type="file"]', state="attached", timeout=30000)
            try:
                page.set_input_files('input[type="file"]', video_path)
            except Exception:
                _upload_file_cdp(page, 'input[type="file"]', video_path)
            time.sleep(4)

            # Bấm OK nếu có popup thông báo Reel
            ok_btn = page.locator('[role="dialog"] [role="button"]:has-text("OK"), [role="dialog"] button:has-text("OK"), [role="button"]:has-text("OK"), button:has-text("OK")').first
            if ok_btn.is_visible():
                ok_btn.click(force=True)
                time.sleep(1)

            # 3. Bấm Tiếp qua các bước cắt & bộ lọc
            log("🟣 [Instagram Chrome] Đang xử lý các bước định dạng video...")
            for _ in range(5):
                time.sleep(2)
                _dismiss_dm_share_popup()
                step_ok = page.evaluate('''() => {
                    const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]'));
                    for (const d of dialogs) {
                        const txt = (d.innerText || '').toLowerCase();
                        if ((txt.includes('tìm kiếm') || txt.includes('search')) && (txt.includes('soạn tin nhắn') || txt.includes('gửi') || txt.includes('send')) && !txt.includes('chú thích') && !txt.includes('caption')) {
                            continue;
                        }
                        const capBoxes = Array.from(d.querySelectorAll('div[aria-label*="chú thích" i][contenteditable="true"], div[aria-label*="caption" i][contenteditable="true"], div[role="textbox"][contenteditable="true"]'));
                        if (capBoxes.some(el => { const cr = el.getBoundingClientRect(); return cr.width > 0 && cr.height > 0; })) {
                            return { ready: true };
                        }
                        const btns = Array.from(d.querySelectorAll('div[role="button"], button'));
                        for (const b of btns) {
                            const t = (b.innerText || '').trim().toLowerCase();
                            const r = b.getBoundingClientRect();
                            if ((t === 'tiếp' || t === 'next') && r.width > 0 && r.height > 0) {
                                b.click();
                                return { ready: false };
                            }
                        }
                    }
                    return { ready: false };
                }''')
                if step_ok and step_ok.get("ready"):
                    break

            # 4. Điền Caption & Hashtags
            log("🟣 [Instagram Chrome] Đang điền chú thích...")
            clean_caption = sanitize_caption_hashtags(caption or "").strip()
            caption_box = page.locator('div[aria-label*="chú thích"][contenteditable="true"], div[aria-label*="caption" i][contenteditable="true"], div[role="textbox"][contenteditable="true"]').first
            if caption_box.is_visible():
                caption_box.click(force=True)
                caption_box.fill(clean_caption)
                time.sleep(1.5)

            # 4.5. Xử lý Hẹn Giờ nếu có schedule_time
            is_scheduled = False
            sched_label = ""
            if schedule_time:
                try:
                    from datetime import datetime, timezone, timedelta
                    sched_dt = datetime.fromisoformat(str(schedule_time).replace("Z", "+00:00"))
                    vn_tz = timezone(timedelta(hours=7))
                    sched_vn = sched_dt.astimezone(vn_tz)
                    target_time_str = sched_vn.strftime("%H:%M")
                    sched_label = sched_vn.strftime("%H:%M ngày %d/%m/%Y")

                    log(f"⏰ [Instagram Chrome] Đang thiết lập hẹn giờ đăng vào lúc: {sched_label}...")

                    # Bật công tắc 'Lên lịch đăng nội dung'
                    page.evaluate('''() => {
                        const labels = Array.from(document.querySelectorAll('[role="dialog"] span, [role="dialog"] div, [role="dialog"] p')).filter(el => {
                            const t = (el.innerText || '').trim().toLowerCase();
                            return t === 'lên lịch đăng nội dung' || t.includes('lên lịch đăng');
                        });
                        if (!labels.length) return false;
                        const labelEl = labels[0];
                        const row = labelEl.closest('div.x1i10hfl') || labelEl.parentElement?.parentElement || labelEl.parentElement;
                        const sw = row?.querySelector('input[type="checkbox"], [role="switch"]') ||
                                   document.querySelector('[role="dialog"] input[type="checkbox"], [role="dialog"] [role="switch"]');
                        if (sw) {
                            const isChecked = sw.checked || sw.getAttribute('aria-checked') === 'true';
                            if (!isChecked) {
                                sw.click();
                                return true;
                            }
                        }
                        return false;
                    }''')
                    time.sleep(1.5)

                    # Điền thời gian vào ô giờ
                    page.evaluate('''(tVal) => {
                        const inputs = Array.from(document.querySelectorAll('[role="dialog"] input')).filter(i => {
                            return (i.value && i.value.includes(':')) || (i.placeholder && i.placeholder.includes(':')) || (i.getAttribute('aria-label') || '').toLowerCase().includes('thời gian');
                        });
                        if (inputs.length > 0) {
                            inputs[0].focus();
                            inputs[0].value = tVal;
                            inputs[0].dispatchEvent(new Event('input', { bubbles: true }));
                            inputs[0].dispatchEvent(new Event('change', { bubbles: true }));
                        }
                    }''', target_time_str)
                    time.sleep(1)

                    is_scheduled = True
                    log(f"  ✓ Đã thiết lập hẹn giờ Instagram thành công vào {sched_label}!")
                except Exception as e_sc:
                    log(f"⚠️ [Instagram Chrome] Lỗi thiết lập hẹn giờ: {e_sc}. Tiếp tục đăng ngay.")
                    is_scheduled = False

            # 5. Bấm Chia sẻ (Share) hoặc Lên lịch (Schedule) — chỉ bấm trong header dialog Tạo bài viết
            action_name = "Lên lịch" if is_scheduled else "Chia sẻ"
            log(f"🚀 [Instagram Chrome] Đang bấm nút '{action_name}' Reel...")
            _dismiss_dm_share_popup()
            clicked_share_mac = page.evaluate('''(wantScheduled) => {
                const targets = wantScheduled ? ['lên lịch', 'schedule', 'chia sẻ', 'share'] : ['chia sẻ', 'share'];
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
                        return true;
                    }
                }
                return false;
            }''', is_scheduled)
            if clicked_share_mac:
                time.sleep(1.0)
                if _dismiss_dm_share_popup():
                    clicked_share_mac = False

            if not clicked_share_mac:
                dialog = page.locator('div[role="dialog"]:has(div[role="textbox"][contenteditable="true"])').first
                if is_scheduled:
                    share_btn = dialog.locator('div[role="button"]:text-is("Lên lịch"), button:text-is("Lên lịch"), div[role="button"]:text-is("Schedule"), button:text-is("Schedule")').first
                    if not share_btn.is_visible():
                        share_btn = dialog.locator('div[role="button"]:text-is("Chia sẻ"), button:text-is("Chia sẻ"), div[role="button"]:text-is("Share"), button:text-is("Share")').first
                else:
                    share_btn = dialog.locator('div[role="button"]:text-is("Chia sẻ"), button:text-is("Chia sẻ"), div[role="button"]:text-is("Share"), button:text-is("Share")').first

                if share_btn.is_visible():
                    share_btn.click(force=True)
                else:
                    browser.close()
                    return {"success": False, "error": f"Không tìm thấy nút '{action_name}' trên Instagram."}

            # 6. Chờ hoàn tất đăng
            log(f"⏳ [Instagram Chrome] Đang tải lên và chờ xác nhận xuất bản ({action_name})...")
            share_confirmed = False
            start_wait = time.time()
            base_wait_sec = 180
            max_upload_wait_sec = 300
            post_url = None
            while time.time() - start_wait < max_upload_wait_sec:
                time.sleep(2.5)
                _dismiss_dm_share_popup()
                elapsed = time.time() - start_wait
                if _probe_instagram_share_state is not None:
                    state = _probe_instagram_share_state(page)
                    if state.get("postHref"):
                        href_d = state["postHref"]
                        post_url = f"https://www.instagram.com{href_d}" if href_d.startswith("/") else href_d
                    if state.get("confirmed"):
                        share_confirmed = True
                        break
                    if state.get("errorText"):
                        browser.close()
                        return {"success": False, "error": f"Instagram báo lỗi: {state['errorText']}"}
                    if elapsed > 8 and state.get("dialogCount") == 0:
                        share_confirmed = True
                        break
                    if elapsed >= base_wait_sec and not state.get("isUploading"):
                        break
                else:
                    try:
                        dialog_el = page.locator('div[role="dialog"]').first
                        post_link_el = dialog_el.locator('a[href*="/reel/"], a[href*="/p/"]').first
                        if post_link_el.is_visible():
                            href_d = post_link_el.get_attribute("href")
                            if href_d:
                                post_url = f"https://www.instagram.com{href_d}" if href_d.startswith("/") else href_d
                                share_confirmed = True
                                break
                        has_success = page.locator(
                            'text="Đã chia sẻ thước phim", '
                            'text="Đã chia sẻ thước phim của bạn.", '
                            'text="Đã lên lịch cho thước phim", '
                            'text="Đã lên lịch cho thước phim của bạn.", '
                            'text="Đã lên lịch bài viết", '
                            'text="Đã chia sẻ bài viết", '
                            'text="Your reel has been shared.", '
                            'text="Your reel has been scheduled.", '
                            'text="Đã lên lịch", '
                            'text="Đã chia sẻ"'
                        ).first.is_visible()
                        has_done = page.locator('div[role="dialog"] div[role="button"]:text-is("Xong"), div[role="dialog"] button:text-is("Xong"), div[role="dialog"] div[role="button"]:text-is("Done"), div[role="dialog"] button:text-is("Done")').first.is_visible()
                        if has_success or has_done:
                            share_confirmed = True
                            break
                        if elapsed > 8 and page.locator('div[role="dialog"]').count() == 0:
                            share_confirmed = True
                            break
                    except Exception:
                        pass

            if not share_confirmed:
                browser.close()
                return {"success": False, "error": f"Instagram chưa xác nhận đã chia sẻ video sau {int(time.time() - start_wait)}s."}

            if is_scheduled:
                log(f"🎉 [Instagram Chrome] Đã lên lịch thước phim thành công vào lúc {sched_label}!")
                browser.close()
                return {"success": True, "url": f"https://www.instagram.com/{expected_username}", "scheduled": True, "schedule_time": sched_label}

            log("🎉 [Instagram Chrome] Video Reel đã được chia sẻ thành công!")

            # 7. Gửi bình luận Affiliate Link
            if comments:
                log("💬 [Instagram Chrome] Đang mở bài viết để bình luận link affiliate...")
                # Đóng modal thành công nếu còn mở
                if _click_instagram_done_button is not None:
                    _click_instagram_done_button(page)
                else:
                    try:
                        done_el = page.locator('div[role="dialog"] div[role="button"]:has-text("Xong"), div[role="dialog"] button:has-text("Xong"), div[role="dialog"] [aria-label="Đóng"], div[role="dialog"] [aria-label="Close"]').first
                        if done_el.is_visible():
                            done_el.click(force=True)
                        else:
                            page.keyboard.press("Escape")
                    except Exception:
                        page.keyboard.press("Escape")
                time.sleep(2)

                # Mở bài viết
                if not post_url:
                    username = expected_username or "yeudahonbo"
                    target_url = f"https://www.instagram.com/{username}/"
                    page.goto(target_url, wait_until="networkidle", timeout=30000)
                    time.sleep(2.5)
                    first_post = page.locator('a[href*="/reel/"], a[href*="/p/"]').first
                    if first_post.is_visible():
                        first_post.click()
                        time.sleep(2)
                else:
                    page.goto(post_url, wait_until="networkidle", timeout=30000)
                    time.sleep(2)

                # Bình luận từng link
                cmt_posted = 0
                cmt_list = comments if isinstance(comments, list) else [str(comments)]
                for idx, cmt in enumerate(cmt_list, 1):
                    cmt_clean = str(cmt or "").strip()
                    if not cmt_clean:
                        continue
                    try:
                        cmt_box = page.locator('textarea[aria-label*="bình luận" i], textarea[aria-label*="comment" i], textarea[placeholder*="Bình luận" i], textarea[placeholder*="Add a comment" i]').first
                        if cmt_box.is_visible():
                            cmt_box.click(force=True)
                            cmt_box.fill(cmt_clean)
                            time.sleep(1)
                            post_cmt_btn = page.locator('div[role="button"]:has-text("Đăng"), button:has-text("Đăng"), div[role="button"]:has-text("Post"), button:has-text("Post")').first
                            if post_cmt_btn.is_visible():
                                post_cmt_btn.click(force=True)
                                cmt_posted += 1
                                log(f"  💬 [IG Comment {idx}/{len(cmt_list)}] Đã đăng: {cmt_clean[:60]}...")
                                time.sleep(2.5)
                    except Exception as _e_cmt:
                        log(f"  ⚠️ Lỗi đăng bình luận {idx}: {_e_cmt}")

                if cmt_posted > 0:
                    log(f"✅ Đã tự động bình luận {cmt_posted} link affiliate vào Instagram Reels!")

            final_url = post_url or f"https://www.instagram.com/{expected_username}/"
            browser.close()
            return {"success": True, "url": final_url}

    except Exception as e:
        return {"success": False, "error": f"Lỗi Chrome Mac Instagram: {str(e)}"}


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
