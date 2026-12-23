# -*- coding: utf-8 -*-
"""
Shopee Video iOS Uploader via macOS iPhone Mirroring (Phản chiếu iPhone).
Sử dụng Apple Vision OCR + Quartz CGEvent + AirDrop để tự động đẩy video sang iPhone, điền mô tả/hashtag và đăng lên Shopee Video.
"""

import os
import re
import sys
import json
import time
import base64
import subprocess
import unicodedata
from typing import Optional, List, Dict, Any, Callable

try:
    from hashtag_utils import build_clean_hashtags_string, sanitize_caption_hashtags
except ImportError:
    try:
        from .hashtag_utils import build_clean_hashtags_string, sanitize_caption_hashtags
    except ImportError:
        def sanitize_caption_hashtags(text: str) -> str:
            return text or ""
        def build_clean_hashtags_string(tags, max_tags=None) -> str:
            return ""

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BIN_DIR = os.path.join(BASE_DIR, "bin")
HELPER_SWIFT = os.path.join(BIN_DIR, "iphone_vision_helper.swift")
HELPER_BIN = os.path.join(BIN_DIR, "iphone_vision_helper")
SCRATCH_OCR_IMG = os.path.join(BASE_DIR, "scratch", "shopee_ios_ocr.png")

TELEX_MAP = {
    "á": "as", "à": "af", "ả": "ar", "ã": "ax", "ạ": "aj",
    "ă": "aw", "ắ": "aws", "ằ": "awf", "ẳ": "awr", "ẵ": "awx", "ặ": "awj",
    "â": "aa", "ấ": "aas", "ầ": "aaf", "ẩ": "aar", "ẫ": "aax", "ậ": "aaj",
    "đ": "dd",
    "é": "es", "è": "ef", "ẻ": "er", "ẽ": "ex", "ẹ": "ej",
    "ê": "ee", "ế": "ees", "ề": "eef", "ể": "eer", "ễ": "eex", "ệ": "eej",
    "í": "is", "ì": "if", "ỉ": "ir", "ĩ": "ix", "ị": "ij",
    "ó": "os", "ò": "of", "ỏ": "or", "õ": "ox", "ọ": "oj",
    "ô": "oo", "ố": "oos", "ồ": "oof", "ổ": "oor", "ỗ": "oox", "ộ": "ooj",
    "ơ": "ow", "ớ": "ows", "ờ": "owf", "ở": "owr", "ỡ": "owx", "ợ": "owj",
    "ú": "us", "ù": "uf", "ủ": "ur", "ũ": "ux", "ụ": "uj",
    "ư": "uw", "ứ": "uws", "ừ": "uwf", "ử": "uwr", "ữ": "uwx", "ự": "uwj",
    "ý": "ys", "ỳ": "yf", "ỷ": "yr", "ỹ": "yx", "ỵ": "yj",
}


class ShopeeIosCancelled(Exception):
    pass


def unicode_to_telex(text: str) -> str:
    """Chuyển chuỗi tiếng Việt Unicode thành chuỗi phím Telex ASCII để gõ qua CGEvent vào iPhone Mirroring."""
    if not text:
        return ""
    norm = unicodedata.normalize("NFC", text)
    out = []
    for ch in norm:
        low = ch.lower()
        if low in TELEX_MAP:
            telex = TELEX_MAP[low]
            if ch.isupper():
                telex = telex[0].upper() + telex[1:]
            out.append(telex)
        else:
            out.append(ch)
    return "".join(out)


def _ensure_helper_binary() -> str:
    os.makedirs(BIN_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(SCRATCH_OCR_IMG), exist_ok=True)
    need_build = not os.path.exists(HELPER_BIN)
    if not need_build and os.path.exists(HELPER_SWIFT):
        if os.path.getmtime(HELPER_SWIFT) > os.path.getmtime(HELPER_BIN):
            need_build = True
    if need_build:
        res = subprocess.run(
            ["swiftc", "-O", HELPER_SWIFT, "-o", HELPER_BIN],
            capture_output=True, text=True, timeout=60
        )
        if res.returncode != 0:
            raise RuntimeError(f"Lỗi biên dịch iphone_vision_helper: {res.stderr.strip()}")
    return HELPER_BIN


def _run_helper(*args: str, timeout: int = 45, cancel_check: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
    if cancel_check and cancel_check():
        raise ShopeeIosCancelled("Đã hủy theo yêu cầu người dùng.")
    bin_path = _ensure_helper_binary()
    proc = subprocess.Popen([bin_path, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    start = time.time()
    while proc.poll() is None:
        if cancel_check and cancel_check():
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
            raise ShopeeIosCancelled("Đã hủy theo yêu cầu người dùng.")
        if time.time() - start > timeout:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
            return {"success": False, "error": f"Helper '{args[0] if args else ''}' timeout sau {timeout}s"}
        time.sleep(0.2)
    out, err = proc.communicate()
    raw = (out or "").strip()
    if raw:
        try:
            return json.loads(raw.splitlines()[-1])
        except Exception:
            pass
    return {"success": False, "error": (err or "").strip() or raw or f"Helper exit {proc.returncode}"}


def check_iphone_mirroring_status() -> Dict[str, Any]:
    if sys.platform != "darwin":
        return {"online": False, "error": "Chỉ hỗ trợ trên macOS"}
    res = _run_helper("window", timeout=15)
    if res.get("success"):
        return {"online": True, "window": res.get("window")}
    return {"online": False, "error": res.get("error", "Chưa mở Phản chiếu iPhone")}


def _ocr_screen(cancel_check=None) -> Dict[str, Any]:
    return _run_helper("ocr", SCRATCH_OCR_IMG, timeout=45, cancel_check=cancel_check)


def _find_ocr_item(items: List[Dict[str, Any]], keywords: List[str], exact: bool = False, max_ry: float = 1.0, min_ry: float = 0.0) -> Optional[Dict[str, Any]]:
    for it in (items or []):
        ry = float(it.get("ry", 0.5))
        if ry < min_ry or ry > max_ry:
            continue
        t = str(it.get("text") or "").strip().lower()
        for kw in keywords:
            k = kw.lower().strip()
            if exact:
                if t == k:
                    return it
            else:
                if k in t:
                    return it
    return None


def _click_xy(x: float, y: float, cancel_check=None):
    return _run_helper("click", str(x), str(y), timeout=15, cancel_check=cancel_check)


def _sleep_cancelable(seconds: float, cancel_check: Optional[Callable[[], bool]] = None):
    end = time.time() + seconds
    while time.time() < end:
        if cancel_check and cancel_check():
            raise ShopeeIosCancelled("Đã hủy theo yêu cầu người dùng.")
        time.sleep(min(0.25, max(0.0, end - time.time())))


def send_video_to_iphone(video_path: str, log=print, cancel_check=None) -> Dict[str, Any]:
    """Đẩy video từ Mac sang iPhone CHỈ bằng AirDrop (không đồng bộ Apple Photos / iCloud)."""
    if not video_path or not os.path.exists(video_path):
        err = f"Không tìm thấy file video trên máy Mac để AirDrop: {video_path or '(chưa chọn video)'}"
        log(f"❌ {err}")
        return {"success": False, "error": err}
    abs_vid = os.path.abspath(video_path)
    log(f"📡 Đang gửi '{os.path.basename(abs_vid)}' sang iPhone qua AirDrop...")
    res = _run_helper("airdrop", abs_vid, timeout=125, cancel_check=cancel_check)
    if res.get("success"):
        detail = res.get("detail") or "hoàn tất"
        log(f"  ✅ Đã gửi xong qua AirDrop ({detail})! Chờ 3.5s để iPhone lưu vào Thư viện...")
        _sleep_cancelable(3.5, cancel_check)
        return {"success": True}

    err = res.get("error") or "AirDrop thất bại không rõ lý do"
    log(f"  ❌ AirDrop thất bại: {err}")
    return {"success": False, "error": f"AirDrop thất bại: {err}"}


def build_shopee_video_caption(title: str, caption: str, tags: Optional[List[str]] = None) -> str:
    """Tạo mô tả <= 150 ký tự cho Shopee Video (ưu tiên mô tả ngắn + tối đa 3 hashtag không dấu viết thường)."""
    base = sanitize_caption_hashtags((caption or title or "").strip())
    base = re.sub(r'(?i)[^.!?\n]*(?:link|sản phẩm|mua)[^.!?\n]*(?:bình luận|comment|cmt)[^.!?\n]*[.!?]?', '', base).strip()
    base = re.sub(r'\s+', ' ', base).strip()

    tag_str = build_clean_hashtags_string(tags or [], max_tags=3)
    if "#" not in base and tag_str:
        combined = f"{base} {tag_str}".strip()
        if len(combined) <= 150:
            return combined
        avail = max(30, 150 - len(tag_str) - 1)
        short_base = base[:avail].rsplit(" ", 1)[0].strip() if len(base) > avail else base
        return f"{short_base} {tag_str}".strip()[:150]
    return base[:150]


def upload_shopee_video_ios(
    video_path: str = "",
    title: str = "",
    caption: str = "",
    tags: Optional[List[str]] = None,
    brand_key: str = "noi_that_dung_that",
    auto_publish: bool = True,
    import_to_photos: bool = True,
    cancel_check: Optional[Callable[[], bool]] = None,
    log_cb=None,
) -> Dict[str, Any]:
    """Đăng video lên Shopee Video qua Phản chiếu iPhone (iPhone Mirroring) bằng OCR + CGEvent."""
    def log(msg: str):
        if log_cb:
            log_cb(msg)
        else:
            print(msg)

    if sys.platform != "darwin":
        return {"success": False, "error": "Shopee Video iOS chỉ chạy trên máy Mac (Phản chiếu iPhone)"}

    try:
        st = check_iphone_mirroring_status()
        if not st.get("online"):
            return {"success": False, "error": st.get("error") or "Vui lòng mở ứng dụng Phản chiếu iPhone trên Mac!"}

        if import_to_photos:
            if not video_path or not os.path.exists(video_path):
                err_vid = f"Chưa chọn file video hợp lệ trên Mac để gửi qua AirDrop: {video_path or '(trống)'}"
                log(f"❌ {err_vid}")
                return {"success": False, "error": err_vid}
            ad_res = send_video_to_iphone(video_path, log=log, cancel_check=cancel_check)
            if not ad_res.get("success"):
                return {"success": False, "error": ad_res.get("error") or "Gửi video qua AirDrop sang iPhone thất bại!"}

        # Lấy lại thông tin cửa sổ và đưa Phản chiếu iPhone lên trên cùng
        st = check_iphone_mirroring_status()
        if not st.get("online"):
            return {"success": False, "error": "Mất kết nối cửa sổ Phản chiếu iPhone!"}
        win = st["window"]
        bx, by, bw, bh = float(win["x"]), float(win["y"]), float(win["w"]), float(win["h"])
        log(f"📱 Kết nối Phản chiếu iPhone (ID {win['wid']}, {int(bw)}x{int(bh)})")

        final_caption = build_shopee_video_caption(title, caption, tags=tags or ["noithatdungthat", "review"])
        telex_caption = unicode_to_telex(final_caption)

        # 1. Nếu đang ở trang profile / Shopee Video, bấm '+ Đăng video'
        ocr = _ocr_screen(cancel_check)
        items = ocr.get("items") or []

        add_btn = _find_ocr_item(items, ["+ đăng video", "đăng video"])
        if add_btn:
            log("➕ Đang bấm '+ Đăng video' trên Shopee Video...")
            _click_xy(add_btn["cx"], add_btn["cy"], cancel_check)
            _sleep_cancelable(2.2, cancel_check)
            ocr = _ocr_screen(cancel_check)
            items = ocr.get("items") or []

        # 2. Tắt popup camera không khả dụng nếu có
        cam_ok = _find_ocr_item(items, ["ok"], exact=True, min_ry=0.45, max_ry=0.75)
        if cam_ok and any("camera" in str(it.get("text", "")).lower() for it in items):
            log("📷 Đang đóng thông báo 'Camera của iPhone không khả dụng'...")
            _click_xy(cam_ok["cx"], cam_ok["cy"], cancel_check)
            _sleep_cancelable(1.0, cancel_check)
            ocr = _ocr_screen(cancel_check)
            items = ocr.get("items") or []

        # 3. Bấm 'Thư viện' nếu đang ở màn hình quay
        lib_lbl = _find_ocr_item(items, ["thư viện"], min_ry=0.75)
        if lib_lbl:
            log("🖼️ Đang mở Thư viện ảnh/video trên iPhone...")
            _click_xy(lib_lbl["cx"], float(lib_lbl["cy"]) - bh * 0.03, cancel_check)
            _sleep_cancelable(2.2, cancel_check)
            ocr = _ocr_screen(cancel_check)
            items = ocr.get("items") or []

        # 4. Chuyển tab 'Video' và chọn video đầu tiên
        if _find_ocr_item(items, ["tất cả hình"], max_ry=0.25) or _find_ocr_item(items, ["tiếp theo"], min_ry=0.82):
            vid_tab = _find_ocr_item(items, ["video"], exact=True, min_ry=0.14, max_ry=0.26)
            if vid_tab:
                log("🎬 Đang chuyển sang tab 'Video'...")
                _click_xy(vid_tab["cx"], vid_tab["cy"], cancel_check)
                _sleep_cancelable(1.5, cancel_check)

            log("👆 Đang chọn video mới nhất ở đầu Thư viện...")
            _click_xy(bx + bw * 0.14, by + bh * 0.37, cancel_check)
            _sleep_cancelable(1.2, cancel_check)

            for _ in range(15):
                ocr = _ocr_screen(cancel_check)
                items = ocr.get("items") or []
                if _find_ocr_item(items, ["thêm mô tả cho video", "thêm mô tả"], max_ry=0.25):
                    break
                next_btn = _find_ocr_item(items, ["tiếp theo(1)", "tiếp theo"], min_ry=0.82)
                if next_btn and not _find_ocr_item(items, ["đang tải"]):
                    log(f"➡️ Đang bấm '{next_btn['text']}'...")
                    _click_xy(next_btn["cx"], next_btn["cy"], cancel_check)
                    _sleep_cancelable(2.8, cancel_check)
                else:
                    _sleep_cancelable(1.8, cancel_check)

        # 5. Điền mô tả & hashtag ở màn hình 'Thêm mô tả'
        ocr = _ocr_screen(cancel_check)
        items = ocr.get("items") or []
        desc_box = _find_ocr_item(items, ["thêm mô tả cho video", "thêm mô tả"], min_ry=0.14, max_ry=0.38)
        if not desc_box:
            sample_txt = ", ".join(str(it.get("text") or "").strip() for it in items[:8] if str(it.get("text") or "").strip())
            if _find_ocr_item(items, ["home", "deals", "mall", "thông báo", "live & video"]):
                return {"success": False, "error": "Chưa mở trang kênh Shopee Video (có nút '+ Đăng video') trên Phản chiếu iPhone! Vui lòng mở sẵn trang kênh Shopee Video rồi bấm Đăng lại."}
            hint = f" (Màn hình hiện tại: {sample_txt[:140]})" if sample_txt else ""
            return {"success": False, "error": f"Không tới được màn hình 'Thêm mô tả' trên Shopee Video!{hint}"}

        if final_caption:
            log(f"✍️ Đang điền mô tả & hashtag ({len(final_caption)} ký tự)...")
            _click_xy(bx + bw * 0.50, by + bh * 0.18, cancel_check)
            _sleep_cancelable(0.8, cancel_check)
            b64_txt = base64.b64encode(telex_caption.encode("utf-8")).decode("ascii")
            _run_helper("type", b64_txt, timeout=45, cancel_check=cancel_check)
            _sleep_cancelable(0.8, cancel_check)

            ocr = _ocr_screen(cancel_check)
            items = ocr.get("items") or []
            done_btn = _find_ocr_item(items, ["đồng ý"], exact=True, max_ry=0.22)
            if done_btn:
                _click_xy(done_btn["cx"], done_btn["cy"], cancel_check)
                _sleep_cancelable(1.0, cancel_check)

        # 6. Bấm nút 'Đăng'
        if not auto_publish:
            return {"success": True, "mode": "ready", "message": "Đã điền xong video & mô tả trên Shopee Video (chờ bấm Đăng)"}

        ocr = _ocr_screen(cancel_check)
        items = ocr.get("items") or []
        pub_btn = _find_ocr_item(items, ["đăng"], exact=True, min_ry=0.82)
        if not pub_btn:
            return {"success": False, "error": "Không tìm thấy nút 'Đăng' trên Shopee Video!"}

        log("🚀 Đang bấm nút 'Đăng' trên Shopee Video (Phản chiếu iPhone)...")
        _click_xy(pub_btn["cx"], pub_btn["cy"], cancel_check)
        _sleep_cancelable(4.0, cancel_check)

        return {
            "success": True,
            "mode": "published",
            "message": f"Đã đăng video lên Shopee Video cho {brand_key} qua Phản chiếu iPhone!"
        }
    except ShopeeIosCancelled as ce:
        log(f"🛑 {ce}")
        return {"success": False, "cancelled": True, "error": str(ce)}
