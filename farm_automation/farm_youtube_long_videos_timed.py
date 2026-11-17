"""
Script nuôi YouTube Video Dài tự động cho 20 Profile AdsPower.
- Tự động mở YouTube (đóng tab cũ thừa, giữ 1 tab duy nhất).
- Chuẩn hóa mức thu phóng Zoom 67%.
- Thời lượng nuôi mục tiêu: khoảng 2 tiếng (~110 đến 130 phút, có phút và giây lẻ bất quy tắc chống bot).
- Thao tác qua lại tự nhiên như người dùng thật:
  * Lướt feed Trang Chủ, tìm và mở video dài bất kỳ (loại bỏ hoàn toàn Shorts và Ads).
  * Tự động bật âm thanh (Unmute), chỉnh âm lượng (75% - 95%).
  * Tự động Bỏ qua quảng cáo (Skip Ads) và đóng banner quảng cáo khi xuất hiện.
  * Random chất lượng video (720p / 1080p) và chế độ rạp chiếu phim (Theater Mode).
  * Thao tác tương tác trong lúc xem:
    + Cuộn nhẹ xuống xem mô tả & bình luận (10 - 25s) rồi cuộn mượt trở lại xem tiếp.
    + Xác suất 35% bấm Thích (Like) video sau khi xem được 30% - 70%.
    + Xác suất 12% bấm Đăng ký kênh (Subscribe).
    + Xác suất 15% tạm dừng (Pause) 5 - 12s như đang bận việc rồi Bấm Play xem tiếp.
    + Xác suất 10% tua nhẹ (Seek forward/backward vài giây).
  * Xem mỗi video dài từ 6 đến 15 phút (hoặc video kết thúc), sau đó chuyển tiếp:
    + 70% chọn video gợi ý liên quan ở cột bên phải (#related / #secondary).
    + 30% quay về Trang Chủ YouTube, lướt feed và chọn video dài mới.
  * Lặp lại liên tục qua lại cho đến khi đủ mốc thời gian ~2 tiếng!
"""

import os
import sys
import json
import time
import random
import asyncio
import argparse
import urllib.request

sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
sys.path.insert(0, r"C:\Affiliate")

import requests
import websockets
from open_all_adspower_profiles import INSTANCES, load_custom_keys, get_actual_port
from youtube_search_helper import (
    generate_dynamic_search_query,
    build_type_and_search_js,
    PICK_LONG_VIDEO_FROM_SEARCH_RESULTS_JS
)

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
            resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=12))
            if resp.get("id") == msg_id:
                return resp.get("result", {})
        except asyncio.TimeoutError:
            return {}

async def set_exact_zoom_67(ws):
    """Chuẩn hóa mức thu phóng 67% cho mọi tab."""
    try:
        await cdp_send(ws, "Runtime.evaluate", {
            "expression": "document.documentElement.style.zoom = ''; document.body.style.zoom = '';"
        })
        await cdp_send(ws, "Emulation.clearDeviceMetricsOverride", {})
        await asyncio.sleep(0.04)

        res_base = await cdp_send(ws, "Runtime.evaluate", {"expression": "window.devicePixelRatio", "returnByValue": True})
        base_dpr = float(res_base.get("result", {}).get("value") or 1.0)
        if base_dpr <= 0: base_dpr = 1.0

        target_dpr = 2.0 / 3.0 # 67%
        scale_factor = target_dpr / base_dpr

        await cdp_send(ws, "Emulation.setDeviceMetricsOverride", {
            "width": 0, "height": 0, "deviceScaleFactor": scale_factor, "mobile": False
        })
        return True
    except Exception:
        return False

DISMISS_DIALOGS_JS = """
(() => {
    const dismissBtns = Array.from(document.querySelectorAll('button, yt-button-shape, tp-yt-paper-button')).filter(b => {
        const t = (b.innerText || '').trim().toLowerCase();
        const a = (b.getAttribute('aria-label') || '').toLowerCase();
        return t.includes('bỏ qua') || t.includes('không, cảm ơn') || t.includes('để sau') ||
               t.includes('skip') || t.includes('no thanks') || a.includes('đóng') || a.includes('close');
    });
    if (dismissBtns.length > 0) {
        dismissBtns[0].click();
        return true;
    }
    return false;
})()
"""

HANDLE_ADS_AND_PLAY_JS = """
(() => {
    // 1. Tự động bấm nút Bỏ qua quảng cáo (Skip Ad)
    const skipSelectors = [
        '.ytp-skip-ad-button',
        '.ytp-ad-skip-button-modern',
        '.ytp-ad-skip-button',
        'button.ytp-ad-skip-button-slot',
        '.videoAdUiSkipButton',
        '[id^="skip-button:"] button'
    ];
    let skipped = false;
    for (const sel of skipSelectors) {
        const btn = document.querySelector(sel);
        if (btn && btn.offsetParent !== null) {
            btn.click();
            skipped = true;
            break;
        }
    }

    // Đóng banner quảng cáo che trên video
    const adCloseBtns = document.querySelectorAll('.ytp-ad-overlay-close-button');
    adCloseBtns.forEach(b => { if (b) b.click(); });

    // 2. Kiểm tra phần tử video chính
    const v = document.querySelector('video');
    if (!v) return { found: false, skipped: skipped };

    if (v.muted) v.muted = false;
    if (v.volume < 0.6) v.volume = 0.85;

    if (v.paused && !skipped) {
        v.play().catch(() => {});
    }

    return {
        found: true,
        skipped: skipped,
        currentTime: v.currentTime || 0,
        duration: v.duration || 0,
        paused: v.paused,
        muted: v.muted,
        volume: v.volume,
        title: document.title.replace(' - YouTube', '').trim()
    };
})()
"""

PICK_LONG_VIDEO_FROM_HOME_JS = """
(async () => {
    const delay = ms => new Promise(r => setTimeout(r, ms));
    
    // 1. Cuộn feed 3 lần mô phỏng người thật tìm video
    window.scrollBy({ top: 350 + Math.floor(Math.random() * 200), behavior: 'smooth' });
    await delay(1500 + Math.floor(Math.random() * 600));

    window.scrollBy({ top: 450 + Math.floor(Math.random() * 250), behavior: 'smooth' });
    await delay(1800 + Math.floor(Math.random() * 600));

    window.scrollBy({ top: -(120 + Math.floor(Math.random() * 80)), behavior: 'smooth' });
    await delay(1200 + Math.floor(Math.random() * 400));

    // 2. Tìm danh sách video dài (loại bỏ hoàn toàn Shorts và Quảng cáo)
    const items = Array.from(document.querySelectorAll('ytd-rich-item-renderer, ytd-video-renderer, ytd-rich-grid-media'));
    const longVideos = [];

    items.forEach((item, idx) => {
        // Loại trừ Shorts shelves
        if (item.closest('ytd-reel-shelf-renderer') || 
            item.closest('ytd-rich-shelf-renderer[is-shorts]') ||
            item.closest('[is-shorts]') ||
            item.querySelector('ytd-reel-item-renderer')) {
            return;
        }

        // Loại trừ Quảng cáo
        if (item.querySelector('.ytd-ad-slot-renderer') || 
            item.querySelector('badge-shape[aria-label*="Được tài trợ"]') ||
            item.querySelector('badge-shape[aria-label*="Sponsored"]') ||
            item.innerText.includes('Được tài trợ') ||
            item.innerText.includes('Sponsored')) {
            return;
        }

        // Tìm link video dài (/watch?v=)
        const link = item.querySelector('a#video-title-link, a[href*="/watch?v="]');
        if (!link || !link.href || link.href.includes('/shorts/')) return;

        const titleEl = item.querySelector('#video-title, h3, .yt-lockup-metadata-view-model-wiz__title');
        const title = titleEl ? titleEl.innerText.trim() : (link.getAttribute('title') || link.getAttribute('aria-label') || '');
        if (!title) return;

        longVideos.push({
            index: idx,
            href: link.href,
            title: title
        });
    });

    if (longVideos.length === 0) {
        return { success: false, msg: 'Không tìm thấy video dài trên feed' };
    }

    const chosen = longVideos[Math.floor(Math.random() * Math.min(longVideos.length, 6))];
    window.location.href = chosen.href;

    return {
        success: true,
        title: chosen.title,
        href: chosen.href,
        totalFound: longVideos.length
    };
})()
"""

PICK_SUGGESTED_LONG_VIDEO_JS = """
(async () => {
    const delay = ms => new Promise(r => setTimeout(r, ms));
    
    // Cuộn nhẹ cột bên phải để tải thêm gợi ý
    window.scrollBy({ top: 250, behavior: 'smooth' });
    await delay(1200);

    const cards = Array.from(document.querySelectorAll(
        '#related yt-lockup-view-model, ' +
        'ytd-watch-next-secondary-results-renderer yt-lockup-view-model, ' +
        '#secondary yt-lockup-view-model, ' +
        '#related ytd-compact-video-renderer, ' +
        '#secondary ytd-compact-video-renderer, ' +
        'ytd-compact-video-renderer'
    ));

    const candidates = [];
    const currentUrl = window.location.href;

    cards.forEach((card, i) => {
        // Bỏ qua shorts
        if (card.querySelector('[is-shorts]') || card.querySelector('ytd-reel-item-renderer') || card.closest('ytd-reel-shelf-renderer')) {
            return;
        }
        // Bỏ qua quảng cáo
        if (card.innerText.includes('Được tài trợ') || card.innerText.includes('Sponsored') || card.querySelector('.ytd-ad-slot-renderer')) {
            return;
        }

        const link = card.querySelector('a[href*="/watch?v="]');
        if (!link || !link.href || link.href.includes('/shorts/') || link.href === currentUrl) return;

        const titleEl = card.querySelector('h3, #video-title, .yt-lockup-metadata-view-model-wiz__title');
        const title = titleEl ? titleEl.innerText.trim() : (link.getAttribute('title') || 'Video Gợi Ý ' + (i + 1));

        candidates.push({ title: title, href: link.href, el: link });
    });

    if (candidates.length === 0) {
        // Fallback: tìm bất kỳ link watch nào không phải shorts
        const links = Array.from(document.querySelectorAll('a[href*="/watch?v="]')).filter(a => !a.href.includes('/shorts/') && a.href !== currentUrl);
        if (links.length > 0) {
            const ch = links[Math.floor(Math.random() * Math.min(links.length, 5))];
            window.location.href = ch.href;
            return { success: true, title: ch.innerText || 'Video liên quan', href: ch.href, method: 'fallback_links' };
        }
        return { success: false, msg: 'Không tìm thấy video gợi ý dài' };
    }

    const chosen = candidates[Math.floor(Math.random() * Math.min(candidates.length, 5))];
    window.location.href = chosen.href;

    return {
        success: true,
        title: chosen.title,
        href: chosen.href,
        method: 'suggested_card'
    };
})()
"""

READ_COMMENTS_AND_SCROLL_BACK_JS = """
(async () => {
    const delay = ms => new Promise(r => setTimeout(r, ms));
    
    // 1. Cuộn xuống khu vực bình luận
    const scrollDownDist = 500 + Math.floor(Math.random() * 350);
    window.scrollBy({ top: scrollDownDist, behavior: 'smooth' });
    
    // Dừng đọc bình luận / xem phản hồi từ 8 - 18 giây
    const readSec = 8 + Math.floor(Math.random() * 11);
    await delay(readSec * 1000);

    // 2. Cuộn mượt trở lại xem video
    window.scrollTo({ top: 0, behavior: 'smooth' });
    await delay(1200);

    return { done: true, readSec: readSec };
})()
"""

LIKE_VIDEO_JS = """
(() => {
    const likeBtn = Array.from(document.querySelectorAll('like-button-view-model button, #segmented-like-button button, button[aria-label*="thích video"], button[aria-label*="like this video"]')).find(b => {
        const a = (b.getAttribute('aria-label') || '').toLowerCase();
        return (a.includes('thích') || a.includes('like')) && !a.includes('không thích') && !a.includes('dislike');
    });

    if (likeBtn) {
        const isPressed = likeBtn.getAttribute('aria-pressed') === 'true';
        if (!isPressed) {
            likeBtn.click();
            return { done: true, label: likeBtn.getAttribute('aria-label') || 'Like' };
        }
    }
    return { done: false, msg: 'already_liked_or_not_found' };
})()
"""

SUBSCRIBE_CHANNEL_JS = """
(() => {
    const subBtn = Array.from(document.querySelectorAll('#subscribe-button button, ytd-subscribe-button-renderer button')).find(b => {
        const t = (b.innerText || '').trim().toLowerCase();
        const a = (b.getAttribute('aria-label') || '').toLowerCase();
        const isSub = (t === 'đăng ký' || t === 'subscribe' || a.startsWith('đăng ký') || a.startsWith('subscribe'));
        const isAlready = a.includes('hủy đăng ký') || a.includes('đã đăng ký') || t.includes('subscribed');
        return isSub && !isAlready;
    });

    if (subBtn) {
        subBtn.click();
        return { done: true, label: subBtn.getAttribute('aria-label') || 'Subscribe' };
    }
    return { done: false, msg: 'already_sub_or_not_found' };
})()
"""

RANDOM_QUALITY_OR_THEATER_JS = """
(async () => {
    // 35% xác suất bấm Theater mode (Chế độ rạp chiếu phim)
    let toggledTheater = false;
    if (Math.random() < 0.35) {
        const theaterBtn = document.querySelector('button.ytp-size-button');
        if (theaterBtn) {
            theaterBtn.click();
            toggledTheater = true;
        }
    }
    return { theater: toggledTheater };
})()
"""

async def perform_youtube_search_and_pick(ws, pid, tag):
    """
    Thực hiện quy trình tìm kiếm chuẩn người dùng thật:
    1. Gõ từ khóa chủ đề kênh vào thanh tìm kiếm (có độ trễ từng phím).
    2. Nhấn phím ENTER (gửi lệnh phần cứng qua CDP Input.dispatchKeyEvent).
    3. Đảm bảo chuyển sang trang kết quả tìm kiếm (/results).
    4. Cuộn lướt duyệt kết quả tìm kiếm (lướt từ từ, dừng lại đọc tiêu đề).
    5. Chọn mở 1 video dài (bỏ qua Shorts & Quảng cáo).
    """
    query_text, ch_name = generate_dynamic_search_query(pid)
    print(f"🔍 {tag} [{ch_name}] Bắt đầu tìm kiếm: '{query_text}'...")

    # 1. Gõ từ khóa
    type_js = build_type_and_search_js(query_text)
    r_type = await cdp_send(ws, "Runtime.evaluate", {
        "expression": type_js,
        "awaitPromise": True,
        "returnByValue": True
    })
    t_val = r_type.get("result", {}).get("value", {})
    if not t_val.get("success"):
        print(f"  ⚠️ {tag} Không tìm thấy ô search, điều hướng thẳng sang trang kết quả...")
        import urllib.parse
        await cdp_send(ws, "Page.navigate", {"url": f"https://www.youtube.com/results?search_query={urllib.parse.quote(query_text)}"})
        await asyncio.sleep(4.0)
    else:
        print(f"  ⌨️ {tag} Đã gõ xong từ khóa vào thanh tìm kiếm")
        await asyncio.sleep(random.uniform(0.6, 1.0))

        # 2. Bấm phím ENTER (Hardware-level key via CDP)
        print(f"  🔘 {tag} Nhấn nút Tìm kiếm (phím ENTER)...")
        await cdp_send(ws, "Input.dispatchKeyEvent", {
            "type": "rawKeyDown",
            "windowsVirtualKeyCode": 13,
            "unmodifiedText": "\r",
            "text": "\r",
            "key": "Enter",
            "code": "Enter"
        })
        await cdp_send(ws, "Input.dispatchKeyEvent", {
            "type": "keyUp",
            "windowsVirtualKeyCode": 13,
            "unmodifiedText": "\r",
            "text": "\r",
            "key": "Enter",
            "code": "Enter"
        })

        # Đợi 2.5s và kiểm tra đã vào trang kết quả chưa
        await asyncio.sleep(2.5)
        eval_u = await cdp_send(ws, "Runtime.evaluate", {"expression": "window.location.href", "returnByValue": True})
        cur_u = eval_u.get("result", {}).get("value", "")

        if "/results" not in cur_u:
            # Fallback điều hướng trực tiếp
            import urllib.parse
            print(f"  ⚠️ {tag} Chưa vào trang kết quả, điều hướng trực tiếp...")
            await cdp_send(ws, "Page.navigate", {"url": f"https://www.youtube.com/results?search_query={urllib.parse.quote(query_text)}"})
            await asyncio.sleep(4.0)
        else:
            await asyncio.sleep(1.5)

    # 3 & 4. Lướt lướt kết quả tìm kiếm và chọn video dài
    print(f"  📜 {tag} Đang lướt lướt xem các video kết quả tìm kiếm...")
    r_pick = await cdp_send(ws, "Runtime.evaluate", {
        "expression": PICK_LONG_VIDEO_FROM_SEARCH_RESULTS_JS,
        "awaitPromise": True,
        "returnByValue": True
    })
    p_res = r_pick.get("result", {}).get("value", {})
    if p_res.get("success"):
        v_title = p_res.get("title", "Video Tìm Kiếm")
        print(f"🎬 {tag} Đã chọn mở video dài từ tìm kiếm: '{v_title[:45]}...' (trong {p_res.get('totalCandidates', 1)} video)")
        await asyncio.sleep(random.uniform(4.0, 5.5))
        return True, v_title
    else:
        print(f"  ⚠️ {tag} Không chọn được video từ search, quay về Trang Chủ...")
        await cdp_send(ws, "Page.navigate", {"url": "https://www.youtube.com/"})
        await asyncio.sleep(4.5)
        return False, ""

async def farm_youtube_long_videos_single_profile(idx, total, inst, pid, custom_keys, min_min=110, max_min=130):
    """Quy trình nuôi YouTube Video Dài độc lập cho 1 profile AdsPower."""
    nick = inst["name"]
    loop = asyncio.get_running_loop()

    # Tính thời lượng phiên nuôi với số giây lẻ bất quy tắc (~2 tiếng)
    min_sec = int(min_min * 60)
    max_sec = int(max_min * 60)
    target_duration_sec = random.randint(min_sec, max_sec) + random.randint(5, 55)
    target_m = target_duration_sec // 60
    target_s = target_duration_sec % 60

    tag = f"[{idx+1:02d}/{total:02d}][{nick} - {pid}]"
    print(f"🎬 {tag} Bắt đầu nuôi YouTube Video Dài. Mục tiêu: {target_m} phút {target_s} giây (~2 tiếng).")

    dport = await get_active_debug_port(inst, pid, custom_keys)
    if not dport:
        print(f"❌ {tag} Không thể kết nối hoặc khởi động profile.")
        return False

    # 1. Lấy danh sách tab và dọn dẹp (đóng tab cũ thừa, giữ 1 tab YouTube duy nhất)
    try:
        def _get_tabs():
            url = f"http://127.0.0.1:{dport}/json"
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=3) as resp:
                return json.loads(resp.read().decode('utf-8'))
        tabs = await loop.run_in_executor(None, _get_tabs)
        pages = [t for t in tabs if t.get('type') == 'page']
        if not pages:
            print(f"❌ {tag} Không tìm thấy trang nào đang mở.")
            return False

        yt_pages = [t for t in pages if 'youtube.com' in t.get('url', '')]
        target_tab = yt_pages[0] if yt_pages else pages[0]
        target_tab_id = target_tab.get('id')

        # Đóng tab thừa
        for p in pages:
            p_id = p.get('id')
            if p_id and p_id != target_tab_id:
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{dport}/json/close/{p_id}", timeout=2)
                except Exception:
                    pass

        ws_url = target_tab.get('webSocketDebuggerUrl')
        if not ws_url:
            print(f"❌ {tag} Không có WebSocket URL.")
            return False
    except Exception as e:
        print(f"❌ {tag} Lỗi khi chuẩn bị tab: {e}")
        return False

    start_time = time.time()
    videos_watched = 0
    search_count = 0
    like_count = 0
    sub_count = 0

    try:
        async with websockets.connect(ws_url, max_size=2**24) as ws:
            # Đảm bảo Zoom 67%
            await set_exact_zoom_67(ws)

            # 2. Điều hướng vào YouTube Trang Chủ (nếu đang ở trang khác hoặc đang ở Shorts)
            cur_url = target_tab.get('url', '')
            if 'youtube.com' not in cur_url or '/shorts/' in cur_url:
                print(f"🌐 {tag} Điều hướng về YouTube Trang Chủ...")
                await cdp_send(ws, "Page.navigate", {"url": "https://www.youtube.com/"})
                await asyncio.sleep(random.uniform(4.5, 6.0))
            else:
                await asyncio.sleep(1.5)

            # Đóng dialogs
            await cdp_send(ws, "Runtime.evaluate", {"expression": DISMISS_DIALOGS_JS})
            await set_exact_zoom_67(ws)

            # VÒNG LẶP NUÔI XEM VIDEO DÀI LIÊN TỤC (~2 TIẾNG)
            while True:
                elapsed = time.time() - start_time
                if elapsed >= target_duration_sec:
                    print(f"🏁 {tag} Đã đạt mốc thời gian mục tiêu ({target_m}m {target_s}s)! Hoàn thành phiên nuôi video dài.")
                    break

                curr_min = int(elapsed // 60)
                await set_exact_zoom_67(ws)

                # KIỂM TRA ĐANG Ở TRANG WATCH HAY TRANG KHÁC
                eval_url = await cdp_send(ws, "Runtime.evaluate", {"expression": "window.location.href", "returnByValue": True})
                current_href = eval_url.get("result", {}).get("value", "")

                is_watching = "/watch?v=" in current_href

                if not is_watching:
                    is_search_page = "/results" in current_href
                    if is_search_page:
                        # ĐANG Ở TRANG KẾT QUẢ TÌM KIẾM -> LƯỚT VÀ CHỌN VIDEO DÀI
                        print(f"📜 {tag} Đang ở trang kết quả tìm kiếm, lướt & chọn video dài...")
                        r_pick_search = await cdp_send(ws, "Runtime.evaluate", {
                            "expression": PICK_LONG_VIDEO_FROM_SEARCH_RESULTS_JS,
                            "awaitPromise": True,
                            "returnByValue": True
                        })
                        ps_val = r_pick_search.get("result", {}).get("value", {})
                        if ps_val.get("success"):
                            v_title = ps_val.get("title", "Video Dài")
                            search_count += 1
                            print(f"🎬 {tag} Đã chọn mở video dài từ tìm kiếm: '{v_title[:45]}...'")
                            await asyncio.sleep(random.uniform(4.0, 5.5))
                        else:
                            await cdp_send(ws, "Page.navigate", {"url": "https://www.youtube.com/"})
                            await asyncio.sleep(5.0)
                            continue
                    else:
                        # XÁC SUẤT 50% TÌM KIẾM THEO CHỦ ĐỀ KÊNH, 50% LƯỚT FEED TRANG CHỦ
                        if random.random() < 0.50:
                            s_ok, s_title = await perform_youtube_search_and_pick(ws, pid, tag)
                            if s_ok:
                                search_count += 1
                            else:
                                continue
                        else:
                            # LƯỚT FEED TRANG CHỦ & CHỌN MỞ VIDEO DÀI
                            print(f"👀 {tag} Đang lướt feed Trang Chủ tìm video dài để xem...")
                            r_pick = await cdp_send(ws, "Runtime.evaluate", {
                                "expression": PICK_LONG_VIDEO_FROM_HOME_JS,
                                "awaitPromise": True,
                                "returnByValue": True
                            })
                            p_val = r_pick.get("result", {}).get("value", {})
                            if not p_val.get("success"):
                                # Fallback điều hướng trực tiếp
                                await cdp_send(ws, "Page.navigate", {"url": "https://www.youtube.com/"})
                                await asyncio.sleep(5.0)
                                continue

                            v_title = p_val.get("title", "Video Dài")
                            print(f"🎬 {tag} Mở xem video mới từ Trang Chủ: '{v_title[:45]}...'")
                            await asyncio.sleep(random.uniform(4.0, 5.5))
                
                # BẮT ĐẦU XEM VIDEO DÀI HIỆN TẠI
                videos_watched += 1
                # Quyết định thời lượng xem video này: từ 6 đến 15 phút (hoặc 1.0 đến 2.0 phút nếu quick_test)
                if min_min <= 5: # Quick test mode
                    watch_this_video_sec = random.uniform(30.0, 60.0)
                else:
                    watch_this_video_sec = random.uniform(360.0, 900.0) # 6 - 15 phút

                # Tính thời gian tương tác (like / comment)
                interact_like_time = watch_this_video_sec * random.uniform(0.35, 0.70)
                interact_comment_time = watch_this_video_sec * random.uniform(0.20, 0.50)
                
                liked_this_video = False
                subbed_this_video = False
                comment_read_done = False
                theater_set = False

                vid_start = time.time()
                print(f"▶️ {tag} [Video #{videos_watched}] Xem dự kiến: {watch_this_video_sec/60:.1f} phút | Tiến độ: {curr_min}m/{target_m}m")

                # Vòng lặp nhỏ trong lúc xem 1 video
                while (time.time() - vid_start) < watch_this_video_sec:
                    # Kiểm tra tổng thời gian toàn phiên
                    if (time.time() - start_time) >= target_duration_sec:
                        break

                    vid_elapsed = time.time() - vid_start

                    # 1. Định kỳ xử lý Ads & đảm bảo Video đang phát + Unmute
                    r_ads = await cdp_send(ws, "Runtime.evaluate", {
                        "expression": HANDLE_ADS_AND_PLAY_JS,
                        "returnByValue": True
                    })
                    ad_val = r_ads.get("result", {}).get("value", {})
                    if ad_val.get("skipped"):
                        print(f"  ⏭️ {tag} Đã tự động bấm Bỏ qua quảng cáo (Skip Ad)!")

                    # 2. Sau 20s đầu: Thử bật chế độ rạp hoặc random chất lượng
                    if not theater_set and vid_elapsed > 20:
                        theater_set = True
                        await cdp_send(ws, "Runtime.evaluate", {
                            "expression": RANDOM_QUALITY_OR_THEATER_JS,
                            "awaitPromise": True,
                            "returnByValue": True
                        })

                    # 3. Thao tác cuộn xuống đọc bình luận / mô tả
                    if not comment_read_done and vid_elapsed >= interact_comment_time:
                        comment_read_done = True
                        print(f"  💬 {tag} Cuộn xuống đọc mô tả & bình luận người xem...")
                        await cdp_send(ws, "Runtime.evaluate", {
                            "expression": READ_COMMENTS_AND_SCROLL_BACK_JS,
                            "awaitPromise": True,
                            "returnByValue": True
                        })

                    # 4. Tương tác Like video (xác suất 35%)
                    if not liked_this_video and vid_elapsed >= interact_like_time:
                        liked_this_video = True
                        if random.random() < 0.35:
                            r_like = await cdp_send(ws, "Runtime.evaluate", {
                                "expression": LIKE_VIDEO_JS,
                                "returnByValue": True
                            })
                            l_res = r_like.get("result", {}).get("value", {})
                            if l_res.get("done"):
                                like_count += 1
                                print(f"  👍 {tag} Đã bấm Thích video dài (Tổng: {like_count})")

                        # Xác suất 12% Đăng ký kênh
                        if not subbed_this_video and random.random() < 0.12:
                            subbed_this_video = True
                            r_sub = await cdp_send(ws, "Runtime.evaluate", {
                                "expression": SUBSCRIBE_CHANNEL_JS,
                                "returnByValue": True
                            })
                            s_res = r_sub.get("result", {}).get("value", {})
                            if s_res.get("done"):
                                sub_count += 1
                                print(f"  🔔 {tag} Đã bấm Đăng ký kênh (Tổng: {sub_count})")

                    # 5. Thao tác phụ: 15% tạm dừng 5-10s rồi xem tiếp, 10% tua nhẹ
                    if random.random() < 0.08 and vid_elapsed > 60:
                        # Tạm dừng xíu
                        await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "rawKeyDown", "windowsVirtualKeyCode": 75, "code": "KeyK", "key": "k"})
                        await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "keyUp", "windowsVirtualKeyCode": 75, "code": "KeyK", "key": "k"})
                        pause_sec = random.uniform(4.0, 9.0)
                        await asyncio.sleep(pause_sec)
                        # Bấm play tiếp
                        await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "rawKeyDown", "windowsVirtualKeyCode": 75, "code": "KeyK", "key": "k"})
                        await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "keyUp", "windowsVirtualKeyCode": 75, "code": "KeyK", "key": "k"})

                    # Chờ nhịp tiếp theo (15 - 25 giây kiểm tra 1 lần)
                    await asyncio.sleep(random.uniform(15.0, 25.0))

                # ĐÃ XONG 1 VIDEO DÀI -> THAO TÁC QUA LẠI: CHUYỂN SANG VIDEO TIẾP THEO
                # Tỷ lệ tự nhiên: 45% Video gợi ý (#related), 35% Search theo chủ đề kênh, 20% Về Trang Chủ
                rnd_val = random.random()
                if rnd_val < 0.45:
                    switch_method = "suggested"
                elif rnd_val < 0.80:
                    switch_method = "search"
                else:
                    switch_method = "home"

                print(f"🔄 {tag} Chuyển video qua lại (Phương thức: {switch_method})...")

                if switch_method == "suggested":
                    r_sug = await cdp_send(ws, "Runtime.evaluate", {
                        "expression": PICK_SUGGESTED_LONG_VIDEO_JS,
                        "awaitPromise": True,
                        "returnByValue": True
                    })
                    s_val = r_sug.get("result", {}).get("value", {})
                    if s_val.get("success"):
                        print(f"  👉 {tag} Chọn video gợi ý: '{s_val.get('title', '')[:45]}...'")
                        await asyncio.sleep(random.uniform(4.0, 6.0))
                    else:
                        # Fallback về trang chủ
                        await cdp_send(ws, "Page.navigate", {"url": "https://www.youtube.com/"})
                        await asyncio.sleep(random.uniform(4.0, 6.0))
                elif switch_method == "search":
                    s_ok, s_title = await perform_youtube_search_and_pick(ws, pid, tag)
                    if s_ok:
                        search_count += 1
                    else:
                        await cdp_send(ws, "Page.navigate", {"url": "https://www.youtube.com/"})
                        await asyncio.sleep(random.uniform(4.0, 6.0))
                else:
                    await cdp_send(ws, "Page.navigate", {"url": "https://www.youtube.com/"})
                    await asyncio.sleep(random.uniform(4.0, 6.0))

            total_elapsed_min = (time.time() - start_time) / 60
            print(f"🎉 {tag} KẾT THÚC: Xem {videos_watched} video dài | {search_count} lần tìm kiếm | {like_count} like | {sub_count} sub | Tổng: {total_elapsed_min:.1f} phút.")
            return True

    except Exception as e:
        print(f"❌ {tag} Lỗi trong phiên nuôi video dài: {e}")
        return False

async def main_async(min_min=110, max_min=130, profile_filter=None):
    custom_keys = load_custom_keys()

    target_list = []
    for inst in INSTANCES:
        for pid in inst["profiles"]:
            if profile_filter and pid not in profile_filter:
                continue
            target_list.append((inst, pid))

    total = len(target_list)
    print("=" * 75)
    print(f"🎬 BẮT ĐẦU KỊCH BẢN NUÔI YOUTUBE VIDEO DÀI (~2 TIẾNG) CHO {total} PROFILE ADSPOWER")
    print(f"⏱️  Thời lượng: {min_min:.0f} - {max_min:.0f} phút mỗi profile (Random giây lẻ chống bot)")
    print(f"🔊  Âm thanh: Tự động Unmute & Chỉnh âm lượng")
    print(f"⏭️  Quảng cáo: Tự động Bỏ qua quảng cáo (Skip Ad) & Tắt banner")
    print(f"💬  Thao tác qua lại: Lướt feed, đọc cmt, Like (35%), Sub (12%), đổi video liên tục")
    print("=" * 75)

    tasks = [
        farm_youtube_long_videos_single_profile(idx, total, inst, pid, custom_keys, min_min, max_min)
        for idx, (inst, pid) in enumerate(target_list)
    ]

    results = await asyncio.gather(*tasks, return_exceptions=True)
    success_count = sum(1 for r in results if r is True)
    print("=" * 75)
    print(f"🏁 ĐÃ HOÀN TẤT TOÀN BỘ PHIÊN NUÔI VIDEO DÀI: {success_count}/{total} PROFILE THÀNH CÔNG.")
    print("=" * 75)

def main():
    parser = argparse.ArgumentParser(description="Kịch bản nuôi YouTube Video Dài (~2 Tiếng) tự động cho 20 Profile AdsPower")
    parser.add_argument("--min-minutes", type=float, default=110, help="Số phút tối thiểu (mặc định: 110 ~1.8 tiếng)")
    parser.add_argument("--max-minutes", type=float, default=130, help="Số phút tối đa (mặc định: 130 ~2.2 tiếng)")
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
