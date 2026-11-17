import os
import sys
import json
import asyncio
import argparse

sys.path.insert(0, r"C:\Affiliate")
import requests
import websockets
from open_all_adspower_profiles import INSTANCES, load_custom_keys, get_actual_port

async def get_active_debug_port(inst, profile_id, custom_keys):
    """Lấy debug_port nếu profile đang Active, nếu chưa thì kích hoạt mở profile."""
    port = get_actual_port(inst)
    headers = {}
    if inst.get("token"):
        headers["login-token"] = inst["token"]
    if inst["key"] in custom_keys:
        headers["api-key"] = custom_keys[inst["key"]]

    loop = asyncio.get_running_loop()

    # 1. Kiểm tra trạng thái Active
    try:
        def _check():
            r = requests.get(
                f"http://127.0.0.1:{port}/api/v1/browser/active?user_id={profile_id}",
                headers=headers,
                timeout=3
            )
            return r.json()

        d_act = await loop.run_in_executor(None, _check)
        if d_act.get("data", {}).get("status") == "Active":
            return d_act["data"].get("debug_port")
    except Exception:
        pass

    # 2. Nếu chưa mở thì khởi động
    try:
        def _start():
            r = requests.get(
                f"http://127.0.0.1:{port}/api/v1/browser/start?user_id={profile_id}&open_tabs=1",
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

async def reset_to_single_blank_tab(idx, inst, profile_id, custom_keys):
    """Mở đúng 1 tab trống (Thẻ mới chrome://newtab) và đóng sạch toàn bộ các tab còn lại."""
    nick_name = inst["name"]
    loop = asyncio.get_running_loop()

    debug_port = await get_active_debug_port(inst, profile_id, custom_keys)
    if not debug_port:
        print(f"  [{idx+1:02d}/20] {nick_name} ({profile_id}) -> [BỎ QUA] Profile chưa khởi động")
        return False

    try:
        def _get_tabs():
            r = requests.get(f"http://127.0.0.1:{debug_port}/json", timeout=3)
            return r.json()

        tabs = await loop.run_in_executor(None, _get_tabs)
        page_tabs = [t for t in tabs if t.get('type') == 'page']

        if not page_tabs:
            # Tạo 1 tab mới nếu chưa có tab page nào
            def _create_new():
                try:
                    r_new = requests.put(f"http://127.0.0.1:{debug_port}/json/new", timeout=3)
                    return r_new.json()
                except Exception:
                    return None
            new_tab_obj = await loop.run_in_executor(None, _create_new)
            if new_tab_obj:
                page_tabs = [new_tab_obj]

        if page_tabs:
            main_tab = page_tabs[0]
            main_id = main_tab.get('id')
            main_ws = main_tab.get('webSocketDebuggerUrl')

            # 1. Đóng sạch toàn bộ các tab còn lại
            if len(page_tabs) > 1:
                def _close_others():
                    for ot in page_tabs[1:]:
                        ot_id = ot.get('id')
                        if ot_id:
                            try:
                                requests.put(f"http://127.0.0.1:{debug_port}/json/close/{ot_id}", timeout=2)
                            except Exception:
                                try:
                                    requests.get(f"http://127.0.0.1:{debug_port}/json/close/{ot_id}", timeout=2)
                                except Exception:
                                    pass
                await loop.run_in_executor(None, _close_others)

            # 2. Điều hướng tab chính về 'chrome://newtab/' (Thẻ mới trống)
            nav_ok = False
            if main_ws:
                try:
                    async with websockets.connect(main_ws, max_size=2**24, open_timeout=3) as ws:
                        await ws.send(json.dumps({
                            'id': 1,
                            'method': 'Page.navigate',
                            'params': {'url': 'chrome://newtab/'}
                        }))
                        try:
                            await asyncio.wait_for(ws.recv(), timeout=1.5)
                        except Exception:
                            pass
                        nav_ok = True
                except Exception:
                    pass

            if not nav_ok:
                # Fallback qua /json/new rồi đóng tab cũ
                def _fallback_newtab():
                    try:
                        r_n = requests.put(f"http://127.0.0.1:{debug_port}/json/new", timeout=3)
                        n_id = r_n.json().get('id')
                        if n_id and main_id:
                            requests.put(f"http://127.0.0.1:{debug_port}/json/close/{main_id}", timeout=2)
                    except Exception:
                        pass
                await loop.run_in_executor(None, _fallback_newtab)

            # 3. Kích hoạt / Focus tab trống đó
            if main_id:
                try:
                    def _activate():
                        try:
                            requests.put(f"http://127.0.0.1:{debug_port}/json/activate/{main_id}", timeout=2)
                        except Exception:
                            requests.get(f"http://127.0.0.1:{debug_port}/json/activate/{main_id}", timeout=2)
                    await loop.run_in_executor(None, _activate)
                except Exception:
                    pass

            print(f"  [{idx+1:02d}/20] {nick_name} ({profile_id}) -> Đã mở 1 Thẻ mới trống & Đóng sạch tab cũ [OK]")
            return True
        else:
            print(f"  [{idx+1:02d}/20] {nick_name} ({profile_id}) -> Không tìm thấy tab hợp lệ")
            return False

    except Exception as e:
        print(f"  [{idx+1:02d}/20] {nick_name} ({profile_id}) -> Lỗi: {e}")
        return False

async def main():
    parser = argparse.ArgumentParser(description="Mở đúng 1 tab trống (Thẻ mới) và đóng sạch các tab khác trên 20 profile AdsPower")
    parser.add_argument("--nicks", nargs="*", default=None, help="Chỉ định danh sách nick")
    parser.add_argument("--profiles", nargs="*", default=None, help="Chỉ định danh sách profile id")
    args = parser.parse_args()

    print("=" * 70)
    print("   DỌN DẸP TAB TRÌNH DUYỆT ADSPOWER (20 PROFILE)")
    print("   -> Hành động: Mở 1 tab trống (Thẻ mới) & Tắt toàn bộ tab còn lại")
    print("=" * 70)

    custom_keys = load_custom_keys()

    tasks = []
    idx = 0
    for inst in INSTANCES:
        if args.nicks and inst["key"] not in args.nicks:
            continue
        for pid in inst["profiles"]:
            if args.profiles and pid not in args.profiles:
                continue
            tasks.append(reset_to_single_blank_tab(idx, inst, pid, custom_keys))
            idx += 1

    total_tasks = len(tasks)
    results = await asyncio.gather(*tasks)
    success_count = sum(1 for r in results if r)

    print("\n" + "=" * 70)
    print(f"   HOÀN TẤT: Đã dọn dẹp và mở 1 tab trống thành công trên {success_count}/{total_tasks} profile!")
    print("=" * 70)

if __name__ == "__main__":
    asyncio.run(main())
