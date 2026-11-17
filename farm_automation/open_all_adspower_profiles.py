import os
import glob
import re
import time
import json
import requests
import sys

# Đảm bảo UTF-8 cho console log
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

CONFIG_KEYS_PATH = r"C:\Affiliate\adspower_api_keys.json"

INSTANCES = [
    {
        "name": "Nick 1",
        "key": "nick1",
        "data_dir": os.path.join(os.environ.get("APPDATA", ""), "adspower_global"),
        "default_port": 50325,
        "token": "5f31bfd75c998a980c2528d6bafc3b3e009acd2d0e49ebff",
        "profiles": ["k1grvlx0", "k1grxqdq"]
    },
    {
        "name": "Nick 2",
        "key": "nick2",
        "data_dir": r"C:\AdsPower_Data2",
        "default_port": 50326,
        "token": "fa2c1ec5fbbb8b06078b495894ea2ae3009b08dd19161c65",
        "profiles": ["k1gue5tx", "k1h5lkyi"]
    },
    {
        "name": "Nick 3",
        "key": "nick3",
        "data_dir": r"C:\AdsPower_Data3",
        "default_port": 50327,
        "token": "ff1fa4635419e9db247399afe3f84dbf009b470baa9cf16a",
        "profiles": ["k1gx03fs", "k1h5p0rj"]
    },
    {
        "name": "Nick 4",
        "key": "nick4",
        "data_dir": r"C:\AdsPower_Data4",
        "default_port": 50328,
        "token": "8f39c7aac00b3bb269fac6852a473fe6009b0878ea5d0f2d",
        "profiles": ["k1gudmir", "k1h5q34q"]
    },
    {
        "name": "Nick 5",
        "key": "nick5",
        "data_dir": r"C:\AdsPower_Data5",
        "default_port": 50329,
        "token": "e6c1d19d07bc7df8406c32b250185e22009b0909d3d9c34b",
        "profiles": ["k1guefcd", "k1h5r3e6"]
    },
    {
        "name": "Nick 6",
        "key": "nick6",
        "data_dir": r"C:\AdsPower_Data6",
        "default_port": 50330,
        "token": "890032ba535d05c288cc31d7ae26576f00a032a8bb90c9f6",
        "profiles": ["k1ifgwx0", "k1iha8q0"]
    },
    {
        "name": "Nick 7",
        "key": "nick7",
        "data_dir": r"C:\AdsPower_Data7",
        "default_port": 50331,
        "token": "97046c41d490f9b4db90d6dc7ad5e82100a032e8dffc0cf2",
        "profiles": ["k1ifhdty", "k1ihagir"]
    },
    {
        "name": "Nick 8",
        "key": "nick8",
        "data_dir": r"C:\AdsPower_Data8",
        "default_port": 50332,
        "token": "825bd7b6dcc64991304e2c2fd878851a00a032f0fa0ad703",
        "profiles": ["k1ifhfv3", "k1ihaygf"]
    },
    {
        "name": "Nick 9",
        "key": "nick9",
        "data_dir": r"C:\AdsPower_Data9",
        "default_port": 50333,
        "token": "b0aa8549a857e90d86166ac7450c9ef700a0331179354631",
        "profiles": ["k1ifhpyg", "k1ihd3u8"]
    },
    {
        "name": "Nick 10",
        "key": "nick10",
        "data_dir": r"C:\AdsPower_Data10",
        "default_port": 50334,
        "token": "8ac4effe0413b5f21b50e296c1c3362700a033242272e17d",
        "profiles": ["k1ifht4j", "k1ihd7pw"]
    }
]

def load_custom_keys():
    if os.path.exists(CONFIG_KEYS_PATH):
        try:
            with open(CONFIG_KEYS_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def extract_dynamic_token(inst):
    # 1. From config.json
    cfg_p = os.path.join(inst["data_dir"], "config.json")
    if os.path.exists(cfg_p):
        try:
            with open(cfg_p, "r", encoding="utf-8") as f:
                d = json.load(f)
                token = d.get("AI_AGENT_STORE_SNAPSHOT", {}).get("loginToken")
                if token and len(token) >= 32:
                    return token
        except Exception:
            pass

    # 2. From LevelDB
    ldb_dir = os.path.join(inst["data_dir"], "Local Storage", "leveldb")
    if os.path.exists(ldb_dir):
        try:
            for f in os.listdir(ldb_dir):
                if f.endswith((".ldb", ".log")):
                    fp = os.path.join(ldb_dir, f)
                    try:
                        with open(fp, "rb") as in_f:
                            raw = in_f.read()
                            m = re.findall(rb'[a-f0-9]{32}00[a-f0-9]{14}', raw)
                            if m:
                                return m[0].decode()
                    except Exception:
                        pass
        except Exception:
            pass

    return inst.get("token", "")

def get_actual_port(inst):
    # 1. Ưu tiên đọc cổng lắng nghe thực tế từ các file log gần nhất của chính instance đó
    data_dir = inst["data_dir"]
    log_files = glob.glob(os.path.join(data_dir, "cwd_global", "log", "log.*.log"))
    token = inst.get("token", "")
    pid = inst["profiles"][0] if inst.get("profiles") else None

    if log_files:
        for lf in reversed(sorted(log_files)):
            try:
                with open(lf, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
                ports = re.findall(r"\[LocalAPI\] listening port (\d+)", content)
                if ports:
                    p = int(ports[-1])
                    try:
                        r = requests.get(f"http://127.0.0.1:{p}/status", timeout=1)
                        if r.status_code == 200:
                            # Xác thực thêm xem port này có khớp đúng tài khoản không
                            if pid and token:
                                r_test = requests.get(
                                    f"http://127.0.0.1:{p}/api/v1/browser/active?user_id={pid}",
                                    headers={"login-token": token},
                                    timeout=1
                                )
                                if r_test.json().get("code") == 0:
                                    return p
                            else:
                                return p
                    except Exception:
                        pass
            except Exception:
                pass

    # 2. Quét nhanh dải cổng 50320 - 50340 để tìm đúng port tương thích của instance
    if pid and token:
        for p in range(50325, 50336):
            try:
                r_test = requests.get(
                    f"http://127.0.0.1:{p}/api/v1/browser/active?user_id={pid}",
                    headers={"login-token": token},
                    timeout=1
                )
                if r_test.json().get("code") == 0:
                    return p
            except Exception:
                pass

    # 3. Fallback thử default_port
    p = inst["default_port"]
    try:
        r = requests.get(f"http://127.0.0.1:{p}/status", timeout=1)
        if r.status_code == 200:
            return p
    except Exception:
        pass

    return inst["default_port"]

def is_instance_running(inst):
    """Kiểm tra xem app AdsPower này có đang chạy hay không (thông qua LocalAPI port)"""
    port = get_actual_port(inst)
    for _ in range(2):
        try:
            r = requests.get(f"http://127.0.0.1:{port}/status", timeout=1.5)
            if r.status_code == 200:
                return True, port
        except Exception:
            time.sleep(0.2)
    return False, port

def ensure_instance_running(inst):
    """Hàm hỗ trợ khi cần chủ động mở app (chỉ dùng cho script xếp lưới hoặc cần thiết)"""
    alive, port = is_instance_running(inst)
    if alive:
        return True, port

    name = inst["name"]
    desktop = os.path.join(os.environ.get("USERPROFILE", ""), "Desktop")
    lnk = os.path.join(desktop, f"AdsPower - {name}.lnk")
    print(f"  [+] Đang tự động khởi chạy App {name}...", end=" ", flush=True)
    if os.path.exists(lnk):
        subprocess.Popen(f'start "" "{lnk}"', shell=True)
    else:
        exe = r"C:\Program Files\AdsPower Global\AdsPower Global.exe"
        data_dir = inst["data_dir"]
        subprocess.Popen(f'start "" "{exe}" --user-data-dir="{data_dir}"', shell=True)

    for _ in range(15):
        time.sleep(1)
        alive, port = is_instance_running(inst)
        if alive:
            print("[Sẵn sàng]")
            return True, port

    print("[Không thể kết nối]")
    return False, port

def open_profile(port, profile_id, token="", api_key=""):
    url = f"http://127.0.0.1:{port}/api/v1/browser/start"
    params = {"user_id": profile_id, "open_tabs": 1}
    headers = {}
    if token:
        headers["login-token"] = token
    if api_key:
        headers["api-key"] = api_key
    try:
        r = requests.get(url, params=params, headers=headers, timeout=30)
        res = r.json()
        if res.get("code") == 0:
            return True, "Thành công"
        return False, res.get("msg", "Lỗi không xác định")
    except Exception as e:
        return False, str(e)

def open_single_instance(inst, custom_keys):
    """
    CHỈ MỞ PROFILE NẾU INSTANCE NÀY ĐANG CHẠY!
    Tuyệt đối không tự tiện khởi chạy app AdsPower mới.
    """
    name = inst["name"]
    key = inst["key"]
    profiles = inst["profiles"]
    api_key = custom_keys.get(key, "")
    token = extract_dynamic_token(inst) or inst.get("token", "")

    # Kiểm tra xem App có đang chạy không
    alive, port = is_instance_running(inst)
    if not alive:
        return name, port, [(pid, False, "App chưa chạy (Bỏ qua)") for pid in profiles], False

    res_list = []
    for pid in profiles:
        success, msg = open_profile(port, pid, token=token, api_key=api_key)
        res_list.append((pid, success, msg))
        time.sleep(0.5)
    return name, port, res_list, True

def main():
    print("=" * 70)
    print("   MỞ TẤT CẢ PROFILE TRONG CÁC APP ADSPOWER ĐANG CHẠY")
    print("   [LƯU Ý: Chỉ mở profile của những App AdsPower đang chạy sẵn]")
    print("=" * 70)
    print()

    custom_keys = load_custom_keys()

    from concurrent.futures import ThreadPoolExecutor
    total_opened = 0
    total_profiles = 0
    running_instances_count = 0
    need_api_key_list = []

    # Quét mở song song cho các app đang chạy
    with ThreadPoolExecutor(max_workers=10) as executor:
        future_map = {executor.submit(open_single_instance, inst, custom_keys): inst for inst in INSTANCES}
        
        # Thu thập kết quả theo thứ tự INSTANCES ban đầu
        instance_results = {}
        for future in future_map:
            name, port, res_list, is_running = future.result()
            instance_results[name] = (port, res_list, is_running)

    for idx, inst in enumerate(INSTANCES, start=1):
        name = inst["name"]
        port, res_list, is_running = instance_results.get(name, (inst["default_port"], [], False))
        
        if not is_running:
            print(f"[{idx:02d}/10] {name} (Port: {port}):")
            print(f"   -> ⚠️ App chưa chạy. Bỏ qua (hãy dùng nút 'Mở 10 App AdsPower' trước nếu muốn mở)")
            print()
            continue

        running_instances_count += 1
        print(f"[{idx:02d}/10] {name} (Port: {port}) - [ĐANG CHẠY]:")
        for pid, success, msg in res_list:
            total_profiles += 1
            if success:
                print(f"   -> Profile {pid}: [THÀNH CÔNG]")
                total_opened += 1
            else:
                print(f"   -> Profile {pid}: [THẤT BẠI] ({msg})")
                if "Require api-key" in msg or "mismatch" in msg:
                    need_api_key_list.append(name)
        print()

    print("=" * 70)
    if running_instances_count == 0:
        print("   ⚠️ KHÔNG CÓ APP ADSPOWER NÀO ĐANG CHẠY!")
        print("   👉 Vui lòng bấm nút '📂 Mở 10 App AdsPower' trước để mở các app.")
    else:
        print(f"   HOÀN TẤT: Đã mở thành công {total_opened}/{total_profiles} profile trong {running_instances_count} App AdsPower đang chạy!")
    print("=" * 70)

    if need_api_key_list:
        unique_needs = sorted(list(set(need_api_key_list)))
        print("\n[CHÚ Ý] Các app sau đang gặp vấn đề về xác thực API:")
        print("  -> " + ", ".join(unique_needs))
        print("Hướng dẫn xử lý:")
        print("1. Mở từng app trên -> Vào Cài đặt (Settings) -> API cục bộ (Local API).")
        print("2. Chuyển công tắc 'Bảo mật API' (API Security) sang TẮT.")
        print("   (Hoặc copy API Key điền vào file C:\\Affiliate\\adspower_api_keys.json)")

if __name__ == "__main__":
    main()
