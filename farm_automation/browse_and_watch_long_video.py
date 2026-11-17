import sys
import os
import json
import asyncio
import urllib.request
import random
import argparse

# Đảm bảo UTF-8 cho console log
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

sys.path.insert(0, r"C:\Affiliate")
import requests
import websockets
from open_all_adspower_profiles import INSTANCES, load_custom_keys, get_actual_port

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
    """Chuẩn hóa mức thu phóng 67% cho tab theo đúng quy tắc chung."""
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

        target_dpr = 2.0 / 3.0 # 67%
        scale_factor = target_dpr / base_dpr

        await cdp_send(ws, "Emulation.setDeviceMetricsOverride", {
            "width": 0, "height": 0,
            "deviceScaleFactor": scale_factor,
            "mobile": False
        })
    except Exception:
        pass

async def process_profile(idx, inst, pid, custom_keys):
    """
    1. Kiểm tra trạng thái Active và lấy debug_port.
    2. Vào YouTube (https://www.youtube.com/) và chuẩn hóa zoom 67%.
    3. Lướt lướt feed trang chủ một lúc (smooth scroll mô phỏng người thật).
    4. Tìm và click mở 1 video dài bất kỳ (tuyệt đối không chọn Shorts).
    5. Phát video và kết thúc.
    """
    nick_name = inst["name"]
    port = get_actual_port(inst)
    headers = {}
    if inst.get("token"):
        headers["login-token"] = inst["token"]
    if inst["key"] in custom_keys:
        headers["api-key"] = custom_keys[inst["key"]]

    loop = asyncio.get_running_loop()

    # 1. Kiểm tra trạng thái Active của Profile
    try:
        def _get_active():
            r = requests.get(
                f"http://127.0.0.1:{port}/api/v1/browser/active?user_id={pid}",
                headers=headers,
                timeout=3
            )
            return r.json()
        d_act = await loop.run_in_executor(None, _get_active)
        dport = d_act.get("data", {}).get("debug_port")
        if not dport:
            return {
                "idx": idx, "nick": nick_name, "pid": pid,
                "status": "NOT_ACTIVE", "msg": "Profile chưa được mở (bỏ qua)"
            }
    except Exception as e:
        return {
            "idx": idx, "nick": nick_name, "pid": pid,
            "status": "ERROR", "msg": f"Lỗi kết nối AdsPower: {e}"
        }

    # 2. Lấy danh sách tab và chọn tab xử lý
    try:
        def _get_tabs():
            url = f"http://127.0.0.1:{dport}/json"
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=3) as resp:
                return json.loads(resp.read().decode('utf-8'))

        tabs = await loop.run_in_executor(None, _get_tabs)
        page_tabs = [t for t in tabs if t.get('type') == 'page']
        if not page_tabs:
            return {
                "idx": idx, "nick": nick_name, "pid": pid,
                "status": "NO_TAB", "msg": "Không có tab trình duyệt nào đang mở"
            }

        # Ưu tiên tab YouTube nếu có
        yt_tabs = [t for t in page_tabs if 'youtube.com' in t.get('url', '')]
        target_tab = yt_tabs[0] if yt_tabs else page_tabs[0]
        tab_ws = target_tab.get("webSocketDebuggerUrl")
        tab_url = target_tab.get("url", "")

        if not tab_ws:
            return {
                "idx": idx, "nick": nick_name, "pid": pid,
                "status": "NO_WS", "msg": "Không lấy được WebSocket debugger"
            }

        # 3. Kết nối WebSocket CDP
        async with websockets.connect(tab_ws, max_size=2**24, open_timeout=5) as ws:
            # A. ĐIỀU HƯỚNG VỀ TRANG CHỦ YOUTUBE (NẾU CHƯA Ở TRANG CHỦ)
            is_home = ("youtube.com" in tab_url) and ("/watch" not in tab_url) and ("/shorts" not in tab_url) and ("/feed/" not in tab_url)
            if not is_home:
                await cdp_send(ws, "Page.navigate", {"url": "https://www.youtube.com/"})
                # Chờ trang chủ tải video
                await asyncio.sleep(4.5)
            else:
                # Đang ở trang chủ, chờ 1s cho ổn định
                await asyncio.sleep(1.0)

            # Đảm bảo zoom 67%
            await set_exact_zoom_67(ws)

            # B. LƯỚT LƯỚT FEED 1 HỒI (MÔ PHỎNG NGƯỜI THẬT CUỘN XEM BÀI)
            js_scroll_feed = """
            (async () => {
                const delay = ms => new Promise(r => setTimeout(r, ms));
                
                // Lần 1: Cuộn nhẹ xuống xem
                window.scrollBy({ top: 400 + Math.floor(Math.random() * 250), behavior: 'smooth' });
                await delay(1800 + Math.floor(Math.random() * 800));

                // Lần 2: Cuộn tiếp xuống
                window.scrollBy({ top: 500 + Math.floor(Math.random() * 300), behavior: 'smooth' });
                await delay(2000 + Math.floor(Math.random() * 1000));

                // Lần 3: Nhích cuộn lên 1 chút (như đang nhìn lại video vừa lướt qua)
                window.scrollBy({ top: -(150 + Math.floor(Math.random() * 100)), behavior: 'smooth' });
                await delay(1500 + Math.floor(Math.random() * 500));

                // Lần 4: Cuộn xuống tiếp để YouTube load thêm video mới
                window.scrollBy({ top: 600 + Math.floor(Math.random() * 300), behavior: 'smooth' });
                await delay(2000 + Math.floor(Math.random() * 800));

                return true;
            })()
            """
            await cdp_send(ws, "Runtime.evaluate", {
                "expression": js_scroll_feed,
                "awaitPromise": True,
                "returnByValue": True
            })

            # C. TÌM VÀ CLICK MỞ 1 VIDEO DÀI BẤT KỲ (LỌC BỎ HOÀN TOÀN SHORTS)
            js_pick_long_video = """
            (() => {
                const items = document.querySelectorAll('ytd-rich-item-renderer, ytd-video-renderer, ytd-rich-grid-media');
                const longVideos = [];

                items.forEach((item, idx) => {
                    // 1. Loại trừ hoàn toàn các kệ Shorts
                    if (item.closest('ytd-reel-shelf-renderer') || 
                        item.closest('ytd-rich-shelf-renderer[is-shorts]') ||
                        item.closest('[is-shorts]') ||
                        item.querySelector('ytd-reel-item-renderer')) {
                        return;
                    }

                    // 2. Loại trừ quảng cáo tài trợ
                    if (item.querySelector('.ytd-ad-slot-renderer') || 
                        item.querySelector('badge-shape[aria-label*="Được tài trợ"]') ||
                        item.querySelector('badge-shape[aria-label*="Sponsored"]') ||
                        item.innerText.includes('Được tài trợ') ||
                        item.innerText.includes('Sponsored')) {
                        return;
                    }

                    // 3. Tìm link video dài (/watch?v=...)
                    const link = item.querySelector('a#video-title-link, a[href*="/watch?v="]');
                    if (!link || !link.href) return;

                    // Tuyệt đối không chọn link có chứa /shorts/
                    if (link.href.includes('/shorts/')) return;

                    // 4. Lấy tiêu đề video
                    const titleEl = item.querySelector('#video-title, h3, .yt-lockup-metadata-view-model-wiz__title');
                    const title = titleEl ? titleEl.innerText.trim() : (link.getAttribute('title') || link.getAttribute('aria-label') || '');
                    if (!title) return;

                    // 5. Kiểm tra thời lượng (Duration badge)
                    const timeEl = item.querySelector('ytd-thumbnail-overlay-time-status-renderer, span.ytd-thumbnail-overlay-time-status-renderer, badge-shape.badge-shape-wiz--thumbnail-badge');
                    let duration = timeEl ? timeEl.innerText.trim() : '';
                    if (duration.toUpperCase().includes('SHORTS')) return;

                    longVideos.push({
                        index: idx,
                        el: link,
                        href: link.href,
                        title: title,
                        duration: duration
                    });
                });

                if (longVideos.length === 0) {
                    return { success: false, msg: 'Không tìm thấy video dài nào trên feed' };
                }

                // Chọn ngẫu nhiên 1 video dài trong danh sách
                const chosenIdx = Math.floor(Math.random() * longVideos.length);
                const chosen = longVideos[chosenIdx];

                // Cuộn mượt đến video và click
                try {
                    chosen.el.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    chosen.el.click();
                } catch (e) {}

                // Fallback điều hướng sau 500ms nếu router chưa chuyển
                const oldUrl = window.location.href;
                setTimeout(() => {
                    if (window.location.href === oldUrl) {
                        window.location.href = chosen.href;
                    }
                }, 500);

                // Tự động phát video sau 1.5s
                setTimeout(() => {
                    const vid = document.querySelector('video');
                    if (vid && vid.paused) {
                        vid.play().catch(() => {});
                    }
                }, 1500);

                return {
                    success: true,
                    title: chosen.title,
                    duration: chosen.duration,
                    href: chosen.href,
                    chosenIndex: chosenIdx + 1,
                    totalFound: longVideos.length
                };
            })()
            """
            res_eval = await cdp_send(ws, "Runtime.evaluate", {
                "expression": js_pick_long_video,
                "returnByValue": True
            })
            val = res_eval.get("result", {}).get("value", {})

            return {
                "idx": idx,
                "nick": nick_name,
                "pid": pid,
                "status": "OK" if val.get("success") else "FAILED",
                "data": val
            }

    except Exception as e:
        return {
            "idx": idx, "nick": nick_name, "pid": pid,
            "status": "ERROR", "msg": str(e)
        }

async def main():
    print("=" * 86)
    print("   VÀO YOUTUBE -> LƯỚT FEED TRANG CHỦ -> MỞ 1 VIDEO DÀI BẤT KỲ (20 PROFILE)")
    print("   [LƯU Ý: Tuyệt đối không chọn Shorts | Chỉ chọn video thường / video dài]")
    print("=" * 86)
    print()

    custom_keys = load_custom_keys()

    # Chuẩn bị tác vụ song song cho cả 20 profile
    tasks = []
    idx = 0
    for inst in INSTANCES:
        for pid in inst["profiles"]:
            tasks.append(process_profile(idx, inst, pid, custom_keys))
            idx += 1

    print("🚀 Đang kết nối CDP và thực hiện đồng thời cho các profile đang mở...")
    print("⏳ Tiến trình: Vào YouTube -> Lướt feed mượt mà (~10s) -> Chọn & mở video dài...")
    print()

    results = await asyncio.gather(*tasks)

    # Thống kê kết quả
    success_count = 0
    skip_count = 0
    fail_count = 0

    print("Chi tiết kết quả từng profile:")
    print("-" * 86)

    for r in results:
        idx_str = f"[{r['idx']+1:02d}/20]"
        nick_str = f"{r['nick']} ({r['pid']})"

        if r["status"] == "OK":
            success_count += 1
            data = r["data"]
            title = (data.get("title") or "Video mới")[:42]
            dur = f"[{data.get('duration')}]" if data.get("duration") else ""
            idx_found = f"#{data.get('chosenIndex')}/{data.get('totalFound')}"
            print(f"  {idx_str} {nick_str:<21} | ✅ Đã mở video {idx_found}: \"{title}\" {dur}")
        elif r["status"] == "NOT_ACTIVE":
            skip_count += 1
            print(f"  {idx_str} {nick_str:<21} | ⚠️ Profile chưa mở (bỏ qua)")
        else:
            fail_count += 1
            msg = r.get("msg") or r.get("data", {}).get("msg", "Thất bại")
            print(f"  {idx_str} {nick_str:<21} | ❌ [THẤT BẠI] {msg}")

    print("\n" + "=" * 86)
    print(f"   TỔNG KẾT:")
    print(f"   - Đã lướt feed & mở video dài thành công: {success_count} profile")
    if skip_count > 0:
        print(f"   - Profile chưa mở (được bỏ qua): {skip_count} profile")
    if fail_count > 0:
        print(f"   - Gặp lỗi / không chọn được: {fail_count} profile")
    print("   👉 Video đã được mở và tiếp tục phát tự nhiên. Kịch bản hoàn tất!")
    print("=" * 86)

if __name__ == "__main__":
    asyncio.run(main())
