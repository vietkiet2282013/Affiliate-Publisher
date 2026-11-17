"""
Script nuôi Reels Facebook tự động cho 20 Profile AdsPower.
- Tự động mở Facebook (đóng tab cũ, giữ 1 tab duy nhất).
- Lướt Bảng tin (News Feed) tìm khay Reels và bấm vào xem Reel.
- Tự động bật âm thanh (Unmute).
- Thời lượng nuôi ngẫu nhiên từ 60 đến 90 phút (có phút và giây lẻ bất quy tắc).
- Tương tác tự nhiên người thật:
  * 10% lướt nhanh video sau 2-5 giây (skip video không hứng thú).
  * Đến 50% - 80% độ dài video: 35% xác suất Like / Thả Tim (Yêu thích) / Haha, 12% Follow kênh.
  * Xem hết 100% video rồi chuyển sang video tiếp theo bằng phím ArrowDown.
  * Hết thời gian nuôi: xem nốt trọn vẹn video hiện tại rồi dừng lại tự nhiên.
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
            resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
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
        if base_dpr <= 0: base_dpr = 1.0

        target_dpr = 2.0 / 3.0 # 67%
        scale_factor = target_dpr / base_dpr

        await cdp_send(ws, "Emulation.setDeviceMetricsOverride", {
            "width": 0, "height": 0, "deviceScaleFactor": scale_factor, "mobile": False
        })
        return True
    except Exception:
        return False

async def farm_facebook_reels_single_profile(idx, total, inst, pid, custom_keys, min_min=60, max_min=90):
    """Quy trình nuôi Facebook Reels độc lập cho 1 profile AdsPower."""
    nick = inst["name"]
    loop = asyncio.get_running_loop()

    # Tính thời lượng phiên nuôi với số giây lẻ bất quy tắc (chống nhận diện bot)
    min_sec = int(min_min * 60)
    max_sec = int(max_min * 60)
    target_duration_sec = random.randint(min_sec, max_sec) + random.randint(7, 53)
    target_m = target_duration_sec // 60
    target_s = target_duration_sec % 60

    tag = f"[{idx+1:02d}/{total:02d}][{nick} - {pid}]"
    print(f"🚀 {tag} Bắt đầu nuôi Reels. Mục tiêu: {target_m} phút {target_s} giây.")

    dport = await get_active_debug_port(inst, pid, custom_keys)
    if not dport:
        print(f"❌ {tag} Không thể kết nối hoặc khởi động profile.")
        return False

    # 1. Lấy danh sách tab và dọn dẹp (đóng tất cả tab thừa, giữ lại duy nhất 1 tab)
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
            for p in pages:
                p_id = p.get('id')
                if p_id and p_id != target_tab.get('id'):
                    try:
                        urllib.request.urlopen(f"http://127.0.0.1:{dport}/json/close/{p_id}", timeout=2)
                    except Exception:
                        pass
        else:
            # Chưa có tab Facebook (ví dụ tab đang mở YouTube): Mở tab mới Facebook sạch
            try:
                def _open_fb_new():
                    req = urllib.request.Request(f"http://127.0.0.1:{dport}/json/new?https://www.facebook.com/", headers={'User-Agent': 'Mozilla/5.0'}, method='PUT')
                    with urllib.request.urlopen(req, timeout=3) as resp:
                        return json.loads(resp.read().decode('utf-8'))
                target_tab = await loop.run_in_executor(None, _open_fb_new)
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
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{dport}/json/activate/{target_tab_id}", timeout=2)
        except Exception:
            pass

        ws_url = target_tab.get('webSocketDebuggerUrl')
        if not ws_url:
            print(f"❌ {tag} Không có WebSocket URL.")
            return False
    except Exception as e:
        print(f"❌ {tag} Lỗi khi xử lý tab: {e}")
        return False

    # 2. Bắt đầu phiên điều khiển CDP
    start_time = time.time()
    video_count = 0
    like_count = 0
    follow_count = 0

    try:
        async with websockets.connect(ws_url, max_size=2**24) as ws:
            await cdp_send(ws, "Page.enable", {})
            # Đảm bảo mức thu phóng tab ở mức 67%
            await set_exact_zoom_67(ws)

            # 2.1. Điều hướng vào Facebook hoặc chuyển sang Reels
            cur_url_res = await cdp_send(ws, "Runtime.evaluate", {"expression": "window.location.href", "returnByValue": True})
            cur_url = cur_url_res.get("result", {}).get("value", "") or target_tab.get('url', '')
            if '/reel/' not in cur_url:
                print(f"🌐 {tag} Điều hướng đến Facebook Bảng Tin...")
                await cdp_send(ws, "Runtime.evaluate", {"expression": "window.location.replace('https://www.facebook.com/');"})
                await cdp_send(ws, "Page.navigate", {"url": "https://www.facebook.com/"})
                await asyncio.sleep(random.uniform(4.0, 6.0))

                # Đóng các popup hoặc thông báo cản trở nếu có
                close_popups_js = """
                (() => {
                    const btns = Array.from(document.querySelectorAll('[role="button"], button'));
                    for (const b of btns) {
                        const t = (b.innerText || '').trim().toLowerCase();
                        const a = (b.getAttribute('aria-label') || '').toLowerCase();
                        if (t === 'để sau' || t === 'lúc khác' || t === 'không phải bây giờ' || t === 'đóng' ||
                            a === 'đóng' || a === 'close' || t === 'not now') {
                            b.click();
                            break;
                        }
                    }
                })()
                """
                await cdp_send(ws, "Runtime.evaluate", {"expression": close_popups_js})

                # Lướt Feed tìm khay Reels tự nhiên
                print(f"👀 {tag} Đang lướt Bảng Tin tìm khay gợi ý Reels...")
                find_reel_js = """
                (async () => {
                    for (let step = 0; step < 5; step++) {
                        const reelLinks = Array.from(document.querySelectorAll('a[href*="/reel/"]'));
                        if (reelLinks.length > 0) {
                            const target = reelLinks[Math.floor(Math.random() * Math.min(reelLinks.length, 3))];
                            target.scrollIntoView({ behavior: 'smooth', block: 'center' });
                            await new Promise(r => setTimeout(r, 800));
                            target.click();
                            return { found: true, method: 'feed_click' };
                        }
                        window.scrollBy({ top: 400 + Math.random() * 200, behavior: 'smooth' });
                        await new Promise(r => setTimeout(r, 1200 + Math.random() * 500));
                    }
                    // Nếu không thấy trên Feed sau 5 lần cuộn, vào trực tiếp Reels
                    window.location.href = 'https://web.facebook.com/reel/';
                    return { found: true, method: 'direct_url' };
                })()
                """
                r_find = await cdp_send(ws, "Runtime.evaluate", {"expression": find_reel_js, "awaitPromise": True, "returnByValue": True})
                find_res = r_find.get("result", {}).get("value", {})
                print(f"🎬 {tag} Vào Reels qua: {find_res.get('method', 'direct_url')}")
                await asyncio.sleep(random.uniform(4.0, 5.5))
                await set_exact_zoom_67(ws)

            # 2.2. VÒNG LẶP XEM REELS LIÊN TỤC
            while True:
                # Đảm bảo duy trì Zoom 67%
                await set_exact_zoom_67(ws)
                elapsed = time.time() - start_time
                if elapsed >= target_duration_sec:
                    print(f"🏁 {tag} Đã đạt mốc thời gian mục tiêu ({target_m}m {target_s}s)! Dừng phiên nuôi thành công.")
                    break

                video_count += 1
                curr_min = int(elapsed // 60)
                curr_sec = int(elapsed % 60)

                # Kích hoạt âm thanh và kiểm tra thông tin video đang active
                check_video_js = """
                (() => {
                    const videos = Array.from(document.querySelectorAll('video'));
                    const midY = window.innerHeight / 2;
                    let active = null;
                    let minDist = Infinity;
                    for (const v of videos) {
                        const rect = v.getBoundingClientRect();
                        if (rect.height > 0 && rect.width > 0) {
                            const vMid = rect.top + rect.height / 2;
                            const dist = Math.abs(vMid - midY);
                            if (dist < minDist) {
                                minDist = dist;
                                active = v;
                            }
                        }
                    }
                    if (!active) return { found: false };

                    // Đảm bảo mở tiếng (Unmute)
                    if (active.muted) active.muted = false;
                    active.volume = 0.9;

                    // Nếu có nút Bật tiếng cụ thể, click nó
                    const muteBtns = Array.from(document.querySelectorAll('[aria-label*="âm thanh" i], [aria-label*="tiếng" i], [aria-label*="mute" i]'));
                    for (const b of muteBtns) {
                        const l = (b.getAttribute('aria-label') || '').toLowerCase();
                        if (l.includes('bật') || l.includes('unmute')) {
                            b.click();
                            break;
                        }
                    }

                    if (active.paused) {
                        active.play().catch(() => {});
                    }

                    return {
                        found: true,
                        currentTime: active.currentTime,
                        duration: active.duration || 30,
                        paused: active.paused,
                        muted: active.muted,
                        url: window.location.href
                    };
                })()
                """

                v_info = await cdp_send(ws, "Runtime.evaluate", {"expression": check_video_js, "returnByValue": True})
                v_data = v_info.get("result", {}).get("value", {})

                if not v_data.get("found"):
                    # Thử ấn Space hoặc cuộn nhẹ nếu chưa nhận diện được video
                    await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "rawKeyDown", "windowsVirtualKeyCode": 40, "code": "ArrowDown", "key": "ArrowDown"})
                    await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "keyUp", "windowsVirtualKeyCode": 40, "code": "ArrowDown", "key": "ArrowDown"})
                    await asyncio.sleep(2.5)
                    continue

                duration = float(v_data.get("duration", 30))
                # Giới hạn an toàn nếu gặp video Reels dài bất thường (trên 3 phút)
                actual_watch_limit = min(duration, random.uniform(40.0, 75.0)) if duration > 90 else duration

                # Xác suất 10% lướt nhanh (bỏ qua video sau 2 - 5 giây như người thật khi gặp nội dung chán)
                skip_early = (random.random() < 0.10 and duration > 15)

                if skip_early:
                    skip_sec = random.uniform(2.5, 5.0)
                    print(f"⏩ {tag} [Video #{video_count}] Lướt nhanh sau {skip_sec:.1f}s (chán). [{curr_min}m/{target_m}m]")
                    await asyncio.sleep(skip_sec)
                else:
                    # Xem bình thường
                    # Quyết định hành vi tương tác tại mốc 50% - 80% độ dài video
                    will_interact = (random.random() < 0.35) # 35% tương tác
                    will_follow = (random.random() < 0.12)   # 12% follow kênh
                    interact_point = actual_watch_limit * random.uniform(0.50, 0.80)

                    print(f"▶️ {tag} [Video #{video_count}] Xem {actual_watch_limit:.1f}s ({duration:.1f}s tổng) | Tiến độ: {curr_min}m/{target_m}m | Like/Tim: {will_interact}")

                    # Chờ tới mốc tương tác
                    if interact_point > 0:
                        await asyncio.sleep(interact_point)

                    # Thực hiện tương tác nếu được chọn
                    if will_interact:
                        # 70% Thích (Like), 20% Yêu thích (Tim), 10% Haha/Thương thương
                        rand_type = random.random()
                        reaction_choice = "Thích" if rand_type < 0.70 else ("Yêu thích" if rand_type < 0.90 else "Haha")

                        interact_js = f"""
                        (async () => {{
                            const videos = Array.from(document.querySelectorAll('video'));
                            const midY = window.innerHeight / 2;
                            let active = null;
                            let minDist = Infinity;
                            for (const v of videos) {{
                                const rect = v.getBoundingClientRect();
                                if (rect.height > 0 && rect.width > 0) {{
                                    const vMid = rect.top + rect.height / 2;
                                    const dist = Math.abs(vMid - midY);
                                    if (dist < minDist) {{
                                        minDist = dist;
                                        active = v;
                                    }}
                                }}
                            }}
                            if (!active) return {{ done: false, error: 'no active video' }};
                            const vRect = active.getBoundingClientRect();

                            // Tìm nút thích hoặc bày tỏ cảm xúc gần video active
                            const btns = Array.from(document.querySelectorAll('[role="button"], [aria-label]'));
                            
                            // Nếu muốn Like thường:
                            if ('{reaction_choice}' === 'Thích') {{
                                const likeBtn = btns.find(b => {{
                                    const r = b.getBoundingClientRect();
                                    const l = (b.getAttribute('aria-label') || '').toLowerCase();
                                    return (r.top >= vRect.top - 60 && r.bottom <= vRect.bottom + 60) &&
                                           (l === 'thích' || l === 'like');
                                }});
                                if (likeBtn) {{
                                    likeBtn.click();
                                    return {{ done: true, type: 'Thích' }};
                                }}
                            }} else {{
                                // Mở thanh bày tỏ cảm xúc
                                const reactTrigger = btns.find(b => {{
                                    const r = b.getBoundingClientRect();
                                    const l = (b.getAttribute('aria-label') || '').toLowerCase();
                                    return (r.top >= vRect.top - 60 && r.bottom <= vRect.bottom + 60) &&
                                           (l.includes('cảm xúc') || l === 'thích' || l === 'like');
                                }});
                                if (reactTrigger) {{
                                    reactTrigger.click();
                                    await new Promise(r => setTimeout(r, 600));
                                    const targetItem = Array.from(document.querySelectorAll('[role="button"], [aria-label]')).find(b => {{
                                        const l = (b.getAttribute('aria-label') || '');
                                        return l.includes('{reaction_choice}');
                                    }});
                                    if (targetItem) {{
                                        targetItem.click();
                                        return {{ done: true, type: '{reaction_choice}' }};
                                    }}
                                }}
                            }}
                            return {{ done: false }};
                        }})()
                        """
                        res_int = await cdp_send(ws, "Runtime.evaluate", {"expression": interact_js, "awaitPromise": True, "returnByValue": True})
                        res_val = res_int.get("result", {}).get("value", {})
                        if res_val.get("done"):
                            like_count += 1
                            print(f"  ❤️ {tag} Đã thả cảm xúc: {res_val.get('type')} (Tổng: {like_count})")

                    # Thực hiện follow kênh nếu được chọn
                    if will_follow:
                        follow_js = """
                        (() => {
                            const videos = Array.from(document.querySelectorAll('video'));
                            const midY = window.innerHeight / 2;
                            let active = null;
                            let minDist = Infinity;
                            for (const v of videos) {
                                const rect = v.getBoundingClientRect();
                                if (rect.height > 0 && rect.width > 0) {
                                    const vMid = rect.top + rect.height / 2;
                                    const dist = Math.abs(vMid - midY);
                                    if (dist < minDist) {
                                        minDist = dist;
                                        active = v;
                                    }
                                }
                            }
                            if (!active) return { done: false };
                            const vRect = active.getBoundingClientRect();

                            const btns = Array.from(document.querySelectorAll('[role="button"], [aria-label], button'));
                            const followBtn = btns.find(b => {
                                const r = b.getBoundingClientRect();
                                const l = (b.getAttribute('aria-label') || '').toLowerCase();
                                const t = (b.innerText || '').trim().toLowerCase();
                                const isNearby = r.top >= vRect.top - 60 && r.bottom <= vRect.bottom + 60 && r.width > 0;
                                const isFollow = (l.startsWith('theo dõi') || t === 'theo dõi' || l.startsWith('follow') || t === 'follow');
                                const isAlready = l.includes('đang theo dõi') || t.includes('đang theo dõi') || l.includes('following');
                                return isNearby && isFollow && !isAlready;
                            });

                            if (followBtn) {
                                followBtn.click();
                                return { done: true, label: followBtn.getAttribute('aria-label') || 'Follow' };
                            }
                            return { done: false };
                        })()
                        """
                        res_fl = await cdp_send(ws, "Runtime.evaluate", {"expression": follow_js, "returnByValue": True})
                        fl_val = res_fl.get("result", {}).get("value", {})
                        if fl_val.get("done"):
                            follow_count += 1
                            print(f"  ➕ {tag} Đã bấm Theo dõi kênh (Tổng: {follow_count})")

                    # Xem nốt phần còn lại của video cho đủ 100%
                    remaining_time = max(1.0, actual_watch_limit - interact_point)
                    await asyncio.sleep(remaining_time)

                # Nghỉ tay tự nhiên giữa các video (1.0 đến 2.5 giây)
                await asyncio.sleep(random.uniform(1.0, 2.5))

                # Gửi phím ArrowDown để chuyển sang Reel tiếp theo
                await cdp_send(ws, "Input.dispatchKeyEvent", {
                    "type": "rawKeyDown",
                    "windowsVirtualKeyCode": 40,
                    "code": "ArrowDown",
                    "key": "ArrowDown"
                })
                await cdp_send(ws, "Input.dispatchKeyEvent", {
                    "type": "keyUp",
                    "windowsVirtualKeyCode": 40,
                    "code": "ArrowDown",
                    "key": "ArrowDown"
                })

                # Chờ load video mới mượt mà
                await asyncio.sleep(random.uniform(1.2, 2.0))

            total_elapsed_min = (time.time() - start_time) / 60
            print(f"🎉 {tag} KẾT THÚC: Xem {video_count} video | {like_count} tương tác | {follow_count} follow | Tổng: {total_elapsed_min:.1f} phút.")
            return True

    except Exception as e:
        print(f"❌ {tag} Lỗi trong phiên nuôi Reels: {e}")
        return False

async def main_async(min_min=60, max_min=90, profile_filter=None):
    custom_keys = load_custom_keys()

    # Thu thập danh sách profile mục tiêu
    target_list = []
    for inst in INSTANCES:
        for pid in inst["profiles"]:
            if profile_filter and pid not in profile_filter:
                continue
            target_list.append((inst, pid))

    total = len(target_list)
    print("=" * 70)
    print(f"🎬 BẮT ĐẦU KỊCH BẢN NUÔI FACEBOOK REELS CHO {total} PROFILE ADSPOWER")
    print(f"⏱️  Thời lượng: {min_min} - {max_min} phút mỗi profile (Random giây lẻ chống bot)")
    print(f"🔊  Âm thanh: Tự động Unmute (bật tiếng)")
    print(f"❤️  Tương tác: 35% Like/Thả Tim/Haha, 12% Follow kênh, 10% Lướt nhanh")
    print("=" * 70)

    # Chạy song song toàn bộ profile độc lập
    tasks = [
        farm_facebook_reels_single_profile(idx, total, inst, pid, custom_keys, min_min, max_min)
        for idx, (inst, pid) in enumerate(target_list)
    ]

    results = await asyncio.gather(*tasks, return_exceptions=True)
    success_count = sum(1 for r in results if r is True)
    print("=" * 70)
    print(f"🏁 ĐÃ HOÀN TẤT TOÀN BỘ PHIÊN NUÔI REELS: {success_count}/{total} PROFILE THÀNH CÔNG.")
    print("=" * 70)

def main():
    parser = argparse.ArgumentParser(description="Kịch bản nuôi Facebook Reels tự động cho 20 Profile AdsPower")
    parser.add_argument("--min-minutes", type=float, default=60, help="Số phút tối thiểu (mặc định: 60)")
    parser.add_argument("--max-minutes", type=float, default=90, help="Số phút tối đa (mặc định: 90)")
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
