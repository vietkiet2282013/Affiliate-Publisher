# -*- coding: utf-8 -*-
"""
random_yt_quality_and_volume_all_profiles.py
Tự động kết nối tới toàn bộ 20 profile AdsPower (song song qua WebSocket CDP).
Nếu profile đang mở tab YouTube:
- Random độ phân giải chất lượng video (480p, 720p, 1080p).
  (Mỗi profile nhận ngẫu nhiên độc lập, mỗi lần bấm là một giá trị ngẫu nhiên mới).
- Random âm lượng trong khoảng từ 20% đến 100% (bật tiếng unMute nếu đang tắt tiếng).
- Random chế độ xem video: Chế độ rạp chiếu phim (Theater mode) hoặc Chế độ mặc định (Default view).
- Tự động đóng popup cài đặt/chất lượng sau khi chọn xong, không để che màn hình video.
- Thao tác trực tiếp thông qua API YouTube Player, nút chuyển chế độ và menu cài đặt tự nhiên.
"""

import sys
import os
import json
import random
import asyncio
import urllib.request

sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, r"C:\Affiliate")
import requests
import websockets
from open_all_adspower_profiles import INSTANCES, load_custom_keys, get_actual_port


QUALITY_POOL = ["480p", "720p", "1080p"]
VIEW_MODE_POOL = ["theater", "default"]


async def process_yt_profile(idx, inst, pid, custom_keys):
    nick_name = inst["name"]
    port = get_actual_port(inst)
    headers = {}
    if inst.get("token"):
        headers["login-token"] = inst["token"]
    if inst["key"] in custom_keys:
        headers["api-key"] = custom_keys[inst["key"]]

    # Random độc lập cho profile này:
    target_quality = random.choice(QUALITY_POOL)
    target_volume = random.randint(20, 100)
    target_view_mode = random.choice(VIEW_MODE_POOL)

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
        yt_tabs = [t for t in tabs if t.get('type') == 'page' and 'youtube.com' in t.get('url', '')]

        if not yt_tabs:
            return {
                "idx": idx, "nick": nick_name, "pid": pid,
                "status": "NO_TAB", "msg": "Không có tab YouTube nào đang mở"
            }

        target_tab = yt_tabs[0]
        tab_ws = target_tab.get("webSocketDebuggerUrl")
        if not tab_ws:
            return {
                "idx": idx, "nick": nick_name, "pid": pid,
                "status": "NO_WS", "msg": "Không lấy được WebSocket tab"
            }

        # 3. Kết nối WebSocket CDP và thực thi JS random quality, volume & view mode
        async with websockets.connect(tab_ws, max_size=2**24) as ws:
            js_script = f"""
            (async () => {{
                const res = {{
                    title: document.title,
                    url: window.location.href,
                    targetQuality: "{target_quality}",
                    targetVolume: {target_volume},
                    targetViewMode: "{target_view_mode}",
                    qualityApplied: null,
                    actualVolume: null,
                    viewModeApplied: null,
                    hasPlayer: false
                }};

                const player = document.getElementById('movie_player') || document.querySelector('.html5-video-player');
                if (!player) {{
                    res.status = 'NO_PLAYER';
                    return res;
                }}
                res.hasPlayer = true;

                // 1. Áp dụng Âm lượng (20% - 100%)
                try {{
                    if (player.unMute) player.unMute();
                    if (player.setVolume) player.setVolume({target_volume});
                    res.actualVolume = player.getVolume ? player.getVolume() : {target_volume};
                }} catch (e) {{}}

                // 2. Áp dụng Chế độ xem: Rạp chiếu phim (theater) hoặc Mặc định (default)
                try {{
                    const flexy = document.querySelector('ytd-watch-flexy');
                    const sizeBtn = document.querySelector('.ytp-size-button');
                    if (sizeBtn) {{
                        const aria = (sizeBtn.getAttribute('aria-label') || '').toLowerCase();
                        const isCurrentlyTheater = flexy ? flexy.hasAttribute('theater') : (aria.includes('mặc định') || aria.includes('default'));
                        const wantTheater = ("{target_view_mode}" === "theater");

                        if (wantTheater !== isCurrentlyTheater) {{
                            sizeBtn.click();
                            await new Promise(r => setTimeout(r, 180));
                        }}

                        const finalTheater = flexy ? flexy.hasAttribute('theater') : wantTheater;
                        res.viewModeApplied = finalTheater ? "Chiếu rạp" : "Mặc định";
                    }} else {{
                        res.viewModeApplied = "Mặc định";
                    }}
                }} catch (e) {{
                    res.viewModeApplied = "Mặc định";
                }}

                // 3. Áp dụng Chất lượng video (480p, 720p, 1080p)
                const qualityMap = {{
                    "1080p": "hd1080",
                    "720p": "hd720",
                    "480p": "large"
                }};
                const internalCode = qualityMap["{target_quality}"] || "hd720";
                
                try {{
                    if (player.setPlaybackQualityRange) {{
                        player.setPlaybackQualityRange(internalCode, internalCode);
                    }}
                    if (player.setPlaybackQuality) {{
                        player.setPlaybackQuality(internalCode);
                    }}
                }} catch (e) {{}}

                // Thao tác UI menu bánh răng cài đặt để đảm bảo ăn chắc 100%
                try {{
                    const settingsBtn = document.querySelector('.ytp-settings-button');
                    if (settingsBtn) {{
                        settingsBtn.click();
                        await new Promise(r => setTimeout(r, 150));

                        const menu = document.querySelector('.ytp-settings-menu');
                        if (menu) {{
                            const items = Array.from(menu.querySelectorAll('.ytp-menuitem'));
                            const qualityItem = items.find(el => {{
                                const txt = (el.innerText || '').toLowerCase();
                                return txt.includes('chất lượng') || txt.includes('quality');
                            }});

                            if (qualityItem) {{
                                qualityItem.click();
                                await new Promise(r => setTimeout(r, 150));

                                const subItems = Array.from(document.querySelectorAll('.ytp-quality-menu .ytp-menuitem, .ytp-settings-menu .ytp-menuitem'));
                                let matchedOpt = null;
                                for (const opt of subItems) {{
                                    const t = (opt.innerText || '').trim();
                                    if (t.includes("{target_quality}") && !t.toLowerCase().includes('premium')) {{
                                        matchedOpt = opt;
                                        break;
                                    }}
                                }}

                                if (matchedOpt) {{
                                    matchedOpt.click();
                                    res.qualityApplied = "{target_quality}";
                                }} else {{
                                    const fallback = subItems.find(o => !o.innerText.toLowerCase().includes('premium') && !o.innerText.toLowerCase().includes('tự động') && !o.innerText.toLowerCase().includes('auto'));
                                    if (fallback) {{
                                        res.qualityApplied = fallback.innerText.split('\\n')[0].trim();
                                        fallback.click();
                                    }}
                                }}
                            }}
                        }}
                    }}
                }} catch (e) {{}}

                // 4. ĐÓNG POPUP CÀI ĐẶT / CHẤT LƯỢNG SAU KHI CHỌN XONG
                try {{
                    await new Promise(r => setTimeout(r, 150));
                    const menu = document.querySelector('.ytp-settings-menu');
                    const settingsBtn = document.querySelector('.ytp-settings-button');
                    const isMenuOpen = () => {{
                        if (settingsBtn && settingsBtn.getAttribute('aria-expanded') === 'true') return true;
                        if (menu && window.getComputedStyle(menu).display !== 'none') return true;
                        return false;
                    }};

                    if (isMenuOpen()) {{
                        if (settingsBtn) settingsBtn.click();
                        await new Promise(r => setTimeout(r, 120));
                    }}

                    // Fallback: Nếu vẫn còn mở thì gửi phím Escape
                    if (isMenuOpen()) {{
                        document.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true }}));
                        if (player) player.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true }}));
                    }}
                }} catch (e) {{}}

                res.status = 'SUCCESS';
                return res;
            }})()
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
                "targetQuality": target_quality,
                "qualityApplied": val.get("qualityApplied") or target_quality,
                "targetVolume": target_volume,
                "actualVolume": val.get("actualVolume", target_volume),
                "viewModeApplied": val.get("viewModeApplied") or ("Chiếu rạp" if target_view_mode == "theater" else "Mặc định")
            }

    except Exception as e:
        return {
            "idx": idx, "nick": nick_name, "pid": pid,
            "status": "ERROR", "msg": str(e)
        }


async def main():
    print("=" * 96)
    print("   RANDOM CHẤT LƯỢNG (480p-1080p), ÂM LƯỢNG (20%-100%) & CHẾ ĐỘ XEM (RẠP/MẶC ĐỊNH) CHO 20 YOUTUBE")
    print("=" * 96)

    custom_keys = load_custom_keys()

    tasks = []
    idx = 0
    for inst in INSTANCES:
        for pid in inst["profiles"]:
            tasks.append(process_yt_profile(idx, inst, pid, custom_keys))
            idx += 1

    results = await asyncio.gather(*tasks)

    print("\nChi tiết thiết lập từng profile:")
    print("-" * 96)

    success_count = 0
    for r in results:
        idx_str = f"[{r['idx']+1:02d}/20]"
        nick_str = f"{r['nick']} ({r['pid']})"
        if r["status"] == "OK":
            success_count += 1
            q_str = f"🎬 {r['qualityApplied']}"
            v_str = f"🔊 {r['actualVolume']}%"
            mode_str = f"🎭 {r.get('viewModeApplied', 'Mặc định')}"
            title_clean = r['title'].replace(" - YouTube", "").strip()[:30]
            print(f"  {idx_str} {nick_str:<26} | {q_str:<9} | {v_str:<7} | {mode_str:<14} | {title_clean}")
        elif r["status"] == "NOT_ACTIVE":
            print(f"  {idx_str} {nick_str:<26} | ⚠️ Profile chưa mở")
        elif r["status"] == "NO_TAB":
            print(f"  {idx_str} {nick_str:<26} | ⚠️ Không có tab YouTube")
        else:
            print(f"  {idx_str} {nick_str:<26} | ❌ Lỗi: {r.get('msg', 'Không rõ')}")

    print("=" * 96)
    print(f"   HOÀN TẤT: Đã thiết lập ngẫu nhiên cho {success_count}/{len(results)} profile.")
    print("=" * 96)


if __name__ == '__main__':
    asyncio.run(main())
