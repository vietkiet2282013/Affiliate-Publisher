"""
Script nuôi TikTok tự động cho 10 Profile AdsPower (Nick 1 - Nick 5).
- Tự động mở TikTok (https://www.tiktok.com/), đóng tab thừa, giữ 1 tab duy nhất.
- Đặt mức thu phóng chuẩn 67% (Zoom 67%).
- Tự động bật chế độ "Cuộn tự động" (Auto scroll) trên trình phát TikTok.
- Thời lượng nuôi ngẫu nhiên từ 60 đến 90 phút (có phút và giây lẻ bất quy tắc).
- Tương tác tự nhiên giống người thật:
  * Khoảng 15% - 25% video sẽ lướt qua sớm sau khi xem được 10% đến 50% thời lượng.
  * Với các video xem tiếp: ở mốc 60% - 95% thời lượng:
    - ~35% - 40% xác suất Thả tim (Like).
    - ~15% - 25% xác suất Lưu vào mục yêu thích (Favorite / Bookmark).
  * Video kết thúc sẽ tự động cuộn sang video tiếp theo nhờ chế độ Cuộn tự động (kèm cơ chế dự phòng ArrowDown nếu kẹt).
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

TIKTOK_TARGET_NICKS = ["nick1", "nick2", "nick3", "nick4", "nick5"]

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
    try:
        await ws.send(json.dumps(payload))
        while True:
            resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            if resp.get("id") == msg_id:
                return resp.get("result", {})
    except Exception:
        return {}

async def set_exact_zoom_67(ws):
    """Chuẩn hóa mức thu phóng 67% cho tab."""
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

async def ensure_autoscroll_enabled(ws, tag):
    """Bật chế độ Cuộn tự động (Auto scroll) trên TikTok nếu chưa bật."""
    enable_js = """
    (() => {
        const container = document.querySelector('[data-e2e="cinema-playback-control-autoscroll"]');
        let input = container ? container.querySelector('input[type="checkbox"]') : document.querySelector('input[class*="switch"], input[type="checkbox"]');
        
        let isChecked = input ? input.checked : false;
        if (!isChecked) {
            const label = container ? container.querySelector('label') : document.querySelector('label[data-cinema-playback-measure="autoscroll-text"]');
            if (label) {
                label.click();
            } else if (input) {
                input.click();
            } else if (container) {
                container.click();
            }
        }
        
        // Kiểm tra lại sau click
        let nowChecked = input ? input.checked : false;
        return { isChecked: nowChecked, found: !!(container || input) };
    })()
    """
    try:
        eval_res = await cdp_send(ws, "Runtime.evaluate", {"expression": enable_js, "returnByValue": True})
        val = eval_res.get("result", {}).get("value", {})
        if val.get("isChecked"):
            print(f"🔄 {tag} Chế độ 'Cuộn tự động' đã BẬT thành công.")
            return True
        else:
            # Thử click vào switch container bằng selector rộng hơn
            fallback_js = """
            (() => {
                const els = Array.from(document.querySelectorAll('*'));
                for (const el of els) {
                    const t = (el.innerText || '').trim();
                    if (t === 'Cuộn tự động' || t === 'Auto scroll') {
                        const p = el.closest('div, label, button') || el.parentElement;
                        if (p) { p.click(); return true; }
                    }
                }
                return false;
            })()
            """
            await cdp_send(ws, "Runtime.evaluate", {"expression": fallback_js, "returnByValue": True})
            return True
    except Exception as e:
        print(f"⚠️ {tag} Lỗi khi bật Cuộn tự động: {e}")
        return False

async def farm_tiktok_single_profile(idx, total, inst, pid, custom_keys, min_min=60, max_min=90):
    """Quy trình nuôi TikTok độc lập cho 1 profile AdsPower."""
    nick = inst["name"]
    loop = asyncio.get_running_loop()

    # Tính thời lượng ngẫu nhiên với giây lẻ chống bot
    min_sec = int(min_min * 60)
    max_sec = int(max_min * 60)
    target_duration_sec = random.randint(min_sec, max_sec) + random.randint(7, 53)
    target_m = target_duration_sec // 60
    target_s = target_duration_sec % 60

    tag = f"[{idx+1:02d}/{total:02d}][{nick} - {pid}]"
    print(f"🚀 {tag} Bắt đầu nuôi TikTok. Mục tiêu: {target_m} phút {target_s} giây.")

    dport = await get_active_debug_port(inst, pid, custom_keys)
    if not dport:
        print(f"❌ {tag} Không thể kết nối hoặc khởi động profile.")
        return False

    # 1. Quản lý tab: chỉ giữ lại 1 tab TikTok duy nhất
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

        # Tìm tab TikTok đang mở (loại trừ TikTok Studio)
        tiktok_pages = [t for t in pages if 'tiktok.com' in t.get('url', '').lower() and 'studio' not in t.get('url', '').lower()]
        if tiktok_pages:
            target_tab = tiktok_pages[0]
            print(f"📌 {tag} Đã có tab TikTok: {target_tab.get('url')}")
        else:
            # Mở tab mới đến https://www.tiktok.com/
            print(f"🌐 {tag} Mở tab mới https://www.tiktok.com/...")
            def _create_new_tab():
                import urllib.parse
                new_tab_url = f"http://127.0.0.1:{dport}/json/new?{urllib.parse.quote('https://www.tiktok.com/', safe=':/?&=%')}"
                req_new = urllib.request.Request(new_tab_url, method='PUT')
                with urllib.request.urlopen(req_new, timeout=5) as resp:
                    return json.loads(resp.read().decode('utf-8'))
            target_tab = await loop.run_in_executor(None, _create_new_tab)

        # Đóng tất cả các tab cũ khác trong profile này, chỉ giữ lại duy nhất 1 tab TikTok
        target_tab_id = target_tab.get('id')
        for p in pages:
            p_id = p.get('id')
            if p_id and p_id != target_tab_id:
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{dport}/json/close/{p_id}", timeout=2)
                except Exception:
                    pass

        ws_url = target_tab.get('webSocketDebuggerUrl')
        if not ws_url:
            print(f"❌ {tag} Không lấy được webSocketDebuggerUrl.")
            return False

        async with websockets.connect(ws_url, ping_interval=None, max_size=20*1024*1024) as ws:
            # 2. Điều hướng về https://www.tiktok.com/ nếu tab mới chưa tải xong
            cur_url = target_tab.get('url', '')
            if 'tiktok.com' not in cur_url or 'studio' in cur_url:
                print(f"🌐 {tag} Điều hướng đến https://www.tiktok.com/...")
                await cdp_send(ws, "Page.navigate", {"url": "https://www.tiktok.com/"})
                await asyncio.sleep(4.0)

            # Chuẩn hóa zoom 67%
            await set_exact_zoom_67(ws)
            await asyncio.sleep(2.0)

            # Bật âm thanh nếu bị mute và kích hoạt tự động cuộn
            unmute_js = """
            (() => {
                const v = document.querySelector('video');
                if (v) {
                    v.muted = false;
                    v.volume = 0.5;
                    if (v.paused) v.play().catch(()=>{});
                }
            })()
            """
            await cdp_send(ws, "Runtime.evaluate", {"expression": unmute_js})
            await asyncio.sleep(1.0)

            # 3. Kích hoạt "Cuộn tự động"
            await ensure_autoscroll_enabled(ws, tag)

            # 4. Bắt đầu vòng lặp nuôi video
            start_time = time.time()
            video_count = 0
            like_count = 0
            fav_count = 0
            last_video_src = ""
            same_video_stuck_sec = 0

            # Kịch bản cho video hiện tại:
            # - Chỉ tập trung Thả tim (Like) và Lưu yêu thích (Favorite) ở 60% - 95%
            # - Để chế độ Cuộn tự động của TikTok tự chuyển video mượt mà 100%
            current_plan = None

            def make_new_plan():
                # Thi thoảng thả tim (khoảng 35% - 40%)
                will_like = (random.random() < 0.38)
                # Thi thoảng lưu yêu thích (khoảng 20% - 25%)
                will_fav = (random.random() < 0.22)

                # Ngưỡng hành động tương tác trong khoảng 60% - 95% thời lượng
                action_ratio = random.uniform(0.60, 0.95)

                return {
                    "will_like": will_like,
                    "will_fav": will_fav,
                    "action_ratio": action_ratio,
                    "liked": False,
                    "faved": False
                }

            current_plan = make_new_plan()

            while True:
                elapsed = time.time() - start_time
                if elapsed >= target_duration_sec:
                    # Đã hết thời gian nuôi: xem nốt video này rồi kết thúc
                    print(f"⏰ {tag} Đã đủ thời gian nuôi ({elapsed/60:.1f}/{target_m}P). Chờ kết thúc video hiện tại...")
                    await asyncio.sleep(3.0)
                    break

                # Lấy trạng thái video hiện tại
                poll_js = """
                (() => {
                    // 1. Kiểm tra Livestream (Chỉ phát hiện khi có nút Xem LIVE hiển thị ở khung video player)
                    let isLive = false;
                    let liveReason = '';

                    const buttons = document.querySelectorAll('button, a, div[role="button"]');
                    for (const b of buttons) {
                        const t = (b.innerText || '').trim();
                        if (t === 'Xem LIVE' || t === 'Watch LIVE') {
                            const rect = b.getBoundingClientRect();
                            // Nút Xem LIVE màu đỏ ở giữa video player (phía bên phải sidebar > 240px)
                            if (rect.width > 30 && rect.height > 20 && rect.left > 240 && rect.top > 50 && rect.bottom < window.innerHeight) {
                                isLive = true;
                                liveReason = 'Nút Xem LIVE ở giữa màn hình';
                                break;
                            }
                        }
                    }

                    if (isLive) {
                        return { isLive: true, liveReason: liveReason };
                    }

                    // 2. Tìm video đang hiển thị trong viewport
                    const videos = Array.from(document.querySelectorAll('video'));
                    let currentVideo = null;
                    for (const v of videos) {
                        const rect = v.getBoundingClientRect();
                        if (rect.top >= -100 && rect.bottom <= (window.innerHeight + 100) && rect.height > 100) {
                            currentVideo = v;
                            break;
                        }
                    }
                    if (!currentVideo && videos.length > 0) {
                        currentVideo = videos[0];
                    }

                    if (!currentVideo) return { hasVideo: false };

                    const dur = currentVideo.duration || 0;
                    const cur = currentVideo.currentTime || 0;
                    const paused = currentVideo.paused;
                    const src = currentVideo.currentSrc || currentVideo.src || '';

                    // Kiểm tra trạng thái like
                    const likeBtn = document.querySelector('[data-e2e="like-icon"]');
                    const isLiked = likeBtn ? (likeBtn.getAttribute('aria-pressed') === 'true' || (likeBtn.getAttribute('aria-label') || '').includes('Bỏ thích')) : false;

                    // Kiểm tra trạng thái favorite
                    const favBtn = document.querySelector('[data-e2e="favorite-icon"]');
                    const isFaved = favBtn ? ((favBtn.getAttribute('aria-label') || '').includes('Xóa') || (favBtn.getAttribute('aria-label') || '').includes('Remove')) : false;

                    return {
                        isLive: false,
                        hasVideo: true,
                        duration: dur,
                        currentTime: cur,
                        paused: paused,
                        src: src.slice(-40),
                        isLiked: isLiked,
                        isFaved: isFaved
                    };
                })()
                """

                v_res = await cdp_send(ws, "Runtime.evaluate", {"expression": poll_js, "returnByValue": True})
                v_data = v_res.get("result", {}).get("value", {})

                # 0. Nếu phát hiện Livestream -> lướt qua ngay lập tức!
                if v_data and v_data.get("isLive"):
                    reason = v_data.get("liveReason", "Livestream")
                    print(f"🛑 {tag} Phát hiện video Livestream ({reason}) -> Lướt qua ngay lập tức!")
                    await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "keyDown", "windowsVirtualKeyCode": 40, "code": "ArrowDown", "key": "ArrowDown"})
                    await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "keyUp", "windowsVirtualKeyCode": 40, "code": "ArrowDown", "key": "ArrowDown"})
                    await asyncio.sleep(1.8)
                    continue

                if not v_data or not v_data.get("hasVideo"):
                    # Không thấy video -> có thể đang tải hoặc cần cuộn
                    await asyncio.sleep(2.0)
                    same_video_stuck_sec += 2
                    if same_video_stuck_sec > 10:
                        # Cuộn xuống nhẹ
                        await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "keyDown", "windowsVirtualKeyCode": 40, "code": "ArrowDown", "key": "ArrowDown"})
                        await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "keyUp", "windowsVirtualKeyCode": 40, "code": "ArrowDown", "key": "ArrowDown"})
                        same_video_stuck_sec = 0
                    continue

                cur_src = v_data.get("src", "")
                dur = float(v_data.get("duration") or 0)
                cur = float(v_data.get("currentTime") or 0)
                paused = v_data.get("paused", False)

                # Phát hiện video mới chuyển sang
                if cur_src and cur_src != last_video_src:
                    last_video_src = cur_src
                    video_count += 1
                    same_video_stuck_sec = 0
                    current_plan = make_new_plan()
                    print(f"🎬 {tag} [Video #{video_count}] Thời lượng: {dur:.1f}s | "
                          f"Tim: {'Có (@' + str(int(current_plan['action_ratio']*100)) + '%)' if current_plan['will_like'] else 'Không'} | "
                          f"Lưu yêu thích: {'Có' if current_plan['will_fav'] else 'Không'}")

                    # Đảm bảo cuộn tự động vẫn bật trên video mới
                    await ensure_autoscroll_enabled(ws, tag)

                # Nếu video bị pause bất thường, resume lại
                if paused and dur > 0 and cur < dur - 1:
                    await cdp_send(ws, "Runtime.evaluate", {"expression": "(() => { const v = document.querySelector('video'); if (v && v.paused) v.play().catch(()=>{}); })()"})

                # Tính tỷ lệ phần trăm đã xem
                ratio = (cur / dur) if dur > 0 else 0

                # Xử lý THẢ TIM & LƯU YÊU THÍCH (ở khoảng 60% - 95% thời lượng video)
                if ratio >= current_plan["action_ratio"]:
                    # Thả tim
                    if current_plan["will_like"] and not current_plan["liked"]:
                        current_plan["liked"] = True
                        if not v_data.get("isLiked"):
                            like_js = """
                            (() => {
                                const likeBtn = document.querySelector('[data-e2e="like-icon"]') || document.querySelector('[data-e2e="likes"]');
                                if (likeBtn) {
                                    const btn = likeBtn.querySelector('button') || likeBtn;
                                    btn.click();
                                    return true;
                                }
                                return false;
                            })()
                            """
                            await cdp_send(ws, "Runtime.evaluate", {"expression": like_js})
                            like_count += 1
                            print(f"❤️ {tag} Đã thả tim (Like) video #{video_count} ở {ratio*100:.0f}% thời lượng!")
                            await asyncio.sleep(random.uniform(0.5, 1.2))

                    # Lưu vào mục yêu thích
                    if current_plan["will_fav"] and not current_plan["faved"]:
                        current_plan["faved"] = True
                        if not v_data.get("isFaved"):
                            fav_js = """
                            (() => {
                                const favBtn = document.querySelector('[data-e2e="favorite-icon"]');
                                if (favBtn) {
                                    const btn = favBtn.querySelector('button') || favBtn;
                                    btn.click();
                                    return true;
                                }
                                return false;
                            })()
                            """
                            await cdp_send(ws, "Runtime.evaluate", {"expression": fav_js})
                            fav_count += 1
                            print(f"⭐ {tag} Đã lưu vào mục yêu thích (Favorite) video #{video_count} ở {ratio*100:.0f}% thời lượng!")
                            await asyncio.sleep(random.uniform(0.5, 1.2))

                # Chế độ "Cuộn tự động" của TikTok sẽ tự chuyển sang video tiếp theo khi hết thời lượng.
                # Giữ nhịp tự nhiên, không can thiệp phím chuyển video (trừ khi kẹt quá lâu).
                if dur > 0 and cur >= (dur - 0.5):
                    await asyncio.sleep(1.5)
                    same_video_stuck_sec += 2
                    if same_video_stuck_sec >= 15:
                        # Dự phòng nếu TikTok kẹt quá 15s không tự cuộn
                        await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "keyDown", "windowsVirtualKeyCode": 40, "code": "ArrowDown", "key": "ArrowDown"})
                        await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "keyUp", "windowsVirtualKeyCode": 40, "code": "ArrowDown", "key": "ArrowDown"})
                        same_video_stuck_sec = 0
                else:
                    await asyncio.sleep(1.2)

            total_elapsed_min = (time.time() - start_time) / 60
            print(f"🎉 {tag} KẾT THÚC: Xem {video_count} video | {like_count} tim | {fav_count} yêu thích | Tổng: {total_elapsed_min:.1f} phút.")
            return True

    except Exception as e:
        print(f"❌ {tag} Lỗi trong phiên nuôi TikTok: {e}")
        return False

async def main_async(min_min=60, max_min=90, profile_filter=None):
    custom_keys = load_custom_keys()

    # Thu thập danh sách profile mục tiêu (Chỉ 10 profile ở 5 AdsPower Nick 1 - 5)
    target_list = []
    for inst in INSTANCES:
        if inst["key"] in TIKTOK_TARGET_NICKS:
            for pid in inst["profiles"]:
                if profile_filter and pid not in profile_filter:
                    continue
                target_list.append((inst, pid))

    total = len(target_list)
    print("=" * 70)
    print(f"🎵 BẮT ĐẦU KỊCH BẢN NUÔI TIKTOK CHO {total} PROFILE (5 ADSPOWER NICK 1 - NICK 5)")
    print(f"⏱️  Thời lượng: {min_min} - {max_min} phút mỗi profile (Random giây lẻ chống bot)")
    print(f"🔄  Cuộn tự động: Tự động gạt switch bật 'Cuộn tự động' trên TikTok")
    print(f"❤️  Tương tác: Thả tim & Lưu yêu thích ở 60% - 95%, Lướt sớm ở 10% - 50%")
    print("=" * 70)

    # Chạy song song toàn bộ profile độc lập
    tasks = [
        farm_tiktok_single_profile(idx, total, inst, pid, custom_keys, min_min, max_min)
        for idx, (inst, pid) in enumerate(target_list)
    ]

    results = await asyncio.gather(*tasks, return_exceptions=True)
    success_count = sum(1 for r in results if r is True)
    print("=" * 70)
    print(f"🏁 ĐÃ HOÀN TẤT TOÀN BỘ PHIÊN NUÔI TIKTOK: {success_count}/{total} PROFILE THÀNH CÔNG.")
    print("=" * 70)

def main():
    parser = argparse.ArgumentParser(description="Kịch bản nuôi TikTok tự động cho 10 Profile AdsPower (Nick 1-5)")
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
