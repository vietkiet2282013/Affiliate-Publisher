# -*- coding: utf-8 -*-
"""
youtube_community_adspower_uploader.py
Đăng bài viết hình ảnh + caption kèm link Shopee Affiliate lên YouTube Tab Cộng đồng
(https://www.youtube.com/@handle/community) thông qua CDP trên profile AdsPower (Windows hoặc Mac).
- Giữ nguyên tab trình duyệt sau khi đăng (không tự đóng tab hay profile).
"""

import os
import sys
import json
import time
import asyncio
import requests
import websockets
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from tiktok_adspower_uploader import ensure_adspower_browser_open


class _CDPClient:
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.ws = None
        self._id = 0

    async def __aenter__(self):
        self.ws = await websockets.connect(self.ws_url, max_size=30 * 1024 * 1024, ping_interval=None, ping_timeout=None)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self.ws:
            try:
                await self.ws.close()
            except Exception:
                pass

    async def call(self, method: str, params: Optional[dict] = None) -> dict:
        self._id += 1
        cid = self._id
        await self.ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            raw = await self.ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == cid:
                return msg.get("result") or {}

    async def eval(self, expr: str) -> Any:
        res = await self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        return (res.get("result") or {}).get("value")


async def _upload_youtube_community_async(
    cdp_port: int,
    yt_handle: str,
    image_paths: List[str],
    caption_with_link: str,
    log=print,
) -> Dict[str, Any]:
    handle_clean = yt_handle.strip() if yt_handle else ""
    if handle_clean and not handle_clean.startswith("@"):
        handle_clean = f"@{handle_clean}"
    comm_url = f"https://www.youtube.com/{handle_clean}/community" if handle_clean else "https://www.youtube.com/"

    log(f"  🌐 [YouTube Community CDP] Đang mở tab mới trên AdsPower: {comm_url}")
    r_new = requests.put(f"http://127.0.0.1:{cdp_port}/json/new?{comm_url}", timeout=10)
    if r_new.status_code != 200:
        r_new = requests.get(f"http://127.0.0.1:{cdp_port}/json/new?{comm_url}", timeout=10)
    tab = r_new.json()
    ws_url = tab.get("webSocketDebuggerUrl")
    if not ws_url:
        return {"success": False, "post_url": comm_url, "error": "Không lấy được WebSocket CDP từ tab YouTube mới."}

    async with _CDPClient(ws_url) as client:
        await client.call("Page.enable")
        await client.call("DOM.enable")
        await client.call("Runtime.enable")

        # 1. Chờ khung đăng bài Cộng đồng xuất hiện
        composer_ready = False
        for _ in range(22):
            await asyncio.sleep(1.5)
            st = await client.eval('''(() => {
                const box = document.querySelector('ytd-backstage-post-dialog-renderer #contenteditable-root, #contenteditable-root[contenteditable="true"], [aria-label*="nội dung cập nhật" i], [aria-label*="Share an update" i]');
                return { ready: !!box, url: location.href };
            })()''')
            if isinstance(st, dict) and st.get("ready"):
                composer_ready = True
                break

        if not composer_ready:
            return {
                "success": False,
                "post_url": comm_url,
                "error": f"Không tìm thấy khung đăng bài Cộng đồng tại {comm_url} trên profile AdsPower (kiểm tra profile đã đăng nhập đúng kênh YouTube chưa).",
            }

        # 2. Bấm nút Hình ảnh / Image để hiển thị input[type="file"]
        log("  🖼️ [YouTube Community CDP] Đang bấm nút Hình ảnh & nạp ảnh Affiliate...")
        await client.eval('''(() => {
            const dlg = document.querySelector('ytd-backstage-post-dialog-renderer') || document;
            const btns = Array.from(dlg.querySelectorAll('button, yt-button-renderer, [role="button"]'));
            const imgBtn = btns.find(b => {
                const t = (b.innerText || '').trim().toLowerCase();
                const ar = (b.getAttribute('aria-label') || '').toLowerCase();
                return t === 'hình ảnh' || t === 'image' || ar.includes('hình ảnh') || ar.includes('add image');
            });
            if (imgBtn) { imgBtn.click(); return 'CLICKED_IMG'; }
            return 'NO_IMG_BTN';
        })()''')
        await asyncio.sleep(1.8)

        # 3. Tìm nodeId của input[type="file"] và upload ảnh trực tiếp qua CDP DOM.setFileInputFiles
        node_id = None
        for _ in range(10):
            doc = await client.call("DOM.getDocument", {"depth": -1, "pierce": True})
            root_id = (doc.get("root") or {}).get("nodeId")
            if root_id:
                for sel in [
                    'ytd-backstage-post-dialog-renderer input[type="file"]',
                    'input[type="file"][accept*="image"]',
                    'input[type="file"]',
                ]:
                    q = await client.call("DOM.querySelector", {"nodeId": root_id, "selector": sel})
                    if q.get("nodeId"):
                        node_id = q["nodeId"]
                        break
            if node_id:
                break
            await asyncio.sleep(1.0)

        if not node_id:
            return {"success": False, "post_url": comm_url, "error": "Không tìm thấy thẻ input[type='file'] trên YouTube Tab Cộng đồng."}

        abs_imgs = [os.path.abspath(p) for p in (image_paths or []) if p and os.path.exists(p)][:5]
        await client.call("DOM.setFileInputFiles", {
            "nodeId": node_id,
            "files": abs_imgs,
        })
        log(f"  ✓ Đã nạp {len(abs_imgs)} ảnh vào YouTube Cộng đồng! Đang chờ hiển thị preview...")
        await asyncio.sleep(5.0 + min(4.0, len(abs_imgs) * 0.8))

        # 4. Điền caption kèm link Shopee Affiliate vào ô soạn bài
        log("  ✍️ [YouTube Community CDP] Đang điền caption kèm link Shopee Affiliate...")
        await client.eval(f'''(() => {{
            const box = document.querySelector('ytd-backstage-post-dialog-renderer #contenteditable-root, #contenteditable-root[contenteditable="true"]');
            if (!box) return 'NO_BOX';
            box.focus();
            document.execCommand('selectAll', false, null);
            document.execCommand('insertText', false, {json.dumps(caption_with_link)});
            box.dispatchEvent(new InputEvent('input', {{ bubbles: true, inputType: 'insertText', data: {json.dumps(caption_with_link)} }}));
            return 'FILLED';
        }})()''')
        await asyncio.sleep(1.5)

        # 5. Bấm nút Đăng / Post (KHÔNG đóng tab sau khi bấm!)
        clicked_post = await client.eval('''(() => {
            const dlg = document.querySelector('ytd-backstage-post-dialog-renderer') || document;
            const btns = Array.from(dlg.querySelectorAll('#submit-button button, button, [role="button"]'));
            const postBtn = btns.find(b => {
                const t = (b.innerText || '').trim().toLowerCase();
                const r = b.getBoundingClientRect();
                return (t === 'đăng' || t === 'post') && r.width > 0 && r.height > 0 && !b.disabled && b.getAttribute('aria-disabled') !== 'true';
            });
            if (postBtn) { postBtn.click(); return 'POSTED'; }
            return 'NO_POST_BTN';
        })()''')

        if clicked_post != "POSTED":
            return {"success": False, "post_url": comm_url, "error": "Không bấm được nút 'Đăng' trên YouTube Tab Cộng đồng (giữ nguyên tab để kiểm tra)."}

        await asyncio.sleep(5.0)
        log(f"  ✅ [YouTube Community CDP] Đã đăng bài ảnh + link affiliate lên {comm_url} (giữ nguyên tab trình duyệt)!")
        return {"success": True, "post_url": comm_url, "message": f"Đã đăng YouTube Cộng đồng thành công ({comm_url})"}


def upload_youtube_community_adspower(
    image_path: str,
    caption: str,
    adspower_id: str,
    yt_handle: str = "",
    log_cb=None,
    image_paths: Optional[List[str]] = None,
) -> Dict[str, Any]:
    log = log_cb or print
    valid_paths = [p for p in (image_paths or []) if p and os.path.exists(p)]
    if not valid_paths and image_path and os.path.exists(image_path):
        valid_paths = [image_path]
    if not valid_paths:
        return {"success": False, "error": f"Không tìm thấy file ảnh: {image_path}"}
    if not adspower_id:
        return {"success": False, "error": "Thiếu adspower_id cho YouTube Community."}

    browser_info = ensure_adspower_browser_open(adspower_id, log_cb=log)
    if not browser_info or not browser_info.get("cdp_port"):
        return {"success": False, "error": f"Không kết nối được profile AdsPower {adspower_id}."}

    cdp_port = int(browser_info["cdp_port"])
    try:
        return asyncio.run(
            asyncio.wait_for(
                _upload_youtube_community_async(
                    cdp_port=cdp_port,
                    yt_handle=yt_handle,
                    image_paths=valid_paths,
                    caption_with_link=caption,
                    log=log,
                ),
                timeout=120,
            )
        )
    except Exception as e:
        return {"success": False, "error": f"Lỗi YouTube Community AdsPower: {e}"}
