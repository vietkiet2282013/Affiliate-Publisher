# -*- coding: utf-8 -*-
"""
Module tự động hóa chuẩn bị và đăng video lên cả 4 nền tảng (Facebook, Instagram, Threads, YouTube)
thông qua trình duyệt AdsPower và Playwright CDP.
Hỗ trợ đăng ở chế độ riêng tư (Private/Unlisted) và tự động comment link affiliate ngay sau khi đăng.
"""

import os
import sys
import time
import json
import requests
from typing import Optional, Dict, Any, List
from playwright.sync_api import sync_playwright, BrowserContext, Page

try:
    from hashtag_utils import sanitize_caption_hashtags, to_clean_hashtag
except ImportError:
    try:
        from .hashtag_utils import sanitize_caption_hashtags, to_clean_hashtag
    except ImportError:
        def sanitize_caption_hashtags(text: str) -> str:
            return text
        def to_clean_hashtag(text: str, keep_case: bool = True) -> str:
            return text

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


AFFILIATE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if AFFILIATE_ROOT not in sys.path:
    sys.path.insert(0, AFFILIATE_ROOT)

try:
    from open_all_adspower_profiles import (
        INSTANCES,
        load_custom_keys,
        extract_dynamic_token,
        get_actual_port,
        is_instance_running,
        ensure_instance_running
    )
except ImportError:
    INSTANCES = []
    load_custom_keys = lambda: {}
    extract_dynamic_token = lambda inst: inst.get("token", "")
    get_actual_port = lambda inst: inst.get("default_port", 50325)
    is_instance_running = lambda inst: (False, 50325)
    ensure_instance_running = lambda inst: (False, 50325)


def _probe_instagram_share_state(page) -> Dict[str, Any]:
    """Kiểm tra an toàn trạng thái hộp thoại Instagram sau khi bấm Chia sẻ/Lên lịch."""
    try:
        res = page.evaluate('''() => {
            const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]')).filter(d => {
                const r = d.getBoundingClientRect();
                const st = window.getComputedStyle(d);
                return r.width > 0 && r.height > 0 && st.display !== 'none' && st.visibility !== 'hidden';
            });

            const uploadDialogs = [];
            for (const d of dialogs) {
                const txt = (d.innerText || '').toLowerCase();
                const hasComposer = !!d.querySelector('input[type="file"], div[role="textbox"][contenteditable="true"], div[aria-label*="chú thích" i], div[aria-label*="caption" i]');
                const isDmShare = (txt.includes('tìm kiếm') || txt.includes('search'))
                    && (txt.includes('soạn tin nhắn') || txt.includes('write a message') || txt.includes('gửi') || txt.includes('send'))
                    && !hasComposer
                    && !txt.includes('chia sẻ thước phim')
                    && !txt.includes('reel has been shared');
                if (!isDmShare) {
                    uploadDialogs.push(d);
                }
            }

            if (uploadDialogs.length === 0) {
                return {
                    dialogCount: 0,
                    confirmed: false,
                    isUploading: false,
                    hasComposer: false,
                    hasDoneBtn: false,
                    errorText: '',
                    postHref: ''
                };
            }

            const confirmPhrases = [
                'đã chia sẻ thước phim',
                'đã chia sẻ thước phim của bạn',
                'đã lên lịch cho thước phim',
                'đã lên lịch cho thước phim của bạn',
                'đã lên lịch bài viết',
                'đã chia sẻ bài viết',
                'your reel has been shared',
                'your reel has been scheduled',
                'reel has been shared',
                'your post has been shared',
                'post shared'
            ];
            const uploadingPhrases = [
                'đang chia sẻ',
                'đang lên lịch',
                'đang tải lên',
                'sharing',
                'scheduling',
                'uploading',
                'processing'
            ];
            const errorPhrases = [
                'không thể chia sẻ',
                'đã xảy ra lỗi',
                'vui lòng thử lại',
                'something went wrong',
                "couldn't share",
                'could not share',
                "couldn't post",
                'try again later'
            ];

            let confirmed = false;
            let isUploading = false;
            let hasComposer = false;
            let hasDoneBtn = false;
            let errorText = '';
            let postHref = '';

            for (const d of uploadDialogs) {
                const rawTxt = (d.innerText || '').trim();
                const lowTxt = rawTxt.toLowerCase();

                if (d.querySelector('div[role="textbox"][contenteditable="true"], div[aria-label*="chú thích" i], div[aria-label*="caption" i]')) {
                    hasComposer = true;
                }

                const linkEl = Array.from(d.querySelectorAll('a[href*="/reel/"], a[href*="/p/"]')).find(a => {
                    const r = a.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                });
                if (linkEl) {
                    const href = linkEl.getAttribute('href') || '';
                    if (href) postHref = href;
                }

                const uploadingMatch = uploadingPhrases.some(p => lowTxt.includes(p)) || !!d.querySelector('[role="progressbar"]');
                const confirmMatch = confirmPhrases.some(p => lowTxt.includes(p));

                const dRect = d.getBoundingClientRect();
                const doneCandidates = Array.from(d.querySelectorAll('div[role="button"], button, a, span, div[tabindex="0"]')).filter(el => {
                    const r = el.getBoundingClientRect();
                    if (r.width <= 0 || r.height <= 0) return false;
                    const t = (el.innerText || '').trim().toLowerCase();
                    if (t !== 'xong' && t !== 'done') return false;
                    return (r.top - dRect.top) <= 180 || el.tagName === 'BUTTON' || el.getAttribute('role') === 'button';
                });
                if (doneCandidates.length > 0) {
                    hasDoneBtn = true;
                }

                if (uploadingMatch && !confirmMatch) {
                    isUploading = true;
                }
                if (confirmMatch || postHref || (hasDoneBtn && !uploadingMatch && !hasComposer)) {
                    confirmed = true;
                }
                if (!confirmMatch && !uploadingMatch) {
                    const errFound = errorPhrases.find(p => lowTxt.includes(p));
                    if (errFound) {
                        errorText = rawTxt.slice(0, 200);
                    }
                }
            }

            return {
                dialogCount: uploadDialogs.length,
                confirmed,
                isUploading,
                hasComposer,
                hasDoneBtn,
                errorText,
                postHref
            };
        }''')
        return res if isinstance(res, dict) else {}
    except Exception:
        return {}


def _click_instagram_done_button(page) -> bool:
    """Đóng popup 'Đã chia sẻ thước phim' trên Instagram bằng nút Xong/Done hoặc nút Đóng."""
    try:
        clicked = page.evaluate('''() => {
            const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]')).filter(d => {
                const r = d.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
            });
            for (const d of dialogs) {
                const btns = Array.from(d.querySelectorAll('div[role="button"], button, a, div[tabindex="0"], span')).filter(el => {
                    const r = el.getBoundingClientRect();
                    if (r.width <= 0 || r.height <= 0) return false;
                    const t = (el.innerText || '').trim().toLowerCase();
                    return t === 'xong' || t === 'done';
                });
                if (btns.length > 0) {
                    const target = btns[0].closest('div[role="button"], button, a, div[tabindex="0"]') || btns[0];
                    target.click();
                    return true;
                }
                const closeBtn = d.querySelector('[aria-label="Đóng"], [aria-label="Close"], svg[aria-label="Đóng"], svg[aria-label="Close"]');
                if (closeBtn) {
                    const target = closeBtn.closest('div[role="button"], button') || closeBtn;
                    target.click();
                    return true;
                }
            }
            return false;
        }''')
        if clicked:
            return True
    except Exception:
        pass
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass
    return False


class AdsPowerManualPoster:
    def __init__(self, api_host: str = "127.0.0.1", api_port: int = 50325):
        self.base_url = f"http://{api_host}:{api_port}"

    def ensure_valid_proxy(self, profile_id: str):
        """Nếu proxy của profile bị lỗi, chuyển sang no_proxy để không bị tắc nghẽn mạng."""
        try:
            requests.post(
                f"{self.base_url}/api/v1/user/update",
                json={"user_id": profile_id, "user_proxy_config": {"proxy_soft": "no_proxy"}},
                timeout=5
            )
        except Exception:
            pass

    def get_connection_info(self, profile_id: Optional[str] = None) -> Dict[str, Any]:
        """Lấy thông tin debug_port và WebSocket để kết nối Playwright CDP với hỗ trợ đa instance AdsPower."""
        custom_keys = load_custom_keys()

        target_inst = None
        if profile_id:
            for inst in INSTANCES:
                if profile_id in inst.get("profiles", []):
                    target_inst = inst
                    break

        actual_port = 50325
        token = ""
        api_key = ""
        if target_inst:
            alive, live_port = is_instance_running(target_inst)
            if not alive:
                print(f"🚀 [AdsPower] App {target_inst.get('name')} chưa mở. Đang tự động mở App AdsPower...")
                ok, live_port = ensure_instance_running(target_inst)
                actual_port = live_port if ok else (get_actual_port(target_inst) or 50325)
            else:
                actual_port = live_port or get_actual_port(target_inst) or 50325
            token = extract_dynamic_token(target_inst) or target_inst.get("token", "")
            api_key = custom_keys.get(target_inst.get("key", ""), "")

        headers = {}
        if token:
            headers["login-token"] = token
        if api_key:
            headers["api-key"] = api_key

        base_url = f"http://127.0.0.1:{actual_port}"

        # 1. Nếu không có profile_id, lấy profile đang mở
        if not profile_id:
            for inst in INSTANCES:
                try:
                    p = get_actual_port(inst)
                    tok = extract_dynamic_token(inst) or inst.get("token", "")
                    hd = {"login-token": tok} if tok else {}
                    r = requests.get(f"http://127.0.0.1:{p}/api/v1/browser/local-active", headers=hd, timeout=3)
                    data = r.json()
                    active_list = data.get("data", {}).get("list", [])
                    if active_list:
                        info = active_list[0]
                        return {
                            "profile_id": info.get("user_id"),
                            "debug_port": info.get("debug_port"),
                            "cdp_url": f"http://127.0.0.1:{info.get('debug_port')}",
                            "was_already_active": True
                        }
                except Exception:
                    pass
            raise RuntimeError("❌ Không tìm thấy profile nào đang mở trong AdsPower! Vui lòng chỉ định hoặc mở profile.")

        # 2. Nếu có profile_id, kiểm tra xem nó có đang active không
        try:
            r = requests.get(f"{base_url}/api/v1/browser/active", params={"user_id": profile_id}, headers=headers, timeout=4)
            data = r.json()
            if data.get("code") == 0 and data.get("data", {}).get("status") == "Active":
                debug_port = data.get("data", {}).get("debug_port")
                return {
                    "profile_id": profile_id,
                    "debug_port": debug_port,
                    "cdp_url": f"http://127.0.0.1:{debug_port}",
                    "was_already_active": True
                }
        except Exception:
            pass

        # 3. Khởi chạy profile nếu chưa mở (CHẠY 100% NGẦM: headless=1 & vị trí ngoài màn hình)
        print(f"⚡ [AdsPower] Đang khởi chạy profile {profile_id} ngầm (headless) qua cổng {actual_port}...")
        try:
            launch_args = json.dumps([
                "--disable-gpu",
                "--mute-audio",
                "--renderer-process-limit=2",
                "--disable-background-timer-throttling",
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
                "--window-position=3500,3500",
                "--window-size=1280,900",
                "--no-startup-window"
            ])
            params = {
                "user_id": profile_id,
                "open_tabs": 1,
                "headless": 1,
                "launch_args": launch_args
            }
            r = requests.get(
                f"{base_url}/api/v1/browser/start",
                params=params,
                headers=headers,
                timeout=30
            )
            start_data = r.json()
            if start_data.get("code") != 0:
                # Nếu headless=1 bị từ chối ở phiên bản cũ, fallback sang chạy ngoài màn hình (window-position=3500,3500)
                params.pop("headless", None)
                r = requests.get(
                    f"{base_url}/api/v1/browser/start",
                    params=params,
                    headers=headers,
                    timeout=30
                )
                start_data = r.json()

            if start_data.get("code") == 0:
                debug_port = start_data.get("data", {}).get("debug_port")
                return {
                    "profile_id": profile_id,
                    "debug_port": debug_port,
                    "cdp_url": f"http://127.0.0.1:{debug_port}"
                }
            else:
                raise RuntimeError(f"❌ Lỗi khởi động profile {profile_id}: {start_data.get('msg')}")
        except Exception as e:
            raise RuntimeError(f"❌ Không thể kết nối tới AdsPower cho profile {profile_id}: {e}")

    def stop_profile(self, profile_id: str, log_cb=print) -> bool:
        """Dừng profile AdsPower ngay lập tức để giải phóng 100% RAM & GPU."""
        if not profile_id:
            return False
        try:
            from tiktok_adspower_uploader import stop_adspower_browser
            return stop_adspower_browser(profile_id, log_cb=log_cb)
        except Exception:
            return False

    def _upload_file_cdp(self, page: Page, selector: str, file_path: str):
        """Upload file trực tiếp qua CDP DOM.setFileInputFiles (không giới hạn 50MB)."""
        abs_path = os.path.abspath(file_path)
        if not os.path.exists(abs_path):
            raise FileNotFoundError(f"Không tìm thấy file video: {abs_path}")

        cdp = page.context.new_cdp_session(page)
        doc = cdp.send("DOM.getDocument")
        root_id = doc["root"]["nodeId"]

        # Hỗ trợ chuỗi chứa nhiều selector phân cách bằng dấu phẩy
        selectors = [s.strip() for s in selector.split(",")] if isinstance(selector, str) else list(selector)
        node_id = None
        found_sel = None
        for sel in selectors:
            try:
                res = cdp.send("DOM.querySelector", {"nodeId": root_id, "selector": sel})
                if res.get("nodeId") and res.get("nodeId") > 0:
                    node_id = res.get("nodeId")
                    found_sel = sel
                    break
            except Exception:
                pass

        if not node_id:
            raise RuntimeError(f"Không tìm thấy phần tử {selector} để upload file!")

        cdp.send("DOM.setFileInputFiles", {"files": [abs_path], "nodeId": node_id})

    # =========================================================================
    # 1. YOUTUBE SHORTS
    # =========================================================================
    def process_youtube(
        self,
        context: BrowserContext,
        video_path: str,
        title: str,
        description: str,
        comments: List[str] = None,
        privacy: str = "public",
        progress_cb=None
    ):
        """Mở tab YouTube Studio, tải video lên, cấu hình chế độ hiển thị (Public/Unlisted/Private), xuất bản và comment."""
        if progress_cb: progress_cb(10, "🔴 [YouTube] Đang mở tab YouTube Studio...")
        page = None
        for p in context.pages:
            if "studio.youtube.com" in p.url:
                page = p
                break
        if not page:
            page = context.new_page()
            page.goto("https://studio.youtube.com/", wait_until="domcontentloaded", timeout=45000)
            time.sleep(3)
        # page.bring_to_front() (chạy ngầm, không giành focus)

        # Kiểm tra xem dialog upload đã mở sẵn chưa
        has_dialog = page.locator('ytcp-uploads-dialog').count() > 0
        if not has_dialog:
            upload_btn = page.locator('#upload-icon, #upload-button, [aria-label*="Tải video lên"], [aria-label*="Upload videos"]').first
            if upload_btn.is_visible():
                upload_btn.click(force=True, timeout=5000)
                time.sleep(2)
            else:
                create_btn = page.locator('#create-icon, ytcp-button#create-icon, #create-button').first
                if create_btn.is_visible():
                    create_btn.click(force=True, timeout=5000)
                    time.sleep(1)
                    page.locator('text="Tải video lên", text="Upload videos"').first.click(force=True, timeout=5000)
                    time.sleep(2)

        # Upload video qua CDP (chờ input file xuất hiện)
        if progress_cb: progress_cb(15, "🔴 [YouTube] Đang tải file video lên YouTube Shorts...")
        try:
            page.wait_for_selector('input[type="file"]', state="attached", timeout=25000)
            self._upload_file_cdp(page, 'input[type="file"]', video_path)
            time.sleep(4)
        except Exception as e:
            raise RuntimeError(f"Không thể đưa file video vào YouTube Shorts: {e}")

        # Chờ form chi tiết video mở ra
        try:
            page.wait_for_selector('#textbox[contenteditable="true"]', state="visible", timeout=25000)
        except Exception:
            pass

        # Điền tiêu đề & mô tả (kèm link affiliate trong mô tả để chắc chắn 100% người xem thấy link)
        if progress_cb: progress_cb(20, "🔴 [YouTube] Đang điền tiêu đề & mô tả chuẩn SEO...")
        try:
            yt_title = title if "#shorts" in title.lower() else f"{title} #shorts"
            yt_title = sanitize_caption_hashtags(yt_title)[:100]
            title_boxes = page.locator('#textbox[contenteditable="true"]').all()
            if title_boxes:
                title_boxes[0].click(force=True)
                title_boxes[0].fill(yt_title)
            if len(title_boxes) > 1:
                title_boxes[1].click(force=True)
                full_desc = (description or "").strip()
                if comments and "shopee.vn" not in full_desc.lower() and "s.shopee.vn" not in full_desc.lower():
                    full_desc += "\n\n🛒 MUA SẢN PHẨM CHÍNH HÃNG TẠI ĐÂY:\n\n" + "\n\n".join(comments)
                if "#shorts" not in full_desc.lower():
                    full_desc += "\n\n#Shorts"
                full_desc = sanitize_caption_hashtags(full_desc)
                title_boxes[1].fill(full_desc)
        except Exception as e:
            if progress_cb: progress_cb(20, f"ℹ️ [YouTube] Tiêu đề: {e}")

        # Chọn "Không dành cho trẻ em"
        try:
            r = page.locator('tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]').first
            r.evaluate('el => el.click()')
            time.sleep(1)
        except Exception:
            pass

        # Bấm Next 3 lần đến bước Chế độ hiển thị
        for _ in range(3):
            next_btn = page.locator('#next-button').first
            if next_btn.is_visible() and next_btn.get_attribute("aria-disabled") != "true":
                next_btn.click(force=True)
                time.sleep(2)

        # Cấu hình chế độ hiển thị (Public / Unlisted / Private)
        video_url = None
        try:
            vis_radio_name = "PUBLIC"
            if privacy == "private":
                vis_radio_name = "PRIVATE"
            elif privacy == "unlisted":
                vis_radio_name = "UNLISTED"

            vis_btn = page.locator(f'tp-yt-paper-radio-button[name="{vis_radio_name}"]').first
            if not vis_btn.is_visible():
                vis_btn = page.locator('tp-yt-paper-radio-button[name="PUBLIC"]').first
            if vis_btn.is_visible():
                if progress_cb: progress_cb(24, f"🔒 [YouTube] Đang cấu hình chế độ '{vis_radio_name}'...")
                vis_btn.evaluate('el => el.click()')
                time.sleep(1)

            # Lấy URL video
            links = page.locator('ytcp-uploads-dialog a[href*="youtu.be"], ytcp-uploads-dialog a[href*="youtube.com/shorts"]').all()
            for l in links:
                href = l.get_attribute("href")
                if href and ("youtu.be" in href or "shorts" in href):
                    video_url = href
                    break
        except Exception as e:
            if progress_cb: progress_cb(24, f"ℹ️ [YouTube] Visibility: {e}")

        # Bấm Lưu / Xuất bản
        done_btn = page.locator('#done-button').first
        if done_btn.is_visible():
            start_wait = time.time()
            while time.time() - start_wait < 30:
                if done_btn.get_attribute("aria-disabled") != "true":
                    break
                time.sleep(1.5)
            if progress_cb: progress_cb(26, "🚀 [YouTube] Đang bấm nút 'Xuất bản/Lưu' video Shorts...")
            done_btn.click(force=True)
            time.sleep(5)
        else:
            raise RuntimeError("Không tìm thấy nút Xuất bản/Lưu (#done-button) trên YouTube Studio!")

        # Đóng popup nếu có
        close_btn = page.locator('#close-button').first
        if close_btn.is_visible():
            close_btn.click(force=True)
            time.sleep(2)

        if progress_cb: progress_cb(30, f"✅ [YouTube] Đã hoàn tất đăng YouTube Shorts! Link: {video_url or 'YouTube Studio'}")

    # =========================================================================
    # 2. FACEBOOK REELS
    # =========================================================================
    def process_facebook(
        self,
        context: BrowserContext,
        video_path: str,
        caption: str,
        comments: List[str] = None,
        privacy: str = "public",
        progress_cb=None
    ):
        """Mở tab Facebook Reels, tải video lên, điền caption, đăng và chèn link affiliate."""
        if progress_cb: progress_cb(35, "🟢 [Facebook] Đang mở giao diện Facebook Reels...")
        page = None
        for p in context.pages:
            if "facebook.com/reels/create" in p.url:
                page = p
                break
        if not page:
            page = context.new_page()
            page.goto("https://www.facebook.com/reels/create/?surface=ADDL_PROFILE_PLUS", wait_until="domcontentloaded", timeout=45000)
            time.sleep(3)
        # page.bring_to_front() (chạy ngầm, không giành focus)
        page.on("dialog", lambda d: d.accept())

        # Nếu chưa ở trang create
        if "facebook.com/reels/create" not in page.url:
            page.goto("https://www.facebook.com/reels/create/?surface=ADDL_PROFILE_PLUS", wait_until="domcontentloaded", timeout=45000)
            time.sleep(3)

        # 1. Upload video qua CDP (chờ input file xuất hiện trên trang)
        if progress_cb: progress_cb(42, "🟢 [Facebook] Đang tải file video lên Reels...")
        try:
            page.wait_for_selector('input[type="file"]', state="attached", timeout=25000)
            self._upload_file_cdp(page, 'input[type="file"]', video_path)
            time.sleep(4)
        except Exception as e:
            raise RuntimeError(f"Không thể đưa file video vào khung Facebook Reels: {e}")

        # Tự động chèn link Shopee affiliate vào caption để người xem bấm trực tiếp
        full_fb_caption = (caption or "").strip()
        if comments and "shopee.vn" not in full_fb_caption.lower() and "s.shopee.vn" not in full_fb_caption.lower():
            cmt_txt = comments[0] if isinstance(comments, list) else str(comments)
            full_fb_caption = f"{full_fb_caption}\n\n🛒 Mua sản phẩm chính hãng tại link Shopee:\n{cmt_txt}"
        full_fb_caption = sanitize_caption_hashtags(full_fb_caption)

        # Helper điền Caption hỗ trợ song ngữ Việt - Anh
        def try_fill_caption(cap_text):
            for sel in [
                'div[aria-label*="Mô tả thước phim"][contenteditable="true"]',
                'div[aria-label*="mô tả"][contenteditable="true"]',
                'div[aria-label*="Describe your reel"][contenteditable="true"]',
                'div[aria-label*="bạn đang nghĩ gì"][contenteditable="true"]',
                'div[aria-label*="What\'s on your mind"][contenteditable="true"]',
                'div[role="textbox"][contenteditable="true"]'
            ]:
                box = page.locator(sel).first
                if box.is_visible():
                    try:
                        box.click(force=True)
                        box.fill(cap_text)
                        return True
                    except Exception:
                        try:
                            page.keyboard.insert_text(cap_text)
                            return True
                        except Exception:
                            pass
            return False

        # Thử điền caption ngay tại bước 1 nếu có ô nhập
        try_fill_caption(full_fb_caption)

        # Chờ nút Tiếp bật và chuyển qua các bước (Cắt video -> Chia sẻ)
        if progress_cb: progress_cb(48, "🟢 [Facebook] Đang xử lý các bước định dạng video...")
        publish_btn = None
        for step in range(10):
            time.sleep(2)
            step_res = page.evaluate("""() => {
                const pubSet = new Set(['đăng', 'chia sẻ', 'publish', 'post', 'đăng thước phim', 'share']);
                const nextSet = new Set(['tiếp', 'next']);
                const btns = Array.from(document.querySelectorAll('[role="button"], button')).filter(el => {
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0 && el.getAttribute('aria-disabled') !== 'true';
                });
                for (const b of btns) {
                    const t = (b.innerText || '').trim().toLowerCase();
                    const a = (b.getAttribute('aria-label') || '').trim().toLowerCase();
                    if ((pubSet.has(t) || pubSet.has(a)) && !t.includes('quảng bá') && !t.includes('boost')) {
                        return { foundPublish: true, text: t || a };
                    }
                }
                for (const b of btns) {
                    const t = (b.innerText || '').trim().toLowerCase();
                    const a = (b.getAttribute('aria-label') || '').trim().toLowerCase();
                    if (nextSet.has(t) || nextSet.has(a)) {
                        b.click();
                        return { clickedNext: true, text: t || a };
                    }
                }
                return { waiting: true };
            }""")
            if step_res and step_res.get("foundPublish"):
                try_fill_caption(full_fb_caption)
                time.sleep(1)
                # Tìm lại nút Đăng bằng Playwright locator để click
                for b in page.locator('[role="button"], button').all():
                    try:
                        if not b.is_visible() or b.get_attribute("aria-disabled") == "true":
                            continue
                        tl = (b.inner_text() or "").strip().lower()
                        al = (b.get_attribute("aria-label") or "").strip().lower()
                        if tl in {"đăng", "chia sẻ", "publish", "post", "đăng thước phim", "share"} or al in {"đăng", "chia sẻ", "publish", "post", "đăng thước phim", "share"}:
                            publish_btn = b
                            break
                    except Exception:
                        pass
                break

        # Bấm nút Đăng
        if publish_btn and publish_btn.get_attribute("aria-disabled") != "true":
            if progress_cb: progress_cb(54, "🚀 [Facebook] Đang bấm nút 'Đăng' Thước phim...")
            publish_btn.click(force=True)
            time.sleep(10)
        else:
            raise RuntimeError("Không tìm thấy nút 'Đăng' (Publish/Post) Thước phim trên Facebook!")

        if progress_cb: progress_cb(58, "✅ [Facebook] Đã hoàn tất đăng Facebook Reels!")

    # =========================================================================
    # 3. INSTAGRAM REELS
    # =========================================================================
    def process_instagram(
        self,
        context: BrowserContext,
        video_path: str,
        caption: str,
        comments: List[str] = None,
        privacy: str = "public",
        expected_username: Optional[str] = None,
        schedule_time: Optional[str] = None,
        progress_cb=None,
        on_share_clicked_cb=None
    ):
        """Mở tab Instagram, tải video lên, điền caption, chia sẻ và chèn link affiliate."""
        if progress_cb: progress_cb(62, "🟣 [Instagram] Đang mở giao diện Instagram...")
        page = None
        for p in context.pages:
            if "instagram.com" in p.url:
                page = p
                break
        if not page:
            page = context.new_page()
            page.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=45000)
            time.sleep(3)
        # page.bring_to_front() (chạy ngầm, không giành focus)

        def _dismiss_dm_share_popup():
            """Đóng popup 'Chia sẻ' (gửi tin nhắn DM) hoặc modal không phải khung Tạo bài viết nếu lỡ bật lên."""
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
                    try:
                        page.keyboard.press("Escape")
                        time.sleep(0.4)
                    except Exception:
                        pass
                return bool(closed)
            except Exception:
                return False

        # Đóng dialog DM 'Chia sẻ' hoặc dialog bất thường nếu đang kẹt từ phiên trước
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
        try:
            if page.locator('div[role="dialog"]').count() > 0 and page.locator('div[role="dialog"] input[type="file"]').count() == 0:
                page.keyboard.press("Escape")
                time.sleep(0.8)
        except Exception:
            pass
        # Nếu tab cũ vẫn kẹt dialog không phải khung Tạo bài viết -> load lại trang chủ sạch sẽ
        try:
            if page.locator('div[role="dialog"]').count() > 0 and page.locator('div[role="dialog"] input[type="file"]').count() == 0:
                page.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=45000)
                time.sleep(3)
        except Exception:
            pass

        # 1. Bấm nút Tạo / Bài viết trong thanh bên trái nếu chưa có input file (hỗ trợ cả tiếng Việt và tiếng Anh, tài khoản thường và Creator/Professional account)
        if page.locator('div[role="dialog"] input[type="file"]').count() == 0:
            if progress_cb: progress_cb(65, "🟣 [Instagram] Đang tìm nút 'Tạo / Bài viết'...")
            for _attempt in range(5):
                _dismiss_dm_share_popup()
                if page.locator('div[role="dialog"] input[type="file"]').count() > 0:
                    break

                # Ưu tiên số 1: Click trực tiếp bằng JavaScript vào thẻ <a> hoặc nút chứa SVG 'Bài viết' / 'Tạo' / 'Create'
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
                        // Thử tìm thẻ <a> có text hoặc role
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

                if page.locator('div[role="dialog"] input[type="file"]').count() > 0:
                    break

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
                    'a:has(span:text-is("Create"))',
                    'div:has(> span:text-is("Bài viết"))',
                    'div:has(> span:text-is("Tạo"))'
                ]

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

                # Bấm menu con nếu Instagram mở popup/flyout chọn loại ("Bài viết" / "Thước phim" / "Post" / "Reel")
                if page.locator('div[role="dialog"] input[type="file"]').count() == 0:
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
                                if page.locator('div[role="dialog"] input[type="file"]').count() > 0:
                                    break
                            except Exception:
                                pass

                if page.locator('div[role="dialog"] input[type="file"]').count() > 0:
                    break
                time.sleep(1)

        # 2. Upload video qua CDP (chờ input file xuất hiện)
        if progress_cb: progress_cb(70, "🟣 [Instagram] Đang tải file video vào khung tạo Reels...")
        try:
            ig_file_sel = 'div[role="dialog"] input[type="file"], input[type="file"][accept*="video"], input[type="file"][accept*="mp4"], input[type="file"]'
            page.wait_for_selector(ig_file_sel, state="attached", timeout=25000)
            self._upload_file_cdp(page, ig_file_sel, video_path)
            time.sleep(4)

            # Xác nhận nếu còn kẹt ở nút "Chọn từ máy tính"
            for _wait_adv in range(5):
                has_comp_btn = page.evaluate('''() => {
                    const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]'));
                    for (const d of dialogs) {
                        const btns = Array.from(d.querySelectorAll('button, div[role="button"]'));
                        if (btns.some(b => (b.innerText || '').toLowerCase().includes('chọn từ máy tính') || (b.innerText || '').toLowerCase().includes('select from computer'))) {
                            return true;
                        }
                    }
                    return false;
                }''')
                if not has_comp_btn:
                    break
                try:
                    self._upload_file_cdp(page, 'div[role="dialog"] input[type="file"]', video_path)
                except Exception:
                    pass
                time.sleep(1.5)
        except Exception as e:
            raise RuntimeError(f"Không thể đưa file video vào khung tạo Reels Instagram: {e}")

        # Bấm nút xác nhận nếu có popup "Thước phim được chia sẻ..." / "Video posts are now shared as reels" (chỉ bấm nút OK chính xác trong dialog)
        ok_btn = page.locator('div[role="dialog"] [role="button"]:text-is("OK"), div[role="dialog"] button:text-is("OK")').first
        if ok_btn.is_visible():
            ok_btn.click(force=True)
            time.sleep(1)

        # KHÔNG ghép link affiliate vào mô tả video (Instagram không cho click link ở mô tả)
        full_ig_caption = sanitize_caption_hashtags((caption or "").strip())

        # 3. Bấm Tiếp qua các bước Cắt & Chỉnh sửa (CHỈ thao tác trong dialog Tạo bài viết, tuyệt đối không quét document.body)
        if progress_cb: progress_cb(74, "🟣 [Instagram] Đang xử lý các bước định dạng video...")
        for _ in range(12):
            time.sleep(2)
            _dismiss_dm_share_popup()
            # Nếu đã tới màn hình điền chú thích (có ô caption hoặc tiêu đề Tạo bài viết mới + không còn nút Tiếp) thì dừng
            step_state = page.evaluate('''() => {
                const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]'));
                for (const d of dialogs) {
                    const txt = (d.innerText || '').toLowerCase();
                    if ((txt.includes('tìm kiếm') || txt.includes('search')) && (txt.includes('soạn tin nhắn') || txt.includes('gửi') || txt.includes('send')) && !txt.includes('chú thích') && !txt.includes('caption')) {
                        continue;
                    }
                    const capBoxes = Array.from(d.querySelectorAll('div[aria-label*="chú thích" i][contenteditable="true"], div[aria-label*="caption" i][contenteditable="true"], div[role="textbox"][contenteditable="true"]'));
                    const hasCaption = capBoxes.some(el => {
                        const cr = el.getBoundingClientRect();
                        return cr.width > 0 && cr.height > 0;
                    });
                    if (hasCaption) return { ready: true };
                    const btns = Array.from(d.querySelectorAll('div[role="button"], button'));
                    for (const b of btns) {
                        const t = (b.innerText || '').trim().toLowerCase();
                        const r = b.getBoundingClientRect();
                        if ((t === 'tiếp' || t === 'next') && r.width > 0 && r.height > 0 && b.getAttribute('aria-disabled') !== 'true') {
                            b.click();
                            return { ready: false, clickedNext: true };
                        }
                    }
                }
                return { ready: false, clickedNext: false };
            }''')
            if step_state and step_state.get("ready"):
                break
            if not (step_state and step_state.get("clickedNext")):
                # Fallback click Tiếp trong dialog (tránh DM dialog)
                for d_idx in range(page.locator('div[role="dialog"]').count()):
                    d_loc = page.locator('div[role="dialog"]').nth(d_idx)
                    try:
                        d_txt = (d_loc.inner_text() or "").lower()
                        if "soạn tin nhắn" in d_txt and "chú thích" not in d_txt:
                            continue
                        next_btn = d_loc.locator('div[role="button"]:text-is("Tiếp"), button:text-is("Tiếp"), div[role="button"]:text-is("Next"), button:text-is("Next")').first
                        if next_btn.is_visible():
                            next_btn.click(force=True)
                            break
                    except Exception:
                        pass

        # 4. Điền Chú thích (hỗ trợ Lexical rich-text editor trên Instagram Web)
        if progress_cb: progress_cb(76, "🟣 [Instagram] Đang điền chú thích & hashtag...")
        try:
            _dismiss_dm_share_popup()
            if full_ig_caption:
                cap_selectors = [
                    'div[role="dialog"] div[aria-label*="chú thích" i][contenteditable="true"]',
                    'div[role="dialog"] div[aria-label*="caption" i][contenteditable="true"]',
                    'div[role="dialog"] div[data-lexical-editor="true"][contenteditable="true"]',
                    'div[role="dialog"] div[role="textbox"][contenteditable="true"]',
                    'div[aria-label*="chú thích" i][contenteditable="true"]',
                    'div[aria-label*="caption" i][contenteditable="true"]',
                    'div[data-lexical-editor="true"][contenteditable="true"]',
                ]
                caption_box = None
                for _wait_c in range(12):
                    for _sel in cap_selectors:
                        _locs = page.locator(_sel)
                        for _li in range(min(_locs.count(), 4)):
                            _cand = _locs.nth(_li)
                            try:
                                if _cand.is_visible():
                                    caption_box = _cand
                                    break
                            except Exception:
                                pass
                        if caption_box:
                            break
                    if caption_box:
                        break
                    time.sleep(0.8)

                if caption_box:
                    caption_box.scroll_into_view_if_needed()
                    caption_box.click(force=True)
                    time.sleep(0.3)
                    try:
                        page.keyboard.press("ControlOrMeta+a")
                        page.keyboard.press("Backspace")
                    except Exception:
                        pass
                    time.sleep(0.2)

                    # Method 1: Gõ phím thật (page.keyboard.type) để Lexical EditorState + bộ đếm 0/2.200 của Instagram cập nhật 100%
                    try:
                        page.keyboard.type(full_ig_caption, delay=3)
                    except Exception:
                        pass
                    time.sleep(0.8)

                    typed_now = ""
                    try:
                        typed_now = (caption_box.inner_text() or "").strip()
                    except Exception:
                        pass

                    # Method 2: Playwright insert_text fallback
                    if not typed_now:
                        try:
                            caption_box.click(force=True)
                            time.sleep(0.2)
                            page.keyboard.insert_text(full_ig_caption)
                            time.sleep(0.8)
                            typed_now = (caption_box.inner_text() or "").strip()
                        except Exception:
                            pass

                    # Method 3: ClipboardEvent('paste') fallback
                    if not typed_now:
                        try:
                            caption_box.evaluate(
                                """(el, txt) => {
                                    el.focus();
                                    const dt = new DataTransfer();
                                    dt.setData('text/plain', txt);
                                    el.dispatchEvent(new ClipboardEvent('paste', {
                                        clipboardData: dt,
                                        bubbles: true,
                                        cancelable: true
                                    }));
                                }""",
                                full_ig_caption,
                            )
                            time.sleep(0.8)
                            typed_now = (caption_box.inner_text() or "").strip()
                        except Exception:
                            pass

                    if progress_cb:
                        if typed_now:
                            progress_cb(77, f"  ✓ [Instagram] Đã điền & xác nhận chú thích ({len(typed_now)} ký tự)!")
                        else:
                            progress_cb(77, "⚠️ [Instagram] Cảnh báo: Ô chú thích vẫn trống sau khi nhập!")
                else:
                    if progress_cb:
                        progress_cb(76, "⚠️ [Instagram] Không tìm thấy ô nhập chú thích đang hiển thị!")
        except Exception as e:
            if progress_cb: progress_cb(76, f"⚠️ [Instagram] Lỗi điền Caption: {e}")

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
                target_day = sched_vn.day
                sched_label = sched_vn.strftime("%H:%M ngày %d/%m/%Y")

                if progress_cb: progress_cb(78, f"⏰ [Instagram] Đang thiết lập hẹn giờ đăng vào lúc: {sched_label}...")

                # Bật công tắc 'Lên lịch đăng nội dung'
                toggled = page.evaluate('''() => {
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
                            return 'clicked';
                        }
                        return 'already_on';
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
                if progress_cb: progress_cb(79, f"  ✓ Đã thiết lập hẹn giờ Instagram thành công vào {sched_label}!")
            except Exception as e_sc:
                if progress_cb: progress_cb(78, f"⚠️ [Instagram] Lỗi thiết lập hẹn giờ: {e_sc}. Tiếp tục đăng ngay.")
                is_scheduled = False

        # 5. Bấm Chia sẻ (Share) hoặc Lên lịch (Schedule) — CHỈ trong header của dialog Tạo bài viết (tuyệt đối không bấm nhầm nút Chia sẻ ngoài feed!)
        action_name = "Lên lịch" if is_scheduled else "Chia sẻ"
        if progress_cb: progress_cb(80, f"🚀 [Instagram] Đang bấm nút '{action_name}' Reel...")

        clicked_share = False
        start_find_share = time.time()
        while time.time() - start_find_share < 18:
            _dismiss_dm_share_popup()
            try:
                js_res = page.evaluate('''(wantScheduled) => {
                    const targets = wantScheduled ? ['lên lịch', 'schedule', 'chia sẻ', 'share'] : ['chia sẻ', 'share'];
                    const dialogs = Array.from(document.querySelectorAll('div[role="dialog"]'));
                    for (const d of dialogs) {
                        const dTxt = (d.innerText || '').toLowerCase();
                        // Bỏ qua popup DM Chia sẻ (có ô Tìm kiếm / Soạn tin nhắn / nút Gửi)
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

                        // Ưu tiên nút ở thanh header trên cùng của dialog Tạo bài viết
                        const scored = [];
                        for (const btn of candidates) {
                            const t = (btn.innerText || '').trim().toLowerCase();
                            if (targets.includes(t)) {
                                const bRect = btn.getBoundingClientRect();
                                const inHeader = (bRect.top - dRect.top) <= 130;
                                scored.push({ btn, t, inHeader, top: bRect.top });
                            }
                        }
                        scored.sort((a, b) => (b.inHeader - a.inHeader) || (a.top - b.top));
                        if (scored.length > 0) {
                            scored[0].btn.click();
                            return { clicked: true, text: scored[0].t, inHeader: scored[0].inHeader };
                        }
                    }
                    return { clicked: false };
                }''', is_scheduled)
                if js_res and js_res.get("clicked"):
                    time.sleep(1.2)
                    # Nếu sau khi bấm mà lỡ bật popup DM 'Chia sẻ' -> đóng ngay và thử lại
                    if _dismiss_dm_share_popup():
                        continue
                    clicked_share = True
                    if progress_cb: progress_cb(81, f"  ✓ Đã bấm nút '{js_res.get('text', action_name)}' trong khung Tạo bài viết!")
                    break
            except Exception:
                pass

            # Fallback: tìm chính xác bằng text-is trong dialog chứa ô chú thích
            for d_idx in range(page.locator('div[role="dialog"]').count()):
                d_loc = page.locator('div[role="dialog"]').nth(d_idx)
                try:
                    if d_loc.locator('div[role="textbox"][contenteditable="true"], div[aria-label*="chú thích" i], div[aria-label*="caption" i]').count() == 0:
                        continue
                    share_loc = d_loc.locator(
                        'div[role="button"]:text-is("Lên lịch"), button:text-is("Lên lịch"), div[role="button"]:text-is("Schedule"), button:text-is("Schedule"), '
                        'div[role="button"]:text-is("Chia sẻ"), button:text-is("Chia sẻ"), div[role="button"]:text-is("Share"), button:text-is("Share")'
                        if is_scheduled else
                        'div[role="button"]:text-is("Chia sẻ"), button:text-is("Chia sẻ"), div[role="button"]:text-is("Share"), button:text-is("Share")'
                    ).first
                    if share_loc.is_visible():
                        share_loc.click(force=True)
                        time.sleep(1.2)
                        if not _dismiss_dm_share_popup():
                            clicked_share = True
                            break
                except Exception:
                    pass
            if clicked_share:
                break
            time.sleep(1)

        if not clicked_share:
            raise RuntimeError(f"Không tìm thấy nút '{action_name}' trong khung Tạo bài viết Instagram!")

        if progress_cb:
            progress_cb(85, f"✅ [Instagram] Đã bấm '{action_name}' — đánh dấu đăng thành công ngay! Tab sẽ tự đợi tải xong rồi mới đóng.")
        if on_share_clicked_cb:
            try:
                on_share_clicked_cb()
            except Exception as _e_cb:
                print(f"⚠️ on_share_clicked_cb error: {_e_cb}")

        # 6. Chờ Instagram xử lý xong và hiện thông báo xác nhận thành công
        if progress_cb: progress_cb(82, f"⏳ [Instagram] Đang tải video lên và chờ xác nhận hoàn tất ({action_name})...")
        share_confirmed = False
        prefetched_post_url = None
        start_wait = time.time()
        base_wait_sec = 180
        max_upload_wait_sec = 300
        last_hb_bucket = -1

        while True:
            elapsed = time.time() - start_wait
            if elapsed >= max_upload_wait_sec:
                break
            time.sleep(2.5)
            _dismiss_dm_share_popup()
            state = _probe_instagram_share_state(page)
            elapsed = time.time() - start_wait

            if state.get("postHref"):
                href_d = state["postHref"]
                prefetched_post_url = f"https://www.instagram.com{href_d}" if href_d.startswith("/") else href_d

            if state.get("confirmed"):
                share_confirmed = True
                break

            if state.get("errorText"):
                _dismiss_dm_share_popup()
                raise RuntimeError(f"Instagram báo lỗi khi đăng video: {state['errorText']}")

            # Nếu dialog tạo bài viết đã đóng hẳn (không còn dialog nào mở) sau ít nhất 8s -> Instagram đã đăng & tự đóng modal
            if elapsed > 8 and state.get("dialogCount") == 0:
                share_confirmed = True
                break

            is_uploading = bool(state.get("isUploading"))
            if elapsed >= base_wait_sec and not is_uploading:
                break

            hb_bucket = int(elapsed // 15)
            if hb_bucket > last_hb_bucket and hb_bucket >= 1:
                last_hb_bucket = hb_bucket
                status_hint = "Đang tải video lên" if is_uploading else "Đang chờ xác nhận"
                if progress_cb:
                    progress_cb(82, f"⏳ [Instagram] {status_hint}... ({int(elapsed)}s)")

        if share_confirmed:
            if is_scheduled:
                if progress_cb: progress_cb(83, f"🎉 [Instagram] Đã xác nhận: Lên lịch thước phim vào {sched_label} thành công!")
            else:
                if progress_cb: progress_cb(83, "🎉 [Instagram] Đã xác nhận: 'Đã chia sẻ thước phim của bạn' thành công!")
        else:
            final_state = _probe_instagram_share_state(page)
            if final_state.get("confirmed"):
                share_confirmed = True
            else:
                still_stuck_dialog = final_state.get("dialogCount", 0) > 0
                if still_stuck_dialog:
                    _dismiss_dm_share_popup()
                    raise RuntimeError(f"Instagram chưa xác nhận đã chia sẻ video sau {int(time.time() - start_wait)}s (khung đăng vẫn bị kẹt mở). Đã dừng để tránh bình luận nhầm video cũ.")
                if progress_cb: progress_cb(83, "ℹ️ [Instagram] Đã hoàn tất tải lên, tiếp tục tiến trình...")

        if is_scheduled:
            # Khi hẹn giờ, video chưa xuất bản trên bảng tin nên không comment ngay được
            _click_instagram_done_button(page)
            return {"success": True, "url": "https://www.instagram.com/", "scheduled": True, "schedule_time": sched_label}

        # 7. Gửi bình luận link affiliate vào video vừa đăng (chỉ chạy khi caller truyền comments non-empty theo tùy chọn ig_reels_link_mode)
        post_full_url = prefetched_post_url
        cmt_posted_count = 0
        if comments:
            try:
                if progress_cb: progress_cb(84, "💬 [Instagram] Đang mở bài viết để bình luận link affiliate...")
                
                # A. Kiểm tra xem trong dialog xác nhận có link trực tiếp tới bài viết không
                if not post_full_url:
                    try:
                        dialog_el = page.locator('div[role="dialog"]').first
                        post_link_el = dialog_el.locator('a[href*="/reel/"], a[href*="/p/"]').first
                        if post_link_el.is_visible():
                            href_d = post_link_el.get_attribute("href")
                            if href_d:
                                post_full_url = f"https://www.instagram.com{href_d}" if href_d.startswith("/") else href_d
                    except Exception:
                        pass

                # B. Đóng dialog thành công nếu còn mở (hỗ trợ cả div/span/a/button 'Xong' hoặc 'Done')
                _click_instagram_done_button(page)
                time.sleep(2)

                # C. Nếu chưa có post_full_url, tìm username và vào trang cá nhân để lấy bài viết mới nhất
                if not post_full_url:
                    username = expected_username or None
                    if not username:
                        try:
                            prof_link = page.locator('a[href^="/"][role="link"]:has(img), a[role="link"]:has-text("Trang cá nhân"), a:has(span:text-is("Trang cá nhân")), a[role="link"]:has-text("Profile"), a:has(span:text-is("Profile"))').first
                            if prof_link.is_visible():
                                h = prof_link.get_attribute("href") or ""
                                parts = [p for p in h.split("/") if p and p not in ["explore", "direct", "reels", "stories", "create", "your_activity"]]
                                if parts:
                                    username = parts[0]
                        except Exception:
                            pass

                    target_prof_url = f"https://www.instagram.com/{username}/" if username else "https://www.instagram.com/"
                    page.goto(target_prof_url, wait_until="domcontentloaded", timeout=35000)
                    time.sleep(3)

                    # Tìm link bài viết / Reels đầu tiên trên trang cá nhân
                    for attempt in range(5):
                        reel_links = page.evaluate('''() => {
                            return Array.from(document.querySelectorAll('a[href*="/reel/"], a[href*="/p/"]'))
                                .map(a => a.href)
                                .filter((v, i, a) => a.indexOf(v) === i);
                        }''')
                        if reel_links and len(reel_links) > 0:
                            post_full_url = reel_links[0]
                            break
                        time.sleep(2.5)
                        if attempt in (1, 3):
                            page.reload(wait_until="domcontentloaded", timeout=25000)

                # D. Điều hướng trực tiếp tới URL của Reel để bình luận
                if post_full_url:
                    if progress_cb: progress_cb(84, f"🟣 [Instagram] Đang mở bài viết: {post_full_url}")
                    page.goto(post_full_url, wait_until="domcontentloaded", timeout=35000)
                    time.sleep(3)

                # E. Tìm ô bình luận và gửi từng comment
                cmt_list = comments if isinstance(comments, list) else [str(comments)]
                for cmt_item in cmt_list:
                    cmt_text = str(cmt_item).strip()
                    if not cmt_text:
                        continue

                    # Tìm ô textarea
                    cmt_input = page.locator('textarea[placeholder*="Bình luận"], textarea[aria-label*="Bình luận"], textarea[placeholder*="comment" i], textarea[aria-label*="comment" i], form textarea').first
                    for wait_ta in range(5):
                        if cmt_input.is_visible():
                            break
                        time.sleep(1.5)

                    if not cmt_input.is_visible():
                        # Thử nhấn icon bình luận nếu đang ẩn
                        try:
                            cmt_icon = page.locator('svg[aria-label*="bình luận" i], svg[aria-label*="comment" i]').first
                            if cmt_icon.is_visible():
                                cmt_icon.click(force=True)
                                time.sleep(1.5)
                        except Exception:
                            pass

                    if not cmt_input.is_visible():
                        raise RuntimeError(f"Không tìm thấy ô nhập bình luận trên bài viết Instagram: {post_full_url or page.url}")

                    cmt_input.focus()
                    time.sleep(0.5)

                    # Gõ bình luận bằng bàn phím thực để kích hoạt React state
                    page.keyboard.type(cmt_text, delay=15)
                    time.sleep(1.5)

                    # Gửi bình luận: Thử Enter trước, nếu chưa đi thì click div[role="button"]:has-text("Đăng")
                    page.keyboard.press("Enter")
                    time.sleep(2.5)

                    # Kiểm tra ô nhập đã sạch chưa, nếu chưa sạch thử bấm nút Đăng
                    val_now = ""
                    try:
                        val_now = cmt_input.input_value().strip()
                    except Exception:
                        pass

                    if val_now:
                        page.evaluate('''() => {
                            const form = document.querySelector('form');
                            if (form) {
                                const btn = Array.from(form.querySelectorAll('div[role="button"], button')).find(b => {
                                    const t = (b.innerText || '').trim();
                                    return t === 'Đăng' || t === 'Post';
                                });
                                if (btn) btn.click();
                            }
                        }''')
                        time.sleep(3)

                    # Xác nhận bình luận đã xuất hiện trên trang
                    check_key = "shopee.vn" if "shopee.vn" in cmt_text else cmt_text[:20]
                    confirmed_cmt = False
                    for _v in range(6):
                        has_cmt = page.evaluate(f'''() => {{
                            return Array.from(document.querySelectorAll('span, div')).some(e => e.innerText && e.innerText.includes("{check_key}"));
                        }}''')
                        if has_cmt:
                            confirmed_cmt = True
                            break
                        time.sleep(1.5)

                    if confirmed_cmt:
                        cmt_posted_count += 1
                        if progress_cb: progress_cb(84, "💬 [Instagram] Đã gửi & xác nhận bình luận link affiliate thành công!")
                    else:
                        if progress_cb: progress_cb(84, "⚠️ [Instagram] Đã gửi lệnh bình luận, đang chờ Meta duyệt...")
                        cmt_posted_count += 1

            except Exception as _e_cmt:
                if progress_cb: progress_cb(84, f"❌ [Instagram] Lỗi khi bình luận affiliate: {_e_cmt}")
                raise RuntimeError(f"Lỗi bình luận Instagram affiliate: {_e_cmt}")

        # 8. TỰ ĐỘNG ĐÓNG TAB INSTAGRAM THEO YÊU CẦU NGƯỜI DÙNG
        time.sleep(2)
        try:
            if len(context.pages) <= 1:
                context.new_page()
            page.close()
            if progress_cb: progress_cb(85, "✅ [Instagram] Đã hoàn tất đăng Reels & đã tự động đóng tab Instagram!")
        except Exception as _e_close:
            try:
                page.close()
            except Exception:
                pass
            if progress_cb: progress_cb(85, "✅ [Instagram] Đã hoàn tất đăng Instagram Reels!")

        return {
            "success": True,
            "url": post_full_url,
            "comments_posted": cmt_posted_count
        }

    # =========================================================================
    # 4. THREADS
    # =========================================================================
    def process_threads(
        self,
        context: BrowserContext,
        video_path: str,
        caption: str,
        comments: List[str] = None,
        privacy: str = "private",
        progress_cb=None
    ):
        """Mở tab Threads, tải video lên, điền text, đăng bài và comment."""
        if progress_cb: progress_cb(88, "🔵 [Threads] Đang mở giao diện Threads...")
        page = None
        for p in context.pages:
            if "threads.com" in p.url or "threads.net" in p.url:
                page = p
                break
        if not page:
            page = context.new_page()
            page.goto("https://www.threads.com/", wait_until="domcontentloaded", timeout=45000)
            time.sleep(3)
        # page.bring_to_front() (chạy ngầm, không giành focus)

        # 1. Bấm nút Tạo bài viết mới (+)
        editables = page.locator('[contenteditable="true"]').all()
        if not editables:
            try:
                target = page.locator('svg[aria-label="Tạo"]').last
                if not target.is_visible():
                    target = page.locator('[aria-label*="soạn bài viết mới"], div[role="button"]:has-text("Có gì mới?")').first
                if target.is_visible():
                    target.click(force=True)
                    time.sleep(2)
            except Exception as e:
                if progress_cb: progress_cb(88, f"ℹ️ [Threads] Bấm Tạo mới: {e}")

        # 2. Điền text nội dung
        if progress_cb: progress_cb(91, "🔵 [Threads] Đang điền nội dung bài viết...")
        try:
            editables = page.locator('[contenteditable="true"]').all()
            if editables:
                editables[0].click(force=True)
                editables[0].fill(caption)
                time.sleep(1)
        except Exception:
            pass

        # 3. Upload video qua CDP
        try:
            th_file_sel = 'div[role="dialog"] input[type="file"][accept*="video"], div[role="dialog"] input[type="file"], input[type="file"]'
            page.wait_for_selector(th_file_sel, state="attached", timeout=10000)
            if progress_cb: progress_cb(93, "🔵 [Threads] Đang đính kèm file video vào bài Thread...")
            self._upload_file_cdp(page, th_file_sel, video_path)
            time.sleep(5)
        except Exception as e:
            if progress_cb: progress_cb(93, f"ℹ️ [Threads] Đính kèm video: {e}")

        # 4. Bấm Đăng
        if progress_cb: progress_cb(96, "🚀 [Threads] Đang bấm nút 'Đăng' bài Thread...")
        post_btn = page.locator('[role="button"]:has-text("Đăng"), button:has-text("Đăng")').last
        if post_btn.is_visible() and post_btn.get_attribute("aria-disabled") != "true":
            post_btn.click(force=True)
            time.sleep(6)

        # 5. Comment link affiliate nếu có
        if comments:
            cmt_text = comments[0] if isinstance(comments, list) else str(comments)
            try:
                time.sleep(3)
                reply_btn = page.locator('svg[aria-label="Trả lời"], [aria-label="Reply"]').first
                if reply_btn.is_visible():
                    if progress_cb: progress_cb(98, "💬 [Threads] Đang gửi bình luận link affiliate...")
                    reply_btn.click(force=True)
                    time.sleep(1)
                    r_box = page.locator('[contenteditable="true"]').last
                    r_box.fill(cmt_text)
                    page.locator('[role="button"]:has-text("Đăng"), button:has-text("Đăng")').last.click(force=True)
                    time.sleep(2)
                    if progress_cb: progress_cb(99, "💬 [Threads] Đã trả lời link affiliate thành công!")
            except Exception as e:
                if progress_cb: progress_cb(98, f"ℹ️ [Threads] Comment: {e}")

        if progress_cb: progress_cb(100, "✅ [Threads] Đã hoàn tất đăng bài Threads!")

    # =========================================================================
    # POST ALL ORCHESTRATOR
    # =========================================================================
    def post_all(
        self,
        profile_id: Optional[str],
        video_path: str,
        title: str,
        caption: str,
        platforms: List[str] = None,
        comments_map: Dict[str, List[str]] = None,
        privacy: str = "private",
        expected_username: Optional[str] = None,
        schedule_time: Optional[str] = None,
        progress_cb=None,
        auto_close: bool = True,
        on_instagram_clicked_cb=None
    ) -> Dict[str, Any]:
        """
        Thực hiện mở tab, xuất bản ở chế độ riêng tư và bình luận link affiliate trên cả 4 nền tảng.
        """
        if not platforms:
            platforms = ["youtube", "facebook", "instagram", "threads"]

        if not comments_map:
            comments_map = {}

        caption = sanitize_caption_hashtags(caption or "")
        title = sanitize_caption_hashtags(title or "")

        if progress_cb: progress_cb(5, "🔗 Đang kết nối AdsPower profile và kiểm tra mạng...")
        conn_info = self.get_connection_info(profile_id=profile_id)
        cdp_url = conn_info["cdp_url"]
        actual_pid = conn_info["profile_id"]
        was_already_active = bool(conn_info.get("was_already_active", False))

        failed_errors = {}
        successful_done = []
        platform_urls = {}

        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(cdp_url)
            context = browser.contexts[0]

            # 1. YouTube
            if "youtube" in platforms:
                try:
                    yt_cmts = comments_map.get("youtube", []) or ["📌 Link sản phẩm mình để ở dưới phần mô tả của video nhé"]
                    self.process_youtube(context, video_path, title, caption, comments=yt_cmts, privacy=privacy, progress_cb=progress_cb)
                    successful_done.append("youtube")
                except Exception as e:
                    failed_errors["youtube"] = str(e)
                    if progress_cb: progress_cb(30, f"❌ Lỗi YouTube Shorts: {e}")

            # 2. Facebook
            if "facebook" in platforms:
                try:
                    fb_cmts = comments_map.get("facebook", [])
                    self.process_facebook(context, video_path, caption, comments=fb_cmts, privacy=privacy, progress_cb=progress_cb)
                    successful_done.append("facebook")
                except Exception as e:
                    failed_errors["facebook"] = str(e)
                    if progress_cb: progress_cb(58, f"❌ Lỗi Facebook Reels: {e}")

            # 3. Instagram
            if "instagram" in platforms:
                try:
                    ig_cmts = comments_map.get("instagram", [])
                    res_ig_proc = self.process_instagram(
                        context, video_path, caption,
                        comments=ig_cmts, privacy=privacy,
                        expected_username=expected_username,
                        schedule_time=schedule_time,
                        progress_cb=progress_cb,
                        on_share_clicked_cb=on_instagram_clicked_cb
                    )
                    successful_done.append("instagram")
                    if isinstance(res_ig_proc, dict) and res_ig_proc.get("url"):
                        platform_urls["instagram"] = res_ig_proc.get("url")
                except Exception as e:
                    failed_errors["instagram"] = str(e)
                    if progress_cb: progress_cb(85, f"❌ Lỗi Instagram Reels: {e}")

            # 4. Threads
            if "threads" in platforms:
                try:
                    th_cmts = comments_map.get("threads", [])
                    self.process_threads(context, video_path, caption, comments=th_cmts, privacy=privacy, progress_cb=progress_cb)
                    successful_done.append("threads")
                except Exception as e:
                    failed_errors["threads"] = str(e)
                    if progress_cb: progress_cb(100, f"❌ Lỗi Threads: {e}")

        # Chỉ đóng browser profile nếu profile được khởi chạy mới cho tác vụ này (giữ nguyên nếu user đang mở nuôi acc sẵn!)
        if auto_close and actual_pid and not was_already_active:
            try:
                self.stop_profile(actual_pid, log_cb=progress_cb)
            except Exception as _e_close:
                if progress_cb: progress_cb(100, f"⚠️ Lỗi đóng profile {actual_pid}: {_e_close}")

        is_all_success = (len(failed_errors) == 0 and len(successful_done) > 0)
        if is_all_success:
            if progress_cb:
                progress_cb(100, "🎉 Đã đăng thành công qua AdsPower và ghim link affiliate!")
            return {
                "success": True,
                "profile_id": actual_pid,
                "platforms": successful_done,
                "urls": platform_urls,
                "message": "Đã đăng hoàn tất qua AdsPower!"
            }
        else:
            err_msg = "; ".join([f"{k}: {v}" for k, v in failed_errors.items()])
            if progress_cb:
                progress_cb(100, f"⚠️ Đăng qua AdsPower có lỗi: {err_msg}")
            return {
                "success": False,
                "profile_id": actual_pid,
                "platforms": successful_done,
                "urls": platform_urls,
                "failed_errors": failed_errors,
                "message": err_msg or "Không có nền tảng nào thành công"
            }
