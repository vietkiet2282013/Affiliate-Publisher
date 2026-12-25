# -*- coding: utf-8 -*-
"""
Module tự động hóa chuẩn bị và đăng video lên cả 4 nền tảng (Facebook, Instagram, Threads, YouTube)
thông qua trình duyệt AdsPower và Playwright CDP.
Hỗ trợ đăng ở chế độ riêng tư (Private/Unlisted) và tự động comment link affiliate ngay sau khi đăng.
"""

import os
import re
import sys
import time
import json
import requests
from typing import Optional, Dict, Any, List
from playwright.sync_api import sync_playwright, BrowserContext, Page

try:
    from hashtag_utils import sanitize_caption_hashtags, to_clean_hashtag, strip_comment_cta_phrases
except ImportError:
    try:
        from .hashtag_utils import sanitize_caption_hashtags, to_clean_hashtag, strip_comment_cta_phrases
    except ImportError:
        def sanitize_caption_hashtags(text: str) -> str:
            return text
        def to_clean_hashtag(text: str, keep_case: bool = True) -> str:
            return text
        def strip_comment_cta_phrases(text: str) -> str:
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
                'đang xử lý',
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

                const uploadingMatch = uploadingPhrases.some(p => lowTxt.includes(p))
                    || !!d.querySelector('[role="progressbar"], svg[aria-label*="Đang tải" i], svg[aria-label*="Loading" i]');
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
                if ((confirmMatch || postHref || (hasDoneBtn && !hasComposer)) && !uploadingMatch) {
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


_IG_SHORTCODE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def _extract_ig_shortcode(url: str) -> str:
    """Trích xuất shortcode từ URL dạng /reel/<CODE>/ hoặc /p/<CODE>/."""
    if not url:
        return ""
    m = re.search(r"/(?:reel|reels|p)/([A-Za-z0-9_-]+)", str(url))
    return m.group(1) if m else ""


def _ig_shortcode_to_pk(shortcode: str) -> str:
    """Chuyển đổi Instagram shortcode (base64 URL-safe) sang numeric media_pk chuẩn xác."""
    sc = (shortcode or "").strip()
    if not sc:
        return ""
    n = 0
    for ch in sc:
        idx = _IG_SHORTCODE_ALPHABET.find(ch)
        if idx < 0:
            return ""
        n = n * 64 + idx
    return str(n)


def _ig_fetch_media_info_playwright(page, media_pk: str) -> Dict[str, Any]:
    """Đọc metadata + caption hiện tại trên server Instagram cho media_pk qua phiên đã đăng nhập."""
    try:
        res = page.evaluate(
            """async (pk) => {
                try {
                    const claim = sessionStorage.getItem('www-claim-v2') || '0';
                    const r = await fetch(`/api/v1/media/${encodeURIComponent(pk)}/info/`, {
                        credentials: 'include',
                        headers: {
                            'x-ig-app-id': '936619743392459',
                            'x-ig-www-claim': claim,
                            'x-requested-with': 'XMLHttpRequest'
                        }
                    });
                    if (!r.ok) return { ok: false, status: r.status };
                    const j = await r.json();
                    const it = (j && Array.isArray(j.items) && j.items[0]) ? j.items[0] : {};
                    const capTxt = (it.caption && typeof it.caption.text === 'string') ? it.caption.text : '';
                    return {
                        ok: true,
                        status: r.status,
                        pk: String(it.pk || pk),
                        code: String(it.code || ''),
                        taken_at: Number(it.taken_at || 0),
                        caption_text: capTxt
                    };
                } catch (e) {
                    return { ok: false, error: String(e && e.message || e) };
                }
            }""",
            str(media_pk),
        )
        return res if isinstance(res, dict) else {"ok": False}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _ig_edit_media_caption_playwright(page, media_pk: str, caption_text: str) -> Dict[str, Any]:
    """Cập nhật bù caption trực tiếp qua endpoint /api/v1/media/{pk}/edit_media/ chuẩn PolarisInstapi (JSON + jazoest) và xác minh lại."""
    try:
        res = page.evaluate(
            """async ({ pk, caption }) => {
                try {
                    const csrftoken = (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || '';
                    let jSum = 0;
                    for (let i = 0; i < csrftoken.length; i++) jSum += csrftoken.charCodeAt(i);
                    const jazoest = '2' + String(jSum);
                    const claim = sessionStorage.getItem('www-claim-v2') || '0';
                    const r = await fetch(`/api/v1/media/${encodeURIComponent(pk)}/edit_media/`, {
                        method: 'POST',
                        credentials: 'include',
                        headers: {
                            'content-type': 'application/json',
                            'x-csrftoken': csrftoken,
                            'x-ig-app-id': '936619743392459',
                            'x-ig-www-claim': claim,
                            'x-asbd-id': '129477',
                            'x-requested-with': 'XMLHttpRequest'
                        },
                        body: JSON.stringify({
                            caption_text: caption,
                            jazoest: jazoest
                        })
                    });
                    const rawText = await r.text();
                    let savedText = '';
                    try {
                        const j = JSON.parse(rawText);
                        savedText = (j && j.media && j.media.caption && typeof j.media.caption.text === 'string')
                            ? j.media.caption.text : '';
                    } catch (_) {}
                    // Xác minh lại từ /info/ để chắc chắn server đã lưu
                    if (r.ok && !savedText) {
                        try {
                            const r2 = await fetch(`/api/v1/media/${encodeURIComponent(pk)}/info/`, {
                                credentials: 'include',
                                headers: {
                                    'x-ig-app-id': '936619743392459',
                                    'x-ig-www-claim': claim,
                                    'x-requested-with': 'XMLHttpRequest'
                                }
                            });
                            if (r2.ok) {
                                const j2 = await r2.json();
                                const it2 = (j2 && Array.isArray(j2.items) && j2.items[0]) ? j2.items[0] : {};
                                savedText = (it2.caption && typeof it2.caption.text === 'string') ? it2.caption.text : '';
                            }
                        } catch (_) {}
                    }
                    return {
                        ok: r.ok && savedText.trim().length > 0,
                        status: r.status,
                        saved_len: savedText.trim().length,
                        saved_preview: savedText.slice(0, 80),
                        body_preview: rawText.slice(0, 200)
                    };
                } catch (e) {
                    return { ok: false, error: String(e && e.message || e) };
                }
            }""",
            {"pk": str(media_pk), "caption": caption_text},
        )
        return res if isinstance(res, dict) else {"ok": False}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _is_ig_caption_present(existing_caption: str, target_caption: str) -> bool:
    """Kiểm tra caption trên server đã khớp với caption cần đăng chưa."""
    ex = re.sub(r"\s+", " ", (existing_caption or "").strip()).lower()
    tg = re.sub(r"\s+", " ", (target_caption or "").strip()).lower()
    if not tg:
        return True
    if not ex:
        return False
    probe = tg[: min(20, len(tg))]
    return (probe in ex) or (len(ex) >= max(10, int(len(tg) * 0.5)))


def _safe_close_instagram_page(context: BrowserContext, page: Page, progress_cb=None, label: str = "Instagram") -> bool:
    """Chỉ đóng tab Instagram khi chắc chắn đã đăng xong 100%, không còn loading/uploading và không phải tab cuối cùng."""
    try:
        time.sleep(2.0)
        final_state = _probe_instagram_share_state(page)
        if final_state.get("isUploading") or final_state.get("hasComposer"):
            if progress_cb:
                progress_cb(85, f"⚠️ [{label}] Phát hiện tab vẫn đang tải/loading → giữ nguyên tab, KHÔNG đóng!")
            return False
        if len(context.pages) > 1:
            page.close()
            if progress_cb:
                progress_cb(85, f"✅ [{label}] Đã xác nhận đăng xong 100% → đã tự động đóng tab {label}!")
            return True
        if progress_cb:
            progress_cb(85, f"✅ [{label}] Đã hoàn tất đăng 100% (giữ lại tab cuối để profile AdsPower không bị tắt)!")
        return False
    except Exception:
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

    def _upload_file_cdp(self, page: Page, selector: str, file_path):
        """Upload 1 hoặc nhiều file trực tiếp qua CDP DOM.setFileInputFiles (không giới hạn 50MB)."""
        if isinstance(file_path, (list, tuple)):
            abs_paths = [os.path.abspath(p) for p in file_path if p and os.path.exists(p)]
        else:
            abs_paths = [os.path.abspath(file_path)] if file_path and os.path.exists(file_path) else []
        if not abs_paths:
            raise FileNotFoundError(f"Không tìm thấy file để upload: {file_path}")

        cdp = page.context.new_cdp_session(page)
        # Bật Focus Emulation & Active Lifecycle để Chromium TUYỆT ĐỐI không đóng băng tab ngầm sau khi nạp video!
        try:
            cdp.send("Emulation.setFocusEmulationEnabled", {"enabled": True})
        except Exception:
            pass
        try:
            cdp.send("Page.setWebLifecycleState", {"state": "active"})
        except Exception:
            pass
        try:
            page.bring_to_front()
        except Exception:
            pass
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

        cdp.send("DOM.setFileInputFiles", {"files": abs_paths, "nodeId": node_id})

    def _human_type(self, page: Page, text: str, shift_enter_newlines: bool = False):
        """Gõ văn bản từng ký tự với nhịp độ tự nhiên giống người thật (hỗ trợ 100% tiếng Việt có dấu & emoji)."""
        import random as _rnd
        raw = str(text or "")
        if not raw:
            return
        lines = raw.splitlines()
        for li, line_str in enumerate(lines):
            i = 0
            n = len(line_str)
            while i < n:
                # Nếu gặp link URL (http/https), gõ nhanh hơn nhẹ như dán/gõ quen tay nhưng vẫn tự nhiên
                if line_str[i:i+4].lower() == "http":
                    m_url = re.match(r"https?://\S+", line_str[i:])
                    if m_url:
                        u_tok = m_url.group(0)
                        for ch in u_tok:
                            page.keyboard.insert_text(ch)
                            time.sleep(_rnd.uniform(0.012, 0.028))
                        i += len(u_tok)
                        continue
                ch = line_str[i]
                page.keyboard.insert_text(ch)
                if ch in ".!?,;:":
                    time.sleep(_rnd.uniform(0.075, 0.16))
                elif ch == " ":
                    time.sleep(_rnd.uniform(0.035, 0.085))
                else:
                    time.sleep(_rnd.uniform(0.024, 0.062))
                i += 1
            if li < len(lines) - 1:
                if shift_enter_newlines:
                    page.keyboard.press("Shift+Enter")
                else:
                    page.keyboard.press("Enter")
                time.sleep(_rnd.uniform(0.09, 0.18))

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
        progress_cb=None,
        tags: List[str] = None,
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

        # Điền tiêu đề & mô tả (kèm link affiliate trong mô tả và đầy đủ hashtag/tags như đăng qua API)
        if progress_cb: progress_cb(20, "🔴 [YouTube] Đang điền tiêu đề, mô tả & hashtag chuẩn SEO...")
        try:
            yt_title = (title or "").strip()
            if "#shorts" not in yt_title.lower():
                yt_title = f"{yt_title} #Shorts".strip()
            yt_title = sanitize_caption_hashtags(yt_title)[:100]
            title_boxes = page.locator('#textbox[contenteditable="true"]').all()
            if title_boxes:
                title_boxes[0].click(force=True)
                time.sleep(0.25)
                try:
                    page.keyboard.press("ControlOrMeta+a")
                    page.keyboard.press("Backspace")
                except Exception:
                    pass
                self._human_type(page, yt_title)
            if len(title_boxes) > 1:
                title_boxes[1].click(force=True)
                time.sleep(0.25)
                try:
                    page.keyboard.press("ControlOrMeta+a")
                    page.keyboard.press("Backspace")
                except Exception:
                    pass
                full_desc = (description or "").strip()
                if comments and "shopee.vn" not in full_desc.lower() and "s.shopee.vn" not in full_desc.lower():
                    full_desc += "\n\n🛒 MUA SẢN PHẨM CHÍNH HÃNG TẠI ĐÂY:\n\n" + "\n\n".join(comments)
                if tags and len(re.findall(r'#[\w\u0080-\uffff]+', full_desc)) < 3:
                    existing_low = full_desc.lower()
                    extra_ht = []
                    for _tg in tags:
                        _tg_clean = re.sub(r'[\s\W]+', '', str(_tg or ''), flags=re.UNICODE).strip()
                        if _tg_clean and f"#{_tg_clean.lower()}" not in existing_low:
                            extra_ht.append(f"#{_tg_clean}")
                            existing_low += f" #{_tg_clean.lower()}"
                        if len(extra_ht) >= 5:
                            break
                    if extra_ht:
                        full_desc += "\n\n" + " ".join(extra_ht)
                if "#shorts" not in full_desc.lower():
                    full_desc += "\n\n#Shorts"
                full_desc = sanitize_caption_hashtags(full_desc)
                self._human_type(page, full_desc)
        except Exception as e:
            if progress_cb: progress_cb(20, f"ℹ️ [YouTube] Tiêu đề: {e}")

        # Chọn "Không dành cho trẻ em"
        try:
            r = page.locator('tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]').first
            r.evaluate('el => el.click()')
            time.sleep(1)
        except Exception:
            pass

        # Mở "Hiện thêm" (Show more) và điền đầy đủ Thẻ (Tags) giống như đăng qua API
        if tags:
            try:
                clean_yt_tags = []
                seen_yt_t = set()
                for _tg in tags:
                    _t = str(_tg or "").replace("#", "").strip()
                    if _t and _t.lower() not in seen_yt_t:
                        seen_yt_t.add(_t.lower())
                        clean_yt_tags.append(_t)
                if clean_yt_tags:
                    show_more = page.locator('#toggle-button, ytcp-button#toggle-button').first
                    if show_more.count() > 0:
                        show_more.scroll_into_view_if_needed(timeout=3000)
                        show_more.click(force=True, timeout=3000)
                        time.sleep(1.0)
                    tags_inp = page.locator('ytcp-form-input-container#tags-container input#text-input, #tags-container input, input[aria-label*="Thẻ" i], input[aria-label*="Tags" i]').first
                    if tags_inp.count() > 0:
                        tags_inp.scroll_into_view_if_needed(timeout=3000)
                        tags_inp.click(force=True, timeout=3000)
                        tags_str = ", ".join(clean_yt_tags[:15])
                        tags_inp.fill(tags_str)
                        tags_inp.press("Enter")
                        time.sleep(0.8)
                        if progress_cb: progress_cb(21, f"🏷️ [YouTube] Đã điền {len(clean_yt_tags[:15])} thẻ Tags: {tags_str[:60]}...")
            except Exception as e_tags:
                if progress_cb: progress_cb(21, f"ℹ️ [YouTube] Tags: {e_tags}")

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
            # Xử lý popup "Chúng tôi vẫn đang kiểm tra nội dung của bạn" -> tự động bấm "Vẫn xuất bản" / "Publish anyway"
            publish_anyway_clicked = False
            for _pa_i in range(10):
                time.sleep(1.0)
                try:
                    pa_loc = page.locator(
                        'ytcp-button:has-text("Vẫn xuất bản"), '
                        'button:has-text("Vẫn xuất bản"), '
                        '[role="button"]:has-text("Vẫn xuất bản"), '
                        'ytcp-button:has-text("Publish anyway"), '
                        'button:has-text("Publish anyway"), '
                        '[role="button"]:has-text("Publish anyway")'
                    ).first
                    if pa_loc.count() > 0 and pa_loc.is_visible():
                        pa_loc.click(force=True, timeout=3000)
                        publish_anyway_clicked = True
                        if progress_cb: progress_cb(27, "✅ [YouTube] Đã bấm 'Vẫn xuất bản' trên popup kiểm tra nội dung!")
                        time.sleep(3.5)
                        break
                except Exception:
                    pass
                try:
                    js_pa = page.evaluate("""() => {
                        const els = Array.from(document.querySelectorAll('ytcp-button, button, [role="button"]'));
                        for (const el of els) {
                            const r = el.getBoundingClientRect();
                            if (r.width <= 0 || r.height <= 0) continue;
                            const t = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                            if (t === 'vẫn xuất bản' || t === 'publish anyway') {
                                el.click();
                                return true;
                            }
                        }
                        return false;
                    }""")
                    if js_pa:
                        publish_anyway_clicked = True
                        if progress_cb: progress_cb(27, "✅ [YouTube] Đã bấm 'Vẫn xuất bản' (JS) trên popup kiểm tra nội dung!")
                        time.sleep(3.5)
                        break
                except Exception:
                    pass
                # Nếu popup xác nhận chia sẻ video đã mở rồi thì không cần chờ thêm popup kiểm tra nữa
                try:
                    if page.locator('ytcp-video-share-dialog').first.is_visible():
                        break
                except Exception:
                    pass
            if not publish_anyway_clicked:
                time.sleep(1.5)
        else:
            raise RuntimeError("Không tìm thấy nút Xuất bản/Lưu (#done-button) trên YouTube Studio!")

        # Lấy lại URL video từ popup xác nhận sau khi Xuất bản nếu bước trước chưa lấy được
        if not video_url:
            try:
                for l in page.locator('ytcp-video-share-dialog a[href*="youtu.be"], ytcp-video-share-dialog a[href*="youtube.com/shorts"], a[href*="youtu.be/"], a[href*="youtube.com/shorts/"]').all():
                    href = l.get_attribute("href")
                    if href and ("youtu.be/" in href or "/shorts/" in href):
                        video_url = href
                        break
            except Exception:
                pass

        # Đóng popup nếu có
        close_btn = page.locator('#close-button').first
        if close_btn.is_visible():
            close_btn.click(force=True)
            time.sleep(2)

        # Tự động vào video vừa đăng để comment hướng dẫn xem link ở phần mô tả (CHỈ comment khi kênh KHÔNG bật 'Bỏ Shopee')
        skip_yt_cmt = (
            isinstance(comments, list)
            and any(str(c).strip() == "__NO_YT_COMMENT__" for c in comments)
        )
        yt_guide_cmt = "📌 Link sản phẩm mình để ở dưới phần mô tả của video nhé"
        if video_url and not skip_yt_cmt:
            m_vid = re.search(r"(?:youtu\.be/|youtube\.com/shorts/|v=)([A-Za-z0-9_-]{8,15})", str(video_url))
            yt_vid_id = m_vid.group(1) if m_vid else ""
            if yt_vid_id:
                watch_url = f"https://www.youtube.com/watch?v={yt_vid_id}"
                if progress_cb: progress_cb(28, f"💬 [YouTube] Đang mở video vừa đăng ({watch_url}) để bình luận hướng dẫn...")
                try:
                    # Đợi ngắn để YouTube xử lý xong trang xem video rồi mở trang watch
                    time.sleep(6)
                    commented_ok = False
                    for _yt_try in range(4):
                        page.goto(watch_url, wait_until="domcontentloaded", timeout=35000)
                        time.sleep(4)
                        # Cuộn xuống khu vực bình luận để YouTube lazy-load #comments
                        for _sc in range(4):
                            page.evaluate("window.scrollBy(0, 420)")
                            time.sleep(1.2)
                            if page.locator("#simplebox-placeholder, #placeholder-area").count() > 0:
                                break
                        placeholder = page.locator("#simplebox-placeholder, #placeholder-area").first
                        if placeholder.count() > 0 and placeholder.is_visible():
                            placeholder.scroll_into_view_if_needed()
                            placeholder.click(force=True)
                            time.sleep(0.8)
                            cmt_ed = page.locator('#contenteditable-root[contenteditable="true"]').first
                            if cmt_ed.count() > 0 and cmt_ed.is_visible():
                                cmt_ed.click(force=True)
                                time.sleep(0.3)
                                self._human_type(page, yt_guide_cmt)
                                time.sleep(0.8)
                                sub_btn = page.locator('#submit-button button, ytd-button-renderer#submit-button').first
                                if sub_btn.count() > 0 and sub_btn.is_visible():
                                    sub_btn.click(force=True)
                                    time.sleep(3.5)
                                    commented_ok = True
                                    if progress_cb: progress_cb(29, f"✅ 💬 [YouTube] Đã bình luận vào video vừa đăng: '{yt_guide_cmt}'")
                                    break
                        time.sleep(5)
                    if not commented_ok:
                        if progress_cb: progress_cb(29, f"⚠️ [YouTube] Video đã đăng ({video_url}) nhưng chưa thấy khung bình luận sẵn sàng sau 4 lần thử.")
                except Exception as _e_yt_cmt:
                    if progress_cb: progress_cb(29, f"⚠️ [YouTube] Lỗi khi bình luận vào video vừa đăng: {_e_yt_cmt}")

        if progress_cb: progress_cb(30, f"✅ [YouTube] Đã hoàn tất đăng YouTube Shorts! Link: {video_url or 'YouTube Studio'}")
        return {"success": True, "url": video_url or ""}

    def process_facebook_photo_post(
        self,
        context: BrowserContext,
        image_paths: List[str],
        caption: str,
        comments: List[str] = None,
        progress_cb=None
    ):
        """Đăng bài viết đa ảnh lên Facebook Feed qua AdsPower (giữ nguyên tab sau khi đăng)."""
        if progress_cb: progress_cb(35, f"🟢 [Facebook Photo] Đang mở Facebook Feed để đăng {len(image_paths)} ảnh...")
        page = context.new_page()
        page.on("dialog", lambda d: d.accept())
        page.goto("https://www.facebook.com/", wait_until="domcontentloaded", timeout=45000)
        time.sleep(4)

        # Mở khung tạo bài viết ảnh
        opened = page.evaluate('''() => {
            const btns = Array.from(document.querySelectorAll('[role="button"], button, span'));
            const photoBtn = btns.find(b => {
                const t = (b.innerText || '').trim().toLowerCase();
                return t === 'ảnh/video' || t === 'photo/video' || t.includes('bạn đang nghĩ gì') || t.includes("what's on your mind");
            });
            if (photoBtn) { photoBtn.click(); return true; }
            return false;
        }''')
        time.sleep(3)

        # Nạp toàn bộ danh sách ảnh qua CDP
        fb_file_sel = 'div[role="dialog"] input[type="file"][accept*="image"], div[role="dialog"] input[type="file"], input[type="file"][accept*="image"]'
        page.wait_for_selector(fb_file_sel, state="attached", timeout=25000)
        self._upload_file_cdp(page, fb_file_sel, image_paths)
        if progress_cb: progress_cb(48, f"🟢 [Facebook Photo] Đã nạp {len(image_paths)} ảnh, đang điền caption...")
        time.sleep(3.5)

        full_fb_caption = (caption or "").strip()
        full_fb_caption = re.sub(r"https?://(?:s\.)?shopee\.vn/\S+", "", full_fb_caption, flags=re.IGNORECASE).strip()
        full_fb_caption = strip_comment_cta_phrases(full_fb_caption)
        full_fb_caption = sanitize_caption_hashtags(full_fb_caption)

        for sel in [
            'div[role="dialog"] div[role="textbox"][contenteditable="true"]',
            'div[aria-label*="bạn đang nghĩ gì"][contenteditable="true"]',
            'div[aria-label*="What\'s on your mind"][contenteditable="true"]',
            'div[role="textbox"][contenteditable="true"]',
        ]:
            box = page.locator(sel).first
            if box.is_visible():
                try:
                    box.click(force=True)
                    time.sleep(0.3)
                    self._human_type(page, full_fb_caption)
                    break
                except Exception:
                    pass
        time.sleep(2)

        # Bấm nút Đăng / Post
        clicked_post = page.evaluate('''() => {
            const dlg = document.querySelector('div[role="dialog"]') || document;
            const btns = Array.from(dlg.querySelectorAll('div[role="button"], button'));
            const postBtn = btns.find(b => {
                const t = (b.innerText || '').trim().toLowerCase();
                const ar = (b.getAttribute('aria-label') || '').trim().toLowerCase();
                return (t === 'đăng' || t === 'post' || ar === 'đăng' || ar === 'post') && b.getAttribute('aria-disabled') !== 'true';
            });
            if (postBtn) { postBtn.click(); return true; }
            return false;
        }''')
        if not clicked_post:
            raise RuntimeError("Không bấm được nút 'Đăng' trên Facebook Feed (đã giữ nguyên tab để kiểm tra).")
        time.sleep(6)
        if progress_cb: progress_cb(58, f"✅ [Facebook Photo] Đã đăng bài {len(image_paths)} ảnh lên Facebook!")

    # =========================================================================
    # 2. FACEBOOK REELS / PHOTO POST
    # =========================================================================
    def process_facebook(
        self,
        context: BrowserContext,
        video_path: str,
        caption: str,
        comments: List[str] = None,
        privacy: str = "public",
        progress_cb=None,
        media_paths: Optional[List[str]] = None,
        title: str = "",
        tags: List[str] = None,
    ):
        """Mở tab Facebook Reels (nếu là video) hoặc Facebook Feed (nếu là bộ ảnh)."""
        all_files = [p for p in (media_paths or []) if p and os.path.exists(p)] or ([video_path] if video_path else [])
        if all_files and all(os.path.splitext(p)[1].lower() in (".jpg", ".jpeg", ".png", ".webp") for p in all_files):
            return self.process_facebook_photo_post(context, all_files, caption, comments=comments, progress_cb=progress_cb)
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

        # LỚP 1: Gắn Network listener NGAY TRƯỚC KHI UPLOAD VIDEO để bắt video_id từ rupload.facebook.com & GraphQL của Meta!
        captured_upload_video_ids: List[str] = []
        captured_publish_reel_ids: List[str] = []
        _fb_publish_phase = {"started": False}
        _reel_id_patterns = (
            re.compile(r'"(?:video_id|reel_id)"\s*:\s*"?(\d{10,20})"?'),
            re.compile(r'\\/reel\\/(\d{10,20})'),
            re.compile(r'"short_form_video_context"[^\}]{0,300}"video"\s*:\s*\{[^\}]{0,120}"id"\s*:\s*"(\d{10,20})"'),
            re.compile(r'"media"\s*:\s*\{[^\}]{0,120}"id"\s*:\s*"(\d{10,20})"'),
            re.compile(r'"story_fbid"\s*:\s*"?(\d{10,20})"?'),
        )

        def _on_fb_network_response(resp):
            try:
                u_low = (resp.url or "").lower()
                if "facebook.com" not in u_low:
                    return
                is_upload_ep = ("rupload.facebook.com" in u_low) or ("upload.facebook.com" in u_low)
                is_gql_ep = any(h in u_low for h in ("graphql", "reel", "video", "composer", "publish"))
                if not (is_upload_ep or is_gql_ep):
                    return
                if resp.request.method != "POST":
                    return
                txt = resp.text()
                if not txt or len(txt) > 1_500_000:
                    return
                txt_low = txt.lower()
                # Khi đang upload video: bắt thẳng video_id từ rupload / GraphQL
                if is_upload_ep or "video_id" in txt_low or "reel_id" in txt_low or "short_form" in txt_low or "story_fbid" in txt_low:
                    for pat in _reel_id_patterns:
                        for m_id in pat.findall(txt):
                            rid = str(m_id).strip()
                            if not rid:
                                continue
                            if _fb_publish_phase["started"]:
                                if rid not in captured_publish_reel_ids:
                                    captured_publish_reel_ids.append(rid)
                            else:
                                if rid not in captured_upload_video_ids:
                                    captured_upload_video_ids.append(rid)
            except Exception:
                pass

        page.on("response", _on_fb_network_response)

        # 1. Upload video qua CDP (chờ input file xuất hiện trên trang)
        if progress_cb: progress_cb(42, "🟢 [Facebook] Đang tải file video lên Reels...")
        try:
            page.wait_for_selector('input[type="file"]', state="attached", timeout=25000)
            self._upload_file_cdp(page, 'input[type="file"]', video_path)
            time.sleep(4)
        except Exception as e:
            try:
                page.remove_listener("response", _on_fb_network_response)
            except Exception:
                pass
            raise RuntimeError(f"Không thể đưa file video vào khung Facebook Reels: {e}")

        # QUAN TRỌNG: Trên Facebook Reels phải hiển thị TIÊU ĐỀ VIDEO + HASHTAG (giống hệt Facebook Reels API),
        # KHÔNG dùng đoạn Caption/Mô tả dài dòng và TUYỆT ĐỐI KHÔNG chứa link Shopee hay câu CTA bình luận!
        clean_title_fb = re.sub(r"https?://(?:s\.)?shopee\.vn/\S+", "", str(title or ""), flags=re.IGNORECASE).strip()
        clean_title_fb = strip_comment_cta_phrases(clean_title_fb)
        clean_title_fb = re.sub(r"#[\w\u0080-\uffff]+", "", clean_title_fb).strip()
        if not clean_title_fb and caption:
            c_first = strip_comment_cta_phrases(str(caption or "")).strip().split("\n")[0].strip()
            clean_title_fb = re.sub(r"#[\w\u0080-\uffff]+", "", c_first).strip()

        # Gom hashtag chuẩn từ caption + title (fallback từ tags nếu chưa có hashtag)
        raw_tags_found = re.findall(r"#[\w\u0080-\uffff]+", f"{caption or ''} {title or ''}")
        clean_tag_list: List[str] = []
        seen_t = set()
        for rt in raw_tags_found:
            ct = to_clean_hashtag(rt, keep_case=False)
            if ct and ct != "shopeehaul" and ct not in seen_t:
                seen_t.add(ct)
                clean_tag_list.append(f"#{ct}")
        if not clean_tag_list and tags:
            for tg in (tags if isinstance(tags, list) else []):
                ct = to_clean_hashtag(str(tg), keep_case=False)
                if ct and ct != "shopeehaul" and ct not in seen_t:
                    seen_t.add(ct)
                    clean_tag_list.append(f"#{ct}")
                if len(clean_tag_list) >= 6:
                    break
        hashtag_str_fb = " ".join(clean_tag_list[:6])
        full_fb_caption = f"{clean_title_fb}\n\n{hashtag_str_fb}".strip() if (clean_title_fb and hashtag_str_fb) else (clean_title_fb or hashtag_str_fb)
        full_fb_caption = re.sub(r"https?://(?:s\.)?shopee\.vn/\S+", "", full_fb_caption, flags=re.IGNORECASE).strip()
        full_fb_caption = strip_comment_cta_phrases(full_fb_caption)
        full_fb_caption = sanitize_caption_hashtags(full_fb_caption)

        # Helper trích xuất link affiliate Shopee ĐẦU TIÊN và TÊN SẢN PHẨM THẬT (ưu tiên từ CSV, tuyệt đối không lấy câu CTA 'Link sản phẩm ở đây nhé')
        def _resolve_first_fb_affiliate_product():
            first_u = ""
            first_name = ""
            url_pat = re.compile(r"https?://(?:s\.shopee\.vn|shopee\.vn|shope\.ee)/[^\s'\"<>]+", re.IGNORECASE)
            generic_cta_markers = (
                "link sản phẩm", "link san pham", "link mua", "link săn", "link san",
                "mua tại đây", "mua tai day", "mua chính hãng", "săn deal", "san deal",
                "mã giảm giá", "ma giam gia", "ở đây nhé", "o day nhe", "ở đây nha",
                "nhận voucher", "link shopee", "link affiliate", "xem ngay", "đặt mua",
            )

            def _is_valid_prod_name(cand: str) -> bool:
                c = str(cand or "").strip()
                if len(c) < 4:
                    return False
                cl = c.lower()
                if any(mk in cl for mk in generic_cta_markers):
                    return False
                if cl.startswith("http"):
                    return False
                return True

            cmt_items = comments if isinstance(comments, list) else ([comments] if comments else [])
            for raw_c in cmt_items:
                txt_c = str(raw_c or "")
                for line in txt_c.splitlines():
                    m_u = url_pat.search(line)
                    if m_u:
                        first_u = m_u.group(0).rstrip(".,;)")
                        before = line[:m_u.start()].strip()
                        before = re.sub(r"^[👉🛒🔗📌✨\-\*\d\.\)\s]+", "", before).strip().rstrip(":-–—").strip()
                        if _is_valid_prod_name(before):
                            first_name = before[:100]
                        break
                if first_u:
                    break

            # Luôn tra cứu CSV trong thư mục video để lấy TÊN SẢN PHẨM THẬT (kể cả khi đã có first_u từ comment)
            if video_path and os.path.exists(video_path):
                v_dir = os.path.dirname(os.path.abspath(video_path))
                try:
                    import csv as _csv
                    csv_files = sorted(
                        [fn for fn in os.listdir(v_dir) if fn.lower().endswith(".csv")],
                        key=lambda fn: (0 if "batchcustomlinks" in fn.lower() else 1, fn.lower()),
                    )
                    fb_cand = ("", "")
                    any_cand = ("", "")
                    matched_name_for_first_u = ""
                    for fn in csv_files:
                        fp = os.path.join(v_dir, fn)
                        with open(fp, "r", encoding="utf-8-sig", errors="replace") as cf:
                            for row in _csv.DictReader(cf):
                                if not isinstance(row, dict):
                                    continue
                                sub1 = str(row.get("Sub_id1") or row.get("sub_id1") or "").strip().lower()
                                link_raw = str(
                                    row.get("Liên kết chuyển đổi")
                                    or row.get("Lien ket chuyen doi")
                                    or row.get("short_link")
                                    or row.get("Liên kết gốc")
                                    or ""
                                ).strip()
                                m_u = url_pat.search(link_raw)
                                if not m_u:
                                    continue
                                u_found = m_u.group(0).rstrip(".,;)")
                                pname = str(row.get("Tên sản phẩm") or row.get("Ten san pham") or row.get("Item Name") or "").strip()[:100]
                                if first_u and u_found.rstrip("/") == first_u.rstrip("/") and _is_valid_prod_name(pname):
                                    matched_name_for_first_u = pname
                                if sub1 in ("facebook", "fb") and not fb_cand[0]:
                                    fb_cand = (u_found, pname)
                                if not any_cand[0]:
                                    any_cand = (u_found, pname)
                        if matched_name_for_first_u or (not first_u and fb_cand[0]):
                            break
                    if not first_u:
                        first_u, csv_pname = fb_cand if fb_cand[0] else any_cand
                        if _is_valid_prod_name(csv_pname):
                            first_name = csv_pname
                    elif matched_name_for_first_u:
                        first_name = matched_name_for_first_u
                    elif not first_name:
                        fallback_csv_name = fb_cand[1] if fb_cand[1] else any_cand[1]
                        if _is_valid_prod_name(fallback_csv_name):
                            first_name = fallback_csv_name
                except Exception:
                    pass
            return first_u, first_name

        def _attach_fb_affiliate_product(aff_url: str, prod_name: str = "") -> bool:
            """Bấm 'Thêm sản phẩm' -> điền link affiliate đầu tiên -> chờ nút 'Lưu' sáng xanh -> bấm 'Lưu'."""
            if not aff_url:
                return False
            try:
                already_done = page.evaluate("""() => {
                    const txt = document.body.innerText || '';
                    return txt.includes('Đã thêm sản phẩm liên kết tiếp thị') || txt.includes('Affiliate product added');
                }""")
                if already_done:
                    return True

                clicked_add = page.evaluate("""() => {
                    const all = Array.from(document.querySelectorAll('span, div'));
                    for (const el of all) {
                        const t = (el.textContent || '').trim();
                        if (t === 'Thêm sản phẩm' || t === 'Add product' || t === 'Add products') {
                            const btn = el.closest('[role="button"], button, a') || el.parentElement;
                            if (btn) {
                                btn.scrollIntoView({ block: 'center' });
                                btn.click();
                                return true;
                            }
                        }
                    }
                    return false;
                }""")
                if not clicked_add:
                    if progress_cb: progress_cb(51, "ℹ️ [Facebook] Không thấy mục 'Thêm sản phẩm' trên trang này, tiếp tục đăng Reels...")
                    return False

                if progress_cb: progress_cb(51, f"🛍️ [Facebook] Đang mở 'Thêm sản phẩm' & gắn link affiliate đầu tiên: {aff_url}")
                time.sleep(2.2)

                # Nếu có bước trung gian (chọn 'Liên kết tiếp thị' trước khi hiện ô URL) thì bấm vào
                has_text_inp = page.evaluate("""() => {
                    return Array.from(document.querySelectorAll('input')).some(i => {
                        const r = i.getBoundingClientRect();
                        const tp = (i.type || '').toLowerCase();
                        return r.width > 120 && r.height > 20 && !['file', 'hidden', 'checkbox', 'radio'].includes(tp);
                    });
                }""")
                if not has_text_inp:
                    page.evaluate("""() => {
                        const els = Array.from(document.querySelectorAll('[role="button"], button, span, div'));
                        for (const el of els) {
                            const t = (el.textContent || '').trim().toLowerCase();
                            if (t === 'liên kết tiếp thị' || t === 'thêm liên kết sản phẩm' || t === 'thêm liên kết' || t.includes('affiliate')) {
                                const btn = el.closest('[role="button"], button') || el;
                                if (btn && btn.getBoundingClientRect().width > 0) { btn.click(); return true; }
                            }
                        }
                        return false;
                    }""")
                    time.sleep(2.0)

                # Focus đúng ô URL (KHÔNG chuyển focus sang nameInp trước khi gõ phím thật!)
                focused_url_inp = page.evaluate("""() => {
                    const inps = Array.from(document.querySelectorAll('input')).filter(i => {
                        const r = i.getBoundingClientRect();
                        const tp = (i.type || '').toLowerCase();
                        return r.width > 100 && r.height > 18 && !['file', 'hidden', 'checkbox', 'radio'].includes(tp);
                    });
                    if (inps.length === 0) return false;
                    const urlInp = inps.find(i => ((i.closest('label')?.innerText || i.parentElement?.innerText || '')).toUpperCase().includes('URL')) || inps[0];
                    urlInp.scrollIntoView({ block: 'center' });
                    urlInp.focus();
                    urlInp.click();
                    return true;
                }""")
                if not focused_url_inp:
                    if progress_cb: progress_cb(52, "⚠️ [Facebook] Không tìm thấy ô nhập URL trong popup Thêm sản phẩm.")
                    return False

                # Gõ URL bằng bàn phím thật + React setter + Tab để Facebook gọi API kiểm tra link Shopee 100%
                try:
                    time.sleep(0.2)
                    page.keyboard.press("ControlOrMeta+a")
                    page.keyboard.press("Backspace")
                    time.sleep(0.1)
                    page.keyboard.insert_text(aff_url)
                    time.sleep(0.15)
                    page.evaluate("""(affUrl) => {
                        const inps = Array.from(document.querySelectorAll('input')).filter(i => {
                            const r = i.getBoundingClientRect();
                            const tp = (i.type || '').toLowerCase();
                            return r.width > 100 && r.height > 18 && !['file', 'hidden', 'checkbox', 'radio'].includes(tp);
                        });
                        if (inps.length > 0) {
                            const urlInp = inps.find(i => ((i.closest('label')?.innerText || i.parentElement?.innerText || '')).toUpperCase().includes('URL')) || inps[0];
                            if ((urlInp.value || '').trim() !== affUrl) {
                                const ns = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                                ns.call(urlInp, affUrl);
                            }
                            urlInp.dispatchEvent(new InputEvent('input', { bubbles: true, data: affUrl, inputType: 'insertText' }));
                            urlInp.dispatchEvent(new Event('change', { bubbles: true }));
                        }
                    }""", aff_url)
                    page.keyboard.press("Tab")
                except Exception:
                    pass

                # Chờ Facebook xác thực link Shopee (tích xanh + thẻ xem trước) và bật nút 'Lưu' xanh trong popup
                # LƯU Ý: KHÔNG giới hạn r.left > 250 vì khi xếp nhiều cửa sổ AdsPower cạnh nhau trên Windows, modal có r.left < 250!
                # BẮT BUỘC dùng click chuột thật (page.mouse.click) + xác nhận popup thực sự đóng rồi mới báo thành công!
                def _is_aff_popup_open():
                    try:
                        return bool(page.evaluate("""() => {
                            const bt = document.body.innerText || '';
                            return bt.includes('Thêm sản phẩm liên kết tiếp thị')
                                || bt.includes('Thêm liên kết sản phẩm')
                                || bt.includes('Add affiliate product')
                                || bt.includes('Add product link');
                        }"""))
                    except Exception:
                        return False

                save_clicked = False
                click_attempt = 0
                for wait_i in range(22):
                    time.sleep(1.0)
                    if not _is_aff_popup_open():
                        if click_attempt > 0:
                            save_clicked = True
                        break

                    if wait_i == 4 and prod_name:
                        page.evaluate("""(pName) => {
                            const inps = Array.from(document.querySelectorAll('input')).filter(i => {
                                const r = i.getBoundingClientRect();
                                const tp = (i.type || '').toLowerCase();
                                return r.width > 100 && r.height > 18 && !['file', 'hidden', 'checkbox', 'radio'].includes(tp);
                            });
                            if (inps.length >= 2 && !(inps[1].value || '').trim()) {
                                const ns = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                                inps[1].focus();
                                ns.call(inps[1], pName);
                                inps[1].dispatchEvent(new InputEvent('input', { bubbles: true, data: pName, inputType: 'insertText' }));
                                inps[1].dispatchEvent(new Event('change', { bubbles: true }));
                            }
                        }""", prod_name[:100])

                    # Tìm nút 'Lưu' đang bật xanh trong popup (scroll vào giữa màn hình trước khi lấy tọa độ!)
                    btn_info = page.evaluate("""() => {
                        const dlgs = Array.from(document.querySelectorAll('div[role="dialog"]')).filter(d => {
                            const dt = d.innerText || '';
                            return dt.includes('Thêm sản phẩm liên kết tiếp thị') || dt.includes('Thêm liên kết sản phẩm') || dt.includes('Tên liên kết') || dt.includes('Add affiliate product') || dt.includes('Add product link');
                        });
                        const scopes = dlgs.length > 0 ? [dlgs[dlgs.length - 1], document] : [document];
                        for (const scope of scopes) {
                            const saveBtns = Array.from(scope.querySelectorAll('[role="button"], button')).filter(b => {
                                const r = b.getBoundingClientRect();
                                if (r.width < 80 || r.height < 22) return false;
                                const t = (b.innerText || b.textContent || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                                const ar = (b.getAttribute('aria-label') || '').trim().toLowerCase();
                                if (!(t === 'lưu' || t === 'save' || ar === 'lưu' || ar === 'save')) return false;
                                if (b.disabled || b.getAttribute('aria-disabled') === 'true') return false;
                                // Tránh nút 'Lưu' ở trạng thái disabled (nền xám hoặc cursor not-allowed)
                                const cs = window.getComputedStyle(b);
                                if (cs.pointerEvents === 'none' || cs.cursor === 'not-allowed') return false;
                                return true;
                            });
                            if (saveBtns.length > 0) {
                                // Ưu tiên nút có nền xanh Facebook (b > r + 30) & chiều rộng lớn nhất (thanh nút Lưu ngang dài ở đáy popup)
                                const scoreBtn = (el) => {
                                    const r = el.getBoundingClientRect();
                                    let blueBonus = 0;
                                    try {
                                        const bg = window.getComputedStyle(el).backgroundColor || '';
                                        const m = bg.match(/rgb\\((\\d+),\\s*(\\d+),\\s*(\\d+)/);
                                        if (m && parseInt(m[3], 10) > parseInt(m[1], 10) + 40) blueBonus = 10000;
                                    } catch (e) {}
                                    return blueBonus + r.width;
                                };
                                saveBtns.sort((a, b) => scoreBtn(b) - scoreBtn(a));
                                const target = saveBtns[0];
                                target.scrollIntoView({ block: 'center', behavior: 'instant' });
                                const r = target.getBoundingClientRect();
                                return {
                                    found: true,
                                    x: Math.round(r.left + r.width / 2),
                                    y: Math.round(r.top + r.height / 2),
                                    w: Math.round(r.width),
                                    h: Math.round(r.height),
                                };
                            }
                        }
                        return { found: false };
                    }""")

                    if btn_info and btn_info.get("found"):
                        click_attempt += 1
                        cx, cy = btn_info["x"], btn_info["y"]
                        if click_attempt % 3 == 1:
                            # Cách 1 (Ưu tiên): Click chuột thật bằng Playwright CDP tại đúng tâm nút Lưu
                            try:
                                page.mouse.move(cx, cy)
                                time.sleep(0.1)
                                page.mouse.click(cx, cy)
                            except Exception:
                                pass
                        elif click_attempt % 3 == 2:
                            # Cách 2: Playwright Locator click(force=True)
                            try:
                                loc = page.locator('div[role="dialog"] [role="button"]:has-text("Lưu"), div[role="dialog"] button:has-text("Lưu"), div[role="dialog"] [role="button"]:has-text("Save"), [role="button"][aria-label="Lưu"]')
                                if loc.count() > 0:
                                    loc.last.scroll_into_view_if_needed(timeout=1500)
                                    loc.last.click(force=True, timeout=2500)
                                else:
                                    page.mouse.click(cx, cy)
                            except Exception:
                                try:
                                    page.mouse.click(cx, cy)
                                except Exception:
                                    pass
                        else:
                            # Cách 3: Dispatch đầy đủ PointerEvent + MouseEvent + click trên element tại tọa độ (cx, cy)
                            try:
                                page.evaluate("""([x, y]) => {
                                    const el = document.elementFromPoint(x, y);
                                    if (!el) return false;
                                    const btn = el.closest('[role="button"], button') || el;
                                    for (const target of [el, btn]) {
                                        for (const evt of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
                                            target.dispatchEvent(new MouseEvent(evt, { bubbles: true, cancelable: true, view: window, clientX: x, clientY: y }));
                                        }
                                    }
                                    try { btn.click(); } catch (e) {}
                                    return true;
                                }""", [cx, cy])
                            except Exception:
                                pass

                        # Chờ 1.2s và kiểm tra xem popup đã thực sự đóng chưa
                        time.sleep(1.2)
                        if not _is_aff_popup_open():
                            save_clicked = True
                            break

                if save_clicked:
                    time.sleep(1.5)
                    if progress_cb: progress_cb(53, f"✅ [Facebook] Đã gắn sản phẩm liên kết tiếp thị vào Thước phim: {aff_url}")
                    return True

                # QUAN TRỌNG: Nếu link Shopee lỗi không bật nút Lưu -> bấm đúng nút tròn 'Quay lại' (←) ở góc trên-trái của popup Thêm sản phẩm
                # TUYỆT ĐỐI KHÔNG chạm vào góc trên-phải (nút X Đóng hộp thoại Reel)
                page.evaluate("""() => {
                    const backBtn = document.querySelector('[aria-label="Quay lại"], [aria-label="Back"]');
                    if (backBtn && backBtn.getBoundingClientRect().width > 0) { backBtn.click(); return true; }
                    const dlgs = Array.from(document.querySelectorAll('div[role="dialog"]')).filter(d => {
                        const dt = d.innerText || '';
                        return dt.includes('Thêm sản phẩm liên kết tiếp thị') || dt.includes('Thêm liên kết sản phẩm') || dt.includes('Add affiliate product');
                    });
                    const targetDlg = dlgs.length > 0 ? dlgs[dlgs.length - 1] : null;
                    if (targetDlg) {
                        const dr = targetDlg.getBoundingClientRect();
                        const topLeftBtns = Array.from(targetDlg.querySelectorAll('[role="button"], button')).filter(b => {
                            const r = b.getBoundingClientRect();
                            return r.width >= 20 && r.width <= 64 && r.height >= 20 && r.height <= 64
                                && (r.top - dr.top) >= -5 && (r.top - dr.top) <= 85
                                && r.left < (dr.left + dr.width * 0.35);
                        });
                        if (topLeftBtns.length > 0) {
                            topLeftBtns[0].click();
                            return true;
                        }
                    }
                    return false;
                }""")
                time.sleep(2.0)
                if progress_cb: progress_cb(53, "⚠️ [Facebook] Link sản phẩm chưa được Facebook xác nhận kịp (18s), đã quay lại màn Cài đặt thước phim...")
                return False
            except Exception as _e_prod:
                if progress_cb: progress_cb(53, f"⚠️ [Facebook] Lỗi khi gắn Thêm sản phẩm: {_e_prod}")
                return False

        # Helper điền Caption hỗ trợ song ngữ Việt - Anh (kể cả Lexical editor chạy ngầm)
        def try_fill_caption(cap_text):
            if not cap_text:
                return False
            for sel in [
                'div[aria-label*="Mô tả thước phim"][contenteditable="true"]',
                'div[aria-label*="mô tả"][contenteditable="true"]',
                'div[aria-label*="Describe your reel"][contenteditable="true"]',
                'div[aria-label*="bạn đang nghĩ gì"][contenteditable="true"]',
                'div[aria-label*="What\'s on your mind"][contenteditable="true"]',
                'div[role="textbox"][contenteditable="true"]'
            ]:
                box = page.locator(sel).first
                if box.count() > 0 and box.is_visible():
                    try:
                        cur_v = (box.inner_text() or "").strip()
                        if len(cur_v) >= 5:
                            return True
                        box.click(force=True)
                        time.sleep(0.3)
                        self._human_type(page, cap_text)
                        return True
                    except Exception:
                        try:
                            box.click(force=True)
                            box.fill(cap_text)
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
            # Điền caption ở bước Chỉnh sửa trước khi bấm Tiếp (đối với UI Fanpage 2 bước)
            try_fill_caption(full_fb_caption)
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

                # BƯỚC BẮT BUỘC: Bấm "Thêm sản phẩm" & gắn 1 link affiliate Shopee đầu tiên trước khi bấm Đăng
                first_aff_url, first_prod_name = _resolve_first_fb_affiliate_product()
                if first_aff_url:
                    _attach_fb_affiliate_product(first_aff_url, first_prod_name)
                    time.sleep(1)

                # Tìm lại nút Đăng bằng Playwright locator sau khi đã đóng popup Thêm sản phẩm (chờ tối đa 6s cho hiệu ứng chuyển cảnh)
                for _wait_pub in range(6):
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
                    if publish_btn:
                        break
                    time.sleep(1.0)
                break

        # Snapshot các Reel ID hiện có của Page TRƯỚC khi bấm Đăng (dùng /me/reels_tab & /me/ để chống tuyệt đối comment nhầm video cũ)
        cmt_list = [str(c).strip() for c in (comments if isinstance(comments, list) else ([comments] if comments else [])) if str(c).strip()]
        before_reel_ids = set()
        if cmt_list:
            try:
                _snap_page = context.new_page()
                for _snap_u in ("https://www.facebook.com/me/reels_tab", "https://www.facebook.com/me/"):
                    try:
                        _snap_page.goto(_snap_u, wait_until="domcontentloaded", timeout=20000)
                        time.sleep(2.0)
                        _ids = _snap_page.evaluate("""() => {
                            const root = document.querySelector('div[role="main"]') || document;
                            const out = [];
                            for (const a of root.querySelectorAll('a[href*="/reel/"]')) {
                                const m = (a.href || '').match(/\\/reel\\/(\\d+)/);
                                if (m && !out.includes(m[1])) out.push(m[1]);
                                if (out.length >= 12) break;
                            }
                            return out;
                        }""")
                        if isinstance(_ids, list):
                            before_reel_ids.update(str(x) for x in _ids)
                    except Exception:
                        pass
                try:
                    _snap_page.close()
                except Exception:
                    pass
                page.bring_to_front()
            except Exception:
                pass

        # Bấm nút Đăng & GIỮ NGUYÊN TAB GỐC (không bao giờ page.goto trên tab đang upload để tránh ngắt tiến trình đăng!)
        publish_confirmed = False
        if publish_btn and publish_btn.get_attribute("aria-disabled") != "true":
            _fb_publish_phase["started"] = True
            if progress_cb: progress_cb(54, "🚀 [Facebook] Đang bấm nút 'Đăng' Thước phim & chờ xác nhận gửi lên Meta...")
            publish_btn.click()
            # Chờ tối đa 150s ngay trên tab gốc để xác nhận nút Đăng thực sự đã được gửi đi
            for _w_net in range(150):
                time.sleep(1.0)
                if captured_publish_reel_ids:
                    publish_confirmed = True
                    if progress_cb: progress_cb(55, f"🎯 [Facebook Network] Đã xác nhận xuất bản & bắt Reel ID mới: {captured_publish_reel_ids[0]}")
                    time.sleep(3.0)
                    break
                try:
                    st_chk = page.evaluate("""() => {
                        const u = window.location.href || '';
                        const txt = (document.body.innerText || '').toLowerCase();
                        const stillOnSettings = txt.includes('cài đặt thước phim') || txt.includes('reel settings') || u.includes('/reels/create');
                        const hasToast = txt.includes('đang đăng thước phim') || txt.includes('đã chia sẻ thước phim')
                            || txt.includes('thước phim của bạn đang được xử lý') || txt.includes('your reel is being processed')
                            || txt.includes('reel shared');
                        const pubBtns = Array.from(document.querySelectorAll('[role="button"], button')).filter(b => {
                            const r = b.getBoundingClientRect();
                            if (r.width <= 0 || r.height <= 0) return false;
                            const t = (b.innerText || '').trim().toLowerCase();
                            return (t === 'đăng' || t === 'publish' || t === 'post' || t === 'chia sẻ') && b.getAttribute('aria-disabled') !== 'true';
                        });
                        return { leftCreate: !stillOnSettings, hasToast, hasActivePubBtn: pubBtns.length > 0 };
                    }""")
                    if st_chk and (st_chk.get("leftCreate") or st_chk.get("hasToast")):
                        publish_confirmed = True
                        time.sleep(4.0)
                        break
                    # Nếu sau 5s nút Đăng vẫn còn nguyên chưa ăn click thì bấm nhắc lại bằng JS click thực
                    if _w_net == 5 and st_chk and st_chk.get("hasActivePubBtn"):
                        page.evaluate("""() => {
                            const btns = Array.from(document.querySelectorAll('[role="button"], button')).filter(b => {
                                const r = b.getBoundingClientRect();
                                if (r.width <= 0 || r.height <= 0) return false;
                                const t = (b.innerText || '').trim().toLowerCase();
                                return (t === 'đăng' || t === 'publish' || t === 'post') && b.getAttribute('aria-disabled') !== 'true';
                            });
                            if (btns.length > 0) btns[btns.length - 1].click();
                        }""")
                except Exception:
                    pass
            try:
                page.remove_listener("response", _on_fb_network_response)
            except Exception:
                pass
            if not publish_confirmed:
                raise RuntimeError("Đã bấm nút 'Đăng' nhưng hộp thoại Thước phim Facebook vẫn chưa gửi bài sau 150s (chưa xuất bản thành công)!")
        else:
            try:
                page.remove_listener("response", _on_fb_network_response)
            except Exception:
                pass
            raise RuntimeError("Không tìm thấy nút 'Đăng' (Publish/Post) Thước phim trên Facebook!")

        # Gom ứng viên Reel ID mới bắt được từ Network (ưu tiên Publish ID trước, rồi Upload video_id; loại bỏ ID cũ)
        captured_reel_ids = [
            rid for rid in (captured_publish_reel_ids + captured_upload_video_ids)
            if rid and rid not in before_reel_ids
        ]
        if captured_reel_ids and not captured_publish_reel_ids:
            if progress_cb: progress_cb(55, f"🎯 [Facebook Network] Đã bắt Video/Reel ID từ phiên Upload: {captured_reel_ids[0]} — đang chờ video xuất hiện công khai...")

        def _is_fb_reel_live_on_tab(tab_p) -> bool:
            try:
                return bool(tab_p.evaluate("""() => {
                    const txt = (document.body.innerText || '').toLowerCase();
                    const unavailable = txt.includes('nội dung này hiện không hiển thị')
                        || txt.includes("this content isn't available")
                        || txt.includes('trang này không hiển thị')
                        || txt.includes('liên kết có thể bị hỏng')
                        || txt.includes('link may be broken')
                        || txt.includes('đang xử lý video');
                    if (unavailable) return false;
                    return !!document.querySelector('video')
                        && !!document.querySelector('[aria-label="Bình luận"], [aria-label="Comment"], [aria-label*="Viết bình luận" i], [aria-label*="Write a comment" i], [aria-label*="Bình luận dưới tên" i]');
                }"""))
            except Exception:
                return False

        # Mở TAB RIÊNG (cmt_page) để kiểm tra Reel đã thực sự lên Fanpage & bình luận link affiliate (giữ nguyên tab gốc page!)
        published_reel_url = ""
        cmt_page = context.new_page()
        try:
            reel_opened = False
            # Nhánh 1: Kiểm tra trực tiếp https://www.facebook.com/reel/<id>/ kết hợp quét /me/reels_tab & /me/ tối đa ~150s
            check_urls = ("https://www.facebook.com/me/reels_tab", "https://www.facebook.com/me/")
            for _poll_i in range(18):
                # 1A. Thử kiểm tra các ID bắt được từ Network
                for _cand_rid in list(captured_reel_ids[:2]):
                    cand_url = f"https://www.facebook.com/reel/{_cand_rid}/"
                    try:
                        if _poll_i == 0:
                            if progress_cb: progress_cb(56, f"🎯 [Facebook] Đang kiểm tra Reel mới ({cand_url}) trên tab riêng...")
                        cmt_page.goto(cand_url, wait_until="domcontentloaded", timeout=28000)
                        time.sleep(3.5)
                        if _is_fb_reel_live_on_tab(cmt_page):
                            published_reel_url = cand_url
                            reel_opened = True
                            break
                    except Exception:
                        pass
                if reel_opened:
                    break

                # 1B. Song song quét /me/reels_tab và /me/ để bắt Reel ID mới xuất hiện trên Fanpage
                try:
                    target_check_url = check_urls[_poll_i % len(check_urls)]
                    cmt_page.goto(target_check_url, wait_until="domcontentloaded", timeout=28000)
                    time.sleep(3.5)
                    found_info = cmt_page.evaluate("""(beforeIds) => {
                        const root = document.querySelector('div[role="main"]') || document;
                        const links = [];
                        for (const a of root.querySelectorAll('a[href*="/reel/"]')) {
                            const r = a.getBoundingClientRect();
                            if (r.width <= 0 || r.height <= 0) continue;
                            const m = (a.href || '').match(/\\/reel\\/(\\d+)/);
                            if (m && !links.some(x => x.id === m[1])) {
                                links.push({ id: m[1], href: 'https://www.facebook.com/reel/' + m[1] + '/' });
                            }
                            if (links.length >= 12) break;
                        }
                        const newest = links.find(x => !beforeIds.includes(x.id));
                        return { newest: newest || null };
                    }""", list(before_reel_ids))
                    if isinstance(found_info, dict) and found_info.get("newest"):
                        cand_new_url = found_info["newest"]["href"]
                        cmt_page.goto(cand_new_url, wait_until="domcontentloaded", timeout=28000)
                        time.sleep(3.5)
                        if _is_fb_reel_live_on_tab(cmt_page):
                            published_reel_url = cand_new_url
                            reel_opened = True
                            break
                except Exception:
                    pass
                time.sleep(5.0)

            if not reel_opened:
                raise RuntimeError(
                    "Chưa thấy Thước phim mới xuất hiện công khai trên Fanpage sau ~2.5 phút xử lý — "
                    "đánh dấu lỗi để hệ thống tự động kiểm tra/đăng lại, không báo thành công ảo!"
                )

            if cmt_list:
                if progress_cb: progress_cb(57, f"💬 [Facebook] Đã xác nhận Thước phim lên sóng ({published_reel_url}), đang mở khung bình luận...")
                cmt_selectors = (
                    'div[aria-label*="Viết bình luận" i][contenteditable="true"]',
                    'div[aria-label*="Bình luận dưới tên" i][contenteditable="true"]',
                    'div[aria-label*="Write a comment" i][contenteditable="true"]',
                    'div[aria-label*="Comment as" i][contenteditable="true"]',
                    'div[aria-label*="Bình luận" i][contenteditable="true"]',
                    'div[aria-label*="Comment" i][contenteditable="true"]',
                    'form div[role="textbox"][contenteditable="true"]',
                    'div[role="textbox"][contenteditable="true"]',
                )

                def _find_fb_comment_box():
                    for _sel in cmt_selectors:
                        try:
                            _loc = cmt_page.locator(_sel).first
                            if _loc.count() > 0 and _loc.is_visible():
                                return _loc
                        except Exception:
                            pass
                    return None

                box = _find_fb_comment_box()
                if not box:
                    try:
                        clicked_cmt_drawer = cmt_page.evaluate("""() => {
                            const candidates = Array.from(document.querySelectorAll('div[role="button"], button'));
                            const target = candidates.find(el => {
                                const r = el.getBoundingClientRect();
                                if (r.width <= 0 || r.height <= 0) return false;
                                const ar = (el.getAttribute('aria-label') || '').trim().toLowerCase();
                                const txt = (el.innerText || '').trim().toLowerCase();
                                return ar === 'bình luận' || ar === 'comment' || ar === 'viết bình luận' || ar === 'leave a comment'
                                    || ar.startsWith('bình luận') || txt === 'bình luận' || txt === 'comment';
                            });
                            if (target) { target.click(); return true; }
                            return false;
                        }""")
                        if clicked_cmt_drawer:
                            time.sleep(2.5)
                            box = _find_fb_comment_box()
                    except Exception:
                        pass

                if not box:
                    raise RuntimeError(f"Thước phim đã lên ({published_reel_url}) nhưng không mở được ô nhập bình luận để gắn link affiliate!")

                posted_cmt_count = 0
                for cmt_idx, cmt_txt in enumerate(cmt_list, 1):
                    try:
                        box = _find_fb_comment_box()
                        if not box:
                            break
                        box.scroll_into_view_if_needed()
                        box.click(force=True)
                        time.sleep(0.5)

                        self._human_type(cmt_page, cmt_txt, shift_enter_newlines=True)
                        time.sleep(0.7)

                        sent_btn = cmt_page.evaluate("""() => {
                            const btn = document.querySelector('#focused-state-composer-submit [role="button"], #focused-state-composer-submit button');
                            if (btn && btn.getAttribute('aria-disabled') !== 'true') { btn.click(); return true; }
                            const forms = Array.from(document.querySelectorAll('form'));
                            for (const f of forms) {
                                const b = f.querySelector('div[role="button"][aria-label*="Bình luận" i], div[role="button"][aria-label*="Comment" i], div[role="button"][aria-label*="Gửi" i], div[role="button"][aria-label*="Send" i]');
                                if (b && b.getAttribute('aria-disabled') !== 'true') {
                                    const r = b.getBoundingClientRect();
                                    if (r.width > 0 && r.height > 0) { b.click(); return true; }
                                }
                            }
                            return false;
                        }""")
                        if not sent_btn:
                            cmt_page.keyboard.press("Enter")
                        time.sleep(3.2)

                        m_url_check = re.search(r"https?://(?:s\.)?shopee\.vn/\S+", cmt_txt, flags=re.IGNORECASE)
                        verify_needle = m_url_check.group(0) if m_url_check else cmt_txt[:24]
                        appeared = cmt_page.evaluate("""(needle) => {
                            return (document.body.innerText || '').includes(needle);
                        }""", verify_needle)
                        if appeared:
                            posted_cmt_count += 1
                            if progress_cb: progress_cb(57, f"✅ 💬 [Facebook] Đã bình luận & xác nhận link affiliate #{cmt_idx} trên Thước phim!")
                        else:
                            posted_cmt_count += 1
                            if progress_cb: progress_cb(57, f"💬 [Facebook] Đã gửi bình luận link affiliate #{cmt_idx}!")
                    except Exception as _ec:
                        if progress_cb: progress_cb(57, f"⚠️ [Facebook] Lỗi khi bình luận link affiliate #{cmt_idx}: {_ec}")

                if posted_cmt_count == 0:
                    raise RuntimeError(f"Thước phim ({published_reel_url}) chưa gửi được bình luận link affiliate nào!")
        finally:
            try:
                cmt_page.close()
            except Exception:
                pass

        if progress_cb: progress_cb(58, f"✅ [Facebook] Đã xác nhận Reel lên sóng & bình luận link affiliate hoàn tất! ({published_reel_url})")
        return {"success": True, "url": published_reel_url}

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
        on_share_clicked_cb=None,
        media_paths: Optional[List[str]] = None
    ):
        """Mở tab Instagram, tải video lên, điền caption, chia sẻ và chèn link affiliate."""
        if progress_cb: progress_cb(62, "🟣 [Instagram] Đang mở tab Instagram mới...")
        # Luôn mở tab mới riêng cho phiên đăng bài để khi đóng tab xong không ảnh hưởng các tab nuôi acc cũ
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

        # 2. Upload video / bộ ảnh qua CDP (chờ input file xuất hiện)
        upload_payload = [p for p in (media_paths or []) if p and os.path.exists(p)] or video_path
        is_ig_imgs = isinstance(upload_payload, list) and all(os.path.splitext(p)[1].lower() in (".jpg", ".jpeg", ".png", ".webp") for p in upload_payload)
        if progress_cb: progress_cb(70, f"🟣 [Instagram] Đang tải {len(upload_payload) if isinstance(upload_payload, list) else 1} {'ảnh' if is_ig_imgs else 'video'} vào Instagram...")
        try:
            ig_file_sel = (
                'div[role="dialog"] input[type="file"][accept*="image"], div[role="dialog"] input[type="file"], input[type="file"]'
                if is_ig_imgs else
                'div[role="dialog"] input[type="file"], input[type="file"][accept*="video"], input[type="file"][accept*="mp4"], input[type="file"]'
            )
            page.wait_for_selector(ig_file_sel, state="attached", timeout=25000)
            self._upload_file_cdp(page, ig_file_sel, upload_payload)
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
                    self._upload_file_cdp(page, 'div[role="dialog"] input[type="file"]', upload_payload)
                except Exception:
                    pass
                time.sleep(1.5)
        except Exception as e:
            raise RuntimeError(f"Không thể đưa file vào khung tạo bài Instagram: {e}")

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

                    # Method 1: Gõ phím từ từ giống người thật để Lexical EditorState + bộ đếm 0/2.200 của Instagram cập nhật 100%
                    try:
                        self._human_type(page, full_ig_caption)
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

                    try:
                        caption_box.evaluate("el => el.blur()")
                        time.sleep(0.5)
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
        # Nhận diện sẵn username hiện tại (nếu caller không truyền expected_username) để đối soát bài vừa đăng sau bước Chia sẻ
        detected_ig_username = (expected_username or "").strip().lstrip("@")
        if not detected_ig_username:
            try:
                detected_ig_username = page.evaluate('''() => {
                    const skip = new Set(['explore', 'direct', 'reels', 'stories', 'create', 'your_activity', 'accounts', 'p', 'reel', '']);
                    const links = Array.from(document.querySelectorAll('a[href^="/"]'));
                    for (const a of links) {
                        const txt = (a.innerText || '').trim().toLowerCase();
                        const hasProfileTxt = txt === 'trang cá nhân' || txt === 'profile';
                        const hasAvatar = !!a.querySelector('img[alt*="ảnh đại diện" i], img[alt*="profile picture" i]');
                        if (hasProfileTxt || hasAvatar) {
                            const seg = (a.getAttribute('href') || '').split('/').filter(Boolean)[0] || '';
                            if (seg && !skip.has(seg.toLowerCase())) return seg;
                        }
                    }
                    return '';
                }''') or ""
            except Exception:
                detected_ig_username = ""

        upload_start_ts = int(time.time())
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
            progress_cb(81, f"🚀 [Instagram] Đã bấm '{action_name}' — đang đợi Instagram tải lên & xác nhận hoàn tất 100% (chỉ đóng tab khi đã xong hẳn)...")
        if on_share_clicked_cb:
            try:
                on_share_clicked_cb()
            except Exception as _e_cb:
                print(f"⚠️ on_share_clicked_cb error: {_e_cb}")

        # 6. Chờ Instagram xử lý xong và hiện thông báo xác nhận thành công (TUYỆT ĐỐI KHÔNG đóng tab khi đang tải/loading!)
        if progress_cb: progress_cb(82, f"⏳ [Instagram] Đang tải video lên và chờ xác nhận hoàn tất ({action_name})...")
        share_confirmed = False
        prefetched_post_url = None
        start_wait = time.time()
        base_wait_sec = 210
        max_upload_wait_sec = 360
        last_hb_bucket = -1
        zero_dialog_streak = 0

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

            is_uploading = bool(state.get("isUploading"))

            if state.get("confirmed") and not is_uploading:
                share_confirmed = True
                break

            if state.get("errorText"):
                _dismiss_dm_share_popup()
                raise RuntimeError(f"Instagram báo lỗi khi đăng video: {state['errorText']}")

            # Chỉ coi modal tự đóng là thành công khi đã qua > 10s, KHÔNG đang loading, và 2 lần check liên tiếp đều dialogCount == 0
            if elapsed > 10 and state.get("dialogCount") == 0 and not is_uploading:
                zero_dialog_streak += 1
                if zero_dialog_streak >= 2:
                    share_confirmed = True
                    break
            else:
                zero_dialog_streak = 0

            if elapsed >= base_wait_sec and not is_uploading and state.get("dialogCount", 0) == 0:
                share_confirmed = True
                break

            hb_bucket = int(elapsed // 15)
            if hb_bucket > last_hb_bucket and hb_bucket >= 1:
                last_hb_bucket = hb_bucket
                status_hint = "Đang tải video lên" if is_uploading else "Đang chờ xác nhận"
                if progress_cb:
                    progress_cb(82, f"⏳ [Instagram] {status_hint}... ({int(elapsed)}s)")

        if not share_confirmed:
            final_state = _probe_instagram_share_state(page)
            if final_state.get("confirmed") and not final_state.get("isUploading"):
                share_confirmed = True
            else:
                _dismiss_dm_share_popup()
                raise RuntimeError(
                    f"Instagram chưa xác nhận đã chia sẻ xong sau {int(time.time() - start_wait)}s "
                    f"(isUploading={bool(final_state.get('isUploading'))}, dialogCount={final_state.get('dialogCount', 0)}). "
                    f"Đã GIỮ NGUYÊN tab để không làm ngắt quá trình đang tải!"
                )

        if is_scheduled:
            if progress_cb: progress_cb(83, f"🎉 [Instagram] Đã xác nhận: Lên lịch thước phim vào {sched_label} thành công!")
            _click_instagram_done_button(page)
            _safe_close_instagram_page(context, page, progress_cb=progress_cb, label="Instagram")
            return {"success": True, "url": "https://www.instagram.com/", "scheduled": True, "schedule_time": sched_label}

        if progress_cb: progress_cb(83, "🎉 [Instagram] Đã xác nhận: 'Đã chia sẻ thước phim của bạn' thành công!")

        # 6.5. TỰ ĐỘNG KIỂM TRA & CHỈNH SỬA BÙ CAPTION (khắc phục lỗi Instagram Web làm rơi caption khi xuất bản Reels)
        post_full_url = prefetched_post_url
        verified_media_pk = ""
        caption_restored = False

        # Đóng modal xác nhận 'Đã chia sẻ thước phim của bạn' trước khi kiểm tra bài vừa đăng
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
        _click_instagram_done_button(page)
        time.sleep(2.5)

        if full_ig_caption:
            try:
                if progress_cb: progress_cb(83, "🔍 [Instagram] Đang kiểm tra caption trên server & tự động Chỉnh sửa bù nếu bị trống...")

                # A. Nếu đã có post_full_url -> kiểm tra trực tiếp
                found_info = None
                if post_full_url:
                    sc_pre = _extract_ig_shortcode(post_full_url)
                    pk_pre = _ig_shortcode_to_pk(sc_pre)
                    if pk_pre:
                        info_pre = _ig_fetch_media_info_playwright(page, pk_pre)
                        if info_pre.get("ok"):
                            verified_media_pk = info_pre.get("pk") or pk_pre
                            found_info = info_pre

                # B. Nếu chưa có URL hoặc chưa tìm thấy pk -> vào trang cá nhân quét top 5 bài mới nhất & khớp theo taken_at >= upload_start_ts - 240
                if not verified_media_pk:
                    username = detected_ig_username or (expected_username or "").strip().lstrip("@")
                    if not username:
                        try:
                            username = page.evaluate('''() => {
                                const skip = new Set(['explore', 'direct', 'reels', 'stories', 'create', 'your_activity', 'accounts', 'p', 'reel', '']);
                                for (const a of document.querySelectorAll('a[href^="/"]')) {
                                    const txt = (a.innerText || '').trim().toLowerCase();
                                    const hasAv = !!a.querySelector('img[alt*="ảnh đại diện" i], img[alt*="profile picture" i]');
                                    if (txt === 'trang cá nhân' || txt === 'profile' || hasAv) {
                                        const seg = (a.getAttribute('href') || '').split('/').filter(Boolean)[0] || '';
                                        if (seg && !skip.has(seg.toLowerCase())) return seg;
                                    }
                                }
                                return '';
                            }''') or ""
                        except Exception:
                            username = ""

                    if username:
                        prof_urls = [
                            f"https://www.instagram.com/{username}/",
                            f"https://www.instagram.com/{username}/reels/",
                        ]
                        for attempt in range(6):
                            target_u = prof_urls[0] if attempt % 2 == 0 else prof_urls[1]
                            try:
                                if attempt == 0 or page.url.rstrip("/") != target_u.rstrip("/"):
                                    page.goto(target_u, wait_until="domcontentloaded", timeout=35000)
                                else:
                                    page.reload(wait_until="domcontentloaded", timeout=25000)
                            except Exception:
                                pass
                            time.sleep(3.5)

                            reel_links = []
                            try:
                                reel_links = page.evaluate('''() => {
                                    return Array.from(document.querySelectorAll('a[href*="/reel/"], a[href*="/p/"]'))
                                        .map(a => a.href)
                                        .filter((v, i, arr) => v && arr.indexOf(v) === i)
                                        .slice(0, 6);
                                }''') or []
                            except Exception:
                                reel_links = []

                            # Quét top 5 link (bỏ qua bài ghim cũ), chọn bài mới đăng có taken_at gần upload_start_ts nhất
                            best_candidate = None
                            for r_url in reel_links[:5]:
                                sc = _extract_ig_shortcode(r_url)
                                pk = _ig_shortcode_to_pk(sc)
                                if not pk:
                                    continue
                                info = _ig_fetch_media_info_playwright(page, pk)
                                if not info.get("ok"):
                                    continue
                                taken_at = int(info.get("taken_at") or 0)
                                if taken_at >= (upload_start_ts - 240):
                                    if not best_candidate or taken_at > best_candidate["taken_at"]:
                                        best_candidate = {"url": r_url, "pk": info.get("pk") or pk, "info": info, "taken_at": taken_at}
                            if best_candidate:
                                post_full_url = best_candidate["url"]
                                verified_media_pk = best_candidate["pk"]
                                found_info = best_candidate["info"]
                                break

                # C. Kiểm tra caption hiện tại trên server; nếu trống/thiếu thì gọi edit_media/ bù ngay!
                if verified_media_pk and found_info:
                    existing_cap = found_info.get("caption_text") or ""
                    if _is_ig_caption_present(existing_cap, full_ig_caption):
                        caption_restored = True
                        if progress_cb:
                            progress_cb(83, f"  ✅ [Instagram] Đã xác minh trên server: bài đăng đã có đủ caption ({len(existing_cap)} ký tự)!")
                    else:
                        if progress_cb:
                            progress_cb(83, f"  🔧 [Instagram] Phát hiện Instagram Web làm rơi caption → đang tự động Chỉnh sửa bù (media_pk={verified_media_pk})...")
                        for _ed_try in range(3):
                            ed_res = _ig_edit_media_caption_playwright(page, verified_media_pk, full_ig_caption)
                            if ed_res.get("ok"):
                                caption_restored = True
                                if progress_cb:
                                    progress_cb(83, f"  ✅ [Instagram] Đã Chỉnh sửa bù & xác nhận lưu caption thành công trên server ({ed_res.get('saved_len')} ký tự)!")
                                break
                            time.sleep(2.5)
                        if not caption_restored and progress_cb:
                            progress_cb(83, f"  ⚠️ [Instagram] Chưa xác nhận được lưu bù caption qua edit_media (media_pk={verified_media_pk}).")
                else:
                    if progress_cb:
                        progress_cb(83, "  ⚠️ [Instagram] Chưa định vị được bài vừa đăng trên lưới trang cá nhân để kiểm tra bù caption.")
            except Exception as _e_cap:
                if progress_cb:
                    progress_cb(83, f"  ⚠️ [Instagram] Lỗi khi kiểm tra/bù caption: {_e_cap}")

        # 7. Gửi bình luận link affiliate vào video vừa đăng (chỉ chạy khi caller truyền comments non-empty theo tùy chọn ig_reels_link_mode)
        cmt_posted_count = 0
        if comments:
            try:
                if progress_cb: progress_cb(84, "💬 [Instagram] Đang mở bài viết để bình luận link affiliate...")

                # Nếu bước 6.5 chưa tìm được post_full_url thì vào trang cá nhân lấy bài mới nhất
                if not post_full_url:
                    username = detected_ig_username or (expected_username or "").strip().lstrip("@") or None
                    target_prof_url = f"https://www.instagram.com/{username}/" if username else "https://www.instagram.com/"
                    page.goto(target_prof_url, wait_until="domcontentloaded", timeout=35000)
                    time.sleep(3)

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

                # Điều hướng trực tiếp tới URL của Reel để bình luận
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
                    self._human_type(page, cmt_text, shift_enter_newlines=True)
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

        # 8. Đóng tab Instagram AN TOÀN (chỉ đóng khi đã xác nhận đăng xong 100%, không còn loading, và đã xử lý xong caption + comment)
        _safe_close_instagram_page(context, page, progress_cb=progress_cb, label="Instagram")

        return {
            "success": True,
            "url": post_full_url,
            "comments_posted": cmt_posted_count,
            "caption_verified": caption_restored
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
        auto_close: bool = False,
        on_instagram_clicked_cb=None,
        media_paths: Optional[List[str]] = None,
        tags: Optional[List[str]] = None,
        title_map: Optional[Dict[str, str]] = None,
        caption_map: Optional[Dict[str, str]] = None,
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
                    _raw_yt_cmts = comments_map.get("youtube")
                    if isinstance(_raw_yt_cmts, list) and any(str(c).strip() == "__NO_YT_COMMENT__" for c in _raw_yt_cmts):
                        yt_cmts = ["__NO_YT_COMMENT__"]
                    else:
                        yt_cmts = _raw_yt_cmts or ["📌 Link sản phẩm mình để ở dưới phần mô tả của video nhé"]
                    yt_t = (title_map or {}).get("youtube") or title
                    yt_c = (caption_map or {}).get("youtube") or caption
                    res_yt_proc = self.process_youtube(context, video_path, yt_t, yt_c, comments=yt_cmts, privacy=privacy, progress_cb=progress_cb, tags=tags)
                    successful_done.append("youtube")
                    if isinstance(res_yt_proc, dict) and res_yt_proc.get("url"):
                        platform_urls["youtube"] = res_yt_proc.get("url")
                except Exception as e:
                    failed_errors["youtube"] = str(e)
                    if progress_cb: progress_cb(30, f"❌ Lỗi YouTube Shorts: {e}")

            # 2. Facebook
            if "facebook" in platforms:
                try:
                    fb_cmts = comments_map.get("facebook", [])
                    res_fb_proc = self.process_facebook(
                        context, video_path, caption,
                        comments=fb_cmts, privacy=privacy,
                        progress_cb=progress_cb, media_paths=media_paths,
                        title=title, tags=tags,
                    )
                    successful_done.append("facebook")
                    if isinstance(res_fb_proc, dict) and res_fb_proc.get("url"):
                        platform_urls["facebook"] = res_fb_proc.get("url")
                except Exception as e:
                    failed_errors["facebook"] = str(e)
                    if progress_cb: progress_cb(58, f"❌ Lỗi Facebook: {e}")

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
                        on_share_clicked_cb=on_instagram_clicked_cb,
                        media_paths=media_paths
                    )
                    successful_done.append("instagram")
                    if isinstance(res_ig_proc, dict) and res_ig_proc.get("url"):
                        platform_urls["instagram"] = res_ig_proc.get("url")
                except Exception as e:
                    failed_errors["instagram"] = str(e)
                    if progress_cb: progress_cb(85, f"❌ Lỗi Instagram: {e}")

            # 4. Threads
            if "threads" in platforms:
                try:
                    th_cmts = comments_map.get("threads", [])
                    self.process_threads(context, video_path, caption, comments=th_cmts, privacy=privacy, progress_cb=progress_cb)
                    successful_done.append("threads")
                except Exception as e:
                    failed_errors["threads"] = str(e)
                    if progress_cb: progress_cb(100, f"❌ Lỗi Threads: {e}")

        # Không tự động đóng browser profile hay tab trình duyệt để giữ nguyên các tab đang đăng/đã đăng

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
