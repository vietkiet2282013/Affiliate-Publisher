"""
Script nuôi Threads tự động cho 20 Profile AdsPower (60 - 90 phút).
- Tự động mở Threads (https://www.threads.net/), đóng các tab cũ khác, giữ 1 tab duy nhất.
- Đảm bảo mức thu phóng Zoom 67% trên toàn bộ 20 profile.
- Thời lượng nuôi ngẫu nhiên từ 60 đến 90 phút (có phút và giây lẻ bất quy tắc chống bot).
- Tương tác tự nhiên mô phỏng người dùng thật 100%:
  * Lướt bài trên Feed mượt mà, dừng lại đọc bài với thời gian tự nhiên (Dwell Time 6 - 16s).
  * Vi mô cuộn (micro-scroll): đọc 1 đoạn -> lăn nhẹ 25-45px -> 25% lăn ngược lại nhìn ảnh.
  * Khi gặp Video: Tự động BẬT TIẾNG (Unmute) và dừng lại chăm chú xem (10 - 28s).
  * 35% xác suất bấm Like (Thả tim) cho bài viết chính.
  * 40% xác suất bấm vào bài viết để đọc các bình luận / thảo luận bên dưới.
  * Khi đọc comment: cuộn nhẹ xem thảo luận, 30% xác suất Like comment hay.
  * Bấm Quay lại (Back) về Feed chính và tiếp tục lướt bài tiếp.
  * Hết thời gian nuôi: kết thúc nhẹ nhàng tự nhiên.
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
    await ws.send(json.dumps(payload))
    while True:
        try:
            resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=12))
            if resp.get("id") == msg_id:
                return resp.get("result", {})
        except asyncio.TimeoutError:
            return {}
        except Exception:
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

async def farm_threads_single_profile(idx, total, inst, pid, custom_keys, min_min=60, max_min=90):
    """Thực thi kịch bản nuôi Threads đầy đủ cho 1 profile độc lập."""
    tag = f"[{idx+1:02d}/{total}] [{inst['name']} - {pid}]"

    # 1. Tính toán thời gian nuôi ngẫu nhiên cho profile này
    target_duration_sec = random.uniform(min_min * 60, max_min * 60)
    target_m = int(target_duration_sec // 60)
    target_s = int(target_duration_sec % 60)
    print(f"🚀 {tag} Mục tiêu nuôi Threads: {target_m} phút {target_s} giây")

    loop = asyncio.get_running_loop()

    # Lấy cổng CDP
    debug_port = await get_active_debug_port(inst, pid, custom_keys)
    if not debug_port:
        print(f"❌ {tag} Không thể kết nối hoặc khởi chạy profile qua AdsPower LocalAPI.")
        return False

    # Lấy danh sách tab và dọn dẹp (chỉ giữ 1 tab)
    try:
        def _get_tabs():
            url = f"http://127.0.0.1:{debug_port}/json"
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=5) as resp:
                return json.loads(resp.read().decode('utf-8'))

        tabs = await loop.run_in_executor(None, _get_tabs)
        page_tabs = [t for t in tabs if t.get('type') == 'page']
        if not page_tabs:
            print(f"❌ {tag} Không tìm thấy tab trình duyệt nào.")
            return False

        # Ưu tiên tab Threads nếu đã có
        threads_tabs = [t for t in page_tabs if 'threads.' in t.get('url', '').lower()]
        target_tab = threads_tabs[0] if threads_tabs else page_tabs[0]

        # Đóng các tab thừa khác
        for t in page_tabs:
            if t.get('id') != target_tab.get('id'):
                try:
                    close_url = f"http://127.0.0.1:{debug_port}/json/close/{t.get('id')}"
                    req = urllib.request.Request(close_url, headers={'User-Agent': 'Mozilla/5.0'})
                    with urllib.request.urlopen(req, timeout=2): pass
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
    post_count = 0
    video_count = 0
    like_post_count = 0
    read_comment_count = 0
    like_comment_count = 0

    try:
        async with websockets.connect(ws_url, max_size=2**24) as ws:
            # Đảm bảo mức thu phóng tab ở mức 67%
            await set_exact_zoom_67(ws)

            # 2.1. Điều hướng vào Threads nếu chưa ở Threads
            cur_url = target_tab.get('url', '').lower()
            if 'threads.' not in cur_url:
                print(f"🌐 {tag} Điều hướng đến Threads (https://www.threads.net/)...")
                await cdp_send(ws, "Page.navigate", {"url": "https://www.threads.net/"})
                await asyncio.sleep(random.uniform(4.0, 6.0))
                await set_exact_zoom_67(ws)
            else:
                print(f"✅ {tag} Đã ở sẵn Threads, bắt đầu chu kỳ tương tác...")

            # Chờ thêm 2-3s cho Feed nạp
            await asyncio.sleep(random.uniform(2.5, 4.0))

            # 2.2. VÒNG LẶP NUÔI THREADS LIÊN TỤC
            while True:
                # Duy trì Zoom 67%
                await set_exact_zoom_67(ws)
                elapsed = time.time() - start_time
                if elapsed >= target_duration_sec:
                    print(f"🏁 {tag} Đã đạt mốc thời gian mục tiêu ({target_m}m {target_s}s)! Dừng phiên nuôi thành công.")
                    break

                post_count += 1
                curr_min = int(elapsed // 60)
                curr_sec = int(elapsed % 60)

                # JS bóc tách bài viết gần trung tâm màn hình nhất
                inspect_js = """
                (async () => {
                    const viewportH = window.innerHeight;
                    const centerY = viewportH / 2;
                    const articles = Array.from(document.querySelectorAll('article, div[data-pressable-container="true"], div[role="article"]'));

                    if (articles.length === 0) {
                        window.scrollBy({ top: 350 + Math.random() * 200, behavior: 'smooth' });
                        return { action: 'scroll_more' };
                    }

                    let bestEl = null;
                    let minDist = Infinity;
                    for (const el of articles) {
                        const rect = el.getBoundingClientRect();
                        if (rect.bottom > 80 && rect.top < viewportH - 80 && rect.height > 50) {
                            const dist = Math.abs((rect.top + rect.height / 2) - centerY);
                            if (dist < minDist) {
                                minDist = dist;
                                bestEl = el;
                            }
                        }
                    }
                    if (!bestEl) bestEl = articles[0];

                    // Cuộn nhẹ bài vào trung tâm
                    try { bestEl.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch(e){}

                    // Bóc tách text bài viết
                    const rawText = (bestEl.innerText || '').trim();
                    const cleanLines = rawText.split('\\n')
                        .map(s => s.trim())
                        .filter(s => s && !['Trả lời', 'Thích', 'Bình luận', 'Chia sẻ', 'Theo dõi', 'Xem thêm', 'Đã theo dõi'].includes(s));
                    const cleanText = cleanLines.join(' ').slice(0, 100);

                    // Kiểm tra Video và BẬT TIẾNG
                    const vids = Array.from(bestEl.querySelectorAll('video'));
                    let hasVideo = vids.length > 0;
                    let unmuted = false;
                    let vidDuration = 0;
                    if (hasVideo) {
                        for (const v of vids) {
                            v.muted = false;
                            v.volume = 0.8;
                            if (v.paused) v.play().catch(() => {});
                            vidDuration = v.duration || 15;
                        }
                        // Tìm icon bật âm thanh trên giao diện Threads
                        const muteBtns = Array.from(bestEl.querySelectorAll('svg[aria-label*="tiếng" i], svg[aria-label*="âm thanh" i], svg[aria-label*="mute" i], svg[aria-label*="audio" i], svg[aria-label*="volume" i], [aria-label*="Bật âm thanh" i]'));
                        for (const mb of muteBtns) {
                            const lbl = (mb.getAttribute('aria-label') || '').toLowerCase();
                            if (lbl.includes('bật') || lbl.includes('unmute') || lbl.includes('tiếng')) {
                                try {
                                    const btn = mb.closest('button, [role="button"]') || mb;
                                    btn.click();
                                    unmuted = true;
                                } catch(e){}
                            }
                        }
                    }

                    // Kiểm tra like bài viết chính (xác suất ~35%)
                    let likedPost = false;
                    if (Math.random() < 0.35) {
                        const likeBtns = Array.from(bestEl.querySelectorAll('svg[aria-label*="Thích" i], svg[aria-label*="Like" i], [aria-label*="Thích" i]'));
                        for (const lb of likeBtns) {
                            const aria = (lb.getAttribute('aria-label') || '').toLowerCase();
                            if (!aria.includes('bỏ thích') && !aria.includes('unlike')) {
                                try {
                                    const btn = lb.closest('button, [role="button"]') || lb;
                                    btn.click();
                                    likedPost = true;
                                    break;
                                } catch(e){}
                            }
                        }
                    }

                    // Tìm link mở chi tiết bài viết (để đọc bình luận)
                    const postLink = bestEl.querySelector('a[href*="/post/"]');
                    const postHref = postLink ? postLink.href : null;

                    return {
                        action: 'inspected',
                        text: cleanText,
                        hasVideo: hasVideo,
                        unmuted: unmuted,
                        vidDuration: vidDuration,
                        likedPost: likedPost,
                        postHref: postHref
                    };
                })()
                """

                res_obj = await cdp_send(ws, "Runtime.evaluate", {"expression": inspect_js, "awaitPromise": True, "returnByValue": True})
                info = res_obj.get("result", {}).get("value", {})

                if info.get("action") == "scroll_more":
                    await asyncio.sleep(random.uniform(2.0, 3.5))
                    continue

                post_text = info.get("text", "")
                has_video = info.get("hasVideo", False)
                liked_post = info.get("likedPost", False)
                post_href = info.get("postHref")

                if liked_post:
                    like_post_count += 1

                # 1. NẾU CÓ VIDEO: BẬT TIẾNG VÀ XEM TỰ NHIÊN
                if has_video:
                    video_count += 1
                    watch_sec = random.uniform(10.0, 24.0)
                    print(f"🎬 {tag} ({curr_min}m{curr_sec:02d}s) [Bài #{post_count}] 🔊 Đã BẬT TIẾNG video và dừng lại xem {watch_sec:.1f}s...")
                    await asyncio.sleep(watch_sec)
                else:
                    # 2. BÀI VIẾT CHỮ / ẢNH: DWELL TIME ĐỌC TỰ NHIÊN
                    dwell_sec = random.uniform(6.0, 14.0)
                    preview = post_text[:50].replace('\n', ' ') or "Hình ảnh / bài viết ngắn"
                    print(f"📖 {tag} ({curr_min}m{curr_sec:02d}s) [Bài #{post_count}] Dừng lại đọc {dwell_sec:.1f}s: \"{preview}...\" {'❤️ (Đã Like)' if liked_post else ''}")

                    # Đọc 1/2 dwell time
                    await asyncio.sleep(dwell_sec * 0.5)

                    # Micro-scroll đọc tiếp
                    micro_dy = random.randint(25, 45)
                    await cdp_send(ws, "Runtime.evaluate", {"expression": f"window.scrollBy({{ top: {micro_dy}, behavior: 'smooth' }});"})
                    await asyncio.sleep(dwell_sec * 0.3)

                    # 25% xác suất lăn ngược lại nhìn lại ảnh/dòng trên
                    if random.random() < 0.25:
                        rev_dy = -random.randint(15, 30)
                        await cdp_send(ws, "Runtime.evaluate", {"expression": f"window.scrollBy({{ top: {rev_dy}, behavior: 'smooth' }});"})
                        await asyncio.sleep(random.uniform(1.0, 2.0))

                    await asyncio.sleep(dwell_sec * 0.2)

                # 3. 40% XÁC SUẤT BẤM VÀO XEM CHI TIẾT BÀI & ĐỌC COMMENT
                if post_href and random.random() < 0.40:
                    read_comment_count += 1
                    print(f"  💬 {tag} Mở xem thảo luận & các bình luận bên dưới bài viết...")
                    open_detail_js = f"""
                    (async () => {{
                        const a = document.querySelector('a[href="{post_href}"]') || document.querySelector('a[href*="/post/"]');
                        if (a) {{
                            a.click();
                            return true;
                        }}
                        window.location.href = "{post_href}";
                        return true;
                    }})()
                    """
                    await cdp_send(ws, "Runtime.evaluate", {"expression": open_detail_js, "awaitPromise": True})
                    await asyncio.sleep(random.uniform(3.0, 4.5))

                    # Đọc bình luận trong trang chi tiết
                    read_cmts_js = """
                    (async () => {
                        // Lăn nhẹ xuống danh sách bình luận
                        window.scrollBy({ top: 220 + Math.random() * 250, behavior: 'smooth' });
                        await new Promise(r => setTimeout(r, 1000));

                        const cmts = Array.from(document.querySelectorAll('article, div[data-pressable-container="true"]'));
                        let likedCmt = false;

                        // 30% xác suất Like 1 comment hay
                        if (Math.random() < 0.30 && cmts.length > 1) {
                            const targetIdx = 1 + Math.floor(Math.random() * Math.min(cmts.length - 1, 4));
                            const targetCmt = cmts[targetIdx];
                            if (targetCmt) {
                                const cmtLike = targetCmt.querySelector('svg[aria-label*="Thích" i], svg[aria-label*="Like" i]');
                                if (cmtLike) {
                                    const aria = (cmtLike.getAttribute('aria-label') || '').toLowerCase();
                                    if (!aria.includes('bỏ thích') && !aria.includes('unlike')) {
                                        try {
                                            const btn = cmtLike.closest('button, [role="button"]') || cmtLike;
                                            btn.click();
                                            likedCmt = true;
                                        } catch(e){}
                                    }
                                }
                            }
                        }
                        return { totalCmts: cmts.length, likedCmt: likedCmt };
                    })()
                    """
                    r_cmt = await cdp_send(ws, "Runtime.evaluate", {"expression": read_cmts_js, "awaitPromise": True, "returnByValue": True})
                    cmt_info = r_cmt.get("result", {}).get("value", {})
                    if cmt_info.get("likedCmt"):
                        like_comment_count += 1
                        print(f"  ❤️ {tag} Đã thả tim 1 bình luận hay (Tổng like cmt: {like_comment_count})")

                    # Dừng lại đọc các thảo luận
                    cmt_dwell = random.uniform(5.5, 11.0)
                    await asyncio.sleep(cmt_dwell)

                    # Bấm quay lại Feed chính (Back)
                    await cdp_send(ws, "Runtime.evaluate", {"expression": "window.history.back();"})
                    await asyncio.sleep(random.uniform(2.5, 3.8))
                    print(f"  ↩️ {tag} Đã đọc xong bình luận, quay lại Bảng Tin tiếp tục lướt.")

                # 4. LƯỚT SANG BÀI VIẾT TIẾP THEO
                scroll_dy = random.randint(340, 520)
                await cdp_send(ws, "Runtime.evaluate", {"expression": f"window.scrollBy({{ top: {scroll_dy}, behavior: 'smooth' }});"})
                await asyncio.sleep(random.uniform(2.2, 4.0))

            total_elapsed_min = (time.time() - start_time) / 60
            print(f"🎉 {tag} KẾT THÚC: Xem {post_count} bài | {video_count} video bật tiếng | {like_post_count} like bài | {read_comment_count} lần đọc cmt | {like_comment_count} like cmt | Tổng: {total_elapsed_min:.1f} phút.")
            return True

    except Exception as e:
        print(f"❌ {tag} Lỗi trong phiên nuôi Threads: {e}")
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
    print(f"🧵 BẮT ĐẦU KỊCH BẢN NUÔI THREADS TỰ ĐỘNG CHO {total} PROFILE ADSPOWER")
    print(f"⏱️  Thời lượng: {min_min} - {max_min} phút mỗi profile (Random giây lẻ chống bot)")
    print(f"🔊  Âm thanh: Tự động Unmute (bật tiếng video Threads)")
    print(f"📖  Hành vi: Lướt Feed, Dwell đọc bài, Xem video, Đọc comment, Like bài & Like cmt")
    print(f"🔍  Thu phóng: Chuẩn hóa Zoom 67% cho toàn bộ 20 profile")
    print("=" * 76)

    tasks = [
        farm_threads_single_profile(idx, total, inst, pid, custom_keys, min_min, max_min)
        for idx, (inst, pid) in enumerate(target_list)
    ]

    results = await asyncio.gather(*tasks, return_exceptions=True)
    success_count = sum(1 for r in results if r is True)
    print("=" * 76)
    print(f"🏁 ĐÃ HOÀN TẤT TOÀN BỘ PHIÊN NUÔI THREADS: {success_count}/{total} PROFILE THÀNH CÔNG.")
    print("=" * 76)

def main():
    parser = argparse.ArgumentParser(description="Kịch bản nuôi Threads tự động cho 20 Profile AdsPower")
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
