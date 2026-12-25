# -*- coding: utf-8 -*-
"""
tiktok_adspower_uploader.py
Hỗ trợ upload video và tự động điền tiêu đề, mô tả, hashtag lên TikTok Studio Web qua AdsPower (Direct CDP).
Đặc biệt:
- Mở 1 tab MỚI, KHÔNG đóng và KHÔNG điều hướng bất kỳ tab cũ nào (bảo toàn các tab đang nuôi acc/xem video).
- Sử dụng Direct CDP qua WebSocket kết nối siêu tốc (<50ms), không bị timeout/hang như Playwright connect_over_cdp.
- Tự động đính kèm file video qua CDP DOM.setFileInputFiles.
- Tự động điền đầy đủ Tiêu đề, Mô tả và Hashtag qua native keyboard events (Input.insertText) để TikTok nhận diện đúng 100%.
- TUYỆT ĐỐI KHÔNG BẤM NÚT ĐĂNG CÔNG KHAI để người dùng vào chỉnh sửa và gắn giỏ hàng sản phẩm.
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
from typing import Dict, Any, Optional, List

try:
    from hashtag_utils import to_clean_hashtag, sanitize_caption_hashtags
except ImportError:
    try:
        from .hashtag_utils import to_clean_hashtag, sanitize_caption_hashtags
    except ImportError:
        def to_clean_hashtag(text: str, keep_case: bool = True) -> str:
            return re.sub(r'[^a-zA-Z0-9]', '', str(text or ''))
        def sanitize_caption_hashtags(text: str) -> str:
            return text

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


def get_adspower_cdp_port(adspower_id: Optional[str] = None, api_port: int = 50325, log_cb=None) -> Optional[int]:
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
                log(f"🚀 [AdsPower {inst_name}] App chưa mở. Đang tự động mở App AdsPower...")
                ok, live_port = ensure_instance_running(target_inst)
                if not ok:
                    log(f"❌ Không thể khởi chạy App AdsPower {inst_name} trên máy!")
                    return None
                actual_port = live_port
            else:
                actual_port = live_port or get_actual_port(target_inst)

            if not actual_port:
                log(f"❌ Không tìm thấy cổng LocalAPI đang hoạt động cho {inst_name}!")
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
                        log(f"⚡ [AdsPower {inst_name}] Profile '{adspower_id}' đang hoạt động tại cổng CDP {port}")
                        return int(port)
            except Exception as e:
                log(f"⚠️ Kiểm tra active profile {adspower_id} trên {inst_name} lỗi: {e}")

            # Nếu chưa active, thử khởi động profile
            log(f"🚀 [AdsPower {inst_name}] Đang khởi động profile '{adspower_id}' ngầm (headless) qua cổng {actual_port}...")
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
                        log(f"⚡ [AdsPower {inst_name}] Profile '{adspower_id}' đã khởi động ngầm tại cổng CDP {port}")
                        return int(port)
                else:
                    log(f"⚠️ Khởi động profile {adspower_id} thất bại: {d_start.get('msg')}")
            except Exception as e:
                log(f"⚠️ Gọi API khởi động profile {adspower_id} lỗi: {e}")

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
                        log(f"⚡ [AdsPower {inst.get('name')}] Tìm thấy profile '{adspower_id}' tại cổng CDP {dport}")
                        return int(dport)
            except Exception:
                pass

        log(f"❌ Không tìm thấy profile AdsPower '{adspower_id}'! Vui lòng đảm bảo App AdsPower chứa profile này đang chạy.")
        return None

    # 2. Nếu KHÔNG CÓ adspower_id (gọi chung chung), tìm profile active đầu tiên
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
                    log(f"⚡ [AdsPower] Sử dụng profile active đầu tiên tại cổng CDP {first_p}")
                    return int(first_p)
        except Exception:
            pass

    # Fallback quét netstat CHỈ KHI adspower_id là None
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
        log(f"⚠️ Lỗi quét netstat tìm AdsPower: {e}")

    return None


def stop_adspower_browser(adspower_id: str, log_cb=None) -> bool:
    """Đóng profile AdsPower ngay lập tức để giải phóng 100% RAM & GPU."""
    if not adspower_id:
        return False
    def log(msg):
        if log_cb:
            log_cb(msg)
        else:
            print(msg)

    target_inst = None
    for inst in INSTANCES:
        if adspower_id in inst.get("profiles", []):
            target_inst = inst
            break
    candidates = [target_inst] if target_inst else INSTANCES
    custom_keys = load_custom_keys()
    for inst in candidates:
        if not inst:
            continue
        try:
            actual_port = get_actual_port(inst)
            if not actual_port:
                continue
            token = extract_dynamic_token(inst) or inst.get("token", "")
            api_key = custom_keys.get(inst.get("key", ""), "")
            headers = {}
            if token:
                headers["login-token"] = token
            if api_key:
                headers["api-key"] = api_key
            r = requests.get(
                f"http://127.0.0.1:{actual_port}/api/v1/browser/stop",
                params={"user_id": adspower_id},
                headers=headers,
                timeout=6
            )
            d = r.json()
            if d.get("code") == 0:
                log(f"🛑 [AdsPower] Đã đóng profile '{adspower_id}' thành công (giải phóng RAM/GPU)!")
                return True
        except Exception:
            pass
    return False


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

    async def eval(self, expr: str, await_promise: bool = False, max_retries: int = 4) -> Any:
        for attempt in range(max_retries):
            try:
                res = await self.call("Runtime.evaluate", {
                    "expression": expr,
                    "returnByValue": True,
                    "awaitPromise": await_promise
                })
                val = res.get("result", {})
                if val.get("subtype") == "error":
                    raise Exception(f"JS Error: {val.get('description')}")
                return val.get("value")
            except Exception as e:
                err_str = str(e)
                if ("Cannot find default execution context" in err_str or "-32000" in err_str) and attempt < max_retries - 1:
                    await asyncio.sleep(0.6)
                    continue
                raise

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


_GENERIC_FILLER_TAGS = {
    "shorts", "short", "reels", "reel", "viral", "trending", "xuhuong",
    "fyp", "foryou", "foryoupage", "shopeehaul", "review", "affiliate",
}


def format_tiktok_title_and_tags(title: str, caption: str, tags: list, max_hashtags: int = 5) -> str:
    """Định dạng tiêu đề và tối đa max_hashtags hashtag 100% KHÔNG DẤU cho TikTok Studio.
    Ưu tiên tuyệt đối hashtag theo SẢN PHẨM / GEMINI GEN (trong caption & tags cụ thể)
    trước các tag chung chung như #shorts #reels #viral #shopeehaul.
    """
    import re
    existing_in_title = re.findall(r'#[\w\u0080-\uffff]+', title or '')
    primary_tags = []
    generic_tags = []
    seen_lower = set()

    def _add_tag(raw_t: str, prefer_primary: bool = True):
        c = to_clean_hashtag(raw_t)
        if not c:
            return
        cl = c.lower()
        if cl in seen_lower or cl == "shopeehaul":
            return
        seen_lower.add(cl)
        if prefer_primary and cl not in _GENERIC_FILLER_TAGS:
            primary_tags.append(f"#{c}")
        else:
            generic_tags.append(f"#{c}")

    # 1. Hashtag có sẵn trong tiêu đề
    for t in existing_in_title:
        _add_tag(t, prefer_primary=True)

    # 2. Hashtag Gemini sinh ra trong caption (thường bám sát sản phẩm nhất)
    if caption:
        for ct in re.findall(r'#[\w\u0080-\uffff]+', caption):
            _add_tag(ct, prefer_primary=True)

    # 3. Tags truyền vào (ưu tiên tag cụ thể/sản phẩm; tag chung chung đẩy xuống cuối)
    if tags:
        for t in tags:
            if not t:
                continue
            _add_tag(str(t), prefer_primary=True)

    final_tags = (primary_tags + generic_tags)[:max_hashtags]
    clean_title = (title or '').strip()
    for t in existing_in_title:
        clean_title = re.sub(re.escape(t), '', clean_title)
    clean_title = re.sub(r'\s+', ' ', clean_title).strip()
    if not clean_title:
        clean_title = (title or '').strip()

    tag_part = ' '.join(final_tags)
    return f"{clean_title} {tag_part}".strip() if tag_part else clean_title


async def _async_upload_tiktok_flow(
    video_path: str,
    full_content: str,
    cdp_port: int,
    log,
    as_draft: bool = False,
    media_paths: Optional[List[str]] = None,
) -> Dict[str, Any]:
    log("🌐 Đang mở TikTok Studio (https://www.tiktok.com/tiktokstudio/content) trên tab mới...")
    new_tab = requests.put(
        f"http://127.0.0.1:{cdp_port}/json/new?https://www.tiktok.com/tiktokstudio/content",
        timeout=10
    ).json()
    page_id = new_tab["id"]
    ws_url = new_tab.get("webSocketDebuggerUrl")
    if not ws_url:
        return {"success": False, "error": "Không thể lấy WebSocket debugger URL của tab TikTok mới tạo!"}

    async with websockets.connect(ws_url, max_size=50 * 1024 * 1024) as ws:
        client = CDPClient(ws)
        await client.call("DOM.enable")
        await client.call("Runtime.enable")

        # 1. Chờ trang tải và kiểm tra trạng thái login
        log("  ⏳ Đang kết nối giao diện TikTok Studio (https://www.tiktok.com/tiktokstudio/content)...")
        is_login_page = False
        for _ in range(25):
            url = await client.eval("window.location.href") or ""
            if "login" in url.lower():
                is_login_page = True
                break
            if "tiktokstudio" in url.lower():
                break
            await asyncio.sleep(1)

        if is_login_page:
            log("⚠️ Phát hiện trang Đăng nhập TikTok! Vui lòng đăng nhập tài khoản TikTok trên profile này trước.")
            return {"success": False, "error": "Tài khoản TikTok chưa đăng nhập trên profile AdsPower này."}

        # 2. Nếu đang ở trang Content, bấm nút 'Tải lên' / 'Upload' để sang giao diện đăng video
        current_url = await client.eval("window.location.href") or ""
        if "tiktokstudio/upload" not in current_url.lower():
            log("  👉 Đang tìm và bấm nút 'Tải lên' trên trang Content...")
            clicked_upload = False
            for _wait_btn in range(15):
                clicked_upload = await client.eval('''(() => {
                    const btn = Array.from(document.querySelectorAll('button, a, div[role="button"]')).find(b => {
                        const t = (b.innerText || '').trim().toLowerCase();
                        return t === 'tải lên' || t === 'upload' || (b.href && b.href.includes('upload'));
                    });
                    if (btn) {
                        btn.click();
                        return true;
                    }
                    return false;
                })()''')
                if clicked_upload:
                    log("  ✓ Đã bấm nút 'Tải lên' thành công!")
                    break
                await asyncio.sleep(1)

            # Chờ chuyển sang trang upload, fallback điều hướng trực tiếp nếu cần
            for _wait_nav in range(6):
                u = await client.eval("window.location.href") or ""
                if "upload" in u.lower():
                    break
                await asyncio.sleep(1)
            else:
                log("  ℹ️ Đang điều hướng trực tiếp tới giao diện Upload TikTok Studio...")
                await client.eval("window.location.href = 'https://www.tiktok.com/tiktokstudio/upload?from=creator_center&tab=video'")
                await asyncio.sleep(2)

        # 3. Đóng modal cảnh báo bản nháp dở dang nếu có
        try:
            dismissed = await client.eval('''(() => {
                const btns = Array.from(document.querySelectorAll('button, div[role="button"]'));
                const discard = btns.find(b => {
                    const t = (b.innerText || '').toLowerCase();
                    return t.includes('hủy bỏ') || t.includes('discard');
                });
                if (discard && discard.offsetParent !== null) {
                    discard.click();
                    return true;
                }
                return false;
            })()''')
            if dismissed:
                log("  ℹ️ Đã bấm 'Hủy bỏ' bản nháp dở dang trước đó...")
                await asyncio.sleep(1)
        except Exception:
            pass

        # 4. Chờ file input xuất hiện và nạp video
        log(f"📤 Đang tìm ô nạp file video: {os.path.basename(video_path)}...")
        file_input_found = False
        for _ in range(25):
            has_input = await client.eval("!!document.querySelector('input[type=\"file\"]')")
            if has_input:
                file_input_found = True
                break
            await asyncio.sleep(1)

        if not file_input_found:
            return {"success": False, "error": "Không tìm thấy ô upload video (input[type='file']) trên TikTok Studio!"}

        doc = await client.call("DOM.getDocument", {"depth": -1})
        node = await client.call("DOM.querySelector", {
            "nodeId": doc["root"]["nodeId"],
            "selector": 'input[type="file"]'
        })
        if not node or not node.get("nodeId"):
            return {"success": False, "error": "Không lấy được nodeId của ô upload file TikTok!"}

        files_to_attach = [os.path.abspath(p) for p in (media_paths or []) if p and os.path.exists(p)] or [os.path.abspath(video_path)]
        log(f"  🎬 Đang nạp {len(files_to_attach)} file vào TikTok qua CDP DOM...")
        await client.call("DOM.setFileInputFiles", {
            "nodeId": node["nodeId"],
            "files": files_to_attach
        })
        log("  ⏳ Đã nạp file video vào TikTok Studio. Đang chờ giao diện biên tập...")

        # 5. Chờ khung soạn thảo xuất hiện
        log("📝 Đang tìm khung soạn thảo mô tả & hashtag...")
        editor_found = False
        for _ in range(45):
            await asyncio.sleep(1)
            has_editor = await client.eval('''(() => {
                const ed = document.querySelector('div[contenteditable="true"], .public-DraftEditor-content');
                return !!(ed && (ed.offsetParent !== null || ed.getBoundingClientRect().width > 0));
            })()''')
            if has_editor:
                editor_found = True
                break

        if not editor_found:
            return {"success": False, "error": "Không tìm thấy khung soạn thảo mô tả trên TikTok Studio sau khi upload video!"}

        # 6. Lấy tọa độ và click chuột thực tế (native mouse click) để kích hoạt con trỏ soạn thảo TikTok
        await asyncio.sleep(1)
        rect = await client.eval('''(() => {
            const ed = document.querySelector('div[contenteditable="true"], .public-DraftEditor-content');
            if (!ed) return null;
            const r = ed.getBoundingClientRect();
            return { x: r.x + 20, y: r.y + 10 };
        })()''')

        if rect:
            await client.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": rect["x"], "y": rect["y"]})
            await client.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": rect["x"], "y": rect["y"], "button": "left", "clickCount": 1})
            await client.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": rect["x"], "y": rect["y"], "button": "left", "clickCount": 1})
        await asyncio.sleep(0.3)

        # 7. Chọn toàn bộ nội dung mặc định và xóa sạch bằng nhiều cơ chế phối hợp (DOM Selection + execCommand + CDP Backspace)
        log("🧹 Đang chọn toàn bộ và xóa sạch tên file video mặc định trong khung mô tả...")
        for _attempt in range(3):
            # Cách 1: Thử xóa bằng JavaScript Selection API & execCommand
            try:
                await client.eval('''(() => {
                    const ed = document.querySelector('div[contenteditable="true"], .public-DraftEditor-content');
                    if (!ed) return;
                    ed.focus();
                    const sel = window.getSelection();
                    sel.removeAllRanges();
                    const range = document.createRange();
                    range.selectNodeContents(ed);
                    sel.addRange(range);
                    document.execCommand('selectAll', false, null);
                    document.execCommand('delete', false, null);
                })()''')
            except Exception:
                pass
            await asyncio.sleep(0.15)

            # Cách 2: Gửi phím tắt Ctrl + A và phím Backspace native qua CDP
            await client.call("Input.dispatchKeyEvent", {
                "type": "rawKeyDown", "key": "Control", "code": "ControlLeft", "windowsVirtualKeyCode": 17, "modifiers": 2
            })
            await client.call("Input.dispatchKeyEvent", {
                "type": "rawKeyDown", "key": "a", "code": "KeyA", "windowsVirtualKeyCode": 65, "modifiers": 2
            })
            await client.call("Input.dispatchKeyEvent", {
                "type": "keyUp", "key": "a", "code": "KeyA", "windowsVirtualKeyCode": 65, "modifiers": 2
            })
            await client.call("Input.dispatchKeyEvent", {
                "type": "keyUp", "key": "Control", "code": "ControlLeft", "windowsVirtualKeyCode": 17, "modifiers": 0
            })
            await asyncio.sleep(0.15)
            await client.call("Input.dispatchKeyEvent", {
                "type": "rawKeyDown", "key": "Backspace", "code": "Backspace", "windowsVirtualKeyCode": 8
            })
            await client.call("Input.dispatchKeyEvent", {
                "type": "keyUp", "key": "Backspace", "code": "Backspace", "windowsVirtualKeyCode": 8
            })
            await asyncio.sleep(0.15)

            # Cách 3: Nếu vẫn còn ký tự sót lại (tên file video), đo độ dài và nhấn Backspace liên tục
            rem_len = await client.eval('''(() => {
                const ed = document.querySelector('div[contenteditable="true"], .public-DraftEditor-content');
                return ed ? (ed.innerText || "").trim().length : 0;
            })()''')
            if rem_len and rem_len > 0:
                for _ in range(min(int(rem_len) + 5, 80)):
                    await client.call("Input.dispatchKeyEvent", {
                        "type": "rawKeyDown", "key": "Backspace", "code": "Backspace", "windowsVirtualKeyCode": 8
                    })
                    await client.call("Input.dispatchKeyEvent", {
                        "type": "keyUp", "key": "Backspace", "code": "Backspace", "windowsVirtualKeyCode": 8
                    })
                await asyncio.sleep(0.15)

            # Kiểm tra xem khung soạn thảo đã trống hoàn toàn chưa
            is_empty = await client.eval('''(() => {
                const ed = document.querySelector('div[contenteditable="true"], .public-DraftEditor-content');
                return !ed || !ed.innerText.trim();
            })()''')
            if is_empty:
                break

        # 8. Gõ nội dung Tiêu đề, Mô tả và Hashtags trực tiếp qua CDP Input.insertText
        log(f"✍️ Đang điền nội dung vào khung mô tả ({len(full_content)} ký tự)...")
        await client.insert_text(full_content)
        await asyncio.sleep(1)

        # Nhấn Escape để đóng menu gợi ý hashtag nếu đang bật
        try:
            await client.call("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
            await client.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
        except Exception:
            pass
        await asyncio.sleep(0.5)

        # Kiểm tra bộ đếm ký tự
        counter = await client.eval("document.body.innerText.match(/\\d+\\/4000/)?.[0]")
        if counter:
            log(f"  ✅ Đã điền xong nội dung! (Bộ đếm ký tự: {counter})")
        else:
            log("  ✅ Đã điền xong nội dung tiêu đề và hashtag.")

        # 9. HOÀN TẤT: LƯU BẢN NHÁP (AS DRAFT) HOẶC ĐỂ TAY
        if as_draft:
            log("💾 Yêu cầu lưu dưới dạng BẢN NHÁP (Draft). Đang tìm nút 'Lưu bản nháp' / 'Save draft'...")
            for _wait in range(90):
                can_save = await client.eval('''(() => {
                    const btns = Array.from(document.querySelectorAll("button, div[role='button']"));
                    const draftBtn = btns.find(b => {
                        const t = (b.innerText || "").trim().toLowerCase();
                        return (t.includes("lưu bản nháp") || t.includes("lưu nháp") || t.includes("save draft"));
                    });
                    if (!draftBtn) return "not_found";
                    if (draftBtn.disabled || draftBtn.getAttribute("aria-disabled") === "true") return "disabled";
                    return "ready";
                })()''')
                if can_save == "ready":
                    break
                await asyncio.sleep(1)

            clicked = await client.eval('''(() => {
                const btns = Array.from(document.querySelectorAll("button, div[role='button']"));
                const draftBtn = btns.find(b => {
                    const t = (b.innerText || "").trim().toLowerCase();
                    return (t.includes("lưu bản nháp") || t.includes("lưu nháp") || t.includes("save draft"));
                });
                if (draftBtn) {
                    draftBtn.click();
                    return true;
                }
                return false;
            })()''')

            if clicked:
                log("  👉 Đã nhấn nút 'Lưu bản nháp'! Đang theo dõi tiến trình lưu & popup bản quyền...")
                # Theo dõi popup bản quyền ("Vẫn lưu" / "Save anyway") trong 15s
                for _step in range(30):
                    await asyncio.sleep(0.5)
                    try:
                        chk_pop = await client.eval('''(() => {
                            const btns = Array.from(document.querySelectorAll("button, div[role='button']"));
                            const saveAnyway = btns.find(b => {
                                const t = (b.innerText || "").trim().toLowerCase();
                                return t === "vẫn lưu" || t === "save anyway" || t.includes("vẫn lưu");
                            });
                            if (saveAnyway && (saveAnyway.offsetParent !== null || saveAnyway.getBoundingClientRect().width > 0)) {
                                saveAnyway.click();
                                return { clicked: true, text: saveAnyway.innerText };
                            }
                            return { clicked: false };
                        })()''')
                        if chk_pop and chk_pop.get("clicked"):
                            log(f"     -> Đã bấm '{chk_pop.get('text')}' trên popup xác nhận bản quyền!")
                            break
                    except Exception:
                        pass

                await asyncio.sleep(3)
                log("  ✅ Đã lưu bản nháp thành công trên TikTok Studio!")

                # Chuyển hướng tab về https://www.tiktok.com/tiktokstudio/content theo yêu cầu người dùng
                try:
                    log("  🌐 Đang chuyển hướng tab về trang Quản lý nội dung (https://www.tiktok.com/tiktokstudio/content)...")
                    await client.eval("window.location.href = 'https://www.tiktok.com/tiktokstudio/content'")
                    await asyncio.sleep(2.5)
                except Exception:
                    pass

                return {
                    "success": True,
                    "mode": "draft",
                    "message": "Đã lưu bản nháp video thành công trên TikTok Studio (Content Manager)!",
                    "full_content": full_content
                }
            else:
                log("  ⚠️ Không tìm thấy nút 'Lưu bản nháp', giữ nguyên tab để lưu bằng tay.")

        log("  ✅ Đã điền xong TIÊU ĐỀ video lên TikTok Studio!")
        log("👉 [TỰ LÀM TAY NỐT] Tab TikTok Studio đã mở sẵn. Bạn có thể tự chọn ảnh bìa, gắn giỏ hàng và nhấn Đăng/Lưu nháp bằng tay.")
        await asyncio.sleep(1)

        return {
            "success": True,
            "mode": "manual",
            "message": "Đã tải video và điền tiêu đề thành công lên TikTok Studio! (Sẵn sàng để làm tay nốt)",
            "full_content": full_content
        }


def upload_tiktok_info_adspower(
    video_path: str,
    title: str,
    caption: str,
    tags: list = None,
    adspower_id: Optional[str] = None,
    brand_key: Optional[str] = None,
    log_cb=None,
    as_draft: bool = False,
    media_paths: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Kết nối tới trình duyệt AdsPower qua Direct CDP WebSocket:
    1. Mở 1 tab MỚI (giữ nguyên toàn bộ tab cũ đang nuôi acc).
    2. Upload file video và điền tiêu đề bằng native input.
    3. Giữ nguyên tab để người dùng vào chỉnh sửa, chọn ảnh bìa và gắn giỏ hàng.
    """
    def log(msg):
        if log_cb:
            log_cb(msg)
        else:
            print(msg)

    if not video_path or not os.path.exists(video_path):
        return {"success": False, "error": f"Không tìm thấy file video: {video_path}"}

    log(f"🔍 Đang kết nối trình duyệt AdsPower cho kênh {brand_key or ''} (Profile: {adspower_id or 'mặc định'})...")
    cdp_port = get_adspower_cdp_port(adspower_id=adspower_id, log_cb=log)
    if not cdp_port:
        return {
            "success": False,
            "error": f"Không tìm thấy profile AdsPower ({adspower_id or 'đang mở'})! Hãy đảm bảo app AdsPower đang bật."
        }

    log(f"🔗 Đã kết nối cổng CDP AdsPower: {cdp_port}. Bắt đầu Direct CDP...")

    # Chuẩn bị tiêu đề sạch và tối đa 5 hashtag (ưu tiên sản phẩm/Gemini trước)
    full_content = format_tiktok_title_and_tags(title=title, caption=caption, tags=tags, max_hashtags=5)
    if not full_content:
        base_name = os.path.splitext(os.path.basename(video_path))[0]
        full_content = base_name.strip()

    try:
        coro = _async_upload_tiktok_flow(
            video_path=video_path,
            full_content=full_content,
            cdp_port=cdp_port,
            log=log,
            as_draft=as_draft,
            media_paths=media_paths,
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
    except Exception as e:
        log(f"❌ Lỗi tự động điền TikTok: {e}")
        return {"success": False, "error": str(e)}


if __name__ == "__main__":
    test_video = r"C:\Affiliate\Nói Thật Dùng Thật\Video_việt_hóa\video đã đăng\đợt 9\012_Một vài bộ đồ\012_Một vài bộ đồ.mp4"
    res = upload_tiktok_info_adspower(
        video_path=test_video,
        title="012_Một vài bộ đồ thể thao cực hot #viral",
        caption="",
        tags=[],
        adspower_id="k1grxqdq",
        brand_key="noi_that_dung_that"
    )
    print("Result:", res)
