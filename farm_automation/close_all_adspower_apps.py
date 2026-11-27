# -*- coding: utf-8 -*-
"""
close_all_adspower_apps.py
Đóng sạch sẽ toàn bộ 10 App AdsPower Global và tất cả các profile trình duyệt (SunBrowser) đang mở.
"""

import os
import sys
import time
import subprocess
import requests
from concurrent.futures import ThreadPoolExecutor

# Đảm bảo UTF-8 cho console log
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

AFFILIATE_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if AFFILIATE_ROOT not in sys.path:
    sys.path.insert(0, AFFILIATE_ROOT)

try:
    from open_all_adspower_profiles import INSTANCES, get_actual_port, load_custom_keys
except ImportError:
    INSTANCES = []
    get_actual_port = lambda inst: inst.get("default_port", 50325)
    load_custom_keys = lambda: {}

def stop_single_profile(inst, pid, custom_keys):
    port = get_actual_port(inst)
    headers = {}
    if inst.get("token"):
        headers["login-token"] = inst["token"]
    if inst.get("key") in custom_keys:
        headers["api-key"] = custom_keys[inst["key"]]
    try:
        r = requests.get(f"http://127.0.0.1:{port}/api/v1/browser/stop?user_id={pid}", headers=headers, timeout=1.0).json()
        if r.get("code") == 0:
            return 1
    except Exception:
        pass
    return 0

def close_all():
    print("=" * 70)
    print("   🛑 BẮT ĐẦU ĐÓNG TẤT CẢ APP ADSPOWER & TOÀN BỘ PROFILE TRÌNH DUYỆT")
    print("=" * 70)
    print()

    # Bước 1: Thử đóng nhẹ nhàng qua Local API trước (chạy song song cho nhanh)
    print("1️⃣ [Bước 1/3] Đang gửi lệnh đóng trình duyệt qua LocalAPI...")
    custom_keys = load_custom_keys()
    tasks = []
    for inst in INSTANCES:
        for pid in inst.get("profiles", []):
            tasks.append((inst, pid))
            
    api_closed = 0
    with ThreadPoolExecutor(max_workers=20) as executor:
        futures = [executor.submit(stop_single_profile, inst, pid, custom_keys) for inst, pid in tasks]
        for f in futures:
            api_closed += f.result()
            
    print(f"   👉 Đã gửi lệnh đóng {api_closed} profile qua Local API.")
    time.sleep(0.5)

    # Bước 2: Force kill SunBrowser (đảm bảo không còn tab ẩn hoặc trình duyệt treo)
    print("2️⃣ [Bước 2/3] Dọn dẹp triệt để tất cả tiến trình trình duyệt SunBrowser...")
    try:
        if sys.platform == "darwin":
            subprocess.run(["pkill", "-9", "-f", "SunBrowser"], capture_output=True)
            print("   ✅ Đã đóng toàn bộ trình duyệt SunBrowser.")
        else:
            res_browser = subprocess.run('taskkill /F /IM "SunBrowser.exe" /T', shell=True, capture_output=True, text=True)
            if "SUCCESS" in res_browser.stdout or "thành công" in res_browser.stdout.lower():
                print("   ✅ Đã đóng toàn bộ trình duyệt SunBrowser.")
            else:
                print("   ℹ️ Không có trình duyệt SunBrowser nào đang chạy.")
    except Exception as e:
        print(f"   ⚠️ Lỗi đóng SunBrowser: {e}")

    # Bước 3: Force kill AdsPower Global (đóng sạch tất cả 10 App AdsPower)
    print("3️⃣ [Bước 3/3] Đóng toàn bộ các App AdsPower Global...")
    try:
        if sys.platform == "darwin":
            subprocess.run(["pkill", "-9", "-f", "AdsPower"], capture_output=True)
            subprocess.run(["pkill", "-9", "-f", "adspower_global"], capture_output=True)
            print("   ✅ Đã đóng toàn bộ 10 App AdsPower Global.")
        else:
            res_adspower = subprocess.run('taskkill /F /IM "AdsPower Global.exe" /T', shell=True, capture_output=True, text=True)
            if "SUCCESS" in res_adspower.stdout or "thành công" in res_adspower.stdout.lower():
                print("   ✅ Đã đóng toàn bộ 10 App AdsPower Global.")
            else:
                print("   ℹ️ Không có App AdsPower Global nào đang chạy.")
    except Exception as e:
        print(f"   ⚠️ Lỗi đóng AdsPower: {e}")

    time.sleep(1.0)
    print()
    print("=" * 70)
    print("   🎉 HOÀN TẤT: ĐÃ ĐÓNG SẠCH SẼ TẤT CẢ APP ADSPOWER & PROFILE TRÌNH DUYỆT!")
    print("   👉 Bây giờ bạn có thể bấm '📂 Mở 10 App AdsPower' để khởi động lại mới 100%.")
    print("=" * 70)

if __name__ == "__main__":
    close_all()
