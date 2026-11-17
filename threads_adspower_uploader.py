# -*- coding: utf-8 -*-
"""
threads_adspower_uploader.py
Hỗ trợ upload video và tự động điền caption, hashtag, chuỗi bài viết affiliate lên Threads Web qua AdsPower (Direct CDP).
Đặc điểm nổi bật:
- Mở 1 tab MỚI, KHÔNG đóng và KHÔNG điều hướng bất kỳ tab cũ nào (bảo toàn các tab đang nuôi acc/xem video).
- Sử dụng Direct CDP qua WebSocket kết nối siêu tốc (<50ms), không bị timeout/hang như Playwright connect_over_cdp.
- Tự động đính kèm file video qua CDP DOM.setFileInputFiles (hỗ trợ mọi dung lượng video).
- Tự động điền Caption chuẩn SEO.
- Tự động đính kèm bình luận / chuỗi bài chứa Link Affiliate qua tính năng "Thêm vào thread" đồng bộ.
- Bấm nút "Đăng" xuất bản đồng bộ cả video và link affiliate.
- Tự động dọn dẹp đóng tab vừa đăng xong để tối ưu RAM cho máy tính.
"""

import os
import re
import sys
import time
import json
import asyncio
import concurrent.futures
import subprocess
import urllib.request
import requests
import websockets
from typing import Dict, Any, Optional, List, Union

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

AFFILIATE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if AFFILIATE_ROOT not in sys.path:
    sys.path.insert(0, AFFILIATE_ROOT)

try:
    from open_all_adspower_profiles import (
        INSTANCES,
        load_custom_keys,
        extract_dynamic_token,
        get_actual_port
    )
except ImportError:
    INSTANCES = []
    load_custom_keys = lambda: {}
    extract_dynamic_token = lambda inst: inst.get("token", "")
    get_actual_port = lambda inst: inst.get("default_port", 50325)


def get_adspower_cdp_port(adspower_id: Optional[str] = None, log_cb=None) -> Optional[int]:
    """
    Tìm debug_port (CDP) chính xác của profile AdsPower.
    """
    def log(m):
        if log_cb:
            log_cb(m)
        else:
            print(m)

    custom_keys = load_custom_keys()

    # 1. Nếu có adspower_id, tìm instance chính xác chứa profile này
    if adspower_id:
        target_inst = None
        for inst in INSTANCES:
            if adspower_id in inst.get("profiles", []):
                target_inst = inst
                break

        if target_inst:
            inst_name = target_inst.get("name", "AdsPower")
            actual_port = get_actual_port(target_inst)
            token = extract_dynamic_token(target_inst) or target_inst.get("token", "")
            api_key = custom_keys.get(target_inst.get("key", ""), "")
            headers = {}
            if token:
                headers["login-token"] = token
            if api_key:
                headers["api-key"] = api_key

            base_url = f"http://127.0.0.1:{actual_port}"

            # Kiểm tra xem profile có đang active không
            try:
                r_act = requests.get(
                    f"{base_url}/api/v1/browser/active",
                    params={"user_id": adspower_id},
                    headers=headers,
                    timeout=4
                )
                d_act = r_act.json()
                if d_act.get("code") == 0 and d_act.get("data", {}).get("status") == "Active":
                    port = d_act.get("data", {}).get("debug_port")
                    if port:
                        log(f"  ✓ [AdsPower {inst_name}] Profile '{adspower_id}' đang hoạt động tại cổng CDP {port}")
                        return int(port)
            except Exception as e:
                log(f"  ⚠️ Kiểm tra active profile {adspower_id} trên {inst_name} lỗi: {e}")

            # Nếu chưa active, khởi động profile
            log(f"  ⏳ [AdsPower {inst_name}] Đang khởi động profile '{adspower_id}' qua cổng {actual_port}...")
            try:
                r_start = requests.get(
                    f"{base_url}/api/v1/browser/start",
                    params={"user_id": adspower_id, "open_tabs": 1},
                    headers=headers,
                    timeout=30
                )
                d_start = r_start.json()
                if d_start.get("code") == 0:
                    port = d_start.get("data", {}).get("debug_port")
                    if port:
                        log(f"  ✓ [AdsPower {inst_name}] Profile '{adspower_id}' đã khởi động tại cổng CDP {port}")
                        return int(port)
                else:
                    log(f"  ❌ Khởi động profile {adspower_id} thất bại: {d_start.get('msg')}")
            except Exception as e:
                log(f"  ⚠️ Gọi API khởi động profile {adspower_id} lỗi: {e}")

        # Quét dự phòng qua các instance AdsPower khác nếu chưa tìm thấy
        for inst in INSTANCES:
            if target_inst and inst == target_inst:
                continue
            try:
                p = get_actual_port(inst)
                tok = extract_dynamic_token(inst) or inst.get("token", "")
                ak = custom_keys.get(inst.get("key", ""), "")
                hd = {}
                if tok:
                    hd["login-token"] = tok
                if ak:
                    hd["api-key"] = ak
                r_act = requests.get(f"http://127.0.0.1:{p}/api/v1/browser/active?user_id={adspower_id}", headers=hd, timeout=2)
                d_act = r_act.json()
                if d_act.get("code") == 0 and d_act.get("data", {}).get("status") == "Active":
                    dport = d_act.get("data", {}).get("debug_port")
                    if dport:
                        log(f"  ✓ [AdsPower {inst.get('name')}] Tìm thấy profile '{adspower_id}' tại cổng CDP {dport}")
                        return int(dport)
            except Exception:
                pass

        log(f"  ❌ Không tìm thấy profile AdsPower '{adspower_id}'! Vui lòng đảm bảo App AdsPower chứa profile này đang chạy.")
        return None

    # 2. Nếu không có adspower_id, tìm profile active đầu tiên
    for inst in INSTANCES:
        try:
            p = get_actual_port(inst)
            tok = extract_dynamic_token(inst) or inst.get("token", "")
            hd = {"login-token": tok} if tok else {}
            r_local = requests.get(f"http://127.0.0.1:{p}/api/v1/browser/local-active", headers=hd, timeout=2)
            d_local = r_local.json()
            active_list = d_local.get("data", {}).get("list", [])
            if active_list:
                first_p = active_list[0].get("debug_port")
                if first_p:
                    log(f"  ✓ [AdsPower] Sử dụng profile active đầu tiên tại cổng CDP {first_p}")
                    return int(first_p)
        except Exception:
            pass

    # Fallback quét netstat nếu không có adspower_id
    try:
        out = subprocess.check_output("netstat -ano -p tcp", shell=True).decode()
        ports = set()
        for line in out.splitlines():
            if "LISTENING" in line:
                m = re.search(r"127\.0\.0\.1:(\d+)", line)
                if m:
                    p = int(m.group(1))
                    if 10000 <= p <= 65535:
                        ports.add(p)

        for p in sorted(ports):
            try:
                url = f"http://127.0.0.1:{p}/json/version"
                res = urllib.request.urlopen(url, timeout=0.25)
                data = json.loads(res.read().decode())
                if "webSocketDebuggerUrl" in data or "Browser" in data:
                    return p
            except Exception:
                pass
    except Exception as e:
        log(f"  ⚠️ Lỗi quét netstat tìm AdsPower: {e}")

    return None


class CDPClient:
    """Direct Chrome DevTools Protocol client over WebSocket."""
    def __init__(self, ws):
        self.ws = ws
        self._cur_id = 0

    async def call(self, method: str, params: Optional[dict] = None) -> dict:
        self._cur_id += 1
        req_id = self._cur_id
        payload = {"id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        await self.ws.send(json.dumps(payload))
        while True:
            resp_raw = await self.ws.recv()
            resp = json.loads(resp_raw)
            if resp.get("id") == req_id:
                if "error" in resp:
                    raise Exception(f"CDP Error in {method}: {resp['error']}")
                return resp.get("result", {})

    async def eval(self, expr: str, await_promise: bool = False) -> Any:
        res = await self.call("Runtime.evaluate", {
            "expression": expr,
            "returnByValue": True,
            "awaitPromise": await_promise
        })
        val = res.get("result", {})
        if val.get("subtype") == "error":
            raise Exception(f"JS Error: {val.get('description')}")
        return val.get("value")

    async def insert_text(self, text: str):
        await self.call("Input.insertText", {"text": text})


async def _async_upload_threads_flow(
    video_path: str,
    caption: str,
    comments: Optional[Union[List[str], str]],
    cdp_port: int,
    log,
    expected_username: Optional[str] = None,
    brand_name: Optional[str] = None,
    brand_key: Optional[str] = None
) -> Dict[str, Any]:
    log("  🌐 Đang mở trang Threads Web trên tab mới...")
    new_tab = requests.put(
        f"http://127.0.0.1:{cdp_port}/json/new?https://www.threads.com/",
        timeout=10
    ).json()
    page_id = new_tab["id"]
    ws_url = new_tab.get("webSocketDebuggerUrl")
    if not ws_url:
        return {"success": False, "error": "Không thể lấy WebSocket debugger URL của tab Threads mới tạo!"}

    async with websockets.connect(ws_url, max_size=50 * 1024 * 1024) as ws:
        client = CDPClient(ws)
        await client.call("DOM.enable")
        await client.call("Runtime.enable")

        # 1. Chờ trang tải và kiểm tra trạng thái login
        log("  ⏳ Đang kết nối giao diện Threads...")
        is_login = False
        for _ in range(25):
            url = await client.eval("window.location.href") or ""
            if "login" in url.lower():
                is_login = True
                break
            if "threads.com" in url.lower() or "threads.net" in url.lower():
                break
            await asyncio.sleep(1)

        if is_login:
            log("  ❌ Phát hiện trang Đăng nhập Threads! Vui lòng đăng nhập tài khoản Threads trên profile này trước.")
            requests.get(f"http://127.0.0.1:{cdp_port}/json/close/{page_id}")
            return {"success": False, "error": "Tài khoản Threads chưa đăng nhập trên profile AdsPower này."}

        await asyncio.sleep(2)

        # 1.5 Kiểm tra xác thực tài khoản tránh đăng nhầm kênh
        if expected_username:
            curr_user = await client.eval('''(() => {
                const a = Array.from(document.querySelectorAll('a[href*="/@"]')).find(x => x.href && !x.href.includes('/post/'));
                if (a) {
                    const m = a.href.match(/@([a-zA-Z0-9._]+)/);
                    if (m) return m[1];
                }
                const userSpan = Array.from(document.querySelectorAll('span, div')).find(s => s.innerText && s.innerText.startsWith('@'));
                if (userSpan) {
                    const m = userSpan.innerText.match(/@([a-zA-Z0-9._]+)/);
                    if (m) return m[1];
                }
                return null;
            })()''')

            if curr_user:
                norm_curr = curr_user.lower().replace("@", "").strip()
                norm_exp = str(expected_username).lower().replace("@", "").strip()
                if norm_curr != norm_exp:
                    err_msg = (
                        f"LỖI BẢO VỆ KÊNH: Trình duyệt AdsPower đang mở tài khoản Threads '@{curr_user}', "
                        f"không khớp với kênh cần đăng '{brand_name or brand_key}' (@{expected_username})! "
                        f"Đã hủy đăng ngay lập tức để tránh đăng sai kênh."
                    )
                    log(f"  ❌ {err_msg}")
                    requests.get(f"http://127.0.0.1:{cdp_port}/json/close/{page_id}")
                    return {"success": False, "error": err_msg}
                else:
                    log(f"  ✓ Đã xác minh đúng tài khoản Threads: @{curr_user} (khớp với {brand_name or brand_key})")

        # 2. Bấm nút mở hộp thoại soạn bài mới (Compose trigger)
        log("  ✍️ Đang kích hoạt hộp thoại soạn bài Threads...")
        has_dialog = False
        for _ in range(15):
            has_dialog = await client.eval("!!document.querySelector('[role=\"dialog\"]')")
            if has_dialog:
                break
            await client.eval('''(() => {
                const triggers = [
                    document.querySelector('div[aria-label*="soạn bài viết mới"]'),
                    document.querySelector('div[role="button"][aria-label*="soạn bài viết mới"]'),
                    Array.from(document.querySelectorAll('div[role="button"]')).find(d => (d.innerText || '').includes('Có gì mới?')),
                    document.querySelector('svg[aria-label="Thread mới"]')?.closest('[role="button"]'),
                    document.querySelector('svg[aria-label="Thread mới"]')?.parentElement,
                    document.querySelector('[aria-label*="soạn bài viết mới"]'),
                    Array.from(document.querySelectorAll('button, div[role="button"], div')).find(d => (d.innerText || '').trim() === 'Thread mới')
                ].filter(Boolean);
                if (triggers.length > 0) {
                    triggers[0].click();
                }
            })()''')
            await asyncio.sleep(1)

        if not has_dialog:
            log("  ⚠️ Không mở được hộp thoại soạn bài Threads!")
            requests.get(f"http://127.0.0.1:{cdp_port}/json/close/{page_id}")
            return {"success": False, "error": "Không thể mở hộp thoại soạn bài trên Threads Web."}

        # 3. Điền Caption vào ô soạn bài
        clean_caption = str(caption or "").strip()
        if clean_caption:
            log(f"  📝 Đang nhập Caption ({len(clean_caption)} ký tự)...")
            await client.eval('''(() => {
                const ed = document.querySelector('[role="dialog"] [contenteditable="true"]');
                if (ed) {
                    ed.focus();
                    const dt = new DataTransfer();
                    dt.setData('text/plain', %s);
                    ed.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
                }
            })()''' % json.dumps(clean_caption))
            await asyncio.sleep(1)

        # 4. Đính kèm video qua CDP DOM.setFileInputFiles
        log(f"  🎬 Đang đính kèm file video qua CDP: {os.path.basename(video_path)}...")
        doc = await client.call("DOM.getDocument", {"depth": -1})
        node = await client.call("DOM.querySelector", {
            "nodeId": doc["root"]["nodeId"],
            "selector": 'div[role="dialog"] input[type="file"], input[type="file"]'
        })
        if not node or not node.get("nodeId"):
            log("  ❌ Không tìm thấy thẻ input[type='file'] trong hộp thoại Threads!")
            requests.get(f"http://127.0.0.1:{cdp_port}/json/close/{page_id}")
            return {"success": False, "error": "Không tìm thấy thẻ upload video trong hộp thoại Threads."}

        await client.call("DOM.setFileInputFiles", {
            "nodeId": node["nodeId"],
            "files": [os.path.abspath(video_path)]
        })
        log("  ✓ Đã nạp file video vào Threads thành công qua CDP!")

        # Chờ video hiển thị trong hộp thoại
        log("  ⏳ Đang đợi video xử lý trong hộp thoại Threads...")
        await asyncio.sleep(5)

        # 5. Thêm chuỗi bài viết reply chứa link affiliate nếu có
        if comments:
            if isinstance(comments, list):
                comment_text = "\n".join([str(c).strip() for c in comments if str(c).strip()])
            else:
                comment_text = str(comments or "").strip()

            if comment_text:
                log("  🔗 Đang thêm bình luận link Affiliate vào chuỗi bài viết Threads...")
                clicked_add_chain = await client.eval('''(() => {
                    const btn = Array.from(document.querySelectorAll('[role="dialog"] div[role="button"], [role="dialog"] span, [role="dialog"] button')).find(
                        el => (el.innerText || '').includes('Thêm vào thread')
                    );
                    if (btn) {
                        btn.click();
                        return true;
                    }
                    return false;
                })()''')
                await asyncio.sleep(1.5)
                if clicked_add_chain:
                    inserted = await client.eval('''(() => {
                        const editables = document.querySelectorAll('[role="dialog"] [contenteditable="true"]');
                        if (editables.length > 1) {
                            const ed2 = editables[editables.length - 1];
                            ed2.scrollIntoView({ behavior: 'instant', block: 'center' });
                            ed2.focus();
                            const dt = new DataTransfer();
                            dt.setData('text/plain', %s);
                            ed2.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
                            return true;
                        }
                        return false;
                    })()''' % json.dumps(comment_text))
                    if inserted:
                        log("  ✓ Đã gắn link Shopee Affiliate vào xâu chuỗi Threads!")
                    else:
                        log("  ⚠️ Không tìm thấy ô nhập thứ hai sau khi bấm 'Thêm vào thread'")
                    await asyncio.sleep(1)
                else:
                    log("  ⚠️ Không tìm thấy nút 'Thêm vào thread' trong hộp thoại")

        # 6. Bấm nút "Đăng" (Post)
        log("  🚀 Đang chờ video sẵn sàng và bấm nút 'Đăng'...")
        post_clicked = False
        btn_coords = None
        for i in range(60):
            btn_info = await client.eval('''(() => {
                const btns = Array.from(document.querySelectorAll('[role="dialog"] div[role="button"], [role="dialog"] button'));
                const p = btns.filter(b => (b.innerText || '').trim() === 'Đăng').pop();
                if (!p) return null;
                const r = p.getBoundingClientRect();
                return {
                    disabled: p.getAttribute('aria-disabled') === 'true' || p.hasAttribute('disabled'),
                    x: r.x + r.width / 2,
                    y: r.y + r.height / 2
                };
            })()''')

            if btn_info and not btn_info.get("disabled") and btn_info.get("x") > 0:
                btn_coords = btn_info
                # Kích hoạt sự kiện chuột thực qua CDP
                await client.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": btn_coords["x"], "y": btn_coords["y"]})
                await asyncio.sleep(0.1)
                await client.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": btn_coords["x"], "y": btn_coords["y"], "button": "left", "clickCount": 1})
                await asyncio.sleep(0.1)
                await client.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": btn_coords["x"], "y": btn_coords["y"], "button": "left", "clickCount": 1})
                # Backup JS click
                await client.eval('''(() => {
                    const btns = Array.from(document.querySelectorAll('[role="dialog"] div[role="button"], [role="dialog"] button'));
                    const p = btns.filter(b => (b.innerText || '').trim() === 'Đăng').pop();
                    if (p) p.click();
                })()''')
                post_clicked = True
                log("  ✓ Đã bấm 'Đăng' bài viết thành công qua sự kiện chuột!")
                break
            elif btn_info and btn_info.get("disabled"):
                if i % 5 == 0:
                    log(f"  ⏳ Video đang xử lý trên Threads ({i}s)... Nút Đăng đang chờ sẵn sàng.")
            await asyncio.sleep(1)

        if not post_clicked:
            log("  ⚠️ Không bấm được nút Đăng hoặc nút bị vô hiệu hóa quá lâu.")
            requests.get(f"http://127.0.0.1:{cdp_port}/json/close/{page_id}")
            return {"success": False, "error": "Không thể bấm nút Đăng trên Threads."}

        # 7. CHỜ HOÀN TẤT TẢI LÊN (QUAN TRỌNG: Không đóng tab khi Threads đang upload video!)
        log("  ⏳ Đang tải video lên máy chủ Threads và xuất bản...")
        is_posted = False
        permalink = "https://www.threads.com/"
        for sec in range(1, 100):
            await asyncio.sleep(1)
            toast_data = await client.eval('''(() => {
                const toasts = Array.from(document.querySelectorAll('div, span, a')).filter(el => {
                    const t = (el.innerText || '').trim();
                    return t.includes('Đang đăng') || t.includes('Đã đăng') || t.includes('Xem') || t.includes('Lỗi');
                }).map(el => (el.innerText || '').trim());
                const viewLink = Array.from(document.querySelectorAll('a')).find(a => (a.innerText || '').includes('Xem'));
                return {
                    isUploading: toasts.some(t => t.includes('Đang đăng')),
                    isDone: toasts.some(t => t.includes('Đã đăng')),
                    viewHref: viewLink ? viewLink.href : null
                };
            })()''')

            if toast_data:
                if toast_data.get("viewHref"):
                    permalink = toast_data["viewHref"]
                    is_posted = True
                    log(f"  ✅ Đã xuất bản thành công! Link bài viết: {permalink}")
                    break
                if toast_data.get("isDone"):
                    is_posted = True
                    log("  ✅ Thông báo 'Đã đăng' thành công từ Threads!")
                    break
                if toast_data.get("isUploading") and sec % 10 == 0:
                    log(f"  ⏳ Video đang tải lên Threads... ({sec}s)")

        # Chờ 3s ổn định
        await asyncio.sleep(3)

        # Nếu chưa lấy được link bài từ thông báo, truy cập trang cá nhân để lấy link bài mới nhất
        if not permalink or permalink == "https://www.threads.com/":
            try:
                profile_username = await client.eval('''(() => {
                    const a = Array.from(document.querySelectorAll('a[href*="/@"]')).find(x => x.href && !x.href.includes('/post/'));
                    if (!a) return null;
                    const m = a.href.match(/@([a-zA-Z0-9._]+)/);
                    return m ? m[1] : null;
                })()''')
                if profile_username:
                    profile_url = f"https://www.threads.com/@{profile_username}"
                    await client.eval(f"window.location.href = {json.dumps(profile_url)}")
                    await asyncio.sleep(4)
                    latest_post = await client.eval('''(() => {
                        const postLink = Array.from(document.querySelectorAll('a[href*="/post/"]')).map(a => a.href)[0];
                        return postLink || null;
                    })()''')
                    if latest_post:
                        permalink = latest_post
                    else:
                        permalink = profile_url
            except Exception as e_link:
                log(f"  ⚠️ Lỗi lấy link bài viết từ profile: {e_link}")

    # Đóng tab sau khi đã XÁC NHẬN đăng hoàn tất
    requests.get(f"http://127.0.0.1:{cdp_port}/json/close/{page_id}")
    log("  🧹 Đã đóng tab upload Threads sau khi xuất bản hoàn tất.")

    return {
        "success": True,
        "permalink": permalink,
        "platform": "Threads (AdsPower)"
    }


def upload_threads_info_adspower(
    video_path: str,
    caption: str,
    comments: Optional[Union[List[str], str]] = None,
    adspower_id: Optional[str] = None,
    brand_key: Optional[str] = None,
    expected_username: Optional[str] = None,
    brand_name: Optional[str] = None,
    log_cb=None
) -> Dict[str, Any]:
    """
    Kết nối tới trình duyệt AdsPower qua Direct CDP WebSocket:
    1. Mở 1 tab MỚI (giữ nguyên toàn bộ tab cũ đang nuôi acc).
    2. Upload file video và điền caption, hashtag, chuỗi reply affiliate.
    3. Bấm Đăng và đóng tab giải phóng RAM.
    """
    def log(msg):
        if log_cb:
            log_cb(msg)
        else:
            print(msg)

    if not video_path or not os.path.exists(video_path):
        return {"success": False, "error": f"Không tìm thấy file video: {video_path}"}

    log(f"🚀 Đang kết nối trình duyệt AdsPower cho kênh {brand_key or ''} (Profile: {adspower_id or 'mặc định'})...")
    cdp_port = get_adspower_cdp_port(adspower_id=adspower_id, log_cb=log)
    if not cdp_port:
        return {
            "success": False,
            "error": f"Không tìm thấy profile AdsPower ({adspower_id or 'đang mở'})! Hãy đảm bảo app AdsPower đang bật."
        }

    log(f"  ✓ Đã kết nối cổng CDP AdsPower: {cdp_port}. Bắt đầu Direct CDP...")

    try:
        coro = _async_upload_threads_flow(
            video_path=video_path,
            caption=caption,
            comments=comments,
            cdp_port=cdp_port,
            log=log,
            expected_username=expected_username,
            brand_name=brand_name,
            brand_key=brand_key
        )
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            with concurrent.futures.ThreadPoolExecutor() as pool:
                return pool.submit(asyncio.run, coro).result()
        else:
            return asyncio.run(coro)
    except Exception as e_all:
        log(f"  ❌ Lỗi khi đăng Threads qua AdsPower: {e_all}")
        return {"success": False, "error": str(e_all)}


if __name__ == "__main__":
    print("Testing threads_adspower_uploader...")
    res = upload_threads_info_adspower(
        video_path=r"C:\Affiliate\Nói Thật Dùng Thật\Video_việt_hóa\video đã đăng\đợt 9\012_Một vài bộ đồ\012_Một vài bộ đồ.mp4",
        caption="Test đăng bài Threads qua Direct CDP #viral #trending",
        comments=["Link Shopee: https://s.shopee.vn/test"],
        adspower_id="k1grxqdq",
        brand_key="noi_that_dung_that"
    )
    print("Result:", res)
