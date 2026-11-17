# -*- coding: utf-8 -*-
"""
farm_facebook_newsfeed_all_profiles.py
=============================================================================
Kịch bản Nuôi Facebook Bảng Tin (Newsfeed) Tự Động Chuẩn Hành Vi Người Thật
Dành cho 20 Profile AdsPower.
- Tự động mở Facebook (đóng tab cũ, giữ 1 tab Newsfeed duy nhất).
- Chuẩn hóa mức thu phóng Zoom 67% (tương thích lưới 4K 5x4).
- Tự động phát hiện khi người dùng chuyển sang trang khác (như YouTube) để DỪNG NGAY.
- Nhịp độ hành vi người thật tự nhiên, tuyệt đối không lướt liên tục như máy:
  * Dừng lại đọc bài viết từ 14 - 28 giây (tùy độ dài) kèm micro-scrolls đọc bài.
  * 18% xác suất cuộn ngược lên 15 - 30px (mô phỏng mắt xem lại ảnh/tiêu đề).
  * 35% xác suất bấm "Xem thêm" (See more) đối với bài viết dài.
  * Nếu gặp Video: Tự động BẬT TIẾNG (Unmute), dừng lại xem chăm chú 20 - 45 giây.
  * 30% xác suất bấm THÍCH (Like) bài viết (chỉ bấm khi chưa thích).
  * 35% xác suất MỞ XEM & ĐỌC BÌNH LUẬN (Dừng 10 - 20 giây đọc thảo luận, cuộn nhẹ).
  * Chuyển bài mượt mà: Nghỉ 3 - 5s, cuộn nhẹ nhàng, nghỉ tiếp 4 - 7s trước khi đọc bài mới.
  * Nếu hết bài / đang tải: Dừng chờ 10 - 16 giây cho Facebook tải dữ liệu, không spam cuộn.
=============================================================================
"""

import os
import sys
import json
import time
import random
import asyncio
import argparse
import urllib.request

# Đảm bảo UTF-8 cho console log
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
    except Exception:
        pass

sys.path.insert(0, r"C:\Affiliate")
import requests
import websockets
from open_all_adspower_profiles import INSTANCES, load_custom_keys, get_actual_port


async def get_active_debug_port(inst, pid, custom_keys):
    """Lấy debug_port nếu profile đang Active, nếu chưa mở thì khởi động."""
    port = get_actual_port(inst)
    headers = {}
    if inst.get("token"):
        headers["login-token"] = inst["token"]
    if inst["key"] in custom_keys:
        headers["api-key"] = custom_keys[inst["key"]]

    loop = asyncio.get_running_loop()
    try:
        def _check():
            r = requests.get(
                f"http://127.0.0.1:{port}/api/v1/browser/active?user_id={pid}",
                headers=headers,
                timeout=3
            )
            return r.json()
        d_act = await loop.run_in_executor(None, _check)
        if d_act.get("data", {}).get("status") == "Active":
            return d_act["data"].get("debug_port")
    except Exception:
        pass

    try:
        def _start():
            r = requests.get(
                f"http://127.0.0.1:{port}/api/v1/browser/start?user_id={pid}&open_tabs=1",
                headers=headers,
                timeout=20
            )
            return r.json()
        d_start = await loop.run_in_executor(None, _start)
        if d_start.get("code") == 0:
            return d_start.get("data", {}).get("debug_port")
    except Exception:
        pass

    return None


async def cdp_send(ws, method, params=None, msg_id=None):
    """Gửi lệnh CDP qua WebSocket và chờ phản hồi."""
    if msg_id is None:
        msg_id = random.randint(100000, 999999)
    payload = {"id": msg_id, "method": method, "params": params or {}}
    await ws.send(json.dumps(payload))
    while True:
        try:
            resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
            if resp.get("id") == msg_id:
                return resp.get("result", {})
        except asyncio.TimeoutError:
            return {}


async def set_exact_zoom_67(ws):
    """Chuẩn hóa mức thu phóng 67% cho mọi tab (Foreground hay Background)."""
    try:
        await cdp_send(ws, "Runtime.evaluate", {
            "expression": "document.documentElement.style.zoom = ''; document.body.style.zoom = '';"
        })
        await cdp_send(ws, "Emulation.clearDeviceMetricsOverride", {})
        await asyncio.sleep(0.04)

        res_base = await cdp_send(ws, "Runtime.evaluate", {"expression": "window.devicePixelRatio", "returnByValue": True})
        base_dpr = float(res_base.get("result", {}).get("value") or 1.0)
        if base_dpr <= 0:
            base_dpr = 1.0

        target_dpr = 2.0 / 3.0  # 67%
        scale_factor = target_dpr / base_dpr

        await cdp_send(ws, "Emulation.setDeviceMetricsOverride", {
            "width": 0, "height": 0, "deviceScaleFactor": scale_factor, "mobile": False
        })
        return True
    except Exception:
        return False


async def farm_facebook_newsfeed_single_profile(idx, total, inst, pid, custom_keys, min_min=45, max_min=75):
    """Quy trình nuôi Facebook Newsfeed độc lập chuẩn hành vi con người thật cho 1 profile."""
    nick = inst["name"]
    loop = asyncio.get_running_loop()

    # Thời lượng phiên nuôi với số giây lẻ bất quy tắc chống nhận diện bot
    min_sec = int(min_min * 60)
    max_sec = int(max_min * 60)
    target_duration_sec = random.randint(min_sec, max_sec) + random.randint(7, 53)
    target_m = target_duration_sec // 60
    target_s = target_duration_sec % 60

    tag = f"[{idx+1:02d}/{total:02d}][{nick} - {pid}]"
    print(f"🚀 {tag} Khởi động nuôi Newsfeed người thật. Mục tiêu: {target_m} phút {target_s} giây.")

    dport = await get_active_debug_port(inst, pid, custom_keys)
    if not dport:
        print(f"❌ {tag} Không thể kết nối hoặc khởi động profile.")
        return False

    # 1. Quản lý tab: Đóng triệt để các tab khác (đặc biệt là YouTube, Shorts...), đảm bảo chỉ mở đúng duy nhất 1 tab Facebook Newsfeed
    try:
        def _get_tabs():
            url = f"http://127.0.0.1:{dport}/json"
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=3) as resp:
                return json.loads(resp.read().decode('utf-8'))
        tabs = await loop.run_in_executor(None, _get_tabs)
        pages = [t for t in tabs if t.get('type') == 'page']
        if not pages:
            print(f"⚠️ {tag} Không tìm thấy trang nào đang mở.")
            return False

        # Phân loại tab Facebook và non-Facebook (YouTube, TikTok, Shorts...)
        fb_pages = [t for t in pages if 'facebook.com' in t.get('url', '')]
        target_tab = None

        if fb_pages:
            target_tab = fb_pages[0]
            # Đóng tất cả tab khác (kể cả tab YouTube và tab Facebook thừa)
            for p in pages:
                p_id = p.get('id')
                if p_id and p_id != target_tab.get('id'):
                    try:
                        urllib.request.urlopen(f"http://127.0.0.1:{dport}/json/close/{p_id}", timeout=2)
                    except Exception:
                        pass
        else:
            # Chưa có tab Facebook nào (ví dụ đang ở YouTube): Mở tab mới Facebook sạch
            try:
                def _open_fb_new():
                    req = urllib.request.Request(f"http://127.0.0.1:{dport}/json/new?https://www.facebook.com/", headers={'User-Agent': 'Mozilla/5.0'}, method='PUT')
                    with urllib.request.urlopen(req, timeout=3) as resp:
                        return json.loads(resp.read().decode('utf-8'))
                target_tab = await loop.run_in_executor(None, _open_fb_new)
                # Đóng các tab cũ thừa (đặc biệt là tab YouTube đang phát)
                for p in pages:
                    p_id = p.get('id')
                    if p_id:
                        try:
                            urllib.request.urlopen(f"http://127.0.0.1:{dport}/json/close/{p_id}", timeout=2)
                        except Exception:
                            pass
            except Exception:
                target_tab = pages[0]
                for p in pages[1:]:
                    p_id = p.get('id')
                    if p_id:
                        try:
                            urllib.request.urlopen(f"http://127.0.0.1:{dport}/json/close/{p_id}", timeout=2)
                        except Exception:
                            pass

        target_tab_id = target_tab.get('id')
        # Kích hoạt tab này lên Foreground
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{dport}/json/activate/{target_tab_id}", timeout=2)
        except Exception:
            pass

        ws_url = target_tab.get('webSocketDebuggerUrl')
        if not ws_url:
            print(f"❌ {tag} Không có WebSocket URL.")
            return False
    except Exception as e:
        print(f"❌ {tag} Lỗi xử lý tab: {e}")
        return False

    start_time = time.time()
    posts_read = 0
    likes_count = 0
    comments_read_count = 0
    videos_watched = 0
    seen_post_signatures = set()

    # Đoạn script khóa chặt điều hướng: Chặn window.open và chặn click link dẫn ra ngoài Facebook (YouTube, Shopee...)
    lock_nav_js = """
    (() => {
        if (window.__fb_farmer_locked) return true;
        window.__fb_farmer_locked = true;

        // 1. Chặn window.open mở tab mới ngoài ý muốn
        try {
            window.open = function(url) {
                console.warn('[FB Farmer] Blocked window.open:', url);
                return null;
            };
        } catch(e) {}

        // 2. Chặn toàn bộ click vào thẻ <a> dẫn sang YouTube hoặc ngoài Facebook
        try {
            document.addEventListener('click', function(e) {
                const a = e.target.closest('a');
                if (a && a.href) {
                    const h = a.href.toLowerCase();
                    if (h.includes('youtube.com') || h.includes('youtu.be') || h.includes('tiktok.com') || 
                        h.includes('instagram.com') || h.includes('threads.net') || h.includes('shopee.vn') ||
                        (h.includes('facebook.com/l.php') && !h.includes('facebook.com/photo'))) {
                        e.preventDefault();
                        e.stopPropagation();
                        e.stopImmediatePropagation();
                        console.warn('[FB Farmer] Blocked external click to:', a.href);
                        return false;
                    }
                }
            }, true);
        } catch(e) {}

        return true;
    })()
    """

    try:
        async with websockets.connect(ws_url, max_size=2**24) as ws:
            await cdp_send(ws, "Page.enable", {})
            await set_exact_zoom_67(ws)

            # 2.1. Đảm bảo vào đúng Facebook Newsfeed
            cur_url_res = await cdp_send(ws, "Runtime.evaluate", {"expression": "window.location.href", "returnByValue": True})
            cur_url = cur_url_res.get("result", {}).get("value", "")
            is_feed = ('facebook.com' in cur_url) and ('/reel/' not in cur_url) and ('/watch' not in cur_url)
            if not is_feed:
                print(f"🌐 {tag} Điều hướng vào Facebook Bảng Tin (https://www.facebook.com/)...")
                await cdp_send(ws, "Runtime.evaluate", {"expression": "window.location.replace('https://www.facebook.com/');"})
                await cdp_send(ws, "Page.navigate", {"url": "https://www.facebook.com/"})
                # Chờ cho đến khi chắc chắn đã vào Facebook
                for _ in range(8):
                    await asyncio.sleep(1.5)
                    chk = await cdp_send(ws, "Runtime.evaluate", {"expression": "window.location.href", "returnByValue": True})
                    u = chk.get("result", {}).get("value", "")
                    if 'facebook.com' in u:
                        break
            else:
                print(f"🌐 {tag} Đã ở sẵn trang Bảng Tin Facebook.")
                await asyncio.sleep(random.uniform(2.0, 3.5))

            # Bơm khóa bảo vệ điều hướng
            await cdp_send(ws, "Runtime.evaluate", {"expression": lock_nav_js})

            # 2.2. VÒNG LẶP NUÔI NEWSFEED CHUẨN NGƯỜI THẬT
            loop_cycle = 0
            while True:
                loop_cycle += 1
                await set_exact_zoom_67(ws)

                # KIỂM TRA ĐIỀU HƯỚNG TỰ SỬA LỖI: Nếu tab bị lệch sang trang khác -> LẬP TỨC KÉO VỀ FACEBOOK
                url_check = await cdp_send(ws, "Runtime.evaluate", {"expression": "window.location.href", "returnByValue": True})
                curr_active_url = url_check.get("result", {}).get("value", "")
                if not curr_active_url or 'facebook.com' not in curr_active_url:
                    print(f"⚠️ {tag} Phát hiện URL đang ở '{curr_active_url}'. Tự động kéo ngay về Facebook Bảng Tin...")
                    await cdp_send(ws, "Runtime.evaluate", {"expression": "window.location.replace('https://www.facebook.com/');"})
                    await asyncio.sleep(4.0)
                    await cdp_send(ws, "Runtime.evaluate", {"expression": lock_nav_js})
                    continue

                # Cứ mỗi 5 vòng lặp, kiểm tra dọn sạch tab YouTube phát sinh ngầm nếu có
                if loop_cycle % 5 == 0:
                    try:
                        def _clean_extra_tabs():
                            u = f"http://127.0.0.1:{dport}/json"
                            req = urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'})
                            with urllib.request.urlopen(req, timeout=2) as resp:
                                t_list = json.loads(resp.read().decode('utf-8'))
                            for t in t_list:
                                if t.get('type') == 'page':
                                    t_url = t.get('url', '').lower()
                                    if 'youtube.com' in t_url or 'youtu.be' in t_url:
                                        urllib.request.urlopen(f"http://127.0.0.1:{dport}/json/close/{t.get('id')}", timeout=2)
                        await loop.run_in_executor(None, _clean_extra_tabs)
                    except Exception:
                        pass
                    # Bơm lại khóa bảo vệ điều hướng
                    await cdp_send(ws, "Runtime.evaluate", {"expression": lock_nav_js})

                elapsed = time.time() - start_time
                if elapsed >= target_duration_sec:
                    print(f"🏁 {tag} Đã đạt mốc thời gian mục tiêu ({target_m}m {target_s}s)! Tổng kết: {posts_read} bài đọc, {likes_count} likes, {comments_read_count} lần đọc cmt, {videos_watched} video đã xem.")
                    break

                curr_min = int(elapsed // 60)
                curr_sec = int(elapsed % 60)

                # Tìm bài viết ở trung tâm hoặc gần tầm nhìn hiện tại (dựa vào cấu trúc Like button và card container)
                find_post_js = """
                (() => {
                    // Đóng popups / dialogs cản trở nếu có
                    const popups = Array.from(document.querySelectorAll('[role="dialog"] [role="button"], [aria-label*="Đóng" i], [aria-label*="Close" i], button'));
                    for (const b of popups) {
                        const txt = (b.innerText || '').trim().toLowerCase();
                        const aria = (b.getAttribute('aria-label') || '').toLowerCase();
                        if (txt === 'để sau' || txt === 'lúc khác' || txt === 'không phải bây giờ' || txt === 'not now' ||
                            txt === 'đóng' || aria === 'đóng' || aria === 'close') {
                            try { b.click(); } catch(e){}
                        }
                    }

                    const likeBtns = Array.from(document.querySelectorAll('[role="button"]')).filter(b => {
                        const a = (b.getAttribute('aria-label') || '').toLowerCase();
                        return a.includes('thích về bài viết') || a.includes('bày tỏ cảm xúc thích') || a === 'thích' || a === 'like';
                    });

                    if (likeBtns.length === 0) return { found: false };

                    const viewportH = window.innerHeight;
                    let bestPost = null;
                    let minDistance = 999999;
                    const centerY = viewportH / 2;

                    for (let idx = 0; idx < likeBtns.length; idx++) {
                        const lb = likeBtns[idx];
                        let card = lb;
                        while (card && card !== document.body && card.offsetHeight < 180) {
                            card = card.parentElement;
                        }
                        if (!card) continue;

                        const rect = card.getBoundingClientRect();
                        // Ưu tiên bài viết đang nằm trong khung nhìn màn hình
                        if (rect.bottom > 140 && rect.top < viewportH * 0.85) {
                            const cCenter = rect.top + (rect.height / 2);
                            const dist = Math.abs(cCenter - centerY);
                            if (dist < minDistance) {
                                minDistance = dist;

                                const textNodes = Array.from(card.querySelectorAll('div[dir="auto"], span[dir="auto"]'))
                                    .map(e => (e.innerText || '').trim())
                                    .filter(t => t.length > 10 && !t.includes('Thích') && !t.includes('Chia sẻ') && !t.includes('Bình luận'));

                                // Nút comment: đảm bảo không phải thẻ link <a>
                                const cmtBtn = Array.from(card.querySelectorAll('[role="button"]')).find(b => {
                                    if (b.closest('a') || b.tagName.toLowerCase() === 'a' || b.getAttribute('href')) return false;
                                    const a = (b.getAttribute('aria-label') || '').toLowerCase();
                                    const t = (b.innerText || '').toLowerCase().trim();
                                    return a.includes('bình luận') || a.includes('comment') || t.includes('bình luận');
                                });

                                // NÚT XEM THÊM: BẮT BUỘC KHÔNG ĐƯỢC LÀ THẺ <a> HAY NẰM TRONG <a> (tránh link YouTube/ngoài)
                                const seeMoreBtn = Array.from(card.querySelectorAll('div[role="button"], span[role="button"]')).find(el => {
                                    if (el.closest('a') || el.tagName.toLowerCase() === 'a' || el.getAttribute('href')) return false;
                                    const t = (el.innerText || '').trim().toLowerCase();
                                    return t === 'xem thêm' || t === 'see more';
                                });

                                // Kiểm tra xem bài có chứa link ngoài / YouTube hay không
                                const hasExternalShare = Boolean(card.querySelector('a[href*="youtube.com"], a[href*="youtu.be"], a[href*="tiktok.com"], a[href*="/l.php"]'));

                                // Chỉ nhận video nếu là video native Facebook, KHÔNG tương tác nếu là bài share YouTube
                                const video = !hasExternalShare ? card.querySelector('video') : null;
                                const isLiked = lb.getAttribute('aria-pressed') === 'true' || (lb.getAttribute('aria-label') || '').toLowerCase().includes('gỡ thích');

                                // Tạo chữ ký duy nhất cho bài viết
                                const sig = (lb.getAttribute('aria-label') || '') + '::' + textNodes.slice(0, 2).join(' ');

                                bestPost = {
                                    found: true,
                                    btnIndex: idx,
                                    sig: sig.slice(0, 150),
                                    author: lb.getAttribute('aria-label') || 'Bài viết',
                                    canLike: !isLiked,
                                    hasCmtBtn: Boolean(cmtBtn),
                                    hasSeeMore: Boolean(seeMoreBtn),
                                    hasVideo: Boolean(video),
                                    hasExternalShare: hasExternalShare,
                                    preview: textNodes.join(' ').slice(0, 160)
                                };
                            }
                        }
                    }

                    if (bestPost) {
                        // Cuộn nhẹ bài viết vào vị trí dễ quan sát nhất
                        const targetLb = likeBtns[bestPost.btnIndex];
                        let card = targetLb;
                        while (card && card !== document.body && card.offsetHeight < 180) {
                            card = card.parentElement;
                        }
                        if (card) {
                            const rect = card.getBoundingClientRect();
                            if (rect.top < 40 || rect.top > 250) {
                                card.scrollIntoView({ behavior: 'smooth', block: 'center' });
                            }
                        }
                        return bestPost;
                    }

                    return { found: false };
                })()
                """
                r_post = await cdp_send(ws, "Runtime.evaluate", {"expression": find_post_js, "returnByValue": True})
                post_data = r_post.get("result", {}).get("value", {})

                # NẾU CHƯA TÌM THẤY BÀI HOẶC CUỐI TRANG: Dừng chờ tự nhiên người thật (10 - 15s), KHÔNG SPAM CUỘN
                if not post_data or not post_data.get("found"):
                    wait_loading = random.uniform(9.0, 14.0)
                    print(f"⏳ {tag} [{curr_min:02d}:{curr_sec:02d}] Tạm dừng {wait_loading:.1f}s đợi Facebook tải thêm bài viết mới...")
                    await asyncio.sleep(wait_loading)
                    # Cuộn nhẹ 280 - 400px
                    await cdp_send(ws, "Runtime.evaluate", {
                        "expression": f"window.scrollBy({{ top: {random.randint(280, 400)}, behavior: 'smooth' }});"
                    })
                    await asyncio.sleep(random.uniform(4.0, 7.0))
                    continue

                posts_read += 1
                post_sig = post_data.get("sig", "")
                preview = post_data.get("preview", "").replace("\n", " ")
                if not preview:
                    preview = post_data.get("author", "Bài viết hình ảnh / video")
                
                # -------------------------------------------------------------
                # 1. DỪNG LẠI ĐỌC BÀI VIẾT (DWELL TIME: 14 - 28 GIÂY)
                # -------------------------------------------------------------
                dwell_time = random.uniform(14.0, 24.0) + min(12.0, len(preview) / 18.0)
                print(f"👀 {tag} [{curr_min:02d}:{curr_sec:02d}] Dừng lại đọc bài ({dwell_time:.1f}s): \"{preview[:70]}...\"")

                # Chia nhịp đọc thành 3 giai đoạn tự nhiên
                part1 = dwell_time * 0.45
                part2 = dwell_time * 0.35
                part3 = dwell_time - part1 - part2

                await asyncio.sleep(part1)

                # Micro-scroll xuống 20 - 45px (mô phỏng mắt đọc xuống các dòng dưới)
                await cdp_send(ws, "Runtime.evaluate", {
                    "expression": f"window.scrollBy({{ top: {random.randint(20, 45)}, behavior: 'smooth' }});"
                })
                await asyncio.sleep(part2)

                # 18% xác suất cuộn nhẹ ngược lên 15 - 30px (xem lại hình ảnh hoặc tác giả)
                if random.random() < 0.18:
                    await cdp_send(ws, "Runtime.evaluate", {
                        "expression": f"window.scrollBy({{ top: -{random.randint(15, 30)}, behavior: 'smooth' }});"
                    })
                    await asyncio.sleep(random.uniform(1.5, 3.0))

                await asyncio.sleep(part3)

                # -------------------------------------------------------------
                # 2. BẤM "XEM THÊM" (SEE MORE) BÀI DÀI (35% XÁC SUẤT)
                # -------------------------------------------------------------
                if post_data.get("hasSeeMore") and random.random() < 0.35:
                    click_more_js = f"""
                    (() => {{
                        const likeBtns = Array.from(document.querySelectorAll('[role="button"]')).filter(b => {{
                            const a = (b.getAttribute('aria-label') || '').toLowerCase();
                            return a.includes('thích về bài viết') || a.includes('bày tỏ cảm xúc thích') || a === 'thích' || a === 'like';
                        }});
                        const targetLb = likeBtns[{post_data.get('btnIndex', 0)}];
                        if (!targetLb) return false;
                        let card = targetLb;
                        while (card && card !== document.body && card.offsetHeight < 180) {{ card = card.parentElement; }}
                        if (!card) return false;

                        // Chặn tuyệt đối thẻ <a> hoặc phần tử có link dẫn sang YouTube/ngoài
                        const seeMore = Array.from(card.querySelectorAll('div[role="button"], span[role="button"]')).find(el => {{
                            if (el.closest('a') || el.tagName.toLowerCase() === 'a' || el.getAttribute('href')) return false;
                            const t = (el.innerText || '').trim().toLowerCase();
                            return t === 'xem thêm' || t === 'see more';
                        }});
                        if (seeMore) {{
                            seeMore.click();
                            return true;
                        }}
                        return false;
                    }})()
                    """
                    r_more = await cdp_send(ws, "Runtime.evaluate", {"expression": click_more_js, "returnByValue": True})
                    if r_more.get("result", {}).get("value"):
                        more_wait = random.uniform(6.0, 12.0)
                        print(f"📖 {tag} Đã bấm 'Xem thêm' mở rộng bài viết, dừng đọc tiếp {more_wait:.1f}s...")
                        await asyncio.sleep(more_wait)

                # -------------------------------------------------------------
                # 3. NẾU CÓ VIDEO: BẬT TIẾNG & DỪNG LẠI XEM 20 - 45 GIÂY
                # -------------------------------------------------------------
                if post_data.get("hasVideo") and not post_data.get("hasExternalShare"):
                    videos_watched += 1
                    watch_sec = random.uniform(20.0, 45.0)
                    unmute_js = f"""
                    (() => {{
                        const likeBtns = Array.from(document.querySelectorAll('[role="button"]')).filter(b => {{
                            const a = (b.getAttribute('aria-label') || '').toLowerCase();
                            return a.includes('thích về bài viết') || a.includes('bày tỏ cảm xúc thích') || a === 'thích' || a === 'like';
                        }});
                        const targetLb = likeBtns[{post_data.get('btnIndex', 0)}];
                        if (!targetLb) return false;
                        let card = targetLb;
                        while (card && card !== document.body && card.offsetHeight < 180) {{ card = card.parentElement; }}
                        if (!card) return false;

                        // Không tương tác nếu có link YouTube trong bài
                        if (card.querySelector('a[href*="youtube.com"], a[href*="youtu.be"]')) return false;

                        const video = card.querySelector('video');
                        if (video) {{
                            video.muted = false;
                            video.volume = 0.8;
                            if (video.paused) video.play().catch(() => {{}});
                        }}

                        const unmuteBtn = card.querySelector('div[role="button"][aria-label*="Bật tiếng" i], div[role="button"][aria-label*="Bật âm thanh" i], div[role="button"][aria-label*="Unmute" i]');
                        if (unmuteBtn && !unmuteBtn.closest('a')) unmuteBtn.click();
                        return true;
                    }})()
                    """
                    await cdp_send(ws, "Runtime.evaluate", {"expression": unmute_js})
                    print(f"🎬 {tag} Gặp Video trên Feed: Đã BẬT TIẾNG và dừng lại chăm chú xem {watch_sec:.1f}s...")
                    await asyncio.sleep(watch_sec)

                # -------------------------------------------------------------
                # 4. THẢ THÍCH (LIKE) BÀI VIẾT (30% XÁC SUẤT)
                # -------------------------------------------------------------
                if post_data.get("canLike") and random.random() < 0.30:
                    like_act_js = f"""
                    (() => {{
                        const likeBtns = Array.from(document.querySelectorAll('[role="button"]')).filter(b => {{
                            const a = (b.getAttribute('aria-label') || '').toLowerCase();
                            return a.includes('thích về bài viết') || a.includes('bày tỏ cảm xúc thích') || a === 'thích' || a === 'like';
                        }});
                        const targetLb = likeBtns[{post_data.get('btnIndex', 0)}];
                        if (targetLb && !targetLb.closest('a')) {{
                            const pressed = targetLb.getAttribute('aria-pressed');
                            const label = (targetLb.getAttribute('aria-label') || '').toLowerCase();
                            if (pressed !== 'true' && !label.includes('gỡ thích') && !label.includes('unlike')) {{
                                targetLb.click();
                                return true;
                            }}
                        }}
                        return false;
                    }})()
                    """
                    r_like = await cdp_send(ws, "Runtime.evaluate", {"expression": like_act_js, "returnByValue": True})
                    if r_like.get("result", {}).get("value"):
                        likes_count += 1
                        pause_like = random.uniform(3.0, 5.5)
                        print(f"👍 {tag} Đã bấm THÍCH bài viết! (Tổng: {likes_count} likes). Nghỉ {pause_like:.1f}s.")
                        await asyncio.sleep(pause_like)

                # -------------------------------------------------------------
                # 5. MỞ XEM & ĐỌC BÌNH LUẬN (35% XÁC SUẤT)
                # -------------------------------------------------------------
                if post_data.get("hasCmtBtn") and random.random() < 0.35:
                    open_cmt_js = f"""
                    (() => {{
                        const likeBtns = Array.from(document.querySelectorAll('[role="button"]')).filter(b => {{
                            const a = (b.getAttribute('aria-label') || '').toLowerCase();
                            return a.includes('thích về bài viết') || a.includes('bày tỏ cảm xúc thích') || a === 'thích' || a === 'like';
                        }});
                        const targetLb = likeBtns[{post_data.get('btnIndex', 0)}];
                        if (!targetLb) return false;
                        let card = targetLb;
                        while (card && card !== document.body && card.offsetHeight < 180) {{ card = card.parentElement; }}
                        if (!card) return false;

                        const cmtBtn = Array.from(card.querySelectorAll('[role="button"]')).find(b => {{
                            if (b.closest('a') || b.tagName.toLowerCase() === 'a' || b.getAttribute('href')) return false;
                            const a = (b.getAttribute('aria-label') || '').toLowerCase();
                            const t = (b.innerText || '').toLowerCase().trim();
                            return a.includes('bình luận') || a.includes('comment') || t.includes('bình luận');
                        }});
                        if (cmtBtn) {{
                            cmtBtn.click();
                            return true;
                        }}
                        return false;
                    }})()
                    """
                    r_cmt = await cdp_send(ws, "Runtime.evaluate", {"expression": open_cmt_js, "returnByValue": True})
                    if r_cmt.get("result", {}).get("value"):
                        comments_read_count += 1
                        cmt_dwell = random.uniform(10.0, 20.0)

                        # Chờ bình luận hiển thị
                        await asyncio.sleep(random.uniform(2.5, 4.0))

                        # Cuộn nhẹ 60 - 90px để bình luận vào tầm mắt
                        await cdp_send(ws, "Runtime.evaluate", {
                            "expression": f"window.scrollBy({{ top: {random.randint(60, 90)}, behavior: 'smooth' }});"
                        })

                        # Bóc tách 1 đoạn bình luận mẫu hiển thị log
                        read_snippet_js = """
                        (() => {
                            const nodes = Array.from(document.querySelectorAll('div[dir="auto"], span[dir="auto"]'));
                            for (const n of nodes) {
                                if (n.closest('a')) continue;
                                const t = (n.innerText || '').trim();
                                if (t.length > 8 && t.length < 100 && !t.includes('Thích') && !t.includes('Phản hồi') && !t.includes('Chia sẻ')) {
                                    return t;
                                }
                            }
                            return "";
                        })()
                        """
                        r_snip = await cdp_send(ws, "Runtime.evaluate", {"expression": read_snippet_js, "returnByValue": True})
                        snippet = r_snip.get("result", {}).get("value", "")

                        if snippet:
                            print(f"💬 {tag} Đang mở xem & đọc bình luận ({cmt_dwell:.1f}s): \"{snippet}\" (Tổng: {comments_read_count} lần xem cmt)")
                        else:
                            print(f"💬 {tag} Đang mở xem & đọc bình luận ({cmt_dwell:.1f}s)... (Tổng: {comments_read_count} lần xem cmt)")

                        # 20% xác suất bấm "Xem thêm bình luận" nếu có
                        if random.random() < 0.20:
                            expand_cmts_js = """
                            (() => {
                                const moreCmtBtns = Array.from(document.querySelectorAll('div[role="button"], span[role="button"]')).find(el => {
                                    if (el.closest('a') || el.tagName.toLowerCase() === 'a' || el.getAttribute('href')) return false;
                                    const txt = (el.innerText || '').toLowerCase().trim();
                                    return txt.includes('xem thêm bình luận') || txt.includes('view more comments') ||
                                           txt.includes('xem các bình luận trước') || txt.includes('bình luận trước');
                                });
                                if (moreCmtBtns) {
                                    moreCmtBtns.click();
                                    return true;
                                }
                                return false;
                            })()
                            """
                            await cdp_send(ws, "Runtime.evaluate", {"expression": expand_cmts_js})
                            await asyncio.sleep(random.uniform(3.0, 5.0))

                        await asyncio.sleep(cmt_dwell)

                        # Cuộn ngược nhẹ lại vị trí ban đầu
                        await cdp_send(ws, "Runtime.evaluate", {
                            "expression": f"window.scrollBy({{ top: -{random.randint(40, 70)}, behavior: 'smooth' }});"
                        })
                        await asyncio.sleep(random.uniform(1.5, 3.0))

                # -------------------------------------------------------------
                # 6. KẾT THÚC BÀI VIẾT: NGHỈ 3 - 6 GIÂY RỒI MỚI CUỘN SANG BÀI TIẾP
                # -------------------------------------------------------------
                post_done_pause = random.uniform(3.0, 6.0)
                await asyncio.sleep(post_done_pause)

                # Cuộn mượt mà sang bài tiếp theo (420 - 680px)
                scroll_dist = random.randint(420, 680)
                await cdp_send(ws, "Runtime.evaluate", {
                    "expression": f"window.scrollBy({{ top: {scroll_dist}, behavior: 'smooth' }});"
                })

                # Nghỉ tiếp 4 - 7.5 giây sau khi cuộn trước khi bắt đầu bài mới
                between_pause = random.uniform(4.0, 7.5)
                print(f"📜 {tag} Lướt sang bài tiếp theo, tạm dừng {between_pause:.1f}s...")
                await asyncio.sleep(between_pause)

    except Exception as e:
        print(f"⚠️ {tag} Phiên kết thúc hoặc có tín hiệu dừng: {e}")
        return False

    return True


async def main_async(min_min, max_min, profile_filter=None):
    custom_keys = load_custom_keys()

    target_list = []
    for inst in INSTANCES:
        for pid in inst["profiles"]:
            if profile_filter and pid not in profile_filter:
                continue
            target_list.append((inst, pid))

    total = len(target_list)
    print("=" * 75)
    print(f"📰 BẮT ĐẦU KỊCH BẢN NUÔI FACEBOOK NEWSFEED NGƯỜI THẬT CHO {total} PROFILE")
    print(f"⏱️  Thời lượng: {min_min} - {max_min} phút mỗi profile (Random giây lẻ chống bot)")
    print(f"👓  Nhịp đọc: Dừng đọc bài 14 - 28s, có micro-scrolls đọc dòng & nhìn lại ảnh")
    print(f"🎬  Video: Tự động BẬT TIẾNG & dừng lại xem 20 - 45s nếu bài viết có video")
    print(f"❤️  Tương tác: 30% Thả Thích (Like), 35% Mở Xem & Đọc Bình Luận (10-20s)")
    print(f"🛑  An toàn: Tự động dừng khi người dùng chuyển tab hoặc đổi sang nền tảng khác")
    print("=" * 75)

    tasks = [
        farm_facebook_newsfeed_single_profile(idx, total, inst, pid, custom_keys, min_min, max_min)
        for idx, (inst, pid) in enumerate(target_list)
    ]

    results = await asyncio.gather(*tasks, return_exceptions=True)
    success_count = sum(1 for r in results if r is True)
    print("=" * 75)
    print(f"🏁 ĐÃ HOÀN TẤT PHIÊN NUÔI FACEBOOK NEWSFEED: {success_count}/{total} PROFILE THÀNH CÔNG.")
    print("=" * 75)


def main():
    parser = argparse.ArgumentParser(description="Kịch bản nuôi Facebook Newsfeed tự động chuẩn người thật cho 20 Profile AdsPower")
    parser.add_argument("--min-minutes", type=float, default=45, help="Số phút tối thiểu (mặc định: 45)")
    parser.add_argument("--max-minutes", type=float, default=75, help="Số phút tối đa (mặc định: 75)")
    parser.add_argument("--quick-test", action="store_true", help="Chế độ test nhanh 1-2 phút")
    parser.add_argument("--profiles", nargs="*", default=None, help="Chỉ định profile_id cụ thể")

    args = parser.parse_args()
    if args.quick_test:
        min_m, max_m = 1.0, 2.0
    else:
        min_m, max_m = args.min_minutes, args.max_minutes

    asyncio.run(main_async(min_m, max_m, args.profiles))


if __name__ == '__main__':
    main()
