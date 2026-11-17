"""
Script tự động đặt mức thu phóng (Browser Zoom Level) về 67% cho tất cả 20 Profile AdsPower.
- Hoạt động siêu tốc qua giao thức CDP song song.
- Sử dụng Emulation.setDeviceMetricsOverride đo base DPR và tự động cân chỉnh về đúng 67% (0.6667).
- Hoạt động 100% cho mọi tab cả Foreground lẫn Background (không phụ thuộc focus cửa sổ).
"""

import os
import sys
import json
import time
import asyncio
import urllib.request

sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
sys.path.insert(0, r"C:\Affiliate")

import requests
import websockets
from open_all_adspower_profiles import INSTANCES, load_custom_keys, get_actual_port

async def cdp_send(ws, method, params=None, msg_id=1):
    payload = {"id": msg_id, "method": method, "params": params or {}}
    await ws.send(json.dumps(payload))
    while True:
        try:
            resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=6))
            if resp.get("id") == msg_id:
                return resp.get("result", {})
        except asyncio.TimeoutError:
            return {}

async def set_exact_zoom_67(ws):
    """
    Chuẩn hóa mức thu phóng 67% cho mọi tab (Foreground hay Background):
    1. Xóa CSS zoom thừa (nếu có)
    2. Reset metrics override để đo base_dpr thực tế của browser
    3. Tính scale_needed = (2/3) / base_dpr và áp dụng qua Emulation
    """
    try:
        # 1. Reset CSS zoom
        await cdp_send(ws, "Runtime.evaluate", {
            "expression": "document.documentElement.style.zoom = ''; document.body.style.zoom = '';"
        }, msg_id=1)

        # 2. Xóa override cũ để lấy base_dpr
        await cdp_send(ws, "Emulation.clearDeviceMetricsOverride", {}, msg_id=2)
        await asyncio.sleep(0.04)

        res_base = await cdp_send(ws, "Runtime.evaluate", {"expression": "window.devicePixelRatio", "returnByValue": True}, msg_id=3)
        base_dpr = float(res_base.get("result", {}).get("value") or 1.0)
        if base_dpr <= 0:
            base_dpr = 1.0

        target_dpr = 2.0 / 3.0 # 0.6666667 (67%)
        scale_factor = target_dpr / base_dpr

        # 3. Áp dụng scale_factor
        await cdp_send(ws, "Emulation.setDeviceMetricsOverride", {
            "width": 0,
            "height": 0,
            "deviceScaleFactor": scale_factor,
            "mobile": False
        }, msg_id=4)

        # 4. Kiểm tra kết quả
        res_final = await cdp_send(ws, "Runtime.evaluate", {"expression": "window.devicePixelRatio", "returnByValue": True}, msg_id=5)
        final_dpr = float(res_final.get("result", {}).get("value") or 0.0)
        return True, final_dpr
    except Exception as e:
        return False, str(e)

async def process_profile(idx, total, inst, pid, custom_keys):
    nick = inst["name"]
    port = get_actual_port(inst)
    headers = {}
    if inst.get("token"): headers["login-token"] = inst["token"]
    if inst["key"] in custom_keys: headers["api-key"] = custom_keys[inst["key"]]

    loop = asyncio.get_running_loop()
    tag = f"[{idx+1:02d}/{total:02d}][{nick} - {pid}]"

    try:
        def _check():
            r = requests.get(f"http://127.0.0.1:{port}/api/v1/browser/active?user_id={pid}", headers=headers, timeout=2.5)
            return r.json()
        d_act = await loop.run_in_executor(None, _check)
        dport = d_act.get("data", {}).get("debug_port")
        if not dport:
            print(f"⚠️ {tag} Profile chưa được mở.")
            return False

        def _get_tabs():
            with urllib.request.urlopen(f"http://127.0.0.1:{dport}/json", timeout=2.5) as resp:
                return json.loads(resp.read().decode('utf-8'))
        tabs = await loop.run_in_executor(None, _get_tabs)
        pages = [t for t in tabs if t.get('type') == 'page']
        if not pages:
            print(f"⚠️ {tag} Không có tab nào.")
            return False

        for p in pages:
            ws_url = p.get('webSocketDebuggerUrl')
            if ws_url:
                async with websockets.connect(ws_url, max_size=2**24) as ws:
                    ok, val = await set_exact_zoom_67(ws)
                    if ok:
                        pct = round(val * 100)
                        print(f"✅ {tag} Đã đưa Zoom về chuẩn {pct}% (dpr: {val:.4f}) | Tab: {p.get('title', '')[:25]}")
                    else:
                        print(f"❌ {tag} Lỗi: {val}")
        return True
    except Exception as e:
        print(f"❌ {tag} Ngoại lệ: {e}")
        return False

async def main():
    custom_keys = load_custom_keys()
    target_list = []
    for inst in INSTANCES:
        for pid in inst["profiles"]:
            target_list.append((inst, pid))

    total = len(target_list)
    print("=" * 65)
    print(f"🔍 BẮT ĐẦU ĐẶT MỨC THU PHÓNG (ZOOM 67%) CHO {total} PROFILE ADSPOWER")
    print("=" * 65)

    tasks = [
        process_profile(idx, total, inst, pid, custom_keys)
        for idx, (inst, pid) in enumerate(target_list)
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    success = sum(1 for r in results if r is True)
    print("=" * 65)
    print(f"🏁 ĐÃ HOÀN TẤT ĐẶT ZOOM 67%: {success}/{total} PROFILE THÀNH CÔNG.")
    print("=" * 65)

if __name__ == '__main__':
    asyncio.run(main())
