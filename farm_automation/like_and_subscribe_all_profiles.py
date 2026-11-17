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
    - Bấm Like nếu chưa Like
    - Video 1 kênh thông thường: Bấm Đăng ký chuẩn như cũ (1 click trực tiếp)
    - Video nhiều kênh cộng sự (Collaborators): Tự động quét đăng ký toàn bộ các kênh, sau đó bấm ra ngoài đóng pop-up
    """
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

    # 2. Lấy danh sách tabs và tìm tab YouTube Watch
    try:
        def _get_tabs():
            url = f"http://127.0.0.1:{dport}/json"
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=3) as resp:
                return json.loads(resp.read().decode('utf-8'))

        tabs = await loop.run_in_executor(None, _get_tabs)
        # Ưu tiên tab watch video
        watch_tabs = [t for t in tabs if t.get('type') == 'page' and 'youtube.com/watch' in t.get('url', '')]
        if not watch_tabs:
            # Fallback sang tab youtube bất kỳ
            watch_tabs = [t for t in tabs if t.get('type') == 'page' and 'youtube.com' in t.get('url', '')]

        if not watch_tabs:
            return {
                "idx": idx, "nick": nick_name, "pid": pid,
                "status": "NO_TAB", "msg": "Không có tab YouTube nào đang mở"
            }

        target_tab = watch_tabs[0]
        tab_ws = target_tab.get("webSocketDebuggerUrl")
        if not tab_ws:
            return {
                "idx": idx, "nick": nick_name, "pid": pid,
                "status": "NO_WS", "msg": "Không lấy được WebSocket tab"
            }

        # 3. Kết nối WebSocket CDP và thực thi JS Like & Subscribe
        async with websockets.connect(tab_ws, max_size=2**24) as ws:
            js_script = """
            (async () => {
                const res = {
                    title: document.title,
                    url: window.location.href,
                    isWatch: window.location.href.includes('watch')
                };

                // Hàm tìm dialog cộng sự đang THỰC SỰ HIỂN THỊ trên màn hình
                function getOpenCollabDialog() {
                    const dialogs = Array.from(document.querySelectorAll('ytd-popup-container tp-yt-paper-dialog, tp-yt-paper-dialog'));
                    for (const d of dialogs) {
                        if (d.offsetHeight > 100 && d.offsetWidth > 100 && d.getAttribute('aria-hidden') !== 'true' && d.style.display !== 'none') {
                            const text = (d.innerText || '').toLowerCase();
                            if (text.includes('cộng sự') || text.includes('cộng sự') || text.includes('collaborator')) {
                                return d;
                            }
                        }
                    }
                    return null;
                }

                // Hàm đóng dialog an toàn không ảnh hưởng video
                async function closeDialog(dialog) {
                    const backdrop = document.querySelector('tp-yt-iron-overlay-backdrop, iron-overlay-backdrop');
                    if (backdrop && backdrop.offsetHeight > 0) {
                        backdrop.click();
                        await new Promise(r => setTimeout(r, 200));
                    }
                    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true }));
                    window.dispatchEvent(new KeyboardEvent('keyup', { key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true }));
                    await new Promise(r => setTimeout(r, 200));
                }

                // --- 1. XỬ LÝ LIKE ---
                const likeBtn = document.querySelector('like-button-view-model button') ||
                                document.querySelector('#segmented-like-button button') ||
                                document.querySelector('ytd-like-button-renderer like-button-view-model button') ||
                                document.querySelector('ytd-like-button-renderer #segmented-like-button button') ||
                                document.querySelector('ytd-like-button-renderer button');
                if (likeBtn) {
                    const pressed = likeBtn.getAttribute('aria-pressed');
                    const label = (likeBtn.getAttribute('aria-label') || '').toLowerCase();
                    const isAlreadyLiked = (pressed === 'true') || label.includes('bỏ thích') || label.includes('unlike');

                    if (isAlreadyLiked) {
                        res.like = 'ALREADY_LIKED';
                    } else {
                        likeBtn.click();
                        res.like = 'NEW_LIKED';
                    }
                } else {
                    res.like = 'NOT_FOUND';
                }

                // --- 2. XỬ LÝ ĐĂNG KÝ (SUBSCRIBE) ---
                // Kiểm tra xem pop-up cộng sự đã mở sẵn từ trước hay chưa
                let openDialog = getOpenCollabDialog();

                if (!openDialog) {
                    // Logic đăng ký 1 kênh CHUẨN NGUYÊN BẢN NHƯ CŨ
                    const subRenderer = document.querySelector('ytd-subscribe-button-renderer');
                    const subBtn = subRenderer ? subRenderer.querySelector('button') : 
                                   (document.querySelector('#subscribe-button button') || document.querySelector('.ytd-subscribe-button-renderer button'));
                    
                    if (subBtn) {
                        let isAlreadySub = false;
                        if (subRenderer && subRenderer.hasAttribute('subscribed')) {
                            isAlreadySub = true;
                        } else {
                            const aria = (subBtn.getAttribute('aria-label') || '').toLowerCase();
                            const text = (subBtn.innerText || '').toLowerCase();
                            if (aria.includes('hủy đăng ký') || aria.includes('unsubscribe') || text.includes('đã đăng ký') || text.includes('subscribed')) {
                                isAlreadySub = true;
                            }
                        }

                        if (isAlreadySub) {
                            res.sub = 'ALREADY_SUBSCRIBED';
                            // Nếu có nhiều người hợp tác, thử bấm vào "và X người khác" nếu có
                            const ownerText = (document.querySelector('#owner')?.innerText || '').toLowerCase();
                            if (ownerText.includes('người khác') || ownerText.includes('cộng sự') || ownerText.includes('others')) {
                                const collabLink = Array.from(document.querySelectorAll('#owner a, #owner span')).find(el => {
                                    const txt = (el.innerText || '').toLowerCase();
                                    return txt.includes('người khác') || txt.includes('others') || txt.includes('cộng sự');
                                });
                                if (collabLink) {
                                    collabLink.click();
                                    await new Promise(r => setTimeout(r, 700));
                                    openDialog = getOpenCollabDialog();
                                }
                            }
                        } else {
                            // Bấm nút đăng ký chuẩn
                            subBtn.click();
                            res.sub = 'NEW_SUBSCRIBED';

                            // Chờ 700ms: NẾU là video nhiều kênh cộng sự thì YouTube sẽ bật pop-up lên
                            await new Promise(r => setTimeout(r, 700));
                            openDialog = getOpenCollabDialog();
                        }
                    } else {
                        res.sub = 'NOT_FOUND';
                    }
                }

                // --- 3. NẾU XUẤT HIỆN POP-UP CỘNG SỰ (NHIỀU KÊNH) ---
                if (openDialog) {
                    const buttons = Array.from(openDialog.querySelectorAll('button'));
                    let newlySubbed = 0;
                    let alreadySubbed = 0;

                    for (const btn of buttons) {
                        const t = (btn.innerText || '').trim().toLowerCase();
                        const a = (btn.getAttribute('aria-label') || '').toLowerCase();
                        const isSubbed = t.includes('đã đăng ký') || t.includes('subscribed') || a.includes('tùy chọn') || a.includes('hủy đăng ký');
                        const isSubBtn = (t.includes('đăng ký') || t.includes('subscribe')) && !isSubbed;

                        if (isSubBtn) {
                            btn.click();
                            newlySubbed++;
                            await new Promise(r => setTimeout(r, 300));
                        } else if (isSubbed) {
                            alreadySubbed++;
                        }
                    }

                    // Chờ YouTube lưu xong và bấm ra ngoài đóng pop-up để xem tiếp video
                    await new Promise(r => setTimeout(r, 400));
                    await closeDialog(openDialog);

                    res.collab = {
                        found: true,
                        newlySubbed: newlySubbed,
                        alreadySubbed: alreadySubbed,
                        total: newlySubbed + alreadySubbed,
                        isClosed: openDialog.offsetHeight === 0 || openDialog.style.display === 'none'
                    };
                    if (newlySubbed > 0) {
                        res.sub = 'NEW_SUBSCRIBED';
                    }
                }

                return res;
            })()
            """
            msg = {
                "id": 1,
                "method": "Runtime.evaluate",
                "params": {
                    "expression": js_script,
                    "returnByValue": True,
                    "awaitPromise": True
                }
            }
            await ws.send(json.dumps(msg))
            resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=12))
            val = resp.get("result", {}).get("result", {}).get("value", {})

            return {
                "idx": idx,
                "nick": nick_name,
                "pid": pid,
                "status": "OK",
                "title": val.get("title", ""),
                "isWatch": val.get("isWatch", False),
                "like": val.get("like", "NOT_FOUND"),
                "sub": val.get("sub", "NOT_FOUND"),
                "collab": val.get("collab")
            }

    except Exception as e:
        return {
            "idx": idx, "nick": nick_name, "pid": pid,
            "status": "ERROR", "msg": str(e)
        }

async def main():
    print("=" * 80)
    print("   TỰ ĐỘNG KIỂM TRA & BẤM LIKE + ĐĂNG KÝ KÊNH CHO 20 PROFILE YOUTUBE")
    print("=" * 80)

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
    new_likes = 0
    already_likes = 0
    new_subs = 0
    already_subs = 0
    collab_count = 0
    not_watch = 0

    print("\nChi tiết trạng thái từng profile:")
    print("-" * 80)

    for r in results:
        idx_str = f"[{r['idx']+1:02d}/20]"
        nick_str = f"{r['nick']} ({r['pid']})"

        if r["status"] == "OK":
            # Format Like
            if r["like"] == "NEW_LIKED":
                like_txt = "👍 Vừa Like"
                new_likes += 1
            elif r["like"] == "ALREADY_LIKED":
                like_txt = "✔️ Đã Like"
                already_likes += 1
            else:
                like_txt = "⚠️ Không thấy Like"

            # Format Sub
            collab = r.get("collab")
            if collab and collab.get("found"):
                collab_count += 1
                c_new = collab.get("newlySubbed", 0)
                c_old = collab.get("alreadySubbed", 0)
                c_tot = collab.get("total", 0)
                if c_new > 0:
                    sub_txt = f"🔔 ĐK +{c_new}/{c_tot} kênh CS"
                    new_subs += c_new
                    already_subs += c_old
                else:
                    sub_txt = f"✔️ Đã ĐK {c_tot}/{c_tot} kênh CS"
                    already_subs += c_tot
            elif r["sub"] == "NEW_SUBSCRIBED":
                sub_txt = "🔔 Vừa Đăng Ký"
                new_subs += 1
            elif r["sub"] == "ALREADY_SUBSCRIBED":
                sub_txt = "✔️ Đã Đăng Ký"
                already_subs += 1
            else:
                sub_txt = "⚠️ Không thấy Sub"

            t_short = (r.get("title") or "")[:35]
            if not r.get("isWatch"):
                not_watch += 1
                t_short = "[Trang chủ / Chưa mở video]"

            print(f"  {idx_str} {nick_str:<23} | {like_txt:<15} | {sub_txt:<24} | {t_short}")
        else:
            print(f"  {idx_str} {nick_str:<23} | [THẤT BẠI] {r.get('msg')}")

    print("\n" + "=" * 80)
    print("   TỔNG KẾT:")
    print(f"   - Lượt Like:     +{new_likes} Vừa Like | {already_likes} Đã Like từ trước")
    print(f"   - Lượt Đăng ký:  +{new_subs} Vừa Đăng Ký | {already_subs} Đã Đăng Ký từ trước")
    if collab_count > 0:
        print(f"   - Video Cộng sự: {collab_count} profile gặp video nhiều kênh cộng tác -> Đã xử lý toàn bộ!")
    if not_watch > 0:
        print(f"   - Chú ý:         {not_watch} profile đang ở trang chủ hoặc chưa mở video.")
    print("=" * 80)

if __name__ == "__main__":
    asyncio.run(main())
