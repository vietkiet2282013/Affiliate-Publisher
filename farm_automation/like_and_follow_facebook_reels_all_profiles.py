# -*- coding: utf-8 -*-
"""
like_and_follow_facebook_reels_all_profiles.py
Tự động kết nối tới toàn bộ 20 profile AdsPower (song song qua WebSocket CDP).
Nếu profile đang mở tab Facebook Reels (hoặc Facebook):
- Tìm video Reels đang phát / hiển thị ở giữa màn hình.
- Tự động bấm 'Thích' (Like) nếu chưa thích.
- Tự động bấm 'Theo dõi' (Follow) trang/kênh nếu chưa theo dõi.
"""

import sys
import os
import json
import asyncio
import urllib.request

sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, r"C:\Affiliate")
import requests
import websockets
from open_all_adspower_profiles import INSTANCES, load_custom_keys, get_actual_port


async def process_fb_profile(idx, inst, pid, custom_keys):
    nick_name = inst["name"]
    port = get_actual_port(inst)
    headers = {}
    if inst.get("token"):
        headers["login-token"] = inst["token"]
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

    # 2. Lấy danh sách tabs và tìm tab Facebook Reels
    try:
        def _get_tabs():
            url = f"http://127.0.0.1:{dport}/json"
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=3) as resp:
                return json.loads(resp.read().decode('utf-8'))

        tabs = await loop.run_in_executor(None, _get_tabs)
        # Ưu tiên tab Reels
        reel_tabs = [t for t in tabs if t.get('type') == 'page' and ('facebook.com/reel' in t.get('url', '') or 'fb.watch' in t.get('url', ''))]
        if not reel_tabs:
            # Fallback sang tab facebook bất kỳ
            reel_tabs = [t for t in tabs if t.get('type') == 'page' and 'facebook.com' in t.get('url', '')]

        if not reel_tabs:
            return {
                "idx": idx, "nick": nick_name, "pid": pid,
                "status": "NO_TAB", "msg": "Không có tab Facebook nào đang mở"
            }

        target_tab = reel_tabs[0]
        tab_ws = target_tab.get("webSocketDebuggerUrl")
        if not tab_ws:
            return {
                "idx": idx, "nick": nick_name, "pid": pid,
                "status": "NO_WS", "msg": "Không lấy được WebSocket tab"
            }

        # 3. Kết nối WebSocket CDP và thực thi JS Like & Follow Facebook Reels
        async with websockets.connect(tab_ws, max_size=2**24) as ws:
            js_script = """
            (() => {
                const res = {
                    title: document.title,
                    url: window.location.href,
                    isReel: window.location.href.includes('reel') || window.location.href.includes('watch')
                };

                const videos = Array.from(document.querySelectorAll('video'));
                if (!videos.length) {
                    res.status = 'NO_VIDEO';
                    res.like = 'NOT_FOUND';
                    res.follow = 'NOT_FOUND';
                    return res;
                }

                // Tìm video active đang phát hoặc ở giữa khung nhìn nhất
                const midY = window.innerHeight / 2;
                let activeVideo = videos.find(v => !v.paused && v.getBoundingClientRect().height > 100);
                if (!activeVideo) {
                    let minDist = Infinity;
                    for (const v of videos) {
                        const r = v.getBoundingClientRect();
                        if (r.height < 100 || r.width < 100) continue;
                        const dist = Math.abs((r.top + r.height / 2) - midY);
                        if (dist < minDist) {
                            minDist = dist;
                            activeVideo = v;
                        }
                    }
                }
                if (!activeVideo) activeVideo = videos[0];

                const vRect = activeVideo.getBoundingClientRect();
                const btns = Array.from(document.querySelectorAll('[role="button"], [aria-label], button, div[tabindex="0"]'));

                // --- 1. XỬ LÝ LIKE ---
                let likeStatus = 'NOT_FOUND';
                let likeBtn = null;

                for (const b of btns) {
                    const r = b.getBoundingClientRect();
                    if (r.width === 0 || r.height === 0) continue;
                    // Bỏ qua thanh menu trái Facebook Reels
                    if (r.left < 80) continue;
                    // Bỏ qua khung video player
                    if (b.getAttribute('aria-label') === 'video player') continue;

                    // Nằm trong dải dọc video active (+/- 60px)
                    if (r.top >= vRect.top - 60 && r.bottom <= vRect.bottom + 60) {
                        const l = (b.getAttribute('aria-label') || '').toLowerCase().trim();
                        // Đã thích từ trước
                        if (l.startsWith('gỡ thích') || l.startsWith('bỏ thích') || l.includes('gỡ thích') || l.includes('unlike') || l.includes('thay đổi cảm xúc')) {
                            likeStatus = 'ALREADY_LIKED';
                            break;
                        }
                        if (l.startsWith('thích') || l.startsWith('like') || l === 'thích' || l === 'like') {
                            likeBtn = b;
                            break;
                        }
                    }
                }

                if (likeStatus !== 'ALREADY_LIKED' && likeBtn) {
                    likeBtn.click();
                    likeStatus = 'NEW_LIKED';
                }

                // --- 2. XỬ LÝ FOLLOW / THEO DÕI ---
                let followStatus = 'NOT_FOUND';
                let followBtn = null;

                for (const b of btns) {
                    const r = b.getBoundingClientRect();
                    if (r.width === 0 || r.height === 0) continue;
                    // Bỏ qua thanh menu trái Facebook Reels (tránh nhầm tab "Đang theo dõi" của thanh điều hướng)
                    if (r.left < 80) continue;
                    // Bỏ qua khung video player
                    if (b.getAttribute('aria-label') === 'video player') continue;

                    if (r.top >= vRect.top - 60 && r.bottom <= vRect.bottom + 60) {
                        const l = (b.getAttribute('aria-label') || '').toLowerCase().trim();
                        const t = (b.innerText || '').toLowerCase().trim();

                        const isAlready = (l.includes('đang theo dõi') || t.includes('đang theo dõi') || l.includes('following') || t === 'đã theo dõi');
                        if (isAlready) {
                            followStatus = 'ALREADY_FOLLOWED';
                            break;
                        }

                        const isFollow = (l.startsWith('theo dõi') || t === 'theo dõi' || l.startsWith('follow') || t === 'follow' || (t.includes('theo dõi') && t.length < 35));
                        if (isFollow) {
                            followBtn = b;
                            break;
                        }
                    }
                }

                if (followStatus !== 'ALREADY_FOLLOWED' && followBtn) {
                    followBtn.click();
                    followStatus = 'NEW_FOLLOWED';
                }

                res.status = 'SUCCESS';
                res.like = likeStatus;
                res.follow = followStatus;
                return res;
            })()
            """

            req_msg = {
                "id": 1,
                "method": "Runtime.evaluate",
                "params": {
                    "expression": js_script,
                    "returnByValue": True,
                    "awaitPromise": True
                }
            }
            await ws.send(json.dumps(req_msg))
            resp = await ws.recv()
            data = json.loads(resp)
            val = data.get("result", {}).get("result", {}).get("value", {})

            return {
                "idx": idx,
                "nick": nick_name,
                "pid": pid,
                "status": "OK",
                "title": val.get("title", ""),
                "url": val.get("url", ""),
                "isReel": val.get("isReel", False),
                "like": val.get("like", "NOT_FOUND"),
                "follow": val.get("follow", "NOT_FOUND")
            }

    except Exception as e:
        return {
            "idx": idx, "nick": nick_name, "pid": pid,
            "status": "ERROR", "msg": str(e)
        }


async def main():
    print("=" * 80)
    print("   TỰ ĐỘNG BẤM LIKE & THEO DÕI (FOLLOW) KÊNH FACEBOOK REELS CHO 20 PROFILE")
    print("=" * 80)

    custom_keys = load_custom_keys()

    # Chuẩn bị tác vụ song song cho cả 20 profile
    tasks = []
    idx = 0
    for inst in INSTANCES:
        for pid in inst["profiles"]:
            tasks.append(process_fb_profile(idx, inst, pid, custom_keys))
            idx += 1

    results = await asyncio.gather(*tasks)

    # Thống kê kết quả
    new_likes = 0
    already_likes = 0
    new_follows = 0
    already_follows = 0
    not_reel = 0

    print("\nChi tiết trạng thái từng profile:")
    print("-" * 80)

    for r in results:
        idx_str = f"[{r['idx']+1:02d}/20]"
        nick_str = f"{r['nick']} ({r['pid']})"

        if r["status"] == "OK":
            # Format Like
            if r["like"] == "NEW_LIKED":
                like_txt = "👍 Vừa Like Reel"
                new_likes += 1
            elif r["like"] == "ALREADY_LIKED":
                like_txt = "✔️ Đã Like từ trước"
                already_likes += 1
            else:
                like_txt = "⚠️ Không thấy nút Like"

            # Format Follow
            if r["follow"] == "NEW_FOLLOWED":
                follow_txt = "🔔 Vừa Follow Kênh"
                new_follows += 1
            elif r["follow"] == "ALREADY_FOLLOWED":
                follow_txt = "✔️ Đã Follow từ trước"
                already_follows += 1
            else:
                follow_txt = "⚠️ Không thấy nút Follow"

            t_short = (r.get("title") or "")[:35]
            if not r.get("isReel"):
                not_reel += 1
                t_short = "[Trang chủ / Chưa mở Reels]"

            print(f"  {idx_str} {nick_str:<23} | {like_txt:<19} | {follow_txt:<22} | {t_short}")
        else:
            print(f"  {idx_str} {nick_str:<23} | [THẤT BẠI] {r.get('msg')}")

    print("\n" + "=" * 80)
    print("   TỔNG KẾT:")
    print(f"   - Lượt Like Reel:    +{new_likes} Vừa Like | {already_likes} Đã Like từ trước")
    print(f"   - Lượt Follow Kênh:  +{new_follows} Vừa Follow | {already_follows} Đã Follow từ trước")
    if not_reel > 0:
        print(f"   - Chú ý:             {not_reel} profile đang ở trang chủ Facebook hoặc chưa mở Reels.")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())
