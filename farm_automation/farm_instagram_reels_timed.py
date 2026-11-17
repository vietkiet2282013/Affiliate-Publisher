"""
Script nuôi Reels Instagram tự động cho 20 Profile AdsPower (60 - 90 phút).
- Tự động mở Instagram Reels (https://www.instagram.com/reels/), đóng các tab cũ thừa, giữ 1 tab duy nhất.
- Đảm bảo mức thu phóng chuẩn Zoom 67% trên toàn bộ 20 profile để hiển thị vừa vặn lưới 4K.
- Luôn BẬT TIẾNG (Unmute) video Reels và duy trì âm thanh trong suốt phiên nuôi.
- Thời lượng nuôi ngẫu nhiên từ 60 đến 90 phút (có phút và giây lẻ bất quy tắc chống bot).
- Tương tác tự nhiên mô phỏng người dùng thật 100%:
  * Lướt xem Reels mượt mà, thời gian xem tự nhiên dựa trên thời lượng video.
  * 10% - 15% xác suất lướt nhanh video sau 2 - 5 giây (bỏ qua video chán / không hứng thú).
  * 35% - 40% xác suất Thả Tim (Like) bài viết Reels.
  * 18% - 25% xác suất Lưu video (Save / Bookmark vào mục Đã Lưu).
  * 25% - 30% xác suất Mở đọc bình luận:
    - Dừng lại 4 - 8 giây đọc các thảo luận.
    - Cuộn nhẹ danh sách bình luận (smooth scroll 120 - 250px).
    - 35% xác suất Thả tim (Like) 1 bình luận hay.
    - Đóng ngăn bình luận tự nhiên (Escape / Nút đóng).
  * Chuyển sang Reel tiếp theo bằng phím ArrowDown.
  * Hết thời gian nuôi: xem nốt trọn vẹn video hiện tại rồi kết thúc nhẹ nhàng tự nhiên.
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
        headers["api-key"] = inst["token"]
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
            resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=12))
            if resp.get("id") == msg_id:
                return resp.get("result", {})
    except Exception:
        return {}

async def set_exact_zoom_67(ws):
    """Chuẩn hóa mức thu phóng 67% cho tab theo đúng quy chuẩn toàn hệ thống."""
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

async def farm_instagram_reels_single_profile(idx, total, inst, pid, custom_keys, min_min=60, max_min=90):
    """Quy trình nuôi Instagram Reels độc lập cho 1 profile AdsPower."""
    nick = inst["name"]
    loop = asyncio.get_running_loop()

    # Tính thời lượng phiên nuôi với số giây lẻ bất quy tắc (chống nhận diện bot)
    min_sec = int(min_min * 60)
    max_sec = int(max_min * 60)
    target_duration_sec = random.randint(min_sec, max_sec) + random.randint(7, 53)
    target_m = target_duration_sec // 60
    target_s = target_duration_sec % 60

    tag = f"[{idx+1:02d}/{total:02d}][{nick} - {pid}]"
    print(f"🚀 {tag} Bắt đầu nuôi Reels Instagram. Mục tiêu: {target_m} phút {target_s} giây.")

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

        ig_pages = [t for t in pages if 'instagram.com' in t.get('url', '')]
        target_tab = ig_pages[0] if ig_pages else pages[0]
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
        print(f"❌ {tag} Lỗi khi xử lý tab: {e}")
        return False

    # 2. Bắt đầu phiên điều khiển CDP
    start_time = time.time()
    reels_count = 0
    like_count = 0
    save_count = 0
    read_comment_count = 0
    like_comment_count = 0

    try:
        async with websockets.connect(ws_url, max_size=2**24) as ws:
            # Đảm bảo mức thu phóng tab ở mức 67%
            await set_exact_zoom_67(ws)

            # 2.1. Điều hướng vào Instagram Reels nếu chưa ở trang Reels
            cur_url = target_tab.get('url', '')
            if '/reels/' not in cur_url and '/reel/' not in cur_url:
                print(f"🌐 {tag} Điều hướng đến Instagram Reels (https://www.instagram.com/reels/)...")
                await cdp_send(ws, "Page.navigate", {"url": "https://www.instagram.com/reels/"})
                await asyncio.sleep(random.uniform(4.5, 6.5))

            # Đóng các popup hoặc thông báo cản trở nếu có ("Lúc khác", "Not now", "Hủy", "Cancel", "Đóng")
            close_popups_js = """
            (() => {
                const btns = Array.from(document.querySelectorAll('button, [role="button"]'));
                for (const b of btns) {
                    const t = (b.innerText || '').trim().toLowerCase();
                    const a = (b.getAttribute('aria-label') || '').toLowerCase();
                    if (t === 'lúc khác' || t === 'not now' || t === 'để sau' || t === 'hủy' || t === 'cancel' ||
                        t === 'đóng' || a === 'đóng' || a === 'close' || a === 'cancel') {
                        b.click();
                        break;
                    }
                }
            })()
            """
            await cdp_send(ws, "Runtime.evaluate", {"expression": close_popups_js})
            await asyncio.sleep(1.0)
            await set_exact_zoom_67(ws)

            # 2.2. VÒNG LẶP XEM VÀ TƯƠNG TÁC REELS LIÊN TỤC
            while True:
                # Đảm bảo duy trì Zoom 67%
                await set_exact_zoom_67(ws)

                elapsed = time.time() - start_time
                if elapsed >= target_duration_sec:
                    print(f"🏁 {tag} Đã đạt mốc thời gian mục tiêu ({target_m}m {target_s}s)! Dừng phiên nuôi Reels thành công.")
                    break

                reels_count += 1
                curr_min = int(elapsed // 60)
                curr_sec = int(elapsed % 60)

                # BẬT TIẾNG (Unmute) và lấy thông tin video Reel đang phát
                ensure_audio_and_get_info_js = """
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

                    if (!active && videos.length > 0) {
                        active = videos[0];
                    }

                    if (!active) return { found: false };

                    // 1. Ép mở tiếng video trực tiếp qua DOM
                    let wasMuted = active.muted;
                    active.muted = false;
                    active.volume = 0.95;
                    if (active.paused) {
                        active.play().catch(() => {});
                    }

                    // 2. Tìm và click nút tắt tiếng nếu giao diện hiển thị icon Muted
                    let clickedMuteBtn = false;
                    const muteElements = Array.from(document.querySelectorAll('svg[aria-label*="âm thanh" i], svg[aria-label*="audio" i], [aria-label*="âm thanh" i], [aria-label*="audio" i], [aria-label*="tiếng" i]'));
                    for (const el of muteElements) {
                        const label = (el.getAttribute('aria-label') || (el.querySelector('svg') && el.querySelector('svg').getAttribute('aria-label')) || '').toLowerCase();
                        if (label.includes('tắt') || label.includes('mute') || label.includes('bật') || label.includes('unmute')) {
                            const btn = el.closest('button') || el.closest('[role="button"]') || el;
                            btn.click();
                            clickedMuteBtn = true;
                            break;
                        }
                    }

                    return {
                        found: true,
                        duration: active.duration || 30,
                        currentTime: active.currentTime || 0,
                        paused: active.paused,
                        muted: active.muted,
                        wasMuted: wasMuted,
                        clickedMuteBtn: clickedMuteBtn,
                        url: window.location.href
                    };
                })()
                """

                v_info = await cdp_send(ws, "Runtime.evaluate", {"expression": ensure_audio_and_get_info_js, "returnByValue": True})
                v_data = v_info.get("result", {}).get("value", {})

                if not v_data.get("found"):
                    # Nếu chưa bắt được video, thử ấn ArrowDown để chuyển hoặc đợi 2s
                    await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "rawKeyDown", "windowsVirtualKeyCode": 40, "code": "ArrowDown", "key": "ArrowDown"})
                    await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "keyUp", "windowsVirtualKeyCode": 40, "code": "ArrowDown", "key": "ArrowDown"})
                    await asyncio.sleep(2.5)
                    continue

                if v_data.get("wasMuted") or v_data.get("clickedMuteBtn"):
                    print(f"🔊 {tag} [Reel #{reels_count}] Đã BẬT TIẾNG video Reels thành công!")

                raw_dur = float(v_data.get("duration", 30))
                if raw_dur <= 0 or raw_dur > 300: raw_dur = 30

                # Tính toán thời gian xem hợp lý:
                # Video ngắn <= 20s: xem 80% - 110% (có thể xem lại 1 lần nếu hay)
                # Video 20s - 60s: xem 65% - 90%
                # Video dài > 60s: xem 25s - 50s
                if raw_dur <= 20:
                    watch_target = raw_dur * random.uniform(0.85, 1.15)
                elif raw_dur <= 60:
                    watch_target = raw_dur * random.uniform(0.65, 0.90)
                else:
                    watch_target = min(raw_dur, random.uniform(28.0, 52.0))

                # 10% - 15% xác suất lướt nhanh video sau 2 - 5s (bỏ qua video chán)
                skip_early = (random.random() < 0.12 and raw_dur > 12)

                if skip_early:
                    skip_sec = random.uniform(2.2, 4.8)
                    print(f"⏩ {tag} [Reel #{reels_count}] Lướt nhanh sau {skip_sec:.1f}s (bỏ qua nội dung chán). [{curr_min}m/{target_m}m]")
                    await asyncio.sleep(skip_sec)
                else:
                    # Xem bình thường
                    will_like = (random.random() < 0.38) # ~38% Like Reel
                    will_save = (random.random() < 0.20) # ~20% Lưu Reel
                    will_read_comments = (random.random() < 0.28) # ~28% Đọc bình luận

                    interact_point = watch_target * random.uniform(0.50, 0.80)
                    print(f"▶️ {tag} [Reel #{reels_count}] Xem {watch_target:.1f}s ({raw_dur:.1f}s tổng) | Tiến độ: {curr_min}m/{target_m}m | Like: {will_like} | Lưu: {will_save} | Cmt: {will_read_comments}")

                    # Chờ tới thời điểm tương tác
                    if interact_point > 0:
                        await asyncio.sleep(interact_point)

                    # 1. TƯƠNG TÁC THẢ TIM (LIKE)
                    if will_like:
                        like_js = """
                        (() => {
                            // Ưu tiên tìm icon Thích / Like chính của Reel
                            const likeSvgs = Array.from(document.querySelectorAll('svg[aria-label="Thích"], svg[aria-label="Like"]'));
                            const mainLikes = likeSvgs.filter(s => {
                                const l = s.getAttribute('aria-label') || '';
                                return l === 'Thích' || l === 'Like';
                            });

                            if (mainLikes.length > 0) {
                                const target = mainLikes[0].closest('div[role="button"]') || mainLikes[0].closest('button') || mainLikes[0].parentElement;
                                if (target) {
                                    target.click();
                                    return { done: true, method: 'click_heart' };
                                }
                            }

                            // Fallback: Double click vào giữa video container để thả tim
                            const v = document.querySelector('video');
                            if (v) {
                                const rect = v.getBoundingClientRect();
                                const evtInit = {
                                    bubbles: true, cancelable: true, view: window,
                                    clientX: rect.left + rect.width / 2, clientY: rect.top + rect.height / 2
                                };
                                v.dispatchEvent(new MouseEvent('dblclick', evtInit));
                                return { done: true, method: 'double_click' };
                            }
                            return { done: false };
                        })()
                        """
                        res_like = await cdp_send(ws, "Runtime.evaluate", {"expression": like_js, "returnByValue": True})
                        if res_like.get("result", {}).get("value", {}).get("done"):
                            like_count += 1
                            print(f"  ❤️ {tag} Đã Thả Tim (Like) Reel! (Tổng Like: {like_count})")
                        await asyncio.sleep(random.uniform(0.8, 1.6))

                    # 2. TƯƠNG TÁC LƯU VIDEO (SAVE / BOOKMARK)
                    if will_save:
                        save_js = """
                        (() => {
                            const saveSvgs = Array.from(document.querySelectorAll('svg[aria-label="Lưu"], svg[aria-label="Save"]'));
                            const validSaves = saveSvgs.filter(s => {
                                const l = s.getAttribute('aria-label') || '';
                                return l === 'Lưu' || l === 'Save';
                            });

                            if (validSaves.length > 0) {
                                const target = validSaves[0].closest('div[role="button"]') || validSaves[0].closest('button') || validSaves[0].parentElement;
                                if (target) {
                                    target.click();
                                    return { done: true };
                                }
                            }
                            return { done: false };
                        })()
                        """
                        res_save = await cdp_send(ws, "Runtime.evaluate", {"expression": save_js, "returnByValue": True})
                        if res_save.get("result", {}).get("value", {}).get("done"):
                            save_count += 1
                            print(f"  🔖 {tag} Đã Lưu Reel vào bộ sưu tập! (Tổng Lưu: {save_count})")
                        await asyncio.sleep(random.uniform(0.8, 1.5))

                    # 3. TƯƠNG TÁC MỞ ĐỌC BÌNH LUẬN & LIKE BÌNH LUẬN
                    if will_read_comments:
                        open_cmt_js = """
                        (() => {
                            const cmtSvgs = Array.from(document.querySelectorAll('svg[aria-label="Bình luận"], svg[aria-label="Comment"]'));
                            if (cmtSvgs.length > 0) {
                                const target = cmtSvgs[0].closest('div[role="button"]') || cmtSvgs[0].closest('button') || cmtSvgs[0].parentElement;
                                if (target) {
                                    target.click();
                                    return { opened: true };
                                }
                            }
                            return { opened: false };
                        })()
                        """
                        res_cmt = await cdp_send(ws, "Runtime.evaluate", {"expression": open_cmt_js, "returnByValue": True})
                        if res_cmt.get("result", {}).get("value", {}).get("opened"):
                            read_comment_count += 1
                            print(f"  💬 {tag} Đang mở ngăn bình luận để đọc các thảo luận...")
                            await asyncio.sleep(random.uniform(2.5, 4.5))

                            # Cuộn nhẹ danh sách bình luận (smooth scroll)
                            scroll_cmt_js = """
                            (() => {
                                const dialog = document.querySelector('div[role="dialog"]') || document.body;
                                const scrollables = Array.from(dialog.querySelectorAll('div')).filter(d => {
                                    const style = window.getComputedStyle(d);
                                    return (style.overflowY === 'auto' || style.overflowY === 'scroll') && d.scrollHeight > d.clientHeight;
                                });
                                if (scrollables.length > 0) {
                                    scrollables[0].scrollBy({ top: 140 + Math.random() * 120, behavior: 'smooth' });
                                    return { scrolled: true };
                                }
                                return { scrolled: false };
                            })()
                            """
                            await cdp_send(ws, "Runtime.evaluate", {"expression": scroll_cmt_js})
                            await asyncio.sleep(random.uniform(3.0, 5.5))

                            # 35% xác suất Like 1 bình luận hay
                            if random.random() < 0.35:
                                like_cmt_js = """
                                (() => {
                                    const dialog = document.querySelector('div[role="dialog"]');
                                    if (!dialog) return { done: false };

                                    const commentHearts = Array.from(dialog.querySelectorAll('svg[aria-label="Thích"], svg[aria-label="Like"]')).filter(s => {
                                        const l = s.getAttribute('aria-label') || '';
                                        return l === 'Thích' || l === 'Like';
                                    });

                                    if (commentHearts.length > 0) {
                                        const chosen = commentHearts[Math.floor(Math.random() * Math.min(commentHearts.length, 3))];
                                        const btn = chosen.closest('button') || chosen.closest('[role="button"]') || chosen.parentElement;
                                        if (btn) {
                                            btn.click();
                                            return { done: true };
                                        }
                                    }
                                    return { done: false };
                                })()
                                """
                                res_lcmt = await cdp_send(ws, "Runtime.evaluate", {"expression": like_cmt_js, "returnByValue": True})
                                if res_lcmt.get("result", {}).get("value", {}).get("done"):
                                    like_comment_count += 1
                                    print(f"  💬❤️ {tag} Đã Like 1 bình luận hay! (Tổng Like Cmt: {like_comment_count})")
                                    await asyncio.sleep(random.uniform(1.0, 2.0))

                            # Đóng ngăn bình luận (bằng phím Escape hoặc click nút đóng)
                            await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "rawKeyDown", "windowsVirtualKeyCode": 27, "code": "Escape", "key": "Escape"})
                            await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "keyUp", "windowsVirtualKeyCode": 27, "code": "Escape", "key": "Escape"})
                            await asyncio.sleep(1.2)
                            print(f"  💬↩️ {tag} Đã đọc xong bình luận, đóng ngăn bình luận tự nhiên.")

                    # Xem nốt thời gian còn lại của video nếu có
                    remaining_watch = max(0, watch_target - interact_point)
                    if remaining_watch > 0:
                        await asyncio.sleep(remaining_watch)

                # 4. CHUYỂN SANG REEL TIẾP THEO (ArrowDown)
                await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "rawKeyDown", "windowsVirtualKeyCode": 40, "code": "ArrowDown", "key": "ArrowDown"})
                await cdp_send(ws, "Input.dispatchKeyEvent", {"type": "keyUp", "windowsVirtualKeyCode": 40, "code": "ArrowDown", "key": "ArrowDown"})
                await asyncio.sleep(random.uniform(1.2, 2.4))

            total_elapsed_min = (time.time() - start_time) / 60
            print(f"🎉 {tag} KẾT THÚC: Xem {reels_count} reels | {like_count} like reels | {save_count} lưu | {read_comment_count} lần đọc cmt | {like_comment_count} like cmt | Tổng: {total_elapsed_min:.1f} phút.")
            return True

    except Exception as e:
        print(f"❌ {tag} Lỗi trong phiên nuôi Instagram Reels: {e}")
        return False

async def main_async(min_min=60, max_min=90, profile_filter=None):
    custom_keys = load_custom_keys()

    target_list = []
    for inst in INSTANCES:
        for pid in inst["profiles"]:
            if profile_filter and pid not in profile_filter:
                continue
            target_list.append((inst, pid))

    total = len(target_list)
    print("=" * 76)
    print(f"📸 BẮT ĐẦU KỊCH BẢN NUÔI REELS INSTAGRAM TỰ ĐỘNG CHO {total} PROFILE ADSPOWER")
    print(f"⏱️  Thời lượng: {min_min} - {max_min} phút mỗi profile (Random giây lẻ chống bot)")
    print(f"🔊  Âm thanh: Tự động Unmute (bật tiếng 100% video Reels)")
    print(f"📖  Hành vi: Xem Reels, Bật tiếng, Thả tim, Lưu video, Đọc bình luận, Like bình luận")
    print(f"🔍  Thu phóng: Chuẩn hóa Zoom 67% cho toàn bộ 20 profile")
    print("=" * 76)

    tasks = [
        farm_instagram_reels_single_profile(idx, total, inst, pid, custom_keys, min_min, max_min)
        for idx, (inst, pid) in enumerate(target_list)
    ]

    results = await asyncio.gather(*tasks, return_exceptions=True)
    success_count = sum(1 for r in results if r is True)
    print("=" * 76)
    print(f"🏁 ĐÃ HOÀN TẤT TOÀN BỘ PHIÊN NUÔI INSTAGRAM REELS: {success_count}/{total} PROFILE THÀNH CÔNG.")
    print("=" * 76)

def main():
    parser = argparse.ArgumentParser(description="Kịch bản nuôi Reels Instagram tự động cho 20 Profile AdsPower")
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
