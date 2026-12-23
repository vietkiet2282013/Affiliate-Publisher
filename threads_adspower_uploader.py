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
- Giữ nguyên tab trình duyệt sau khi đăng (không tự động đóng tab để tránh ngắt upload đang xử lý).
"""

import os
import re
import sys
import time
import json
import asyncio

try:
    from hashtag_utils import sanitize_caption_hashtags, build_clean_hashtags_string
except ImportError:
    try:
        from .hashtag_utils import sanitize_caption_hashtags, build_clean_hashtags_string
    except ImportError:
        def sanitize_caption_hashtags(text: str) -> str:
            return text
        def build_clean_hashtags_string(tags, max_tags=None) -> str:
            return ""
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
        get_actual_port,
        is_instance_running,
        ensure_instance_running
    )
except ImportError:
    INSTANCES = []
    load_custom_keys = lambda: {}
    extract_dynamic_token = lambda inst: inst.get("token", "")
    get_actual_port = lambda inst: inst.get("default_port", 50325)
    is_instance_running = lambda inst: (False, 50325)
    ensure_instance_running = lambda inst: (False, 50325)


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
            
            # Tự động mở App AdsPower nếu chưa mở
            alive, live_port = is_instance_running(target_inst)
            if not alive:
                log(f"  🚀 [AdsPower {inst_name}] App chưa mở. Đang tự động mở App AdsPower...")
                ok, live_port = ensure_instance_running(target_inst)
                if not ok:
                    log(f"  ❌ Không thể khởi chạy App AdsPower {inst_name} trên máy!")
                    return None
                actual_port = live_port
            else:
                actual_port = live_port or get_actual_port(target_inst)

            if not actual_port:
                log(f"  ❌ Không tìm thấy cổng LocalAPI đang hoạt động cho {inst_name}!")
                return None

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

            # Nếu chưa active, khởi động profile (CHẠY NGẦM: headless=1 & vị trí ngoài màn hình)
            log(f"  ⏳ [AdsPower {inst_name}] Đang khởi động profile '{adspower_id}' ngầm (headless) qua cổng {actual_port}...")
            try:
                launch_args = json.dumps([
                    "--disable-gpu",
                    "--mute-audio",
                    "--renderer-process-limit=2",
                    "--disable-background-timer-throttling",
                    "--disable-backgrounding-occluded-windows",
                    "--disable-renderer-backgrounding",
                    "--window-position=3500,3500",
                    "--window-size=1280,900",
                    "--no-startup-window"
                ])
                params = {
                    "user_id": adspower_id,
                    "open_tabs": 1,
                    "headless": 1,
                    "launch_args": launch_args
                }
                r_start = requests.get(
                    f"{base_url}/api/v1/browser/start",
                    params=params,
                    headers=headers,
                    timeout=30
                )
                d_start = r_start.json()
                if d_start.get("code") != 0:
                    params.pop("headless", None)
                    r_start = requests.get(
                        f"{base_url}/api/v1/browser/start",
                        params=params,
                        headers=headers,
                        timeout=30
                    )
                    d_start = r_start.json()

                if d_start.get("code") == 0:
                    port = d_start.get("data", {}).get("debug_port")
                    if port:
                        log(f"  ✓ [AdsPower {inst_name}] Profile '{adspower_id}' đã khởi động ngầm tại cổng CDP {port}")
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
            try:
                resp_raw = await asyncio.wait_for(self.ws.recv(), timeout=20.0)
            except asyncio.TimeoutError:
                raise TimeoutError(f"CDP call {method} timed out after 20s waiting for WebSocket response")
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

    async def insert_text(self, text: str, human_like: bool = True):
        raw = str(text or "")
        if not raw:
            return
        if not human_like:
            await self.call("Input.insertText", {"text": raw})
            return
        import random as _rnd
        for ch in raw:
            await self.call("Input.insertText", {"text": ch})
            if ch in ".!?,;:\n":
                await asyncio.sleep(_rnd.uniform(0.075, 0.16))
            elif ch == " ":
                await asyncio.sleep(_rnd.uniform(0.032, 0.08))
            else:
                await asyncio.sleep(_rnd.uniform(0.022, 0.058))


async def _async_upload_threads_flow(
    video_path: str,
    caption: str,
    comments: Optional[Union[List[str], str]],
    cdp_port: int,
    log,
    expected_username: Optional[str] = None,
    brand_name: Optional[str] = None,
    brand_key: Optional[str] = None,
    schedule_time: Optional[str] = None,
    state_ref: Optional[dict] = None,
    tags: Optional[List[str]] = None,
    media_paths: Optional[List[str]] = None,
) -> Dict[str, Any]:
    log("  🌐 Đang mở trang Threads Web trên tab mới...")
    new_tab = requests.put(
        f"http://127.0.0.1:{cdp_port}/json/new?https://www.threads.com/",
        timeout=10
    ).json()
    page_id = new_tab["id"]
    if isinstance(state_ref, dict):
        state_ref["page_id"] = page_id
    ws_url = new_tab.get("webSocketDebuggerUrl")
    if not ws_url:
        return {"success": False, "error": "Không thể lấy WebSocket debugger URL của tab Threads mới tạo!"}

    async with websockets.connect(ws_url, max_size=50 * 1024 * 1024) as ws:
        client = CDPClient(ws)
        await client.call("DOM.enable")
        await client.call("Runtime.enable")
        # Bật Focus Emulation & Active Tab để Chromium không đóng băng giao diện Threads khi chạy nhiều profile
        try:
            await client.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        except Exception:
            pass
        try:
            await client.call("Page.bringToFront")
        except Exception:
            pass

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
            return {"success": False, "error": "Không thể mở hộp thoại soạn bài trên Threads Web."}

        # 3. Điền Caption vào ô soạn bài (100% không dấu + tự động gắn hashtag nếu chưa có)
        clean_caption = sanitize_caption_hashtags(str(caption or "")).strip()
        if tags and "#" not in clean_caption:
            tag_str = build_clean_hashtags_string(tags, max_tags=5)
            if tag_str:
                clean_caption = f"{clean_caption}\n\n{tag_str}" if clean_caption else tag_str
        if clean_caption:
            log(f"  📝 Đang gõ Caption tự nhiên giống người thật ({len(clean_caption)} ký tự)...")
            focused_ed = await client.eval('''(() => {
                const ed = document.querySelector('[role="dialog"] [contenteditable="true"]');
                if (ed) { ed.focus(); ed.click(); return true; }
                return false;
            })()''')
            if focused_ed:
                await asyncio.sleep(0.3)
                await client.insert_text(clean_caption, human_like=True)
            else:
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

        # 4. Đính kèm video / bộ ảnh qua CDP DOM.setFileInputFiles
        files_to_attach = [os.path.abspath(p) for p in (media_paths or []) if p and os.path.exists(p)] or [os.path.abspath(video_path)]
        is_image_mode = all(os.path.splitext(p)[1].lower() in (".jpg", ".jpeg", ".png", ".webp") for p in files_to_attach)
        log(f"  🎬 Đang đính kèm {len(files_to_attach)} file ({'ảnh' if is_image_mode else 'video'}) qua CDP...")
        doc = await client.call("DOM.getDocument", {"depth": -1})
        node = None
        sels = (
            [
                'div[role="dialog"] input[type="file"][accept*="image"]',
                'div[role="dialog"] input[type="file"]',
                'input[type="file"]',
            ]
            if is_image_mode else
            [
                'div[role="dialog"] input[type="file"][accept*="video"]',
                'div[role="dialog"] input[type="file"][accept*="mp4"]',
                'div[role="dialog"] input[type="file"]',
                'input[type="file"]',
            ]
        )
        for f_sel in sels:
            try:
                q_res = await client.call("DOM.querySelector", {
                    "nodeId": doc["root"]["nodeId"],
                    "selector": f_sel
                })
                if q_res and q_res.get("nodeId") and q_res.get("nodeId") > 0:
                    node = q_res
                    break
            except Exception:
                pass
        if not node or not node.get("nodeId"):
            log("  ❌ Không tìm thấy thẻ input[type='file'] trong hộp thoại Threads!")
            return {"success": False, "error": "Không tìm thấy thẻ upload trong hộp thoại Threads."}

        await client.call("DOM.setFileInputFiles", {
            "nodeId": node["nodeId"],
            "files": files_to_attach
        })
        log(f"  ✓ Đã nạp {len(files_to_attach)} file vào Threads thành công qua CDP!")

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
                    focused_ed2 = await client.eval('''(() => {
                        const editables = document.querySelectorAll('[role="dialog"] [contenteditable="true"]');
                        if (editables.length > 1) {
                            const ed2 = editables[editables.length - 1];
                            ed2.scrollIntoView({ behavior: 'instant', block: 'center' });
                            ed2.focus();
                            ed2.click();
                            return true;
                        }
                        return false;
                    })()''')
                    if focused_ed2:
                        await asyncio.sleep(0.3)
                        await client.insert_text(comment_text, human_like=True)
                        log("  ✓ Đã gõ & gắn link Shopee Affiliate vào xâu chuỗi Threads!")
                    else:
                        log("  ⚠️ Không tìm thấy ô nhập thứ hai sau khi bấm 'Thêm vào thread'")
                    await asyncio.sleep(1)
                else:
                    log("  ⚠️ Không tìm thấy nút 'Thêm vào thread' trong hộp thoại")

        # 5.5. Cài đặt Hẹn giờ (Schedule) nếu có schedule_time
        is_scheduled = False
        sched_label = ""
        if schedule_time:
            try:
                from datetime import datetime, timezone, timedelta
                sched_dt = datetime.fromisoformat(str(schedule_time).replace("Z", "+00:00"))
                vn_tz = timezone(timedelta(hours=7))
                sched_vn = sched_dt.astimezone(vn_tz)
                target_hh = sched_vn.strftime("%H")
                target_mm = sched_vn.strftime("%M")
                target_day = sched_vn.day
                sched_label = sched_vn.strftime("%H:%M ngày %d/%m/%Y")

                log(f"  ⏰ [Threads] Đang thiết lập hẹn giờ đăng vào lúc: {sched_label}...")

                # Bấm menu 3 chấm 'Xem thêm'
                clicked_more = await client.eval('''(() => {
                    const btn = document.querySelector('[role="dialog"] div[role="button"][aria-label="Xem thêm"], [role="dialog"] div[role="button"][aria-label*="Xem thêm"], [role="dialog"] div[role="button"][aria-label*="More"]');
                    if (btn) { btn.click(); return true; }
                    return false;
                })()''')
                await asyncio.sleep(1)

                if clicked_more:
                    # Bấm menuitem 'Lên lịch...'
                    clicked_sched = await client.eval('''(() => {
                        const items = Array.from(document.querySelectorAll('div[role="menuitem"], div[role="button"], span'));
                        const it = items.find(el => (el.innerText || '').trim().startsWith('Lên lịch'));
                        if (it) { it.click(); return true; }
                        return false;
                    })()''')
                    await asyncio.sleep(1.5)

                    if clicked_sched:
                        # Điền giờ, phút và chọn ngày
                        await client.eval('''((hh, mm, dayNum) => {
                            const hhInp = document.querySelector('input[placeholder="hh"]');
                            const mmInp = document.querySelector('input[placeholder="mm"]');
                            if (hhInp) {
                                hhInp.focus();
                                hhInp.value = hh;
                                hhInp.dispatchEvent(new Event('input', { bubbles: true }));
                                hhInp.dispatchEvent(new Event('change', { bubbles: true }));
                            }
                            if (mmInp) {
                                mmInp.focus();
                                mmInp.value = mm;
                                mmInp.dispatchEvent(new Event('input', { bubbles: true }));
                                mmInp.dispatchEvent(new Event('change', { bubbles: true }));
                            }
                            if (dayNum) {
                                const dayBtns = Array.from(document.querySelectorAll('div[role="button"], button, span')).filter(el => {
                                    return (el.innerText || '').trim() === String(dayNum) && el.children.length === 0;
                                });
                                if (dayBtns.length > 0) {
                                    dayBtns[dayBtns.length - 1].click();
                                }
                            }
                        })('%s', '%s', %d)''' % (target_hh, target_mm, target_day))
                        await asyncio.sleep(0.5)

                        # Bấm nút 'Xong'
                        await client.eval('''(() => {
                            const doneBtn = Array.from(document.querySelectorAll('div[role="button"], button')).find(b => (b.innerText || '').trim() === 'Xong');
                            if (doneBtn) { doneBtn.click(); return true; }
                            return false;
                        })()''')
                        await asyncio.sleep(1.5)
                        is_scheduled = True
                        log(f"  ✓ Đã thiết lập hẹn giờ Threads thành công vào {sched_label}!")
            except Exception as e_sched:
                log(f"  ⚠️ Lỗi khi cài đặt hẹn giờ Threads: {e_sched}. Tiếp tục đăng ngay.")
                is_scheduled = False

        # 6. Bấm nút "Đăng" (Post) hoặc "Lên lịch" (Schedule)
        action_name = "Lên lịch" if is_scheduled else "Đăng"
        log(f"  🚀 Đang chờ video sẵn sàng và bấm nút '{action_name}'...")
        post_clicked = False
        btn_coords = None
        for i in range(120):
            btn_info = await client.eval('''(() => {
                const btns = Array.from(document.querySelectorAll('[role="dialog"] div[role="button"], [role="dialog"] button'));
                const p = btns.filter(b => {
                    const t = (b.innerText || '').trim();
                    return t === 'Đăng' || t === 'Lên lịch' || t === 'Schedule' || t === 'Post';
                }).pop();
                if (!p) return null;
                const r = p.getBoundingClientRect();
                return {
                    text: (p.innerText || '').trim(),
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
                    const p = btns.filter(b => {
                        const t = (b.innerText || '').trim();
                        return t === 'Đăng' || t === 'Lên lịch' || t === 'Schedule' || t === 'Post';
                    }).pop();
                    if (p) p.click();
                })()''')
                post_clicked = True
                log(f"  ✓ Đã bấm '{btn_info.get('text', action_name)}' thành công!")
                break
            elif btn_info and btn_info.get("disabled"):
                if i % 8 == 0:
                    log(f"  ⏳ Video đang xử lý trên Threads ({i}s)... Nút Đăng đang chờ sẵn sàng.")
            await asyncio.sleep(1)

        if not post_clicked:
            log("  ⚠️ Không bấm được nút Đăng hoặc nút bị vô hiệu hóa quá lâu.")
            return {"success": False, "error": "Không thể bấm nút Đăng trên Threads."}

        # 7. CHỜ HOÀN TẤT TẢI LÊN: Sau khi đã bấm Đăng trên Threads -> GIỮ NGUYÊN TAB,
        # đợi bao giờ hết quay loading / hết "Đang đăng..." thì mới báo đăng thành công (KHÔNG đóng tab, KHÔNG chuyển trang làm gián đoạn upload!)
        log("  ⏳ Đang tải video lên máy chủ Threads (giữ nguyên tab chờ hết loading)...")
        is_posted = False
        permalink = "https://www.threads.com/"
        closed_streak = 0
        start_post_wait = time.time()
        while time.time() - start_post_wait < 240:
            await asyncio.sleep(2.0)
            elapsed_post = int(time.time() - start_post_wait)
            try:
                toast_data = await asyncio.wait_for(client.eval('''(() => {
                    const dialog = document.querySelector('[role="dialog"]');
                    const hasDialog = Boolean(dialog && dialog.getBoundingClientRect().width > 0);
                    const overlays = Array.from(document.querySelectorAll('[role="status"], [role="alert"], [aria-live], body > div'));
                    const toastNodes = [];
                    for (const el of overlays) {
                        if (el.closest('[role="main"]')) continue;
                        const r = el.getBoundingClientRect();
                        if (r.width <= 0 || r.height <= 0) continue;
                        if (el.tagName === 'DIV' && el.parentElement === document.body) {
                            const fixedNodes = el.querySelectorAll('[role="status"], [role="alert"], [aria-live], a[href*="/post/"]');
                            fixedNodes.forEach(fn => toastNodes.push(fn));
                        } else {
                            toastNodes.push(el);
                        }
                    }
                    let viewHref = null;
                    let isUploading = false;
                    let isDone = false;
                    let hasError = false;
                    for (const node of toastNodes) {
                        const txt = (node.textContent || '').trim();
                        if (!txt || txt.length > 260) continue;
                        const low = txt.toLowerCase();
                        if (low.includes('đang đăng') || low.includes('posting') || low.includes('đang tải lên') || low.includes('uploading')) {
                            isUploading = true;
                        }
                        if (low.includes('đã đăng') || low.includes('đã lên lịch') || low.includes('posted') || low.includes('scheduled') || low.includes('your thread has been')) {
                            isDone = true;
                        }
                        if (low.includes('không thể đăng') || low.includes('something went wrong') || low.includes('failed to post')) {
                            hasError = true;
                        }
                        if (node.tagName === 'A' && node.href && node.href.includes('/post/')) {
                            const lt = low;
                            if (lt === 'xem' || lt === 'view' || lt === 'view post') {
                                viewHref = node.href;
                            }
                        } else if (isDone || isUploading) {
                            const link = node.querySelector && node.querySelector('a[href*="/post/"]');
                            if (link && link.href) viewHref = link.href;
                        }
                    }
                    if (!viewHref && isDone) {
                        const toastLink = Array.from(document.querySelectorAll('a[href*="/post/"]')).find(a => {
                            if (a.closest('[role="main"]')) return false;
                            const lt = (a.textContent || '').trim().toLowerCase();
                            return lt === 'xem' || lt === 'view' || lt === 'view post';
                        });
                        if (toastLink) viewHref = toastLink.href;
                    }
                    if (!isUploading) {
                        const bodyLow = (document.body.innerText || '').toLowerCase();
                        const hasProgBar = !!document.querySelector('[role="progressbar"], [aria-label*="Đang tải" i], [aria-label*="Loading" i], svg[aria-label*="Đang tải" i], svg[aria-label*="Loading" i]');
                        if (hasProgBar || bodyLow.includes('đang đăng...') || bodyLow.includes('posting...') || bodyLow.includes('đang tải lên')) {
                            isUploading = true;
                        }
                    }
                    return { hasDialog, isUploading, isDone, hasError, viewHref };
                })()'''), timeout=10.0)
            except Exception:
                toast_data = None

            if isinstance(toast_data, dict):
                if toast_data.get("hasError") and not toast_data.get("isUploading"):
                    return {"success": False, "error": "Threads báo lỗi khi đăng video."}
                if toast_data.get("viewHref") and not toast_data.get("isUploading"):
                    permalink = toast_data["viewHref"]
                    is_posted = True
                    log(f"  ✅ Threads đã tải xong & xuất bản thành công! Link: {permalink}")
                    break
                if toast_data.get("isDone") and not toast_data.get("isUploading"):
                    is_posted = True
                    log("  ✅ Threads đã hết loading & báo 'Đã đăng' thành công!")
                    break
                if toast_data.get("isUploading") or toast_data.get("hasDialog"):
                    closed_streak = 0
                    if elapsed_post % 12 < 2:
                        log(f"  ⏳ Threads vẫn đang quay loading / tải video lên... ({elapsed_post}s)")
                elif elapsed_post >= 10:
                    closed_streak += 1
                    if closed_streak >= 3:
                        is_posted = True
                        log("  ✅ Threads đã hết quay loading & đóng khung soạn bài -> Đăng thành công!")
                        break
            else:
                if elapsed_post > 20:
                    try:
                        still_busy = await asyncio.wait_for(client.eval('''(() => {
                            const hasDlg = Boolean(document.querySelector('[role="dialog"]'));
                            const hasProg = Boolean(document.querySelector('[role="progressbar"], [aria-label*="Đang tải" i], [aria-label*="Loading" i]'));
                            return hasDlg || hasProg;
                        })()'''), timeout=5.0)
                        if not still_busy:
                            is_posted = True
                            log("  ✅ Threads đã hết loading -> Đăng thành công!")
                            break
                    except Exception:
                        pass

        # Nếu chưa có link bài từ toast, lấy URL trang cá nhân hiện tại (KHÔNG chuyển trang, KHÔNG lấy nhầm bài cũ)
        if permalink == "https://www.threads.com/":
            try:
                profile_username = await client.eval('''(() => {
                    const a = Array.from(document.querySelectorAll('a[href*="/@"]')).find(x => x.href && !x.href.includes('/post/'));
                    if (!a) return null;
                    const m = a.href.match(/@([a-zA-Z0-9._]+)/);
                    return m ? m[1] : null;
                })()''')
                if profile_username:
                    permalink = f"https://www.threads.com/@{profile_username}"
            except Exception:
                pass

    if not is_posted:
        # Đã bấm nút Đăng thành công nhưng quá 240s vẫn còn loading -> vẫn giữ nguyên tab Threads
        log("  ✅ Đã bấm Đăng trên Threads (hệ thống vẫn giữ nguyên tab Threads để hoàn tất nốt).")
    else:
        log("  ✅ Đã xác nhận Threads đăng xong 100% (giữ nguyên tab Threads theo yêu cầu).")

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
    schedule_time: Optional[str] = None,
    cdp_port: Optional[int] = None,
    log_cb=None,
    tags: Optional[List[str]] = None,
    media_paths: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Kết nối tới trình duyệt AdsPower qua Direct CDP WebSocket:
    1. Mở 1 tab MỚI (giữ nguyên toàn bộ tab cũ đang nuôi acc).
    2. Upload file video và điền caption, hashtag, chuỗi reply affiliate.
    3. Bấm Đăng hoặc Lên lịch và đóng tab giải phóng RAM.
    """
    def log(msg):
        if log_cb:
            log_cb(msg)
        else:
            print(msg)

    if not video_path or not os.path.exists(video_path):
        return {"success": False, "error": f"Không tìm thấy file video: {video_path}"}

    if not cdp_port:
        log(f"🚀 Đang kết nối trình duyệt AdsPower cho kênh {brand_key or ''} (Profile: {adspower_id or 'mặc định'})...")
        cdp_port = get_adspower_cdp_port(adspower_id=adspower_id, log_cb=log)
        if not cdp_port:
            return {
                "success": False,
                "error": f"Không tìm thấy profile AdsPower ({adspower_id or 'đang mở'})! Hãy đảm bảo app AdsPower đang bật."
            }

    log(f"  ✓ Đã kết nối cổng CDP AdsPower: {cdp_port}. Bắt đầu Direct CDP...")

    state_ref = {"page_id": None}
    try:
        coro = asyncio.wait_for(
            _async_upload_threads_flow(
                video_path=video_path,
                caption=caption,
                comments=comments,
                cdp_port=cdp_port,
                log=log,
                expected_username=expected_username,
                brand_name=brand_name,
                brand_key=brand_key,
                schedule_time=schedule_time,
                state_ref=state_ref,
                media_paths=media_paths,
                tags=tags
            ),
            timeout=360.0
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
    except asyncio.TimeoutError:
        log("  ⚠️ Hết thời gian chờ đăng Threads (Timeout 360s). Giữ nguyên tab trình duyệt để không ngắt quá trình đang tải.")
        return {"success": False, "error": "Hết thời gian chờ đăng Threads (Timeout 360s)"}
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
