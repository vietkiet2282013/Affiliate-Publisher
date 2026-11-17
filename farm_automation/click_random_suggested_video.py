import sys
import os
import json
import asyncio
import urllib.request
import argparse

sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, r"C:\Affiliate")
import requests
import websockets
from open_all_adspower_profiles import INSTANCES, load_custom_keys, get_actual_port

async def process_profile(idx, inst, pid, custom_keys):
    """
    Kết nối CDP đến tab YouTube của profile và thực hiện:
    - Nếu đang xem video (/watch): Chọn ngẫu nhiên 1 video gợi ý ở cột bên phải (#related / #secondary) và mở xem.
    - Nếu đang ở trang chủ (youtube.com): Chọn ngẫu nhiên 1 video trên trang chủ để mở xem.
    - Tự động chuyển đổi mượt mà bằng click hoặc điều hướng trực tiếp window.location.href.
    - Kích hoạt play video sau khi tải trang mới.
    """
    nick_name = inst["name"]
    port = get_actual_port(inst)
    headers = {}
    if inst.get("token"):
        headers["login-token"] = inst["token"]
        headers["api-key"] = inst["token"]
    if inst["key"] in custom_keys:
        headers["api-key"] = custom_keys[inst["key"]]

    loop = asyncio.get_running_loop()

    # 1. Kiểm tra trạng thái Active và lấy debug_port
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
                "status": "NOT_ACTIVE", "msg": "Profile chưa được mở"
            }
    except Exception as e:
        return {
            "idx": idx, "nick": nick_name, "pid": pid,
            "status": "ERROR", "msg": f"Lỗi kết nối AdsPower LocalAPI: {e}"
        }

    # 2. Lấy danh sách tabs và tìm tab YouTube
    try:
        def _get_tabs():
            url = f"http://127.0.0.1:{dport}/json"
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=3) as resp:
                return json.loads(resp.read().decode('utf-8'))

        tabs = await loop.run_in_executor(None, _get_tabs)
        page_tabs = [t for t in tabs if t.get('type') == 'page']

        # Ưu tiên tab watch video
        watch_tabs = [t for t in page_tabs if 'youtube.com/watch' in t.get('url', '')]
        if not watch_tabs:
            # Fallback sang tab youtube bất kỳ
            watch_tabs = [t for t in page_tabs if 'youtube.com' in t.get('url', '')]

        # Nếu không có tab YouTube nào, dùng tab page đầu tiên
        if not watch_tabs and page_tabs:
            watch_tabs = [page_tabs[0]]

        if not watch_tabs:
            return {
                "idx": idx, "nick": nick_name, "pid": pid,
                "status": "NO_TAB", "msg": "Không có tab trình duyệt nào đang mở"
            }

        target_tab = watch_tabs[0]
        tab_ws = target_tab.get("webSocketDebuggerUrl")
        if not tab_ws:
            return {
                "idx": idx, "nick": nick_name, "pid": pid,
                "status": "NO_WS", "msg": "Không lấy được WebSocket tab"
            }

        # 3. Kết nối WebSocket CDP và thực thi JS chọn & click video gợi ý
        async with websockets.connect(tab_ws, max_size=2**24) as ws:
            js_script = """
            (async () => {
                const isWatch = window.location.href.includes('/watch');
                const oldTitle = document.title.replace(' - YouTube', '').trim();
                const oldUrl = window.location.href;
                let currentVId = '';
                try {
                    currentVId = (new URL(oldUrl)).searchParams.get('v') || '';
                } catch(e) {}

                function collectVideos() {
                    const list = [];
                    const seenVids = new Set();
                    if (currentVId) seenVids.add(currentVId);

                    if (isWatch) {
                        // CỘT GỢI Ý (RELATED / SUGGESTED / SECONDARY)
                        const containers = document.querySelectorAll(
                            '#related yt-lockup-view-model, ' +
                            'ytd-watch-next-secondary-results-renderer yt-lockup-view-model, ' +
                            '#secondary yt-lockup-view-model, ' +
                            '#related ytd-compact-video-renderer, ' +
                            '#secondary ytd-compact-video-renderer, ' +
                            'ytd-compact-video-renderer'
                        );

                        containers.forEach((card, i) => {
                            const linkEl = card.querySelector('a[href*="/watch?v="]');
                            if (!linkEl) return;
                            const href = linkEl.href;
                            if (href.includes('/shorts/')) return;
                            let vId = '';
                            try { vId = (new URL(href)).searchParams.get('v') || ''; } catch(e){}
                            if (!vId || seenVids.has(vId)) return;
                            seenVids.add(vId);

                            const titleEl = card.querySelector('h3, #video-title, .yt-lockup-metadata-view-model-wiz__title');
                            const title = titleEl ? titleEl.innerText.trim() : (linkEl.getAttribute('title') || linkEl.getAttribute('aria-label') || 'Video ' + (i+1));

                            list.push({
                                title: title,
                                href: href,
                                vId: vId,
                                el: linkEl,
                                type: 'suggested'
                            });
                        });

                        // Fallback 1: Quét mọi thẻ a watch trong #related / #secondary
                        if (list.length === 0) {
                            const rawLinks = document.querySelectorAll('#related a[href*="/watch?v="], #secondary a[href*="/watch?v="]');
                            rawLinks.forEach((a, i) => {
                                const href = a.href;
                                if (href.includes('/shorts/') || href.includes('/channel/') || href.includes('/@')) return;
                                let vId = '';
                                try { vId = (new URL(href)).searchParams.get('v') || ''; } catch(e){}
                                if (!vId || seenVids.has(vId)) return;
                                seenVids.add(vId);

                                const title = a.innerText.trim() || a.getAttribute('title') || ('Video ' + (i+1));
                                list.push({
                                    title: title,
                                    href: href,
                                    vId: vId,
                                    el: a,
                                    type: 'suggested_fallback'
                                });
                            });
                        }

                        // Fallback 2: Quét bất kỳ video watch nào trên toàn trang khác video hiện tại
                        if (list.length === 0) {
                            const allWatch = document.querySelectorAll('a[href*="/watch?v="]');
                            allWatch.forEach((a, i) => {
                                const href = a.href;
                                if (href.includes('/shorts/') || href.includes('/channel/') || href.includes('/@')) return;
                                let vId = '';
                                try { vId = (new URL(href)).searchParams.get('v') || ''; } catch(e){}
                                if (!vId || seenVids.has(vId)) return;
                                seenVids.add(vId);

                                list.push({
                                    title: a.innerText.trim() || ('Video ' + (i+1)),
                                    href: href,
                                    vId: vId,
                                    el: a,
                                    type: 'suggested_anywhere'
                                });
                            });
                        }
                    } else {
                        // ĐANG Ở TRANG CHỦ / TÌM KIẾM YOUTUBE: Quét các video trên feed
                        const feedItems = document.querySelectorAll(
                            'ytd-rich-item-renderer, ' +
                            'ytd-video-renderer, ' +
                            'ytd-compact-video-renderer, ' +
                            'yt-lockup-view-model'
                        );

                        feedItems.forEach((card, i) => {
                            const linkEl = card.querySelector('a#video-title-link, a.yt-lockup-metadata-view-model-wiz__title, a[href*="/watch?v="]');
                            if (!linkEl) return;
                            const href = linkEl.href;
                            if (href.includes('/shorts/')) return;
                            let vId = '';
                            try { vId = (new URL(href)).searchParams.get('v') || ''; } catch(e){}
                            if (!vId || seenVids.has(vId)) return;
                            seenVids.add(vId);

                            const titleEl = card.querySelector('#video-title, h3, .yt-lockup-metadata-view-model-wiz__title');
                            const title = titleEl ? titleEl.innerText.trim() : (linkEl.getAttribute('title') || 'Video ' + (i+1));

                            list.push({
                                title: title,
                                href: href,
                                vId: vId,
                                el: linkEl,
                                type: 'feed'
                            });
                        });

                        // Fallback trang chủ nếu feedItems chưa load: Quét mọi thẻ a watch
                        if (list.length === 0) {
                            const anyWatch = document.querySelectorAll('a[href*="/watch?v="]');
                            anyWatch.forEach((a, i) => {
                                const href = a.href;
                                if (href.includes('/shorts/') || href.includes('/channel/') || href.includes('/@')) return;
                                let vId = '';
                                try { vId = (new URL(href)).searchParams.get('v') || ''; } catch(e){}
                                if (!vId || seenVids.has(vId)) return;
                                seenVids.add(vId);

                                list.push({
                                    title: a.innerText.trim() || ('Video ' + (i+1)),
                                    href: href,
                                    vId: vId,
                                    el: a,
                                    type: 'feed_fallback'
                                });
                            });
                        }
                    }
                    return list;
                }

                let list = collectVideos();

                // Nếu ban đầu danh sách rỗng, thử cuộn nhẹ xuống và quét lại
                if (list.length === 0) {
                    window.scrollBy({ top: 400, behavior: 'smooth' });
                    await new Promise(r => setTimeout(r, 400));
                    list = collectVideos();
                }

                if (list.length === 0) {
                    return {
                        success: false,
                        isWatch: isWatch,
                        msg: 'Không tìm thấy video nào để chọn',
                        oldTitle: oldTitle,
                        oldUrl: oldUrl
                    };
                }

                // Chọn ngẫu nhiên trong top 10 video đầu tiên
                const poolSize = Math.min(list.length, 10);
                const chosenIdx = Math.floor(Math.random() * poolSize);
                const chosen = list[chosenIdx];

                // Thực hiện click vào link
                try {
                    if (chosen.el) {
                        chosen.el.scrollIntoView({ behavior: 'instant', block: 'center' });
                        chosen.el.dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true, view: window}));
                        chosen.el.dispatchEvent(new MouseEvent('mouseup', {bubbles: true, cancelable: true, view: window}));
                        chosen.el.click();
                    }
                } catch(e) {}

                // Chờ 400ms để kiểm tra xem YouTube SPA navigation đã kích hoạt chưa
                await new Promise(r => setTimeout(r, 400));

                // Nếu URL vẫn chưa đổi sang video mới: Gán trực tiếp window.location.href!
                let navigatedDirectly = false;
                const currentNow = window.location.href;
                if (!currentNow.includes(chosen.vId)) {
                    window.location.href = chosen.href;
                    navigatedDirectly = true;
                    await new Promise(r => setTimeout(r, 500));
                }

                // Thử kích hoạt phát video nếu có video element
                try {
                    const vid = document.querySelector('video');
                    if (vid && vid.paused) {
                        vid.play().catch(() => {});
                    }
                } catch(e) {}

                return {
                    success: true,
                    isWatch: isWatch,
                    sourceType: chosen.type,
                    chosenRank: chosenIdx + 1,
                    totalFound: list.length,
                    newTitle: chosen.title,
                    newHref: chosen.href,
                    newVId: chosen.vId,
                    navigatedDirectly: navigatedDirectly,
                    oldTitle: oldTitle,
                    oldUrl: oldUrl
                };
            })()
            """
            msg = {
                "id": 1,
                "method": "Runtime.evaluate",
                "params": {
                    "expression": js_script,
                    "awaitPromise": True,
                    "returnByValue": True
                }
            }
            await ws.send(json.dumps(msg))
            resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            val = resp.get("result", {}).get("result", {}).get("value", {})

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
    print("=" * 84)
    print("    TỰ ĐỘNG CHỌN VÀ BẤM XEM VIDEO GỢI Ý (SUGGESTED) CHO 20 PROFILE YOUTUBE")
    print("=" * 84)

    custom_keys = load_custom_keys()

    # Chuẩn bị tác vụ song song cho cả 20 profile
    tasks = []
    idx = 0
    for inst in INSTANCES:
        for pid in inst["profiles"]:
            tasks.append(process_profile(idx, inst, pid, custom_keys))
            idx += 1

    results = await asyncio.gather(*tasks)

    # Thống kê kết quả
    success_count = 0
    fail_count = 0

    print("\nChi tiết kết quả chuyển video từng profile:")
    print("-" * 84)

    for r in results:
        idx_str = f"[{r['idx']+1:02d}/20]"
        nick_str = f"{r['nick']} ({r['pid']})"

        if r["status"] == "OK":
            success_count += 1
            data = r["data"]
            rank = data.get("chosenRank", 1)
            total = data.get("totalFound", 0)
            new_title = (data.get("newTitle") or "Video mới")[:38]
            src_type = "Gợi ý" if data.get("isWatch") else "Trang chủ"
            direct_tag = " (Direct)" if data.get("navigatedDirectly") else ""

            print(f"  {idx_str} {nick_str:<21} | 🎯 {src_type} #{rank}/{total} | ➡️ {new_title:<38}{direct_tag}")
        else:
            fail_count += 1
            msg = r.get("msg") or r.get("data", {}).get("msg", "Thất bại")
            print(f"  {idx_str} {nick_str:<21} | ❌ [THẤT BẠI] {msg}")

    print("\n" + "=" * 84)
    print(f"   TỔNG KẾT:")
    print(f"   - Đã chuyển sang xem video gợi ý thành công: {success_count}/20 profile")
    if fail_count > 0:
        print(f"   - Không chuyển được: {fail_count}/20 profile")
    print("=" * 84)

if __name__ == "__main__":
    asyncio.run(main())
