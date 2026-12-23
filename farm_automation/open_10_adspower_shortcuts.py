# -*- coding: utf-8 -*-
"""
open_10_adspower_shortcuts.py
Tự động mở đầy đủ 10 App AdsPower (Nick 1 -> Nick 10) trực tiếp lên màn hình tương tác của người dùng.
Hỗ trợ đa nền tảng: macOS (Apple Silicon M1/M2/M3 / Intel) và Windows.
- macOS: Mở lần lượt 10 shortcut app trên Desktop (~/Desktop/AdsPower 1.app -> 10.app),
         shell script hoặc lệnh open AdsPower Global với user-data-dir riêng biệt.
- Windows: Sử dụng Task Scheduler Interactive (/IT) hoặc Desktop shortcuts.
"""

import os
import sys
import time
import re
import subprocess
import requests

# Đảm bảo UTF-8 cho console log
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

AFFILIATE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if AFFILIATE_ROOT not in sys.path:
    sys.path.insert(0, AFFILIATE_ROOT)

farm_dir = os.path.join(AFFILIATE_ROOT, "post1", "farm_automation")
if os.path.exists(farm_dir) and farm_dir not in sys.path:
    sys.path.insert(0, farm_dir)

try:
    from open_all_adspower_profiles import INSTANCES, get_actual_port, is_instance_running
except Exception:
    INSTANCES = []
    def get_actual_port(inst):
        return inst.get("default_port", 50325)
    def is_instance_running(inst):
        return False, 0

# Khởi tạo Windows user32 nếu đang chạy trên Windows
user32 = None
if IS_WIN:
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        h_winsta = user32.OpenWindowStationW("WinSta0", False, 0x037F)
        if h_winsta:
            user32.SetProcessWindowStation(h_winsta)
        h_desk = user32.OpenDesktopW("default", 0, False, 0x01FF)
        if h_desk:
            user32.SetThreadDesktop(h_desk)
    except Exception:
        user32 = None


# ==============================================================================
# HÀM DÀNH CHO MACOS (DARWIN)
# ==============================================================================

def get_mac_running_instances():
    """
    Trả về tập hợp các chỉ số nick (1..N) hiện đang chạy trên macOS
    bằng cách quét danh sách tiến trình ps -ef tìm tham số --user-data-dir
    """
    max_nicks = max(12, len(INSTANCES))
    running_set = set()
    try:
        res = subprocess.run(["ps", "-ef"], capture_output=True, text=True, errors="ignore")
        output = res.stdout
        for line in output.splitlines():
            if "AdsPower Global" in line and "--user-data-dir=" in line:
                for idx in range(1, max_nicks + 1):
                    target = "adspower_global" if idx == 1 else f"adspower_global_{idx}"
                    if target in line:
                        if idx == 1:
                            if re.search(r"adspower_global(?![0-9_])", line):
                                running_set.add(idx)
                        else:
                            running_set.add(idx)
    except Exception:
        pass
    return running_set


def launch_mac_adspower_shortcut(idx):
    """
    Khởi chạy app shortcut AdsPower `idx` trên macOS.
    Ưu tiên 1: Shortcut App trên Desktop: ~/Desktop/AdsPower {idx}.app
    Ưu tiên 2: Shell script: ~/post1/adspower/open_adspower_account{idx}.sh
    Ưu tiên 3: Lệnh open -n -a "AdsPower Global" --args --user-data-dir=...
    """
    home = os.path.expanduser("~")
    desktop_app = os.path.join(home, "Desktop", f"AdsPower {idx}.app")
    
    data_dir_name = "adspower_global" if idx == 1 else f"adspower_global_{idx}"
    data_dir = os.path.join(home, "Library", "Application Support", data_dir_name)
    
    # 1. Thử mở Desktop App Shortcut (.app)
    if os.path.exists(desktop_app):
        try:
            subprocess.Popen(["open", desktop_app])
            return True, f"Desktop Shortcut: AdsPower {idx}.app"
        except Exception:
            pass

    # 2. Thử chạy shell script
    sh_candidates = [
        os.path.join(home, "post1", "adspower", f"open_adspower_account{idx}.sh"),
        os.path.join(AFFILIATE_ROOT, "post1", "adspower", f"open_adspower_account{idx}.sh"),
    ]
    for sh_p in sh_candidates:
        if os.path.exists(sh_p):
            try:
                subprocess.Popen(["bash", sh_p])
                return True, f"Shell Script: {os.path.basename(sh_p)}"
            except Exception:
                pass

    # 3. Lệnh open trực tiếp AdsPower Global với --user-data-dir
    try:
        subprocess.Popen([
            "open", "-n", "-a", "AdsPower Global",
            "--args", f"--user-data-dir={data_dir}"
        ])
        return True, f"AdsPower Global ({data_dir_name})"
    except Exception as e:
        return False, str(e)


def bring_all_adspower_windows_to_front_mac():
    """Kích hoạt và đưa các cửa sổ AdsPower Global lên trước màn hình tương tác"""
    try:
        script = '''
        tell application "System Events"
            set procList to every process whose name contains "AdsPower"
            repeat with p in procList
                try
                    set frontmost of p to true
                end try
            end repeat
        end tell
        tell application "AdsPower Global" to activate
        '''
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=5)
    except Exception:
        pass


# ==============================================================================
# HÀM DÀNH CHO WINDOWS (WIN32)
# ==============================================================================

def ensure_win_desktop_shortcuts():
    """Đảm bảo đủ shortcut AdsPower - Nick 1..N (.lnk) trên Desktop Windows."""
    if not IS_WIN:
        return
    try:
        desktop = os.path.join(os.environ.get("USERPROFILE", ""), "Desktop")
        exe_path = r"C:\Program Files\AdsPower Global\AdsPower Global.exe"
        if not desktop or not os.path.exists(exe_path):
            return
        missing = []
        for idx, inst in enumerate(INSTANCES, start=1):
            name = inst.get("name", f"Nick {idx}")
            data_dir = inst.get("data_dir", "")
            lnk_path = os.path.join(desktop, f"AdsPower - {name}.lnk")
            if not os.path.exists(lnk_path) and data_dir:
                os.makedirs(data_dir, exist_ok=True)
                missing.append((lnk_path, data_dir, name))
        if not missing:
            return
        ps_cmds = [
            "$ws = New-Object -ComObject WScript.Shell;",
            f"$exe = '{exe_path}';",
        ]
        for lnk_path, data_dir, name in missing:
            lnk_esc = lnk_path.replace("'", "''")
            dir_esc = data_dir.replace("'", "''")
            args_str = "" if name == "Nick 1" else f'--user-data-dir="{dir_esc}"'
            args_esc = args_str.replace("'", "''")
            ps_cmds.append(
                f"$s = $ws.CreateShortcut('{lnk_esc}'); $s.TargetPath = $exe; $s.Arguments = '{args_esc}'; "
                f"$s.WorkingDirectory = 'C:\\Program Files\\AdsPower Global'; $s.IconLocation = $exe + ',0'; $s.Save();"
            )
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", " ".join(ps_cmds)], capture_output=True, timeout=15)
    except Exception:
        pass


def create_and_run_interactive_launcher_win():
    """Tạo file batch và chạy qua schtasks /it để hiển thị toàn bộ GUI lên màn hình Windows"""
    ensure_win_desktop_shortcuts()
    total_nicks = len(INSTANCES)
    bat_path = os.path.join(AFFILIATE_ROOT, "launch_10_interactive.bat")
    bat_lines = [
        "@echo off",
        "chcp 65001 >nul",
        'cd /d "C:\\Program Files\\AdsPower Global"',
        "echo ===================================================",
        f"echo   KHOI CHAY {total_nicks} APP ADSPOWER TREN INTERACTIVE DESKTOP",
        "echo ===================================================",
    ]
    for idx, inst in enumerate(INSTANCES, start=1):
        name = inst.get("name", f"Nick {idx}")
        data_dir = inst.get("data_dir", "")
        bat_lines.append(f"echo [{idx:02d}/{total_nicks}] Dang mo AdsPower - {name}...")
        if data_dir and name != "Nick 1":
            bat_lines.append(f'start "" "AdsPower Global.exe" --user-data-dir="{data_dir}"')
        else:
            bat_lines.append('start "" "AdsPower Global.exe"')
        if idx < len(INSTANCES):
            bat_lines.append("ping -n 3 127.0.0.1 >nul")
            
    bat_lines.append("echo Hoan tat lenh khoi chay 10 app AdsPower.")
    with open(bat_path, "w", encoding="utf-8") as f:
        f.write("\n".join(bat_lines))
        
    task_name = "Affiliate_Launch_AdsPower"
    cmd_create = f'schtasks /create /tn "{task_name}" /tr "cmd.exe /c \"{bat_path}\"" /sc once /st 23:59 /ru ADMIN /it /f'
    subprocess.run(cmd_create, shell=True, capture_output=True)
    cmd_run = f'schtasks /run /tn "{task_name}"'
    subprocess.run(cmd_run, shell=True, capture_output=True)
    time.sleep(1.5)
    subprocess.run(f'schtasks /delete /tn "{task_name}" /f', shell=True, capture_output=True)


def bring_all_adspower_windows_to_front_win():
    """Tìm tất cả các cửa sổ AdsPower trên Desktop chính Windows và restore để nổi lên màn hình"""
    if not user32:
        return 0
    windows = []
    hwnd = 0
    while True:
        hwnd = user32.FindWindowExW(0, hwnd, None, None)
        if not hwnd:
            break
        cls_buff = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buff, 256)
        if cls_buff.value == "Chrome_WidgetWin_1":
            length = user32.GetWindowTextLengthW(hwnd)
            title_buff = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title_buff, length + 1)
            if "AdsPower" in title_buff.value:
                vis = user32.IsWindowVisible(hwnd)
                rect = wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                windows.append((hwnd, vis, (rect.left, rect.top, rect.right, rect.bottom), title_buff.value))
                
    for w in windows:
        user32.ShowWindow(w[0], 9)  # SW_RESTORE
        user32.ShowWindow(w[0], 5)  # SW_SHOW
        user32.BringWindowToTop(w[0])
    return len(windows)


# ==============================================================================
# HÀM CHÍNH (MAIN)
# ==============================================================================

def main():
    platform_name = "macOS (Apple Silicon / Intel)" if IS_MAC else "Windows"
    print("=" * 70)
    print("   🚀 BẮT ĐẦU MỞ ĐẦY ĐỦ 10 APP SHORTCUT ADSPOWER (NICK 1 -> NICK 10)")
    print(f"   [Nền tảng: {platform_name}]")
    print("   [LƯU Ý: Chức năng này CHỈ mở ứng dụng AdsPower, KHÔNG mở profile]")
    print("=" * 70)
    print()

    if IS_MAC:
        total_nicks = max(12, len(INSTANCES))
        # 1. Kiểm tra trạng thái hiện tại của các Nick trên macOS
        running_nicks = get_mac_running_instances()
        print(f"📊 Trạng thái ban đầu: {len(running_nicks)}/{total_nicks} App AdsPower đang chạy.")
        print()

        # 2. Lần lượt mở những app chưa chạy
        opened_new = 0
        for idx in range(1, total_nicks + 1):
            nick_name = f"Nick {idx}"
            if idx in running_nicks:
                print(f"  [{idx:02d}/{total_nicks}] {nick_name}: ℹ️ [ĐÃ CHẠY SẴN] (Bỏ qua)")
            else:
                print(f"  [{idx:02d}/{total_nicks}] {nick_name}: 🚀 Đang khởi chạy...", end=" ", flush=True)
                ok, via = launch_mac_adspower_shortcut(idx)
                if ok:
                    print(f"✅ [ĐÃ GỬI LỆNH MỞ] ({via})")
                    opened_new += 1
                else:
                    print(f"⚠️ [LỖI] ({via})")
                # Giãn cách 1.5s giữa các app để hệ thống phân bổ RAM/Port mượt mà
                time.sleep(1.5)

        print()
        if opened_new > 0:
            print(f"⏳ Đã gửi lệnh mở {opened_new} App mới. Đang chờ hệ thống đồng bộ cửa sổ...")
            time.sleep(3.0)
        else:
            print(f"ℹ️ Toàn bộ {total_nicks} App đã được mở từ trước.")

        # 3. Kích hoạt đưa cửa sổ lên màn hình chính
        bring_all_adspower_windows_to_front_mac()

        # 4. Kiểm tra tổng kết trạng thái sau khi mở
        final_running = get_mac_running_instances()
        print()
        print(f"--- DANH SÁCH CHI TIẾT {total_nicks} APP ADSPOWER TRÊN MAC ---")
        for idx in range(1, total_nicks + 1):
            nick_name = f"Nick {idx}"
            if idx in final_running:
                # Đọc LocalAPI port nếu có
                port_str = ""
                if idx <= len(INSTANCES):
                    try:
                        p = get_actual_port(INSTANCES[idx - 1])
                        port_str = f" | LocalAPI Port: {p}"
                    except Exception:
                        pass
                print(f"  [{idx:02d}/{total_nicks}] {nick_name}: ✅ [ĐANG CHẠY & SẴN SÀNG]{port_str}")
            else:
                print(f"  [{idx:02d}/{total_nicks}] {nick_name}: ⏳ [ĐANG KHỞI ĐỘNG]")

        print()
        print("=" * 70)
        print(f"   🎉 HOÀN TẤT: Hiện có {len(final_running)}/{total_nicks} App AdsPower đang hoạt động trên macOS!")
        print("   👉 Bạn có thể tương tác trực tiếp với các cửa sổ AdsPower trên màn hình.")
        print("   👉 Để mở các profile trình duyệt nuôi kênh, bấm nút '🌐 Mở Tất Cả Profile'.")
        print("=" * 70)

    else:
        # Logic Windows
        ensure_win_desktop_shortcuts()
        all_ready = True
        for inst in INSTANCES:
            running, _ = is_instance_running(inst)
            if not running:
                all_ready = False
                break

        if not all_ready:
            print("📢 Đang gửi lệnh khởi chạy tương tác 10 App AdsPower vào Desktop người dùng...")
            create_and_run_interactive_launcher_win()
        else:
            print("ℹ️ Toàn bộ 10 App AdsPower đã chạy sẵn, đang kiểm tra và đưa cửa sổ lên màn hình...")

        print("⏳ Đang theo dõi tiến trình khởi động và đồng bộ cửa sổ lên màn hình...")
        start_time = time.time()
        last_reported = -1
        while time.time() - start_time < 35:
            ready_count = 0
            for inst in INSTANCES:
                running, _ = is_instance_running(inst)
                if running:
                    ready_count += 1
            win_count = bring_all_adspower_windows_to_front_win()
            if ready_count != last_reported:
                elapsed = int(time.time() - start_time)
                print(f"[{elapsed:02d}s] LocalAPI sẵn sàng: {ready_count}/10 | Cửa sổ AdsPower hiển thị: {win_count}")
                last_reported = ready_count
            if ready_count == len(INSTANCES) and win_count >= len(INSTANCES):
                break
            time.sleep(2.0)

        print()
        print("--- KIỂM TRA CHI TIẾT 10 APP ADSPOWER TRÊN MÀN HÌNH ---")
        final_count = 0
        for idx, inst in enumerate(INSTANCES, start=1):
            name = inst.get("name", f"Nick {idx}")
            running, port = is_instance_running(inst)
            if running:
                print(f"  [{idx:02d}/10] {name} -> LocalAPI Port {port}: ✅ [SẴN SÀNG & HIỂN THỊ CỬA SỔ]")
                final_count += 1
            else:
                print(f"  [{idx:02d}/10] {name} -> LocalAPI Port {port}: ⚠️ [CHƯA KẾT NỐI ĐƯỢC]")

        final_wins = bring_all_adspower_windows_to_front_win()
        print()
        print("=" * 70)
        print(f"   🎉 HOÀN TẤT: Đã mở {final_count}/{len(INSTANCES)} App AdsPower với {final_wins} cửa sổ trên màn hình!")
        print("   👉 Bạn có thể tương tác trực tiếp với các cửa sổ AdsPower trên màn hình.")
        print("   👉 Để mở các profile trình duyệt nuôi kênh, bấm nút '🌐 Mở Tất Cả Profile'.")
        print("=" * 70)


if __name__ == "__main__":
    main()
