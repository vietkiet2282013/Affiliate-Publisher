# -*- coding: utf-8 -*-
"""
douyin_auto_downloader.py
Module tự động hóa quy trình:
1. Dùng Gemini API sinh từ khóa tìm kiếm tiếng Trung theo đúng chủ đề từng kênh.
2. Mở douyin.com/search/<từ khóa> qua Playwright (hỗ trợ CDP Chrome 9222 hoặc persistent profile),
   inject /Users/nguyendinhthe/Affiliate/download_video_douyin_auto.js để quét video & phát hiện CAPTCHA.
3. Lọc trùng tuyệt đối qua SQLite (workflow_db.py), tải về thư mục đợt tiếp theo của kênh.
4. Gửi macOS Notification khi hoàn tất & cho phép kích hoạt Edit ngay đúng thư mục đợt vừa tải.
"""

import os
import re
import sys
import json
import time
import uuid
import queue
import shutil
import unicodedata
import urllib.parse
import threading
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from flask import Blueprint, jsonify, request
import requests

import workflow_db as wdb

POST1_DIR = os.path.dirname(os.path.abspath(__file__))
AFFILIATE_ROOT = os.path.dirname(POST1_DIR)
AUTO_JS_PATH = os.path.join(AFFILIATE_ROOT, "download_video_douyin_auto.js")
CAPCUT_SCRIPT = os.path.join(AFFILIATE_ROOT, "CapCut_Auto_Batch", "auto_batch_capcut.py")
FFMPEG_PATH = os.path.join(AFFILIATE_ROOT, "CapCut_Auto_Batch", "ffmpeg")
if not os.path.exists(FFMPEG_PATH):
    FFMPEG_PATH = "ffmpeg"

BROWSER_PROFILE_DIR = os.path.join(POST1_DIR, "data", "douyin_browser_profile")
EDIT_LOGS_DIR = os.path.join(POST1_DIR, "data", "edit_logs")
BRANDS_JSON_PATH = os.path.join(POST1_DIR, "POST", "config", "brands.json")

douyin_auto_bp = Blueprint("douyin_auto_bp", __name__)

_JOB_QUEUE = queue.Queue()
_WORKER_STARTED = False
_WORKER_LOCK = threading.Lock()
_MAX_CONCURRENT_CHANNELS = 3
_ACTIVE_WORKERS = 0
_ACTIVE_WORKERS_LOCK = threading.Lock()
_STOP_FLAGS = {}
_MAC_CHROME_WIN_ID = None
_MAC_CHROME_TAB_ID = None
_MAC_CHROME_LOCK = threading.Lock()
_DOUYIN_SEARCH_LOCK = threading.Lock()
_LAST_DOUYIN_SEARCH_TS = 0.0
_DOUYIN_VIDEO_NAV_LOCK = threading.Lock()
_LAST_DOUYIN_VIDEO_NAV_TS = 0.0
_CAPTCHA_CIRCUIT_OPEN = False

# Từ khóa fallback theo chủ đề nếu Gemini API chưa cấu hình hoặc lỗi
FALLBACK_TOPIC_KEYWORDS = {
    "cham_da_tiet_kiem": ["平价护肤好物", "学生党护肤", "性价比护肤品"],
    "dung_roi_moi_noi": ["好物推荐真实测评", "家居实用好物", "生活好物分享"],
    "goc_tap_luyen": ["居家健身好物", "运动装备测评", "减肥塑形"],
    "noi_that_dung_that": ["家居好物推荐", "提升幸福感好物", "实用家居"],
    "quan_ao_gia_hoi": ["平价穿搭", "高性价比女装", "显瘦穿搭"],
    "review_that_viec_that": ["真实测评开箱", "避坑测评", "好物实测"],
    "setup_phong_xinh": ["卧室改造", "出租屋改造", "桌面好物"],
    "cham_cong_nghe": ["数码好物推荐", "桌面数码装备", "黑科技好物"],
    "tu_do_mua_moi": ["秋冬穿搭", "日常穿搭分享", "百搭单品"],
    "yeu_da_hon_bo": ["科学护肤", "改善肤质", "护肤干货"],
    "che_that_khen_that": ["护肤品红黑榜", "美妆真实测评", "化妆品避雷测评"],
    "boc_phot_my_pham": ["化妆品测评避坑", "成分党护肤", "平价彩妆测评"],
    "do_choi_cho_be": ["儿童益智玩具", "宝宝玩具推荐", "亲子玩具"],
    "chua_lanh_cai_chuong": ["宠物用品推荐", "养猫好物", "养狗好物"],
    "dung_tin_quang_cao": ["智商税测评", "网红产品实测", "广告产品测评"],
    "khua_nay_hay_an": ["零食测评", "网红美食试吃", "宝藏零食"],
    "hoc_cach_dep_trai": ["男生穿搭", "男生护肤发型", "男生变帅"],
    "cam_nang_me_bim": ["母婴好物推荐", "育儿经验分享", "宝宝用品"],
    "tiem_an_vat_la": ["奇葩零食测评", "小众零食试吃", "地方特色零食"],
    "me_do_an_vat": ["办公室零食", "追剧零食推荐", "平价好吃零食"],
    "khua_me_cong_nghe": ["数码测评", "实用科技产品", "手机电脑好物"],
    "nghien_sap_xep": ["收纳神器", "居家整理收纳", "厨房收纳"],
    "o_chuot_5_0": ["桌面改造", "房间布置好物", "书桌好物推荐", "出租屋改造"],
    "tu_do_khong_day": ["冬季穿搭", "冬天保暖穿搭", "冬季外套测评", "秋冬平价女装"],
    "luong_bay_theo_gio": ["平价彩妆测评", "饰品穿搭分享", "女生好物推荐", "显白首饰美妆"],
    "hoi_luoi_viec_nha": ["懒人家务神器", "家居清洁好物测评", "实用小家电开箱", "厨房实用神器"],
    "sen_cay_thue": ["宠物好物测评", "养猫必备神器", "养狗好物推荐", "宠物用品开箱"],
    "boc_phot_quang_cao": ["网红产品实测避坑", "智商税测评", "广告产品真假实测", "踩雷测评开箱"],
    "da_chinh": ["男生聊天技巧", "恋爱心理学", "高情商沟通", "男生自我提升"],
    "tiem_do_cho_meo": ["宠物用品推荐", "养猫好物测评", "养狗必备神器", "猫狗玩具零食开箱"],
    "cham_soc_toc_that": ["护发好物推荐", "洗发水真实测评", "头皮护理防脱", "头发毛躁改善"],
    "review_do_van_phong": ["办公桌好物推荐", "上班族实用神器", "文具桌面收纳", "办公室效率装备"],
}

BRAND_TOPIC_GUIDANCE = {
    "che_that_khen_that": (
        "Chuyên review ĐÁNH GIÁ THẬT (chê thật khen thật) về MỸ PHẨM & SKINCARE: "
        "sữa rửa mặt, toner, serum, kem dưỡng, kem chống nắng, tẩy trang, son, phấn nền, mặt nạ, "
        "bóc phốt/đánh giá hồng-đen bảng (红黑榜) mỹ phẩm & skincare (KHÔNG tìm đồ gia dụng, KHÔNG tìm đồ ăn, CHỈ tìm mỹ phẩm & chăm sóc da để gắn link affiliate)."
    ),
    "o_chuot_5_0": (
        "Chuyên về setup phòng, decor bàn làm việc, cải tạo phòng ngủ/phòng trọ, "
        "nâng cấp không gian sống và đồ decor/đèn/phụ kiện bàn làm việc (dễ gắn link affiliate)."
    ),
    "tu_do_khong_day": (
        "Chuyên thời trang, phối đồ, review quần áo ĐÚNG THEO MÙA HIỆN TẠI ({season_vi} — "
        "bắt buộc ưu tiên từ khóa {season_zh}, ví dụ mùa đông tìm áo khoác, áo len, đồ giữ nhiệt, phối đồ mùa đông)."
    ),
    "luong_bay_theo_gio": (
        "Chuyên review mỹ phẩm, trang điểm, skincare, thời trang, quần áo, trang sức, vòng cổ/nhẫn/khuyên tai, "
        "túi xách và phụ kiện — tất cả các món làm đẹp, mặc và đeo lên người (dễ gắn link affiliate)."
    ),
    "hoi_luoi_viec_nha": (
        "Chuyên review ĐỒ GIA DỤNG THÔNG MINH & DỤNG CỤ LÀM VIỆC NHÀ: máy hút bụi, cây lau nhà tự vắt, "
        "dụng cụ vệ sinh nhà cửa/nhà tắm, đồ bếp thông minh, kệ/hộp sắp xếp — những món giúp lười làm việc nhà mà nhà vẫn sạch gọn (dễ gắn link affiliate Shopee)."
    ),
    "sen_cay_thue": (
        "Chuyên review ĐỒ CHO THÚ CƯNG (chó, mèo): nhà cây cattree, máy cho ăn/uống nước tự động, "
        "cát/nhà vệ sinh mèo, đồ chơi, lược chải lông, quần áo và phụ kiện chăm sóc chó mèo (dễ gắn link affiliate Shopee)."
    ),
    "boc_phot_quang_cao": (
        "Chuyên BÓC PHỐT, kiểm chứng & test thực tế các sản phẩm chạy quảng cáo trên mạng (đồ hot TikTok/Douyin, "
        "đồ gia dụng, làm đẹp, tiện ích...) xem có đúng như quảng cáo không — phải là sản phẩm cụ thể có thể gắn link affiliate."
    ),
    "da_chinh": (
        "Chuyên về TÁN GÁI, PHÁT TRIỂN BẢN THÂN NAM GIỚI, KỸ NĂNG GIAO TIẾP, tâm lý học giao tiếp & tình yêu: "
        "cách nói chuyện thu hút/EQ cao, nâng cấp sự tự tin, phong thái đàn ông, kỹ năng nhắn tin và ứng xử xã hội "
        "(KHÔNG tìm đồ ăn, mỹ phẩm hay gia dụng; ưu tiên video chia sẻ bài học thực tế, dễ nghe)."
    ),
    "tiem_do_cho_meo": (
        "Chuyên về THÚ CƯNG, CHÓ MÈO & ĐỒ DÙNG CHĂM SÓC THÚ CƯNG: phụ kiện chó mèo, nhà cây/nệm ngủ, máy cho ăn/uống nước tự động, "
        "cát/nhà vệ sinh mèo, đồ chơi, lược chải lông, quần áo, sữa tắm, thức ăn/bánh thưởng chó mèo "
        "(CHỈ tìm sản phẩm và nội dung liên quan đến thú cưng chó mèo để gắn link affiliate Shopee)."
    ),
    "cham_soc_toc_that": (
        "Chuyên review CHĂM SÓC TÓC & DA ĐẦU THẬT: dầu gội, dầu xả, mặt nạ/ủ tóc, tinh dầu dưỡng tóc, xịt mọc tóc, "
        "tẩy tế bào chết da đầu, máy sấy tóc, máy uốn/duỗi, lược gỡ rối và bí quyết trị gàu/rụng tóc/tóc khô xơ "
        "(CHỈ tìm sản phẩm & kiến thức chăm sóc tóc để gắn link affiliate Shopee)."
    ),
    "review_do_van_phong": (
        "Chuyên review ĐỒ VĂN PHÒNG & GÓC LÀM VIỆC: phụ kiện bàn làm việc, giá đỡ laptop/màn hình, đèn bàn, "
        "ghế/đệm tựa lưng công thái học, kệ/hộp sắp xếp văn phòng, sổ bút/văn phòng phẩm, chuột bàn phím và tiện ích cho dân văn phòng "
        "(ưu tiên sản phẩm thực tế dễ gắn link affiliate Shopee)."
    ),
}


def _get_current_season_fashion_info() -> dict:
    """Xác định mùa hiện tại (theo tháng) để tự động tìm quần áo đúng mùa cho các kênh thời trang theo mùa."""
    m = datetime.now().month
    if m in (11, 12, 1, 2):
        return {
            "season_vi": "MÙA ĐÔNG (tháng " + str(m) + ")",
            "season_zh": "冬季穿搭 / 冬天保暖穿搭 / 冬季外套",
            "fallback": ["冬季穿搭", "冬天保暖穿搭", "冬季外套测评", "秋冬平价女装"],
        }
    if m in (3, 4):
        return {
            "season_vi": "MÙA XUÂN (tháng " + str(m) + ")",
            "season_zh": "春季穿搭 / 早春显瘦穿搭 / 春天外套",
            "fallback": ["春季穿搭", "早春显瘦穿搭", "春天平价女装", "春季外套推荐"],
        }
    if m in (5, 6, 7, 8):
        return {
            "season_vi": "MÙA HÈ (tháng " + str(m) + ")",
            "season_zh": "夏季穿搭 / 夏天显瘦穿搭 / 夏日清凉穿搭",
            "fallback": ["夏季穿搭", "夏天显瘦穿搭", "夏季平价女装", "夏日清爽穿搭"],
        }
    return {
        "season_vi": "MÙA THU (tháng " + str(m) + ")",
        "season_zh": "秋季穿搭 / 早秋显瘦穿搭 / 秋天针织衫",
        "fallback": ["秋季穿搭", "早秋显瘦穿搭", "秋天平价女装", "秋季针织衫推荐"],
    }


def _load_brands_dict(include_disabled: bool = False) -> dict:
    try:
        with open(BRANDS_JSON_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return {
                k: v for k, v in data.items()
                if isinstance(v, dict) and (include_disabled or not v.get("disabled"))
            }
    except Exception:
        pass
    return {}


def _get_gemini_key(model_name: str = "gemini-flash-lite-latest") -> str:
    try:
        from gemini_quota_monitor import get_active_gemini_key
        pool_key = get_active_gemini_key(model_name=model_name)
        if pool_key and pool_key.strip():
            return pool_key.strip()
    except Exception:
        pass
    k = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""
    if k.strip():
        return k.strip()
    for env_p in (
        os.path.join(AFFILIATE_ROOT, ".env"),
        os.path.join(POST1_DIR, ".env"),
        os.path.join(POST1_DIR, "POST", ".env"),
    ):
        if os.path.exists(env_p):
            try:
                with open(env_p, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line.startswith("GEMINI_API_KEY="):
                            val = line.split("=", 1)[1].strip().strip('"\'')
                            if val:
                                return val
            except Exception:
                pass
    return ""


def _send_mac_notification(title: str, message: str):
    """Gửi thông báo nổi macOS Notification Center và lưu vào lịch sử noti."""
    try:
        from notification_history import record_notification
        record_notification(title, message, source="douyin_edit", sound="Glass")
    except Exception:
        pass
    try:
        if sys.platform == "darwin":
            t = str(title).replace('"', "'")
            m = str(message).replace('"', "'")
            script = f'display notification "{m}" with title "{t}" sound name "Glass"'
            subprocess.Popen(["osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def _parse_batch_num(folder_name: str) -> int:
    m = re.search(r"(\d+)", str(folder_name or ""))
    return int(m.group(1)) if m else 0


def _get_next_batch_info(channel_dir: str) -> tuple:
    """Tính đợt tiếp theo (đợt N+1) trong <channel_dir>/Video_douyin."""
    douyin_root = os.path.join(channel_dir, "Video_douyin")
    os.makedirs(douyin_root, exist_ok=True)
    max_n = 0
    try:
        for e in os.listdir(douyin_root):
            ep = os.path.join(douyin_root, e)
            if os.path.isdir(ep) and not e.startswith("."):
                n = _parse_batch_num(e)
                if n > max_n:
                    max_n = n
    except Exception:
        pass
    next_name = f"đợt {max_n + 1}"
    return next_name, os.path.join(douyin_root, next_name), douyin_root


def _is_long_video_item(v: dict) -> bool:
    p = str((v or {}).get("rel_path") or (v or {}).get("full_path") or (v or {}).get("name") or "").lower()
    return ("video dài" in p) or ("video dai" in p) or ("video_dai" in p)


def _get_unposted_short_videos(brand_key: str, channel_dir: str, force_refresh: bool = False) -> list:
    """
    Lấy đúng danh sách video SHORT chưa đăng của kênh, dùng chung 100% nguồn dữ liệu
    với Tab Đăng Video (/api/brand-files) để không bao giờ lệch số lượng (loại trừ video dài
    và video đã đăng nhưng còn nằm sót trong thư mục 'video chưa đăng').
    """
    try:
        from flask import current_app
        view_fn = current_app.view_functions.get("get_brand_files")
        if view_fn:
            qs = f"/api/brand-files?brand_key={brand_key}" + ("&refresh=1" if force_refresh else "")
            with current_app.test_request_context(qs):
                resp = view_fn()
                if isinstance(resp, tuple):
                    resp = resp[0]
                payload = resp.get_json(silent=True) or {}
            videos = payload.get("videos") or []
            unposted_shorts = [
                v for v in videos
                if not v.get("is_uploaded") and not _is_long_video_item(v)
            ]
            unposted_shorts.sort(
                key=lambda v: (
                    v.get("batch_num") if (v.get("batch_num") or 0) > 0 else 999999,
                    v.get("ep_num") if v.get("ep_num") is not None else 999,
                    str(v.get("display_name") or v.get("name") or ""),
                )
            )
            return [
                {
                    "name": v.get("name") or "",
                    "display_name": v.get("display_name") or v.get("rel_path") or v.get("name") or "",
                    "rel_path": v.get("rel_path") or "",
                    "full_path": v.get("full_path") or "",
                    "batch_num": v.get("batch_num") or 0,
                    "size_mb": v.get("size_mb") or 0,
                }
                for v in unposted_shorts
            ]
    except Exception:
        pass

    # Fallback khi chạy ngoài Flask app context
    short_dir = os.path.join(channel_dir, "Video_việt_hóa", "video chưa đăng")
    if not os.path.exists(short_dir):
        return []
    out = []
    try:
        for r, ds, fs in os.walk(short_dir):
            ds[:] = [d for d in ds if not d.startswith(".")]
            for f in fs:
                fl = f.lower()
                if not fl.endswith((".mp4", ".mov")) or fl.endswith("_goc.mp4") or "_goc" in fl or fl.endswith(".part.mp4") or f.startswith("."):
                    continue
                fp = os.path.join(r, f)
                try:
                    sz = os.path.getsize(fp)
                    if sz < 10240:
                        continue
                except Exception:
                    continue
                rel = os.path.relpath(fp, os.path.join(channel_dir, "Video_việt_hóa")).replace("\\", "/")
                out.append({
                    "name": f,
                    "display_name": os.path.relpath(fp, short_dir).replace("\\", "/"),
                    "rel_path": rel,
                    "full_path": fp,
                    "batch_num": 0,
                    "size_mb": round(sz / (1024 * 1024), 2),
                })
    except Exception:
        pass
    return out


def _count_unposted_short_videos(channel_dir: str, brand_key: str = "", force_refresh: bool = False) -> int:
    if brand_key:
        return len(_get_unposted_short_videos(brand_key, channel_dir, force_refresh=force_refresh))
    return len(_get_unposted_short_videos("", channel_dir, force_refresh=force_refresh))


def _generate_gemini_search_keywords(brand_key: str, brand_name: str, tags: list, recent_kws: list) -> list:
    """Dùng Gemini API (ưu tiên flash-lite + tự xoay key khi 429) sinh 4 từ khóa tìm kiếm tiếng Trung phù hợp chủ đề kênh."""
    model_name = "gemini-flash-lite-latest"
    api_key = _get_gemini_key(model_name)
    season_info = _get_current_season_fashion_info()
    if brand_key == "tu_do_khong_day":
        fallback = list(season_info["fallback"])
    else:
        fallback = list(FALLBACK_TOPIC_KEYWORDS.get(brand_key, [brand_name]))
    if not api_key:
        return fallback

    raw_guidance = BRAND_TOPIC_GUIDANCE.get(brand_key, "") or str(_load_brands_dict().get(brand_key, {}).get("douyin_topic") or "").strip()
    topic_guidance = raw_guidance.format(
        season_vi=season_info["season_vi"],
        season_zh=season_info["season_zh"],
    ) if raw_guidance else ""
    guidance_block = f"Định hướng nội dung BẮT BUỘC của kênh: {topic_guidance}\n" if topic_guidance else ""

    prompt = (
        f"Bạn là chuyên gia tìm kiếm video review/affiliate trên Douyin (TikTok Trung Quốc).\n"
        f"Hãy tạo đúng 4 từ khóa tìm kiếm bằng TIẾNG TRUNG GIẢN THỂ (mỗi từ khóa 3-8 chữ Hán, tự nhiên như người Trung hay gõ tìm trên Douyin) "
        f"phù hợp với kênh YouTube/TikTok Việt Nam tên: '{brand_name}'.\n"
        f"{guidance_block}"
        f"Thẻ chủ đề kênh: {', '.join(tags or [])}.\n"
        f"Tránh lặp lại các từ khóa đã tìm gần đây: {', '.join(recent_kws[:10]) if recent_kws else 'Không có'}.\n"
        f"Chỉ trả về một mảng JSON gồm 4 chuỗi tiếng Trung, ví dụ: [\"好物推荐\", \"平价护肤\"]. Không giải thích thêm."
    )
    tried_keys = set()
    for _ in range(4):
        if not api_key or api_key in tried_keys:
            break
        tried_keys.add(api_key)
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
            resp = requests.post(
                url,
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=20,
            )
            if resp.status_code == 429 or "RESOURCE_EXHAUSTED" in resp.text:
                rotated = None
                try:
                    from gemini_quota_monitor import record_gemini_429
                    r429 = record_gemini_429(api_key, model_name, f"Tạo từ khóa Douyin ({brand_name})", resp.text[:350])
                    rotated = r429.get("rotated_key")
                except Exception:
                    pass
                if rotated and rotated not in tried_keys:
                    api_key = rotated
                    continue
                break
            elif resp.status_code == 200:
                try:
                    from gemini_quota_monitor import record_gemini_usage
                    record_gemini_usage(api_key, model_name, f"Tạo từ khóa Douyin ({brand_name})")
                except Exception:
                    pass
                data = resp.json()
                txt = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                m = re.search(r"\[[\s\S]*?\]", txt)
                if m:
                    arr = json.loads(m.group(0))
                    kws = [str(x).strip() for x in arr if str(x).strip()]
                    if kws:
                        return kws[:5]
                break
        except Exception:
            break
    return list(fallback)


def _translate_title_to_vi(text_cn: str) -> str:
    if not text_cn or text_cn == "Không có tiêu đề":
        return "video_douyin"
    try:
        r = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "zh-CN", "tl": "vi", "dt": "t", "q": text_cn},
            timeout=10,
        ).json()
        vi = "".join(part[0] for part in r[0] if part and part[0])
        return vi.strip() or "video_douyin"
    except Exception:
        return "video_douyin"


def _sanitize_filename(name: str, max_len: int = 70) -> str:
    clean = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(name or ""))
    clean = re.sub(r"\s+", " ", clean).strip()
    if len(clean) > max_len:
        clean = clean[:max_len].strip()
    return clean or "video"


def _verify_mp4_integrity(fp: str, expected_bytes: int = 0, require_audio: bool = False) -> tuple:
    """
    Kiểm tra nghiêm ngặt tính toàn vẹn file MP4 (tốc độ < 0.5s/video):
    1. Kiểm tra kích thước tối thiểu (>= 50KB) và khớp Content-Length (>= 99.5%) nếu server trả về.
    2. Kiểm tra ffprobe có video stream hợp lệ (width, height > 0, duration >= 2s) và audio stream (nếu require_audio=True).
    3. Quét toàn bộ cấu trúc container (ffmpeg -c copy) phát hiện partial file / moov / truncated / NAL lỗi.
    4. Tua về 2 giây cuối video và giải mã thật 3 frame để chắc chắn file không bị đứt dữ liệu ở đoạn giữa/cuối.
    """
    if not os.path.exists(fp):
        return False, "File không tồn tại"
    fsize = os.path.getsize(fp)
    if fsize < 50 * 1024:
        return False, f"File quá nhỏ ({fsize} bytes)"
    if expected_bytes and expected_bytes > 0 and fsize < int(expected_bytes * 0.995):
        return False, f"Tải thiếu dữ liệu ({fsize}/{expected_bytes} bytes)"

    ffprobe_bin = shutil.which("ffprobe") or FFMPEG_PATH.replace("ffmpeg", "ffprobe")
    dur_sec = 0.0
    try:
        pr = subprocess.run(
            [
                ffprobe_bin, "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", fp,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
        )
        if pr.returncode != 0:
            return False, f"ffprobe lỗi: {(pr.stderr or '').strip()[:120]}"
        info = json.loads(pr.stdout or "{}")
        streams = info.get("streams") or []
        v_streams = [s for s in streams if s.get("codec_type") == "video"]
        if not v_streams:
            return False, "Không có video stream hợp lệ"
        if require_audio:
            a_streams = [s for s in streams if s.get("codec_type") == "audio"]
            if not a_streams:
                return False, "Video bị mất tiếng (không có audio stream)"
        vw = int(v_streams[0].get("width") or 0)
        vh = int(v_streams[0].get("height") or 0)
        if vw <= 0 or vh <= 0:
            return False, "Kích thước khung hình không hợp lệ"
        dur_sec = float((info.get("format") or {}).get("duration") or v_streams[0].get("duration") or 0.0)
        if dur_sec < 2.0:
            return False, f"Thời lượng quá ngắn ({dur_sec:.1f}s)"
    except Exception as e_pr:
        return False, f"Lỗi đọc metadata video: {e_pr}"

    bad_patterns = (
        "partial file",
        "invalid nal unit size",
        "moov atom not found",
        "error reading header",
        "invalid data found",
        "missing picture",
        "error splitting the input",
        "truncated",
        "end of file",
    )

    # Quét toàn bộ cấu trúc container (rất nhanh ~0.1s)
    try:
        res = subprocess.run(
            [FFMPEG_PATH, "-v", "error", "-i", fp, "-c", "copy", "-f", "null", "-"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=25,
        )
        low = (res.stderr or "").lower()
        for bad in bad_patterns:
            if bad in low:
                return False, f"Container lỗi ({bad})"
        if res.returncode != 0:
            return False, f"FFmpeg remux lỗi (code {res.returncode})"
    except Exception as e_rmx:
        return False, f"Lỗi kiểm tra container: {e_rmx}"

    # Tua về cuối video (dur - 2s) và giải mã thật 3 frame để bắt triệt để file bị cắt cụt giữa chừng
    try:
        tail_ss = max(0.0, dur_sec - 2.0)
        res_tail = subprocess.run(
            [FFMPEG_PATH, "-v", "error", "-ss", f"{tail_ss:.2f}", "-i", fp, "-frames:v", "3", "-f", "null", "-"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=20,
        )
        low_t = (res_tail.stderr or "").lower()
        for bad in bad_patterns:
            if bad in low_t:
                return False, f"Hỏng dữ liệu đoạn cuối ({bad})"
        if res_tail.returncode != 0:
            return False, f"Không giải mã được đoạn cuối video (code {res_tail.returncode})"
    except Exception as e_tl:
        return False, f"Lỗi giải mã đoạn cuối: {e_tl}"

    return True, "OK"


def _verify_mp4_ok(fp: str, expected_bytes: int = 0) -> bool:
    ok, _ = _verify_mp4_integrity(fp, expected_bytes=expected_bytes)
    return ok


def _extract_search_videos_from_api_payload(payload: dict) -> list:
    """Trích xuất danh sách aweme_info từ JSON response của Douyin Search API."""
    out = []
    if not isinstance(payload, dict):
        return out
    items = payload.get("data") or payload.get("aweme_list") or []
    if not isinstance(items, list):
        return out
    for it in items:
        if not isinstance(it, dict):
            continue
        aw = it.get("aweme_info") or (it if "video" in it and "aweme_id" in it else None)
        if not isinstance(aw, dict):
            continue
        vid_obj = aw.get("video") or {}
        play_addr = vid_obj.get("play_addr") or {}
        urls = list(play_addr.get("url_list") or [])
        if not urls and vid_obj.get("download_addr"):
            urls = list(vid_obj["download_addr"].get("url_list") or [])
        clean_urls = [u for u in urls if isinstance(u, str) and u.startswith("http") and "mp3" not in u]
        if not clean_urls:
            continue
        vids = []
        if play_addr.get("uri"):
            vids.append(play_addr["uri"])
        if vid_obj.get("uri"):
            vids.append(vid_obj["uri"])
        ct = aw.get("create_time") or int(time.time())
        date_str = datetime.fromtimestamp(ct).strftime("%Y%m%d")
        out.append(
            {
                "aweme_id": str(aw.get("aweme_id") or ""),
                "desc": str(aw.get("desc") or "").strip(),
                "dateStr": date_str,
                "urlCandidates": clean_urls,
                "vids": list(dict.fromkeys([v for v in vids if v])),
            }
        )
    return out


def _run_osascript(script: str, args=None, timeout: int = 20) -> tuple:
    cmd = ["osascript", "-e", script] + [str(a) for a in (args or [])]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return -1, "", f"Google Chrome phản hồi quá chậm (quá {timeout}s)"
    except Exception as e:
        return -1, "", str(e)[:180]


class _MacLiveChromeDouyin:
    """
    Điều khiển trực tiếp 1 tab CHẠY NGẦM (background tab) trong chính cửa sổ Google Chrome thật
    của người dùng trên macOS (đúng profile đã đăng nhập Douyin):
    - KHÔNG tạo cửa sổ mới che màn hình.
    - KHÔNG tự nhảy/chuyển tab đang làm việc của người dùng.
    - KHÔNG kéo Google Chrome lên trên các ứng dụng khác.
    - Khi tải xong chỉ đóng đúng tab chạy ngầm đó, giữ nguyên toàn bộ tab làm việc của người dùng.
    """

    def __init__(self):
        self.win_id = None
        self.tab_id = None

    @staticmethod
    def is_chrome_running() -> bool:
        if sys.platform != "darwin":
            return False
        rc, out, _ = _run_osascript(
            'tell application "System Events" to return (name of processes) contains "Google Chrome"',
            timeout=8,
        )
        return rc == 0 and out.lower() == "true"

    @staticmethod
    def _find_tab_window(tab_id) -> str:
        """Kiểm tra tab chạy ngầm còn tồn tại không (trên mọi cửa sổ Chrome); trả về win_id chứa nó hoặc ''."""
        if not tab_id:
            return ""
        s = '''
on run argv
    set tIdStr to item 1 of argv
    tell application "Google Chrome"
        repeat with w in windows
            repeat with t in tabs of w
                if (id of t as text) = tIdStr then return (id of w as text)
            end repeat
        end repeat
    end tell
    return ""
end run
'''
        rc, out, _ = _run_osascript(s, [str(tab_id)], timeout=10)
        return out if (rc == 0 and out.isdigit()) else ""

    def ensure_window(self, initial_url: str = "https://www.douyin.com/", activate_window: bool = False) -> str:
        global _MAC_CHROME_WIN_ID, _MAC_CHROME_TAB_ID
        with _MAC_CHROME_LOCK:
            # Nếu chính instance này đã có tab còn sống -> tái sử dụng tab riêng của nó
            if self.tab_id:
                found_wid = self._find_tab_window(self.tab_id)
                if found_wid:
                    self.win_id = found_wid
                    if initial_url:
                        self.navigate(initial_url)
                    if activate_window:
                        self._focus_tab()
                    else:
                        self._tuck_window_offscreen(found_wid)
                    return self.tab_id

            # Nếu cửa sổ Chrome Douyin riêng đã tồn tại -> tái sử dụng hoặc mở 1 TAB MỚI ngay trong cửa sổ ngầm đó
            if _MAC_CHROME_WIN_ID:
                add_tab_script = '''
on run argv
    set wIdStr to item 1 of argv
    set targetUrl to item 2 of argv
    set doAct to item 3 of argv
    tell application "Finder"
        set deskBounds to bounds of window of desktop
    end tell
    set sw to item 3 of deskBounds
    set sh to item 4 of deskBounds
    tell application "Google Chrome"
        repeat with w in windows
            if (id of w as text) = wIdStr then
                if doAct = "1" then
                    set bounds of w to {160, 100, 1400, 940}
                    if targetUrl is not "" then
                        set newTab to make new tab at end of tabs of w with properties {URL:targetUrl}
                    else
                        set newTab to active tab of w
                    end if
                    set index of w to 1
                    activate
                    return (id of w as text) & "|" & (id of newTab as text)
                else
                    -- Giữ cửa sổ Douyin ẩn ở mép ngoài góc dưới-phải màn hình (vẫn giữ visibilityState=visible, không che màn hình)
                    set bounds of w to {sw - 4, sh - 4, sw + 1150, sh + 820}
                    set newTab to make new tab at end of tabs of w with properties {URL:targetUrl}
                    return (id of w as text) & "|" & (id of newTab as text)
                end if
            end if
        end repeat
    end tell
    return "__NO_WIN__"
end run
'''
                rc_t, res_t, _ = _run_osascript(add_tab_script, [str(_MAC_CHROME_WIN_ID), initial_url, "1" if activate_window else "0"], timeout=15)
                if rc_t == 0 and "|" in res_t and res_t != "__NO_WIN__":
                    wid, tid = res_t.split("|", 1)
                    self.win_id = wid
                    self.tab_id = tid
                    _MAC_CHROME_TAB_ID = tid
                    return tid
                _MAC_CHROME_WIN_ID = None

            open_script = '''
on run argv
    set targetUrl to item 1 of argv
    set doAct to item 2 of argv
    tell application "System Events"
        set frontApp to name of first application process whose frontmost is true
    end tell
    tell application "Finder"
        set deskBounds to bounds of window of desktop
    end tell
    set sw to item 3 of deskBounds
    set sh to item 4 of deskBounds
    tell application "Google Chrome"
        set prevWinId to ""
        if (count of windows) > 0 then
            set prevWinId to (id of front window as text)
        end if
        set newWin to make new window
        if doAct = "1" then
            set bounds of newWin to {160, 100, 1400, 940}
            set URL of active tab of newWin to targetUrl
            set index of newWin to 1
            activate
        else
            -- Đặt cửa sổ Douyin ra ngoài góc dưới-phải màn hình (chỉ 4px chạm mép để Chrome vẫn render video 100% mà KHÔNG hiện đè lên màn hình làm việc)
            set bounds of newWin to {sw - 4, sh - 4, sw + 1150, sh + 820}
            set URL of active tab of newWin to targetUrl
            if prevWinId is not "" then
                repeat with w in windows
                    if (id of w as text) = prevWinId then
                        set index of w to 1
                        exit repeat
                    end if
                end repeat
            end if
        end if
        set retVal to (id of newWin as text) & "|" & (id of active tab of newWin as text)
    end tell
    if doAct is not "1" and frontApp is not "Google Chrome" then
        try
            tell application frontApp to activate
        end try
    end if
    return retVal
end run
'''
            rc, res, err = _run_osascript(open_script, [initial_url, "1" if activate_window else "0"], timeout=20)
            if rc != 0 or "|" not in res:
                raise RuntimeError(f"Không mở được tab chạy ngầm trong Google Chrome thật: {err or res}")
            wid, tid = res.split("|", 1)
            self.win_id = wid
            self.tab_id = tid
            _MAC_CHROME_WIN_ID = wid
            _MAC_CHROME_TAB_ID = tid
            return tid

    def _tuck_window_offscreen(self, win_id: str = ""):
        target_wid = str(win_id or self.win_id or "").strip()
        if not target_wid:
            return
        s = '''
on run argv
    set wIdStr to item 1 of argv
    tell application "Finder"
        set deskBounds to bounds of window of desktop
    end tell
    set sw to item 3 of deskBounds
    set sh to item 4 of deskBounds
    tell application "Google Chrome"
        repeat with w in windows
            if (id of w as text) = wIdStr then
                set bounds of w to {sw - 4, sh - 4, sw + 1150, sh + 820}
                return "OK"
            end if
        end repeat
    end tell
end run
'''
        _run_osascript(s, [target_wid], timeout=8)

    def _focus_tab(self):
        if not self.tab_id:
            return
        s = '''
on run argv
    set tIdStr to item 1 of argv
    tell application "Google Chrome"
        repeat with w in windows
            set idx to 0
            repeat with t in tabs of w
                set idx to idx + 1
                if (id of t as text) = tIdStr then
                    set bounds of w to {160, 100, 1400, 940}
                    set active tab index of w to idx
                    set index of w to 1
                    activate
                    return "OK"
                end if
            end repeat
        end repeat
    end tell
end run
'''
        _run_osascript(s, [str(self.tab_id)], timeout=10)

    def navigate(self, url: str):
        if not self.tab_id:
            self.ensure_window(initial_url=url, activate_window=False)
            return
        s = '''
on run argv
    set tIdStr to item 1 of argv
    set targetUrl to item 2 of argv
    tell application "Google Chrome"
        repeat with w in windows
            set idx to 0
            repeat with t in tabs of w
                set idx to idx + 1
                if (id of t as text) = tIdStr then
                    -- Chỉ chuyển active tab BÊN TRONG cửa sổ ngầm (KHÔNG activate, KHÔNG đổi thứ tự cửa sổ của người dùng)
                    set active tab index of w to idx
                    set URL of t to targetUrl
                    return "OK"
                end if
            end repeat
        end repeat
    end tell
    return "__NO_TAB__"
end run
'''
        rc, out, _ = _run_osascript(s, [str(self.tab_id), url], timeout=20)
        if rc != 0 or out == "__NO_TAB__":
            self.tab_id = None
            self.ensure_window(initial_url=url, activate_window=False)

    def exec_js(self, js_code: str, timeout: int = 25) -> str:
        if not self.tab_id:
            return ""
        s = '''
on run argv
    set tIdStr to item 1 of argv
    set jsCode to item 2 of argv
    tell application "Google Chrome"
        repeat with w in windows
            repeat with t in tabs of w
                if (id of t as text) = tIdStr then
                    return execute t javascript jsCode
                end if
            end repeat
        end repeat
    end tell
    return "__NO_TAB__"
end run
'''
        rc, out, err = _run_osascript(s, [str(self.tab_id), js_code], timeout=timeout)
        if rc != 0:
            low = (err or "").lower()
            if "apple events" in low or "javascript" in low:
                raise RuntimeError(
                    "Google Chrome chưa bật 'Cho phép JavaScript từ Sự kiện Apple' "
                    "(Chrome → Xem → Nhà phát triển → Cho phép JavaScript từ Sự kiện Apple)."
                )
            return ""
        return "" if out == "__NO_TAB__" else out

    def close_if_idle(self):
        global _MAC_CHROME_WIN_ID, _MAC_CHROME_TAB_ID
        with _MAC_CHROME_LOCK:
            tid = self.tab_id
            if not tid:
                return
            # CHỈ đóng đúng tab của kênh hiện tại — KHÔNG đóng tab của các kênh khác đang chạy song song!
            s = '''
on run argv
    set tIdStr to item 1 of argv
    tell application "Google Chrome"
        repeat with w in windows
            repeat with t in tabs of w
                if (id of t as text) = tIdStr then
                    close t
                    return "CLOSED"
                end if
            end repeat
        end repeat
    end tell
end run
'''
            _run_osascript(s, [str(tid)], timeout=10)
            if _MAC_CHROME_TAB_ID == tid:
                _MAC_CHROME_TAB_ID = None
            self.tab_id = None
            self.win_id = None


def _live_chrome_check_captcha_once(chrome: _MacLiveChromeDouyin) -> tuple:
    """
    Kiểm tra 1 lần xem màn hình Douyin có ĐANG HIỂN THỊ THẬT sự khung CAPTCHA chặn người dùng hay không.
    KHÔNG quét mù document.body.innerText vì Douyin luôn chèn text ẩn/thoáng qua hoặc bình luận/tiêu đề chứa chữ xác minh
    kể cả khi video đang phát bình thường!
    """
    raw = chrome.exec_js('''(() => {
        try {
            const href = String(location.href || "").toLowerCase();
            if (href.includes("verifycenter") || href.includes("/captcha") || href.includes("bdturing")) {
                return JSON.stringify({detected: true, reason: "URL chuyển hướng tới trang xác minh CAPTCHA"});
            }
            const vw = window.innerWidth || 1280;
            const vh = window.innerHeight || 800;
            function isTrulyVisible(el, minW, minH) {
                if (!el) return false;
                let cur = el;
                while (cur && cur.nodeType === 1) {
                    const st = window.getComputedStyle(cur);
                    if (!st || st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity || "1") < 0.08) {
                        return false;
                    }
                    cur = cur.parentElement;
                }
                const r = el.getBoundingClientRect();
                if (r.width < (minW || 150) || r.height < (minH || 100)) return false;
                if (r.bottom <= 0 || r.right <= 0 || r.top >= vh || r.left >= vw) return false;
                return true;
            }

            // 1. Khung/iframe CAPTCHA đích danh đang hiển thị thật trên viewport
            const capSelectors = [
                '#captcha_container',
                '.vc-captcha-verify-container',
                '.captcha_verify_container',
                '.secsdk-captcha-drag-wrapper',
                '#secsdk-captcha-drag-wrapper',
                '.captcha_verify_img--wrapper',
                '.verify-bar-close',
                'iframe[src*="captcha"]',
                'iframe[src*="verifycenter"]',
                'iframe[src*="bdturing"]'
            ];
            for (const sel of capSelectors) {
                const els = document.querySelectorAll(sel);
                for (const el of els) {
                    if (isTrulyVisible(el, 150, 100)) {
                        return JSON.stringify({detected: true, reason: "Phát hiện khung xác minh CAPTCHA đang hiển thị trên Douyin"});
                    }
                }
            }

            // 2. Nếu video đã tải/đang phát bình thường và không có khung CAPTCHA đích danh nào -> chắc chắn KHÔNG bị CAPTCHA
            const vids = document.querySelectorAll("video");
            for (const v of vids) {
                if ((v.videoWidth > 0 || v.readyState >= 2) && isTrulyVisible(v, 180, 180)) {
                    return JSON.stringify({detected: false, reason: ""});
                }
            }

            // 3. Chỉ kiểm tra text trong các hộp thoại/overlay đang nổi thật sự (fixed/dialog/modal/captcha), KHÔNG quét toàn bộ body
            const strictPhrases = ["请完成安全验证", "拖动滑块", "请按顺序点击", "拖拽到这里", "请完成下列验证"];
            const overlays = document.querySelectorAll('[role="dialog"], [class*="captcha"], [class*="verify"], [class*="modal"], .semi-modal-content');
            for (const ov of overlays) {
                if (!isTrulyVisible(ov, 160, 110)) continue;
                const txt = (ov.innerText || "").trim();
                if (!txt || txt.length > 700) continue;
                for (const p of strictPhrases) {
                    if (txt.includes(p)) {
                        return JSON.stringify({detected: true, reason: "Douyin hiển thị hộp thoại xác minh: " + p});
                    }
                }
            }
        } catch (e) {}
        return JSON.stringify({detected: false, reason: ""});
    })()''')
    try:
        obj = json.loads(raw) if raw and raw.startswith("{") else {}
        return bool(obj.get("detected")), str(obj.get("reason") or "")
    except Exception:
        return False, ""


def _live_chrome_check_captcha(chrome: _MacLiveChromeDouyin) -> tuple:
    """
    Xác nhận kép 2 lần cách nhau 1.6s trước khi kết luận bị CAPTCHA thật sự,
    tránh hoàn toàn báo nhầm do lớp xác minh ngầm thoáng qua 0.3s của Douyin tự biến mất.
    """
    hit1, reason1 = _live_chrome_check_captcha_once(chrome)
    if not hit1:
        return False, ""
    time.sleep(1.6)
    hit2, reason2 = _live_chrome_check_captcha_once(chrome)
    if hit2:
        return True, (reason2 or reason1)
    return False, ""


def _live_chrome_collect_search_candidates(chrome: _MacLiveChromeDouyin, kw: str, job_uid: str) -> tuple:
    """
    Tìm kiếm từ khóa bằng chính thanh tìm kiếm của douyin.com/jingxuan trên Google Chrome thật
    (đảm bảo trả về 100% video đúng chủ đề & không kích hoạt CAPTCHA).
    """
    cur_href = chrome.exec_js("location.href || ''")
    if "/jingxuan" not in cur_href:
        chrome.navigate("https://www.douyin.com/jingxuan")

    # Đợi trang tải xong hoàn toàn (document.readyState === 'complete') và có thanh tìm kiếm (tối đa 12s)
    inp_ready = False
    for _ in range(15):
        if _STOP_FLAGS.get(job_uid):
            return [], False, ""
        time.sleep(0.8)
        cap_hit, cap_reason = _live_chrome_check_captcha(chrome)
        if cap_hit:
            return [], True, cap_reason
        chk = chrome.exec_js('''(() => {
            const hasInp = !!document.querySelector('input[data-e2e="searchbar-input"], input[type="text"]');
            return (document.readyState === "complete" && hasInp) ? "READY" : "WAIT";
        })()''')
        if chk == "READY":
            inp_ready = True
            time.sleep(1.5)  # Đợi React hydrate xong sự kiện onClick trên nút Tìm kiếm
            break

    import random as _rnd
    if inp_ready:
        for attempt in range(3):
            if _STOP_FLAGS.get(job_uid):
                return [], False, ""
            # 1. Click & focus vào ô tìm kiếm tự nhiên, xóa chữ cũ (nếu có)
            chrome.exec_js('''(() => {
                const inp = document.querySelector('input[data-e2e="searchbar-input"], input[type="text"]');
                if (!inp) return "NO_INP";
                inp.dispatchEvent(new PointerEvent("pointerdown", {bubbles: true}));
                inp.dispatchEvent(new MouseEvent("mousedown", {bubbles: true}));
                inp.focus();
                inp.dispatchEvent(new MouseEvent("mouseup", {bubbles: true}));
                inp.click();
                const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
                if (inp.value) {
                    setter.call(inp, "");
                    inp.dispatchEvent(new InputEvent("input", {bubbles: true, inputType: "deleteContentBackward", data: null}));
                }
                return "FOCUSED";
            })()''')
            time.sleep(_rnd.uniform(0.38, 0.72))

            # 2. Gõ từng ký tự từ từ như người thật (không dán 1 cục cùng lúc)
            typed_so_far = ""
            for idx_ch, ch in enumerate(kw):
                if _STOP_FLAGS.get(job_uid):
                    return [], False, ""
                typed_so_far += ch
                val_js = json.dumps(typed_so_far, ensure_ascii=False)
                ch_js = json.dumps(ch, ensure_ascii=False)
                chrome.exec_js(f'''(() => {{
                    const inp = document.querySelector('input[data-e2e="searchbar-input"], input[type="text"]');
                    if (!inp) return "NO_INP";
                    inp.focus();
                    inp.dispatchEvent(new KeyboardEvent("keydown", {{key: {ch_js}, bubbles: true}}));
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
                    setter.call(inp, {val_js});
                    inp.dispatchEvent(new InputEvent("input", {{bubbles: true, inputType: "insertText", data: {ch_js}}}));
                    inp.dispatchEvent(new KeyboardEvent("keyup", {{key: {ch_js}, bubbles: true}}));
                    return "OK";
                }})()''')
                delay_ch = _rnd.uniform(0.11, 0.24)
                if ch == " " or (idx_ch > 0 and idx_ch % 4 == 0):
                    delay_ch += _rnd.uniform(0.12, 0.28)
                time.sleep(delay_ch)

            # 3. Dừng nhẹ như người thật xem gợi ý rồi mới bấm Tìm kiếm / Enter
            time.sleep(_rnd.uniform(0.55, 1.05))
            chrome.exec_js('''(() => {
                const inp = document.querySelector('input[data-e2e="searchbar-input"], input[type="text"]');
                const btn = document.querySelector('button[data-e2e="searchbar-button"], [data-e2e="searchbar-button"]');
                if (inp) {
                    inp.dispatchEvent(new Event("change", {bubbles: true}));
                }
                if (btn) {
                    btn.dispatchEvent(new PointerEvent("pointerdown", {bubbles: true}));
                    btn.dispatchEvent(new MouseEvent("mousedown", {bubbles: true}));
                    btn.dispatchEvent(new MouseEvent("mouseup", {bubbles: true}));
                    btn.click();
                } else if (inp) {
                    inp.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true}));
                    inp.dispatchEvent(new KeyboardEvent("keyup", {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true}));
                }
                return "SUBMITTED";
            })()''')
            time.sleep(_rnd.uniform(2.2, 3.0))
            now_href = chrome.exec_js("location.href || ''")
            if "/search/" in now_href:
                break
            time.sleep(1.0)
    else:
        search_url = f"https://www.douyin.com/jingxuan/search/{urllib.parse.quote(kw)}?type=general"
        chrome.navigate(search_url)

    # Đợi các thẻ video kết quả (waterfall_item_<id>) xuất hiện trên trang tìm kiếm (tối đa 15s)
    for _ in range(15):
        if _STOP_FLAGS.get(job_uid):
            return [], False, ""
        time.sleep(1.0)
        cap_hit, cap_reason = _live_chrome_check_captcha(chrome)
        if cap_hit:
            return [], True, cap_reason
        cnt_s = chrome.exec_js('''(() => {
            const wf = document.querySelectorAll('[id^="waterfall_item_"]').length;
            const lnk = document.querySelectorAll('#search-content-area a[href*="/video/"], [data-e2e="scroll-list"] a[href*="/video/"]').length;
            return String(Math.max(wf, lnk));
        })()''')
        if cnt_s.isdigit() and int(cnt_s) >= 5:
            break

    # Cuộn nhẹ 4 lần với nhịp độ tự nhiên để nạp thêm kết quả tìm kiếm
    for _ in range(4):
        if _STOP_FLAGS.get(job_uid):
            break
        scroll_step = _rnd.randint(950, 1550)
        chrome.exec_js(f'''(() => {{
            window.scrollBy(0, {scroll_step});
            document.querySelectorAll('div').forEach(d => {{
                if (d.scrollHeight > d.clientHeight + 250 && d.clientHeight > 300) {{
                    d.scrollTop += {scroll_step};
                }}
            }});
            return "OK";
        }})()''')
        time.sleep(_rnd.uniform(1.3, 2.2))
        cap_hit, cap_reason = _live_chrome_check_captcha(chrome)
        if cap_hit:
            return [], True, cap_reason

    raw = chrome.exec_js('''(() => {
        const seen = new Set();
        const out = [];
        function extractFiberMeta(el) {
            const meta = {vid: "", desc: ""};
            try {
                const fk = Object.keys(el).find(k => k.startsWith("__reactFiber$") || k.startsWith("__reactProps$"));
                if (!fk) return meta;
                let node = el[fk];
                for (let depth = 0; depth < 14 && node; depth++) {
                    const p = node.memoizedProps || node.pendingProps || node;
                    if (p && typeof p === "object") {
                        const aw = p.awemeInfo || p.aweme_info || p.data?.aweme_info || p.item?.aweme_info || p.videoInfo || p.data;
                        if (aw && typeof aw === "object") {
                            if (!meta.desc && typeof aw.desc === "string" && aw.desc.trim()) meta.desc = aw.desc.trim();
                            const v = aw.video;
                            if (v && typeof v === "object") {
                                const cand = v.vid || (v.play_addr && v.play_addr.uri) || (v.playAddr && v.playAddr.uri) || v.uri || "";
                                if (typeof cand === "string" && /^v[0-9a-zA-Z_]{20,40}$/.test(cand)) meta.vid = cand;
                            }
                        }
                        if (meta.vid && meta.desc) break;
                    }
                    node = node.return;
                }
            } catch (e) {}
            return meta;
        }
        document.querySelectorAll('[id^="waterfall_item_"]').forEach(el => {
            const m = (el.id || "").match(/waterfall_item_(\\d{10,})/);
            if (!m) return;
            const id = m[1];
            if (seen.has(id)) return;
            seen.add(id);
            const fm = extractFiberMeta(el);
            const txt = (el.innerText || "").replace(/\\s+/g, " ").trim().slice(0, 220);
            out.push({aweme_id: id, card_text: txt, vid: fm.vid, desc: fm.desc});
        });
        if (out.length === 0) {
            document.querySelectorAll('#search-content-area a[href*="/video/"], [data-e2e="scroll-list"] a[href*="/video/"], a[href*="/video/"]').forEach(a => {
                const m = (a.href || "").match(/\\/video\\/(\\d{10,})/);
                if (!m) return;
                const id = m[1];
                if (seen.has(id)) return;
                seen.add(id);
                const fm = extractFiberMeta(a);
                const txt = (a.innerText || "").replace(/\\s+/g, " ").trim().slice(0, 220);
                out.push({aweme_id: id, card_text: txt, vid: fm.vid, desc: fm.desc});
            });
        }
        return JSON.stringify(out);
    })()''')
    try:
        items = json.loads(raw) if raw and raw.startswith("[") else []
    except Exception:
        items = []
    return items, False, ""


def _live_chrome_capture_video_streams(chrome: _MacLiveChromeDouyin, aweme_id: str, job_uid: str) -> dict:
    """Mở trang /video/<aweme_id> trong đúng cửa sổ Chrome thật, tắt tiếng ngay và bắt link video/audio từ Performance API."""
    chrome.navigate(f"https://www.douyin.com/video/{aweme_id}")

    best_info = {
        "video_urls": [],
        "audio_urls": [],
        "combined_urls": [],
        "real_vids": [],
        "title_cn": "",
        "cookie": "",
        "ua": "",
        "captcha_hit": False,
        "captcha_reason": "",
    }
    t0 = time.time()
    aid_js = json.dumps(str(aweme_id))
    for _ in range(16):
        if _STOP_FLAGS.get(job_uid):
            break
        time.sleep(0.7)
        cap_hit, cap_reason = _live_chrome_check_captcha(chrome)
        if cap_hit:
            best_info["captcha_hit"] = True
            best_info["captcha_reason"] = cap_reason
            return best_info

        raw = chrome.exec_js(f'''(() => {{
            if (!String(location.href || "").includes({aid_js})) {{
                return JSON.stringify({{domUrls: [], urls: [], title: "", cookie: "", ua: ""}});
            }}
            const domUrls = [];
            document.querySelectorAll("video").forEach(v => {{
                try {{
                    v.muted = true;
                    v.volume = 0;
                    if (v.paused) v.play().catch(() => {{}});
                }} catch(e) {{}}
                if (v.currentSrc && /^https?:\\/\\//.test(v.currentSrc)) domUrls.push(v.currentSrc);
                if (v.src && /^https?:\\/\\//.test(v.src)) domUrls.push(v.src);
                v.querySelectorAll("source").forEach(s => {{
                    if (s.src && /^https?:\\/\\//.test(s.src)) domUrls.push(s.src);
                }});
            }});
            const perf = performance.getEntriesByType("resource")
                .map(r => r.name || "")
                .filter(u =>
                    (u.includes("douyinvod.com") || u.includes("zjcdn.com") || u.includes("/aweme/v1/play")) &&
                    !u.includes(".jpg") && !u.includes(".jpeg") && !u.includes(".webp") &&
                    !u.includes(".png") && !u.includes(".js") && !u.includes(".css") &&
                    !u.includes(".svg") && !u.includes(".ico") && !u.includes("ttwid")
                );
            const uniqPerf = Array.from(new Set(perf));
            const uniqDom = Array.from(new Set(domUrls)).filter(u =>
                !u.includes(".jpg") && !u.includes(".jpeg") && !u.includes(".png") && !u.includes(".webp")
            );
            const genericTitles = new Set(["发现更多精彩视频", "抖音精选", "抖音", "抖音搜索", "抖音-记录美好生活", "抖音短视频"]);
            const titleEl = document.querySelector('[data-e2e="video-desc"], [data-e2e="detail-video-info"] h1, h1');
            let title = (titleEl ? titleEl.innerText : "").replace(/\\s+/g, " ").trim();
            title = title.replace(/\\s*-\\s*抖音.*$/, "").trim();
            if (!title || genericTitles.has(title)) {{
                let dt = (document.title || "").replace(/\\s+/g, " ").trim().replace(/\\s*-\\s*抖音.*$/, "").trim();
                if (dt && !genericTitles.has(dt)) title = dt;
                else title = "";
            }}
            const realVids = new Set();
            const addRealVid = (cand) => {{
                if (typeof cand === "string" && /^v[0-3][0-9a-zA-Z_]{{24,36}}$/.test(cand)) realVids.add(cand);
            }};
            // Rút real Douyin vid (v0200.../v0300.../v1e00...) từ React fiber của thẻ video đang phát (TRƯỚC khi tải file)
            document.querySelectorAll("video, [data-e2e='feed-active-video'], [data-e2e='detail-video-info']").forEach(el => {{
                try {{
                    const fk = Object.keys(el).find(k => k.startsWith("__reactFiber$") || k.startsWith("__reactProps$"));
                    if (!fk) return;
                    let node = el[fk];
                    for (let depth = 0; depth < 20 && node; depth++) {{
                        const p = node.memoizedProps || node.pendingProps || node;
                        if (p && typeof p === "object") {{
                            const aw = p.awemeInfo || p.aweme_info || p.videoInfo || p.data?.aweme_info || p.data;
                            if (aw && typeof aw === "object") {{
                                addRealVid(aw.vid);
                                addRealVid(aw.video?.vid);
                                addRealVid(aw.video?.uri);
                                addRealVid(aw.video?.play_addr?.uri);
                                addRealVid(aw.video?.playAddr?.uri);
                                if (Array.isArray(aw.video?.bit_rate)) {{
                                    aw.video.bit_rate.forEach(br => addRealVid(br?.play_addr?.uri));
                                }}
                            }}
                            addRealVid(p.vid);
                            addRealVid(p.videoId);
                        }}
                        node = node.return;
                    }}
                }} catch (e) {{}}
            }});
            // Thử thêm từ thẻ script RENDER_DATA / SSR JSON nếu khớp aweme_id
            if (realVids.size === 0) {{
                try {{
                    const rd = document.getElementById("RENDER_DATA");
                    if (rd && rd.textContent) {{
                        const dec = decodeURIComponent(rd.textContent);
                        const ms = dec.match(/v[0-3][0-9a-zA-Z_]{{24,36}}/g) || [];
                        ms.slice(0, 3).forEach(addRealVid);
                    }}
                }} catch (e) {{}}
            }}
            return JSON.stringify({{
                domUrls: uniqDom,
                urls: uniqPerf,
                realVids: Array.from(realVids),
                title,
                cookie: document.cookie || "",
                ua: navigator.userAgent || ""
            }});
        }})()''')
        try:
            obj = json.loads(raw) if raw and raw.startswith("{") else {}
        except Exception:
            obj = {}
        dom_urls = obj.get("domUrls") or []
        urls = obj.get("urls") or []
        v_urls = [u for u in urls if "media-video" in u]
        a_urls = [u for u in urls if "media-audio" in u]
        perf_combined = [
            u for u in urls
            if "media-video" not in u and "media-audio" not in u
            and ("mime_type=video_mp4" in u or "/video/tos/" in u or "/aweme/v1/play" in u)
        ]
        c_urls = []
        seen_c = set()
        for u in (dom_urls + perf_combined):
            if u not in seen_c:
                seen_c.add(u)
                c_urls.append(u)

        def _br_key(u):
            m = re.search(r"[?&]br=(\d+)", u)
            return int(m.group(1)) if m else 0
        v_urls.sort(key=_br_key, reverse=True)

        best_info["video_urls"] = v_urls
        best_info["audio_urls"] = a_urls
        best_info["combined_urls"] = c_urls
        for rv in (obj.get("realVids") or []):
            if rv and rv not in best_info["real_vids"]:
                best_info["real_vids"].append(rv)
        if obj.get("title"):
            best_info["title_cn"] = obj["title"]
        best_info["cookie"] = obj.get("cookie") or best_info["cookie"]
        best_info["ua"] = obj.get("ua") or best_info["ua"]

        if c_urls or (v_urls and a_urls):
            chrome.exec_js('document.querySelectorAll("video").forEach(v => { try { v.muted = true; v.pause(); } catch(e) {} }); "OK";')
            break
    return best_info


def _extract_vid_from_urls(urls: list) -> str:
    """Chỉ rút trích ID thật của Douyin (v0200.../v0300.../v1e00...), KHÔNG lấy nhầm mã hash CDN /tos-cn-v*/."""
    for u in urls or []:
        m1 = re.search(r"[?&]video_id=(v[0-9a-zA-Z_]{20,40})", u)
        if m1:
            return m1.group(1)
        m2 = re.search(r"/(v[0-3][0-9a-zA-Z_]{24,36})(?:[/.?]|$)", u)
        if m2:
            return m2.group(1)
    return ""


def _download_single_stream_to_file(url: str, headers: dict, dest_path: str) -> tuple:
    """Tải 1 stream HTTP về file đích và kiểm tra khớp Content-Length (>= 99.5%)."""
    expected_len = 0
    with requests.get(url, headers=headers, stream=True, timeout=60) as r:
        if r.status_code != 200:
            return False, 0, f"HTTP {r.status_code}"
        ctype = (r.headers.get("Content-Type") or "").lower()
        if ctype and ("text/html" in ctype or "application/json" in ctype):
            return False, 0, f"Content-Type không phải media ({ctype[:40]})"
        try:
            expected_len = int(r.headers.get("Content-Length") or 0)
        except Exception:
            expected_len = 0
        with open(dest_path, "wb") as wf:
            for chunk in r.iter_content(chunk_size=65536):
                if chunk:
                    wf.write(chunk)
    fsize = os.path.getsize(dest_path) if os.path.exists(dest_path) else 0
    if fsize < 10 * 1024:
        return False, expected_len, f"Stream quá nhỏ ({fsize} bytes)"
    if expected_len > 0 and fsize < int(expected_len * 0.995):
        return False, expected_len, f"Tải thiếu stream ({fsize}/{expected_len} bytes)"
    return True, expected_len, "OK"


def _download_and_verify_live_streams(stream_info: dict, out_path: str) -> tuple:
    """
    Tải và xác thực file MP4 từ stream bắt được trên Google Chrome thật:
    - Nếu có link MP4 gộp sẵn (combined_urls): tải trực tiếp & verify.
    - Nếu là DASH (media-video + media-audio): tải song song video+audio rồi ghép lossless bằng ffmpeg -c copy & verify.
    """
    ua = stream_info.get("ua") or "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    headers = {
        "User-Agent": ua,
        "Referer": "https://www.douyin.com/",
        "Cookie": stream_info.get("cookie") or "",
    }
    tmp_path = out_path + ".part.mp4"
    last_reason = "Không tìm thấy link tải video hợp lệ"

    for u in (stream_info.get("combined_urls") or [])[:3]:
        try:
            ok_dl, exp_len, rsn = _download_single_stream_to_file(u, headers, tmp_path)
            if not ok_dl:
                last_reason = rsn
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                continue
            ok_mp4, reason_mp4 = _verify_mp4_integrity(tmp_path, expected_bytes=exp_len, require_audio=True)
            if ok_mp4:
                os.replace(tmp_path, out_path)
                return True, "OK"
            last_reason = reason_mp4
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception as e:
            last_reason = str(e)[:90]
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

    v_urls = stream_info.get("video_urls") or []
    a_urls = stream_info.get("audio_urls") or []
    if v_urls and a_urls:
        tmp_v = out_path + ".v.mp4"
        tmp_a = out_path + ".a.mp4"
        try:
            with ThreadPoolExecutor(max_workers=2) as pair_ex:
                fv = pair_ex.submit(_download_single_stream_to_file, v_urls[0], headers, tmp_v)
                fa = pair_ex.submit(_download_single_stream_to_file, a_urls[0], headers, tmp_a)
                ok_v, _, rsn_v = fv.result()
                ok_a, _, rsn_a = fa.result()
            if not ok_v:
                return False, f"Lỗi tải video stream: {rsn_v}"
            if not ok_a:
                return False, f"Lỗi tải audio stream: {rsn_a}"

            mux = subprocess.run(
                [
                    FFMPEG_PATH, "-y", "-v", "error",
                    "-i", tmp_v, "-i", tmp_a,
                    "-c", "copy", "-movflags", "+faststart",
                    "-f", "mp4", tmp_path,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                timeout=45,
            )
            if mux.returncode != 0:
                return False, f"Lỗi ghép video+audio: {(mux.stderr or '')[:100]}"
            ok_mp4, reason_mp4 = _verify_mp4_integrity(tmp_path, require_audio=True)
            if ok_mp4:
                os.replace(tmp_path, out_path)
                return True, "OK"
            return False, reason_mp4
        except Exception as e:
            return False, str(e)[:100]
        finally:
            for p_tmp in (tmp_v, tmp_a, tmp_path):
                if os.path.exists(p_tmp):
                    try:
                        os.remove(p_tmp)
                    except Exception:
                        pass

    return False, last_reason


def _run_download_via_mac_live_chrome(
    job_uid: str,
    brand_key: str,
    brand_name: str,
    batch_name: str,
    batch_dir: str,
    target_count: int,
    keywords: list,
) -> tuple:
    """
    Quy trình tải bằng CHÍNH Google Chrome thật của người dùng trên macOS (mở 'Cửa sổ mới'
    trong đúng profile đã đăng nhập Douyin) + tải song song 3 luồng MP4 ở nền.
    """
    global _LAST_DOUYIN_SEARCH_TS, _LAST_DOUYIN_VIDEO_NAV_TS, _CAPTCHA_CIRCUIT_OPEN
    chrome = _MacLiveChromeDouyin()
    chrome.ensure_window(initial_url="https://www.douyin.com/", activate_window=False)
    wdb.add_process_log(
        job_uid,
        "🥷 Đã mở 1 tab chạy ngầm ở cuối thanh tab Google Chrome (đúng profile Douyin của bạn — không bật cửa sổ mới, không chiếm màn hình)!",
        "info",
    )

    downloaded_now = 0
    captcha_hit = False
    captcha_reason = ""
    session_seen_ids = set()
    seq_counter = 0

    def _format_dup_source(dup_info: dict) -> str:
        if not dup_info:
            return "hệ thống"
        mb = str(dup_info.get("matched_brand") or "").strip()
        mbatch = str(dup_info.get("matched_batch") or "").strip()
        if mb == brand_key:
            return f"chính kênh này ({mbatch})" if mbatch else "chính kênh này"
        return f"kênh '{mb}' ({mbatch})" if mbatch else f"kênh '{mb}'"

    def _handle_completed_future(fut, meta):
        nonlocal downloaded_now
        all_vids = list(meta.get("claimed_vids") or [])
        try:
            ok_dl, reason_dl = fut.result()
        except Exception as e_f:
            ok_dl, reason_dl = False, str(e_f)[:90]
        try:
            if ok_dl and os.path.exists(meta["out_path"]):
                # LỚP CHỐNG TRÙNG CUỐI (CHẮC CHẮN 100%): đọc thẳng vid:v0200... thật trong byte MP4 trước khi chấp nhận file!
                mp4_vid = wdb._extract_vid_fast(meta["out_path"])
                final_vid = mp4_vid if wdb.is_real_douyin_vid(mp4_vid) else (meta["vid_primary"] if wdb.is_real_douyin_vid(meta["vid_primary"]) else mp4_vid)
                if final_vid:
                    ok_vid_claim, dup_after = wdb.claim_inflight_vid_after_download(
                        brand_key=brand_key,
                        mp4_vid=final_vid,
                        own_vids=all_vids,
                    )
                    if not ok_vid_claim:
                        try:
                            os.remove(meta["out_path"])
                        except Exception:
                            pass
                        wdb.add_process_log(
                            job_uid,
                            f"⏭️ Bỏ qua video trùng ID Douyin ({final_vid}) — đã có ở {_format_dup_source(dup_after)}: {meta['safe_vi'][:45]}",
                            "warning",
                        )
                        return
                    if final_vid not in all_vids:
                        all_vids.append(final_vid)

                fsize = os.path.getsize(meta["out_path"])
                wdb.record_downloaded_video(
                    brand_key=brand_key,
                    aweme_id=meta["aweme_id"],
                    vid=final_vid,
                    title_cn=meta["title_cn"],
                    title_vi=meta["title_vi"],
                    search_keyword=meta["kw"],
                    batch_name=batch_name,
                    file_path=meta["out_path"],
                    file_size=fsize,
                )
                downloaded_now += 1
                wdb.update_download_job(job_uid, downloaded_count=downloaded_now)
                wdb.add_process_log(
                    job_uid,
                    f"✅ [{downloaded_now}/{target_count}] Đã tải: {meta['out_name']} ({fsize / (1024 * 1024):.1f} MB)",
                    "success",
                )
            else:
                if os.path.exists(meta["out_path"]):
                    try:
                        os.remove(meta["out_path"])
                    except Exception:
                        pass
                wdb.add_process_log(
                    job_uid,
                    f"⚠️ Bỏ qua video hỏng/không tải được ({reason_dl}): {meta['safe_vi'][:45]}",
                    "warning",
                )
        finally:
            wdb.release_inflight_video(
                aweme_id=meta["aweme_id"],
                vids=all_vids,
                title_cn=meta["title_cn"],
                title_vi=meta["title_vi"],
            )

    def _finish_pending(pending_list):
        still = []
        for fut, meta in pending_list:
            if fut.done():
                _handle_completed_future(fut, meta)
            else:
                still.append((fut, meta))
        return still

    pending = []
    try:
        with ThreadPoolExecutor(max_workers=3) as dl_ex:
            for kw in keywords:
                if downloaded_now >= target_count or _STOP_FLAGS.get(job_uid):
                    break
                if _CAPTCHA_CIRCUIT_OPEN:
                    captcha_hit = True
                    captcha_reason = "Douyin đang yêu cầu xác minh CAPTCHA trên Chrome — đã tạm dừng các kênh song song để bạn xác minh thủ công."
                    wdb.add_process_log(job_uid, f"🛑 {captcha_reason}", "error")
                    break

                # Điều phối xếp hàng bước gõ tìm kiếm trên Douyin giữa các kênh chạy song song (tránh 10 tab cùng bắn search 1 lúc trên 1 cookie/IP)
                with _DOUYIN_SEARCH_LOCK:
                    if _CAPTCHA_CIRCUIT_OPEN or _STOP_FLAGS.get(job_uid):
                        if _CAPTCHA_CIRCUIT_OPEN:
                            captcha_hit = True
                            captcha_reason = "Douyin đang yêu cầu xác minh CAPTCHA trên Chrome — đã tạm dừng để bạn xác minh thủ công."
                            wdb.add_process_log(job_uid, f"🛑 {captcha_reason}", "error")
                        break
                    import random as _rnd_pace
                    gap_s = _rnd_pace.uniform(4.2, 6.8) - (time.time() - _LAST_DOUYIN_SEARCH_TS)
                    if gap_s > 0:
                        time.sleep(gap_s)
                    wdb.add_process_log(job_uid, f"🔎 Đang tìm trên Douyin (Chrome thật) với từ khóa: {kw}", "info")
                    candidates, cap_hit, cap_reason = _live_chrome_collect_search_candidates(chrome, kw, job_uid)
                    _LAST_DOUYIN_SEARCH_TS = time.time()
                    if cap_hit:
                        _CAPTCHA_CIRCUIT_OPEN = True
                if cap_hit:
                    captcha_hit = True
                    captcha_reason = cap_reason or "Phát hiện CAPTCHA trên Douyin!"
                    wdb.add_process_log(job_uid, f"🛑 CẢNH BÁO CAPTCHA: {captcha_reason} (Bấm '🔓 Xác minh CAPTCHA' khi bạn rảnh rồi bấm Tải lại — không tự bật đè màn hình)", "error")
                    _send_mac_notification("🛑 Douyin gặp CAPTCHA", f"{brand_name}: Bấm 'Xác minh CAPTCHA' trên Dashboard khi rảnh để tiếp tục.")
                    break

                fresh_candidates = []
                skipped_dup_cnt = 0
                for cand in candidates:
                    aid = str(cand.get("aweme_id") or "").strip()
                    if not aid or aid in session_seen_ids:
                        continue
                    session_seen_ids.add(aid)
                    card_vid = str(cand.get("vid") or "").strip()
                    card_desc = str(cand.get("desc") or "").strip()
                    if wdb.find_duplicate_video_info(aweme_id=aid, vid=card_vid, title_cn=card_desc):
                        skipped_dup_cnt += 1
                        continue
                    fresh_candidates.append(cand)

                wdb.add_process_log(
                    job_uid,
                    f"📦 Từ khóa '{kw}': tìm thấy {len(candidates)} video → bỏ {skipped_dup_cnt} trùng, còn {len(fresh_candidates)} video mới chưa trùng kênh nào.",
                    "info",
                )

                for cand in fresh_candidates:
                    pending = _finish_pending(pending)
                    if _STOP_FLAGS.get(job_uid):
                        break
                    if downloaded_now + len(pending) >= target_count:
                        for fut, meta in pending:
                            _handle_completed_future(fut, meta)
                        pending = []
                        if downloaded_now >= target_count:
                            break
                    while len(pending) >= 3 and not _STOP_FLAGS.get(job_uid):
                        time.sleep(0.3)
                        pending = _finish_pending(pending)

                    aid = cand["aweme_id"]
                    if _CAPTCHA_CIRCUIT_OPEN:
                        captcha_hit = True
                        captcha_reason = "Douyin đang yêu cầu xác minh CAPTCHA trên Chrome — đã tạm dừng để bạn xác minh thủ công."
                        wdb.add_process_log(job_uid, f"🛑 {captcha_reason}", "error")
                        break
                    with _DOUYIN_VIDEO_NAV_LOCK:
                        if _CAPTCHA_CIRCUIT_OPEN or _STOP_FLAGS.get(job_uid):
                            break
                        import random as _rnd_vnav
                        nav_gap = _rnd_vnav.uniform(1.6, 2.8) - (time.time() - _LAST_DOUYIN_VIDEO_NAV_TS)
                        if nav_gap > 0:
                            time.sleep(nav_gap)
                        s_info = _live_chrome_capture_video_streams(chrome, aid, job_uid)
                        _LAST_DOUYIN_VIDEO_NAV_TS = time.time()
                        if s_info.get("captcha_hit"):
                            _CAPTCHA_CIRCUIT_OPEN = True
                    if s_info.get("captcha_hit"):
                        captcha_hit = True
                        captcha_reason = s_info.get("captcha_reason") or "Phát hiện CAPTCHA trên trang video Douyin!"
                        wdb.add_process_log(job_uid, f"🛑 CẢNH BÁO CAPTCHA: {captcha_reason} (Bấm '🔓 Xác minh CAPTCHA' khi rảnh rồi Tải lại)", "error")
                        _send_mac_notification("🛑 Douyin gặp CAPTCHA", f"{brand_name}: Bấm 'Xác minh CAPTCHA' trên Dashboard khi rảnh để tiếp tục.")
                        break

                    all_stream_urls = (s_info.get("combined_urls") or []) + (s_info.get("video_urls") or [])
                    if not all_stream_urls:
                        continue

                    cand_vids = []
                    for rv in (list(s_info.get("real_vids") or []) + [cand.get("vid"), _extract_vid_from_urls(all_stream_urls)]):
                        rvs = str(rv or "").strip()
                        if rvs and wdb.is_real_douyin_vid(rvs) and rvs not in cand_vids:
                            cand_vids.append(rvs)
                    vid_primary = cand_vids[0] if cand_vids else ""

                    raw_t = (s_info.get("title_cn") or cand.get("desc") or "").strip()
                    if raw_t in {"发现更多精彩视频", "抖音精选", "抖音", "抖音搜索", "抖音-记录美好生活", "抖音短视频"}:
                        raw_t = ""
                    card_t = re.sub(r"^\d{1,2}:\d{2}\s*", "", str(cand.get("card_text") or "").strip()).strip()
                    title_cn = (raw_t or card_t or "").strip()
                    title_vi = _translate_title_to_vi(title_cn)

                    # LỚP CHỐNG TRÙNG TRƯỚC KHI TẢI (kiểm tra cả kênh hiện tại + mọi kênh khác + kênh đang tải song song + Drive)
                    claimed_ok, dup_before = wdb.try_claim_inflight_video(
                        brand_key=brand_key,
                        aweme_id=aid,
                        vids=cand_vids,
                        title_cn=title_cn,
                        title_vi=title_vi,
                    )
                    if not claimed_ok:
                        wdb.add_process_log(
                            job_uid,
                            f"⏭️ Bỏ qua trước khi tải (trùng với {_format_dup_source(dup_before)}): {_sanitize_filename(title_vi)[:45]}",
                            "info",
                        )
                        continue

                    safe_vi = _sanitize_filename(title_vi)
                    date_str = datetime.now().strftime("%Y%m%d")
                    seq_counter += 1
                    seq_str = str(seq_counter).zfill(3)
                    out_name = f"{date_str}_{seq_str}_{safe_vi}.mp4"
                    out_path = os.path.join(batch_dir, out_name)

                    meta = {
                        "aweme_id": aid,
                        "vid_primary": vid_primary,
                        "claimed_vids": list(cand_vids),
                        "title_cn": title_cn,
                        "title_vi": title_vi,
                        "safe_vi": safe_vi,
                        "kw": kw,
                        "out_name": out_name,
                        "out_path": out_path,
                    }
                    fut = dl_ex.submit(_download_and_verify_live_streams, s_info, out_path)
                    pending.append((fut, meta))

                if captcha_hit:
                    break

            for fut, meta in pending:
                _handle_completed_future(fut, meta)
            pending = []
    finally:
        # Luôn đóng đúng tab Douyin của kênh vừa tải xong (trừ khi gặp CAPTCHA để người dùng xác minh)
        if not captcha_hit:
            chrome.close_if_idle()

    return downloaded_now, captcha_hit, captcha_reason


def _run_download_job(job_uid: str):
    job = wdb.get_download_job(job_uid)
    if not job:
        return
    if _CAPTCHA_CIRCUIT_OPEN:
        msg_cap = "Đã tạm dừng do Douyin đang hiển thị CAPTCHA trên Chrome — vui lòng xác minh thủ công trên Chrome rồi bấm tải lại."
        wdb.update_download_job(
            job_uid,
            status="captcha",
            error_msg=msg_cap,
            finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        wdb.add_process_log(job_uid, f"🛑 {msg_cap}", "error")
        return

    brand_key = job["brand_key"]
    brand_name = job["brand_name"]
    target_count = int(job["target_count"] or 10)
    batch_name = job["batch_name"]
    batch_dir = job["batch_dir"]
    auto_edit = bool(job.get("auto_edit"))

    brands_dict = _load_brands_dict(include_disabled=True)
    b_cfg = brands_dict.get(brand_key, {})
    channel_dir = os.path.join(AFFILIATE_ROOT, brand_name)
    douyin_root = os.path.join(channel_dir, "Video_douyin")

    wdb.update_download_job(job_uid, status="running", error_msg="")
    wdb.add_process_log(job_uid, f"🔄 Đang đồng bộ video Douyin của tất cả các kênh (kể cả kênh cũ/tắt) vào Database (chống trùng chéo)...", "info")
    synced = wdb.sync_all_brands_douyin_folders_to_db(AFFILIATE_ROOT, brands_dict)
    if synced:
        wdb.add_process_log(job_uid, f"📚 Đã đồng bộ thêm {synced} video cũ từ các kênh vào SQLite DB.", "info")
    # Kéo & hợp nhất danh sách chống trùng chéo Mac <-> Windows từ Google Drive
    try:
        from gdrive_video_uploader import sync_douyin_dedup_with_drive
        dd_res = sync_douyin_dedup_with_drive(pull_only=False)
        if dd_res.get("success"):
            wdb.add_process_log(job_uid, f"☁️ {dd_res['message']}", "info")
    except Exception:
        pass

    stats = wdb.get_brand_db_stats(brand_key)
    tags = b_cfg.get("youtube_tags") or []
    keywords = _generate_gemini_search_keywords(brand_key, brand_name, tags, stats.get("recent_keywords") or [])
    wdb.update_download_job(job_uid, keywords_json=json.dumps(keywords, ensure_ascii=False))
    wdb.add_process_log(job_uid, f"✨ Gemini AI đề xuất từ khóa Douyin: {', '.join(keywords)}", "info")

    os.makedirs(batch_dir, exist_ok=True)

    downloaded_now = 0
    captcha_hit = False
    captcha_reason = ""
    session_seen_ids = set()

    try:
        # ƯU TIÊN TUYỆT ĐỐI trên macOS: Mở 'Cửa sổ mới' trong chính Google Chrome thật (đúng profile đã đăng nhập Douyin)
        if sys.platform == "darwin" and _MacLiveChromeDouyin.is_chrome_running():
            downloaded_now, captcha_hit, captcha_reason = _run_download_via_mac_live_chrome(
                job_uid=job_uid,
                brand_key=brand_key,
                brand_name=brand_name,
                batch_name=batch_name,
                batch_dir=batch_dir,
                target_count=target_count,
                keywords=keywords,
            )
        else:
            os.makedirs(BROWSER_PROFILE_DIR, exist_ok=True)
            auto_js_code = ""
            if os.path.exists(AUTO_JS_PATH):
                with open(AUTO_JS_PATH, "r", encoding="utf-8") as f:
                    auto_js_code = f.read()

            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = None
                context = None
                using_cdp = False
                try:
                    browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222", timeout=2500)
                    context = browser.contexts[0] if browser.contexts else browser.new_context()
                    using_cdp = True
                    wdb.add_process_log(job_uid, "🔗 Đã kết nối Chrome đang mở sẵn (CDP 9222).", "info")
                except Exception:
                    launch_errs = []
                    for _ch in ("chrome", "msedge", None):
                        try:
                            kw_launch = {
                                "user_data_dir": BROWSER_PROFILE_DIR,
                                "headless": False,
                                "viewport": {"width": 1280, "height": 860},
                                "args": ["--disable-blink-features=AutomationControlled", "--new-window"],
                            }
                            if _ch:
                                kw_launch["channel"] = _ch
                            context = p.chromium.launch_persistent_context(**kw_launch)
                            wdb.add_process_log(job_uid, f"🌐 Đã mở cửa sổ mới trình duyệt ({_ch or 'chromium'}) để tải Douyin (lưu sẵn đăng nhập).", "info")
                            break
                        except Exception as _e_l:
                            launch_errs.append(f"{_ch or 'chromium'}: {_e_l}")
                    if context is None:
                        raise RuntimeError("Không mở được trình duyệt nào: " + " | ".join(launch_errs))

                page = context.new_page()
                captured_api_videos = []

                def _on_response(resp):
                    try:
                        u = resp.url
                        if "/aweme/v1/web/general/search" in u or "/aweme/v1/web/search/item" in u:
                            if resp.status == 200:
                                js = resp.json()
                                extracted = _extract_search_videos_from_api_payload(js)
                                if extracted:
                                    captured_api_videos.extend(extracted)
                    except Exception:
                        pass

                page.on("response", _on_response)

                try:
                    for kw in keywords:
                        if downloaded_now >= target_count or _STOP_FLAGS.get(job_uid):
                            break

                        captured_api_videos.clear()
                        wdb.add_process_log(job_uid, f"🔎 Đang tìm trên Douyin với từ khóa: {kw}", "info")
                        try:
                            import random as _rnd_pw
                            if "douyin.com" not in (page.url or ""):
                                page.goto("https://www.douyin.com/jingxuan", wait_until="domcontentloaded", timeout=35000)
                                page.wait_for_timeout(_rnd_pw.randint(1800, 2800))
                            s_inp = page.locator('input[data-e2e="searchbar-input"], input[type="text"]').first
                            if s_inp.count() > 0:
                                s_inp.click(timeout=5000)
                                page.wait_for_timeout(_rnd_pw.randint(350, 650))
                                s_inp.fill("")
                                page.keyboard.type(kw, delay=_rnd_pw.randint(115, 220))
                                page.wait_for_timeout(_rnd_pw.randint(550, 1000))
                                page.keyboard.press("Enter")
                                page.wait_for_timeout(_rnd_pw.randint(3000, 4200))
                            else:
                                search_url = f"https://www.douyin.com/search/{urllib.parse.quote(kw)}?type=video"
                                page.goto(search_url, wait_until="domcontentloaded", timeout=35000)
                                page.wait_for_timeout(3500)
                        except Exception:
                            search_url = f"https://www.douyin.com/search/{urllib.parse.quote(kw)}?type=video"
                            page.goto(search_url, wait_until="domcontentloaded", timeout=35000)
                            page.wait_for_timeout(3500)

                        # Inject download_video_douyin_auto.js ở chế độ tự động
                        if auto_js_code:
                            try:
                                page.evaluate("window.__DY_AUTO_HEADLESS_MODE = true;")
                                page.evaluate(auto_js_code)
                            except Exception:
                                pass

                        # Kiểm tra CAPTCHA
                        try:
                            cap_res = page.evaluate("() => window.__dyAutoCheckCaptcha ? window.__dyAutoCheckCaptcha() : {detected: false}")
                        except Exception:
                            cap_res = {"detected": False}
                        if isinstance(cap_res, dict) and cap_res.get("detected"):
                            captcha_hit = True
                            captcha_reason = cap_res.get("reason") or "Phát hiện CAPTCHA trên Douyin!"
                            wdb.add_process_log(job_uid, f"🛑 CẢNH BÁO CAPTCHA: {captcha_reason}", "error")
                            break

                        # Cuộn trang để tải thêm kết quả tìm kiếm
                        for _ in range(4):
                            if _STOP_FLAGS.get(job_uid):
                                break
                            page.evaluate("window.scrollBy(0, 1500)")
                            page.wait_for_timeout(1200)
                            try:
                                cap_res = page.evaluate("() => window.__dyAutoCheckCaptcha ? window.__dyAutoCheckCaptcha() : {detected: false}")
                                if isinstance(cap_res, dict) and cap_res.get("detected"):
                                    captcha_hit = True
                                    captcha_reason = cap_res.get("reason") or "Phát hiện CAPTCHA khi cuộn trang Douyin!"
                                    break
                            except Exception:
                                pass

                        if captcha_hit:
                            wdb.add_process_log(job_uid, f"🛑 CẢNH BÁO CAPTCHA: {captcha_reason}", "error")
                            break

                        # Gom ứng viên từ API Search + DOM React fiber (từ download_video_douyin_auto.js)
                        dom_candidates = []
                        try:
                            dom_candidates = page.evaluate("() => window.__dyAutoExtractSearchVideos ? window.__dyAutoExtractSearchVideos() : []") or []
                        except Exception:
                            dom_candidates = []

                        all_candidates = list(captured_api_videos) + list(dom_candidates)
                        wdb.add_process_log(job_uid, f"📦 Từ khóa '{kw}' thu được {len(all_candidates)} video ứng viên.", "info")

                        # Lấy cookies từ context để tải file trực tiếp tốc độ cao
                        cookies = context.cookies("https://www.douyin.com")
                        cookie_header = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
                        dl_headers = {
                            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                            "Referer": "https://www.douyin.com/",
                            "Cookie": cookie_header,
                        }

                        for item in all_candidates:
                            if downloaded_now >= target_count or _STOP_FLAGS.get(job_uid):
                                break
                            aweme_id = str(item.get("aweme_id") or "").strip()
                            vids = [str(vv).strip() for vv in (item.get("vids") or []) if str(vv).strip()]
                            real_vids = [vv for vv in vids if wdb.is_real_douyin_vid(vv)]
                            vid_primary = real_vids[0] if real_vids else (vids[0] if vids else "")
                            if not aweme_id or aweme_id in session_seen_ids:
                                continue
                            session_seen_ids.add(aweme_id)

                            urls = item.get("urlCandidates") or ([item["videoUrl"]] if item.get("videoUrl") else [])
                            if not urls:
                                continue

                            title_cn = str(item.get("desc") or "").strip()
                            title_vi = _translate_title_to_vi(title_cn)

                            # Chống trùng toàn hệ thống + giữ chỗ nguyên tử cho kênh chạy song song (Windows/Playwright)
                            claimed_ok, dup_pw = wdb.try_claim_inflight_video(
                                brand_key=brand_key,
                                aweme_id=aweme_id,
                                vids=vids,
                                title_cn=title_cn,
                                title_vi=title_vi,
                            )
                            if not claimed_ok:
                                continue

                            safe_vi = _sanitize_filename(title_vi)
                            date_str = str(item.get("dateStr") or datetime.now().strftime("%Y%m%d"))
                            seq_str = str(downloaded_now + 1).zfill(3)
                            out_name = f"{date_str}_{seq_str}_{safe_vi}.mp4"
                            out_path = os.path.join(batch_dir, out_name)
                            tmp_path = out_path + ".part"

                            saved_ok = False
                            dup_skipped_after = False
                            final_vid = vid_primary
                            last_verify_reason = ""
                            try:
                                for u in urls[:3]:
                                    try:
                                        expected_len = 0
                                        with requests.get(u, headers=dl_headers, stream=True, timeout=45) as r:
                                            if r.status_code != 200:
                                                continue
                                            try:
                                                expected_len = int(r.headers.get("Content-Length") or 0)
                                            except Exception:
                                                expected_len = 0
                                            with open(tmp_path, "wb") as wf:
                                                for chunk in r.iter_content(chunk_size=65536):
                                                    if chunk:
                                                        wf.write(chunk)
                                        ok_mp4, reason_mp4 = _verify_mp4_integrity(tmp_path, expected_bytes=expected_len)
                                        if ok_mp4:
                                            mp4_vid = wdb._extract_vid_fast(tmp_path)
                                            if wdb.is_real_douyin_vid(mp4_vid):
                                                final_vid = mp4_vid
                                                ok_vc, dup_after_pw = wdb.claim_inflight_vid_after_download(
                                                    brand_key=brand_key,
                                                    mp4_vid=mp4_vid,
                                                    own_vids=vids,
                                                )
                                                if not ok_vc:
                                                    if os.path.exists(tmp_path):
                                                        os.remove(tmp_path)
                                                    dup_skipped_after = True
                                                    mb_pw = dup_after_pw.get("matched_brand") or "kênh khác"
                                                    wdb.add_process_log(
                                                        job_uid,
                                                        f"⏭️ Bỏ qua video trùng ID Douyin ({mp4_vid}) — đã có ở '{mb_pw}': {safe_vi[:45]}",
                                                        "warning",
                                                    )
                                                    break
                                            os.replace(tmp_path, out_path)
                                            saved_ok = True
                                            break
                                        last_verify_reason = reason_mp4
                                        if os.path.exists(tmp_path):
                                            os.remove(tmp_path)
                                    except Exception as e_dl:
                                        last_verify_reason = str(e_dl)[:80]
                                        if os.path.exists(tmp_path):
                                            try:
                                                os.remove(tmp_path)
                                            except Exception:
                                                pass

                                if not saved_ok and not dup_skipped_after and last_verify_reason:
                                    wdb.add_process_log(
                                        job_uid,
                                        f"⚠️ Bỏ qua video hỏng/tải thiếu ({last_verify_reason}): {safe_vi[:45]}",
                                        "warning",
                                    )

                                if saved_ok:
                                    fsize = os.path.getsize(out_path)
                                    wdb.record_downloaded_video(
                                        brand_key=brand_key,
                                        aweme_id=aweme_id,
                                        vid=final_vid,
                                        title_cn=title_cn,
                                        title_vi=title_vi,
                                        search_keyword=kw,
                                        batch_name=batch_name,
                                        file_path=out_path,
                                        file_size=fsize,
                                    )
                                    downloaded_now += 1
                                    wdb.update_download_job(job_uid, downloaded_count=downloaded_now)
                                    wdb.add_process_log(
                                        job_uid,
                                        f"✅ [{downloaded_now}/{target_count}] Đã tải: {out_name} ({fsize / (1024 * 1024):.1f} MB)",
                                        "success",
                                    )
                                    time.sleep(0.5)
                            finally:
                                wdb.release_inflight_video(
                                    aweme_id=aweme_id,
                                    vid=final_vid,
                                    vids=vids,
                                    title_cn=title_cn,
                                    title_vi=title_vi,
                                )
                finally:
                    try:
                        page.close()
                    except Exception:
                        pass
                    if not using_cdp and context:
                        try:
                            context.close()
                        except Exception:
                            pass
                    if using_cdp and browser:
                        try:
                            browser.close()
                        except Exception:
                            pass

        if captcha_hit:
            wdb.update_download_job(
                job_uid,
                status="captcha",
                captcha_detected=1,
                error_msg=captcha_reason,
                finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )
            _send_mac_notification("⚠️ Douyin báo CAPTCHA!", f"Kênh {brand_name} gặp CAPTCHA: {captcha_reason}")
        elif _STOP_FLAGS.get(job_uid):
            wdb.update_download_job(
                job_uid,
                status="stopped",
                error_msg="Đã dừng bởi người dùng",
                finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )
        else:
            wdb.update_download_job(
                job_uid,
                status="completed",
                downloaded_count=downloaded_now,
                finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )
            wdb.add_process_log(
                job_uid,
                f"🎉 Hoàn tất tải {downloaded_now}/{target_count} video vào '{batch_name}'!",
                "success",
            )
            if downloaded_now > 0:
                try:
                    from gdrive_video_uploader import sync_douyin_dedup_with_drive
                    dd_after = sync_douyin_dedup_with_drive(pull_only=False)
                    if dd_after.get("success"):
                        wdb.add_process_log(job_uid, f"☁️ {dd_after['message']}", "info")
                except Exception:
                    pass
            _send_mac_notification(
                f"📥 Tải xong {brand_name} ({batch_name})",
                f"Đã tải {downloaded_now}/{target_count} video mới (không trùng). Sẵn sàng Edit!",
            )
            if auto_edit and downloaded_now > 0:
                _trigger_edit_for_job(job_uid)

    except Exception as exc:
        clean_err = str(exc)
        if len(clean_err) > 260:
            clean_err = clean_err[:260] + "..."
        wdb.update_download_job(
            job_uid,
            status="error",
            error_msg=clean_err,
            finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        wdb.add_process_log(job_uid, f"❌ Lỗi quy trình tải: {clean_err}", "error")
        _send_mac_notification("❌ Lỗi tải video Douyin", f"{brand_name}: {clean_err[:100]}")


def _run_job_with_slot(job_uid: str):
    global _ACTIVE_WORKERS
    try:
        _run_download_job(job_uid)
    except Exception:
        pass
    finally:
        with _ACTIVE_WORKERS_LOCK:
            _ACTIVE_WORKERS = max(0, _ACTIVE_WORKERS - 1)
        _JOB_QUEUE.task_done()


def _worker_loop():
    global _ACTIVE_WORKERS
    while True:
        job_uid = _JOB_QUEUE.get()
        while True:
            with _ACTIVE_WORKERS_LOCK:
                if _ACTIVE_WORKERS < max(1, int(_MAX_CONCURRENT_CHANNELS or 3)):
                    _ACTIVE_WORKERS += 1
                    break
            time.sleep(0.35)
        threading.Thread(target=_run_job_with_slot, args=(job_uid,), daemon=True).start()


def _ensure_worker_started():
    global _WORKER_STARTED
    with _WORKER_LOCK:
        if not _WORKER_STARTED:
            t = threading.Thread(target=_worker_loop, daemon=True)
            t.start()
            _WORKER_STARTED = True


def _is_pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def _trigger_edit_for_job(job_uid: str) -> dict:
    job = wdb.get_download_job(job_uid)
    if not job:
        return {"success": False, "message": "Không tìm thấy tác vụ tải."}
    batch_dir = job.get("batch_dir") or ""
    if not batch_dir or not os.path.isdir(batch_dir):
        return {"success": False, "message": f"Thư mục đợt không tồn tại: {batch_dir}"}

    os.makedirs(EDIT_LOGS_DIR, exist_ok=True)
    log_path = os.path.join(EDIT_LOGS_DIR, f"{job_uid}.log")
    pid_file = os.path.join(EDIT_LOGS_DIR, f"{job_uid}.pid")
    done_file = os.path.join(EDIT_LOGS_DIR, f"{job_uid}.done")
    cancel_file = os.path.join(EDIT_LOGS_DIR, f"{job_uid}.cancelled")
    for p in (pid_file, done_file, cancel_file):
        if os.path.exists(p):
            try:
                os.remove(p)
            except Exception:
                pass

    cmd_script = os.path.join(AFFILIATE_ROOT, "TỰ_ĐỘNG_VIỆT_HÓA_VÀ_RENDER_VIDEO.command")
    runner_sh = os.path.join(EDIT_LOGS_DIR, f"{job_uid}_run.sh")
    with open(log_path, "w", encoding="utf-8") as lf:
        lf.write(f"🎬 Đang mở Terminal chạy ngầm (thu nhỏ vào Dock) Edit: {batch_dir}\n")

    if sys.platform == "darwin" and os.path.exists(cmd_script):
        with open(runner_sh, "w", encoding="utf-8") as sf:
            sf.write(
                "#!/bin/bash\n"
                "export PYTHONIOENCODING=utf-8\n"
                "export PATH=\"/Library/Frameworks/Python.framework/Versions/3.10/bin:/usr/local/bin:$PATH:/opt/homebrew/bin\"\n"
                f'echo $$ > "{pid_file}"\n'
                f'"{cmd_script}" "{batch_dir}" 2>&1 | tee -a "{log_path}"\n'
                'EC=${PIPESTATUS[0]}\n'
                f'echo "$EC" > "{done_file}"\n'
                "exit $EC\n"
            )
        os.chmod(runner_sh, 0o755)
        escaped_sh = runner_sh.replace("\\", "\\\\").replace('"', '\\"')
        term_bg_script = f'''
tell application "System Events"
    set frontApp to name of first application process whose frontmost is true
end tell
tell application "Terminal"
    set newTab to do script "bash \\"{escaped_sh}\\""
    try
        repeat with w in windows
            if (tabs of w) contains newTab then
                set miniaturized of w to true
                exit repeat
            end if
        end repeat
    end try
end tell
if frontApp is not "Terminal" then
    try
        tell application frontApp to activate
    end try
end if
'''
        subprocess.Popen(
            ["osascript", "-e", term_bg_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        term_pid = 0
        for _ in range(20):
            if os.path.exists(pid_file):
                try:
                    p_val = int(open(pid_file).read().strip() or "0")
                    if p_val > 0:
                        term_pid = p_val
                        break
                except Exception:
                    pass
            time.sleep(0.2)

        wdb.update_download_job(
            job_uid,
            edit_status="running",
            edit_pid=term_pid,
            edit_log_path=log_path,
        )
        wdb.add_process_log(job_uid, f"🖥️ Đã mở Terminal chạy ngầm (thu nhỏ vào Dock) Edit '{job['batch_name']}'!", "info")

        def _watch_terminal():
            while not os.path.exists(done_file) and not os.path.exists(cancel_file):
                time.sleep(2.0)
                if term_pid > 0 and not _is_pid_alive(term_pid):
                    break
            if os.path.exists(cancel_file):
                wdb.update_download_job(job_uid, edit_status="cancelled", edit_pid=0)
                return
            rc = 0
            if os.path.exists(done_file):
                try:
                    rc = int(open(done_file).read().strip() or "0")
                except Exception:
                    rc = 0
            st = "completed" if rc == 0 else "error"
            wdb.update_download_job(job_uid, edit_status=st, edit_pid=0)
            msg = f"🎉 Đã Edit xong {job['brand_name']} ({job['batch_name']})!" if rc == 0 else f"❌ Edit {job['brand_name']} kết thúc với mã lỗi {rc}"
            wdb.add_process_log(job_uid, msg, "success" if rc == 0 else "error")
            _send_mac_notification("🎬 Kết thúc Edit Video", msg)

        threading.Thread(target=_watch_terminal, daemon=True).start()
        return {"success": True, "pid": term_pid, "log_path": log_path}

    log_f = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-u", CAPCUT_SCRIPT, batch_dir],
        stdout=log_f,
        stderr=subprocess.STDOUT,
        cwd=os.path.dirname(CAPCUT_SCRIPT),
    )
    wdb.update_download_job(
        job_uid,
        edit_status="running",
        edit_pid=proc.pid,
        edit_log_path=log_path,
    )
    wdb.add_process_log(job_uid, f"🎬 Đã kích hoạt Edit thư mục '{job['batch_name']}' (PID {proc.pid}).", "info")

    def _watch_proc():
        rc = proc.wait()
        try:
            log_f.close()
        except Exception:
            pass
        if os.path.exists(cancel_file):
            wdb.update_download_job(job_uid, edit_status="cancelled", edit_pid=0)
            return
        st = "completed" if rc == 0 else "error"
        wdb.update_download_job(job_uid, edit_status=st, edit_pid=0)
        msg = f"🎉 Đã Edit xong {job['brand_name']} ({job['batch_name']})!" if rc == 0 else f"❌ Edit {job['brand_name']} kết thúc với mã lỗi {rc}"
        wdb.add_process_log(job_uid, msg, "success" if rc == 0 else "error")
        _send_mac_notification("🎬 Kết thúc Edit Video", msg)

    threading.Thread(target=_watch_proc, daemon=True).start()
    return {"success": True, "pid": proc.pid, "log_path": log_path}


@douyin_auto_bp.route("/api/douyin-auto/channels", methods=["GET"])
def api_douyin_auto_channels():
    force_refresh = str(request.args.get("refresh") or "").lower() in ("1", "true")
    brands = _load_brands_dict()
    rows = []
    for bkey, bcfg in brands.items():
        bname = bcfg.get("name") or bkey
        cdir = os.path.join(AFFILIATE_ROOT, bname)
        next_batch, _, _ = _get_next_batch_info(cdir)
        unposted_shorts = _get_unposted_short_videos(bkey, cdir, force_refresh=force_refresh)
        db_stats = wdb.get_brand_db_stats(bkey)
        rows.append(
            {
                "brand_key": bkey,
                "brand_name": bname,
                "next_batch_name": next_batch,
                "unposted_short_count": len(unposted_shorts),
                "unposted_short_videos": unposted_shorts,
                "db_video_count": db_stats.get("db_video_count", 0),
                "last_job": db_stats.get("last_job"),
                "tags": bcfg.get("youtube_tags") or [],
            }
        )
    rows.sort(key=lambda x: (x["unposted_short_count"], x["brand_name"]))
    return jsonify({"success": True, "channels": rows})


@douyin_auto_bp.route("/api/douyin-auto/start", methods=["POST"])
def api_douyin_auto_start():
    global _MAX_CONCURRENT_CHANNELS, _CAPTCHA_CIRCUIT_OPEN
    _CAPTCHA_CIRCUIT_OPEN = False
    data = request.get_json(silent=True) or {}
    items = data.get("items") or []
    auto_edit = bool(data.get("auto_edit", False))
    try:
        concurrent_n = max(1, min(10, int(data.get("concurrent_channels") or 3)))
    except Exception:
        concurrent_n = 3
    _MAX_CONCURRENT_CHANNELS = concurrent_n
    if not items:
        return jsonify({"success": False, "message": "Bạn chưa chọn kênh nào để tải!"}), 400

    brands = _load_brands_dict()
    _ensure_worker_started()
    created = []
    for it in items:
        bkey = str(it.get("brand_key") or "").strip()
        if bkey not in brands:
            continue
        cnt = max(1, min(100, int(it.get("count") or 10)))
        bname = brands[bkey].get("name") or bkey
        cdir = os.path.join(AFFILIATE_ROOT, bname)
        next_batch, batch_dir, _ = _get_next_batch_info(cdir)
        job_uid = f"dl_{uuid.uuid4().hex[:10]}"
        job = wdb.create_download_job(
            job_uid=job_uid,
            brand_key=bkey,
            brand_name=bname,
            target_count=cnt,
            batch_name=next_batch,
            batch_dir=batch_dir,
            auto_edit=auto_edit,
        )
        wdb.add_process_log(job_uid, f"📋 Đã xếp hàng tải {cnt} video cho '{bname}' ➔ {next_batch} (Tải đồng thời {concurrent_n} kênh)", "info")
        _JOB_QUEUE.put(job_uid)
        created.append(job)

    return jsonify({"success": True, "jobs": created, "message": f"Đã khởi chạy {len(created)} kênh (tải đồng thời {concurrent_n} kênh/lượt)!"})


@douyin_auto_bp.route("/api/douyin-auto/cancel-edit/<job_uid>", methods=["POST"])
def api_douyin_auto_cancel_edit(job_uid):
    """Hủy tiến trình Edit đang chạy (kể cả cây tiến trình con), giữ nguyên video đã xong để lần sau Edit tiếp."""
    job = wdb.get_download_job(job_uid)
    if not job:
        return jsonify({"success": False, "message": "Không tìm thấy tác vụ."}), 404

    os.makedirs(EDIT_LOGS_DIR, exist_ok=True)
    cancel_file = os.path.join(EDIT_LOGS_DIR, f"{job_uid}.cancelled")
    with open(cancel_file, "w", encoding="utf-8") as cf:
        cf.write("1")

    batch_dir = job.get("batch_dir") or ""
    edit_pid = int(job.get("edit_pid") or 0)

    # Dừng toàn bộ tiến trình con của edit_pid và tiến trình auto_batch_capcut đang chạy đúng batch_dir
    pids_to_kill = set()
    if edit_pid > 0:
        pids_to_kill.add(edit_pid)
        try:
            kids = subprocess.check_output(["pgrep", "-P", str(edit_pid)], text=True).split()
            for k in kids:
                if k.strip().isdigit():
                    pids_to_kill.add(int(k.strip()))
        except Exception:
            pass
    if batch_dir:
        try:
            ps_out = subprocess.check_output(["pgrep", "-f", batch_dir], text=True).split()
            for k in ps_out:
                if k.strip().isdigit():
                    pids_to_kill.add(int(k.strip()))
        except Exception:
            pass

    for p in list(pids_to_kill):
        try:
            if p > 0 and p != os.getpid():
                # Lấy thêm tiến trình cháu (ffmpeg nếu đang render dở video hiện tại)
                try:
                    g_kids = subprocess.check_output(["pgrep", "-P", str(p)], text=True).split()
                    for gk in g_kids:
                        if gk.strip().isdigit() and int(gk.strip()) != os.getpid():
                            os.kill(int(gk.strip()), 9)
                except Exception:
                    pass
                os.kill(p, 9)
        except Exception:
            pass

    # Ghi nhận vào log edit
    lp = job.get("edit_log_path") or ""
    if lp and os.path.exists(lp):
        try:
            with open(lp, "a", encoding="utf-8") as lf:
                lf.write("\n⏹ [ĐÃ HỦY EDIT] Các video đã xuất xong vẫn được giữ lại. Bấm 'Edit tiếp' bất kỳ lúc nào để chạy tiếp từ video chưa xong!\n")
        except Exception:
            pass

    wdb.update_download_job(job_uid, edit_status="cancelled", edit_pid=0)
    wdb.add_process_log(job_uid, f"⏹ Đã hủy Edit '{job['batch_name']}'. Video đã xong được giữ lại để lần sau Edit tiếp!", "warning")
    return jsonify({"success": True, "message": "Đã hủy Edit! Các video đã xong được giữ nguyên, lần sau bấm 'Edit tiếp' sẽ làm tiếp từ chỗ dừng."})


@douyin_auto_bp.route("/api/douyin-auto/jobs", methods=["GET"])
def api_douyin_auto_jobs():
    jobs = wdb.list_download_jobs(limit=60)
    for j in jobs:
        if j.get("edit_status") == "running":
            cancel_file = os.path.join(EDIT_LOGS_DIR, f"{j['job_uid']}.cancelled")
            done_file = os.path.join(EDIT_LOGS_DIR, f"{j['job_uid']}.done")
            if os.path.exists(cancel_file):
                wdb.update_download_job(j["job_uid"], edit_status="cancelled", edit_pid=0)
                j["edit_status"] = "cancelled"
            elif os.path.exists(done_file):
                wdb.update_download_job(j["job_uid"], edit_status="completed")
                j["edit_status"] = "completed"
            elif j.get("edit_pid") and not _is_pid_alive(int(j["edit_pid"])):
                wdb.update_download_job(j["job_uid"], edit_status="completed")
                j["edit_status"] = "completed"
        lp = j.get("edit_log_path") or ""
        if lp and os.path.exists(lp):
            try:
                with open(lp, "r", encoding="utf-8", errors="replace") as lf:
                    non_empty = [ln.strip() for ln in lf.readlines()[-15:] if ln.strip()]
                if non_empty:
                    j["edit_live_line"] = non_empty[-1][:140]
            except Exception:
                pass
    return jsonify({"success": True, "jobs": jobs})


@douyin_auto_bp.route("/api/douyin-auto/stop/<job_uid>", methods=["POST"])
def api_douyin_auto_stop(job_uid):
    _STOP_FLAGS[job_uid] = True
    wdb.add_process_log(job_uid, "⏹ Người dùng yêu cầu dừng tác vụ này...", "warning")
    return jsonify({"success": True})


@douyin_auto_bp.route("/api/douyin-auto/retry/<job_uid>", methods=["POST"])
def api_douyin_auto_retry(job_uid):
    """Tải lại đúng tác vụ theo cài đặt ban đầu (số video, đợt, auto_edit) sau khi xử lý CAPTCHA/lỗi/dừng."""
    global _CAPTCHA_CIRCUIT_OPEN
    job = wdb.get_download_job(job_uid)
    if not job:
        return jsonify({"success": False, "message": "Không tìm thấy tác vụ tải này trong Database."}), 404
    if job.get("status") in ("running", "queued"):
        return jsonify({"success": False, "message": "Tác vụ này đang chạy hoặc đang chờ trong hàng đợi."}), 400

    _CAPTCHA_CIRCUIT_OPEN = False
    _STOP_FLAGS.pop(job_uid, None)
    _ensure_worker_started()

    target_count = int(job.get("target_count") or 10)
    bname = job.get("brand_name") or job.get("brand_key")
    batch_name = job.get("batch_name") or ""
    wdb.update_download_job(
        job_uid,
        status="queued",
        error_msg="",
        finished_at=None,
    )
    wdb.add_process_log(
        job_uid,
        f"🔁 Tải lại theo cài đặt ban đầu: tìm & tải {target_count} video cho '{bname}' ➔ {batch_name}",
        "info",
    )
    _JOB_QUEUE.put(job_uid)
    return jsonify({
        "success": True,
        "job_uid": job_uid,
        "message": f"Đã xếp hàng tải lại '{bname}' ({target_count} video ➔ {batch_name})!",
    })


@douyin_auto_bp.route("/api/douyin-auto/edit-batch", methods=["POST"])
def api_douyin_auto_edit_batch():
    data = request.get_json(silent=True) or {}
    job_uid = str(data.get("job_uid") or "").strip()
    res = _trigger_edit_for_job(job_uid)
    return jsonify(res), (200 if res.get("success") else 400)


@douyin_auto_bp.route("/api/douyin-auto/open-folder", methods=["POST"])
def api_douyin_auto_open_folder():
    data = request.get_json(silent=True) or {}
    job_uid = str(data.get("job_uid") or "").strip()
    job = wdb.get_download_job(job_uid)
    if not job:
        return jsonify({"success": False, "message": "Không tìm thấy tác vụ."}), 404
    batch_dir = job.get("batch_dir") or ""
    if not batch_dir or not os.path.isdir(batch_dir):
        return jsonify({"success": False, "message": f"Thư mục chưa tồn tại: {batch_dir}"}), 404
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", batch_dir])
        elif sys.platform == "win32":
            os.startfile(batch_dir)
        return jsonify({"success": True, "path": batch_dir})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@douyin_auto_bp.route("/api/douyin-auto/open-login-browser", methods=["POST"])
def api_douyin_auto_open_login_browser():
    """Đưa cửa sổ Chrome Douyin lên màn hình khi người dùng chủ động bấm để đăng nhập / giải CAPTCHA."""
    if sys.platform == "darwin" and _MacLiveChromeDouyin.is_chrome_running():
        try:
            chrome = _MacLiveChromeDouyin()
            if _MAC_CHROME_TAB_ID:
                chrome.tab_id = _MAC_CHROME_TAB_ID
                chrome.win_id = _MAC_CHROME_WIN_ID
                if chrome._find_tab_window(chrome.tab_id):
                    chrome._focus_tab()
                    return jsonify({
                        "success": True,
                        "message": "Đã đưa cửa sổ Douyin lên màn hình để bạn đăng nhập / giải CAPTCHA (khi bấm Tải lại hệ thống sẽ tự giấu cửa sổ chạy ngầm lại)!",
                    })
                chrome.tab_id = None
            chrome.ensure_window(initial_url="https://www.douyin.com/", activate_window=True)
            return jsonify({
                "success": True,
                "message": "Đã mở cửa sổ douyin.com trong Google Chrome thật để bạn đăng nhập / giải CAPTCHA!",
            })
        except Exception as e:
            return jsonify({"success": False, "message": str(e)}), 500

    os.makedirs(BROWSER_PROFILE_DIR, exist_ok=True)
    helper_code = f'''
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    ctx = None
    for _ch in ("chrome", "msedge", None):
        try:
            kw = dict(
                user_data_dir={BROWSER_PROFILE_DIR!r},
                headless=False,
                viewport={{"width": 1280, "height": 860}},
                args=["--disable-blink-features=AutomationControlled", "--new-window"],
            )
            if _ch:
                kw["channel"] = _ch
            ctx = p.chromium.launch_persistent_context(**kw)
            break
        except Exception:
            continue
    if ctx is None:
        raise RuntimeError("Không mở được Google Chrome/Edge trên máy!")
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=35000)
    try:
        page.wait_for_event("close", timeout=0)
    except Exception:
        pass
    try:
        ctx.close()
    except Exception:
        pass
'''
    subprocess.Popen([sys.executable, "-c", helper_code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return jsonify({
        "success": True,
        "message": "Đã mở trình duyệt Douyin! Hãy đăng nhập / quét QR xong rồi đóng cửa sổ trình duyệt đó lại.",
    })


@douyin_auto_bp.route("/api/douyin-auto/edit-log/<job_uid>", methods=["GET"])
def api_douyin_auto_edit_log(job_uid):
    job = wdb.get_download_job(job_uid)
    if not job:
        return jsonify({"success": False, "log": ""}), 404
    lp = job.get("edit_log_path") or ""
    if not lp or not os.path.exists(lp):
        return jsonify({"success": True, "log": "(Chưa có log edit)"})
    try:
        with open(lp, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-50:]
        return jsonify({"success": True, "log": "".join(lines)})
    except Exception as e:
        return jsonify({"success": True, "log": str(e)})


# ==============================================================================
# KIỂM TRA VIDEO VIỆT HÓA LỖI (CHƯA ĐĂNG & ĐÃ ĐĂNG — NGẮN & DÀI + TRÀN PHỤ ĐỀ)
# ==============================================================================
_VIET_CHECK_LOCK = threading.Lock()
_VIET_CHECK_STATE = {
    "running": False,
    "stop_requested": False,
    "brand_key": "",
    "brand_label": "Tất cả kênh",
    "video_type": "all",
    "post_status": "all",
    "total": 0,
    "checked": 0,
    "ok_count": 0,
    "broken_count": 0,
    "short_total": 0,
    "long_total": 0,
    "short_broken": 0,
    "long_broken": 0,
    "unposted_total": 0,
    "posted_total": 0,
    "unposted_broken": 0,
    "posted_broken": 0,
    "broken_items": [],
    "started_at": "",
    "finished_at": "",
    "elapsed_sec": 0.0,
    "current_file": "",
    "error": "",
}


def _norm_vn_name(name: str) -> str:
    return unicodedata.normalize("NFC", str(name or "")).strip().lower()


def _is_edited_viet_mp4(filename: str) -> bool:
    low = _norm_vn_name(filename)
    if not low.endswith(".mp4"):
        return False
    if low.startswith(".") or low.startswith("._"):
        return False
    if low.endswith("_goc.mp4") or low == "video_goc.mp4" or low == "hook.mp4":
        return False
    if low.startswith("temp_") or low.startswith("tmp_"):
        return False
    return True


def _check_viet_subtitle_overflow(fp: str) -> tuple:
    """
    Phát hiện lỗi phụ đề tiếng Việt bị tràn ra ngoài khung nền vàng (văn bản dài hàng chục dòng
    che kín màn hình như 059_Nếu điều này tiếp.mp4). Tốc độ ~0.12s/video bằng OpenCV.
    Trả về (is_overflow: bool, reason: str).
    """
    try:
        import cv2
        import numpy as np
    except Exception:
        return False, ""

    cap = cv2.VideoCapture(fp)
    if not cap.isOpened():
        return False, ""
    try:
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if frames < 10 or w < 200 or h < 200:
            return False, ""

        overflow_hits = 0
        checked = 0
        min_box_pct = 7.9 if h >= w else 11.5

        for frac in (0.08, 0.22, 0.38, 0.54, 0.72, 0.88):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(frames * frac))
            ok, img = cap.read()
            time.sleep(0.005)
            if not ok or img is None:
                continue
            # Thu nhỏ về tối đa 540px ngang giúp giảm 4x tải CPU/RAM và giữ Flask phản hồi mượt
            if img.shape[1] > 540:
                scale = 540.0 / img.shape[1]
                img = cv2.resize(img, (540, max(100, int(img.shape[0] * scale))), interpolation=cv2.INTER_AREA)
            sh, sw = img.shape[:2]
            band_h = max(18, int(sh * 0.055))
            checked += 1
            b, g, r = img[:, :, 0], img[:, :, 1], img[:, :, 2]
            ymask = (r > 215) & (g > 185) & (b < 75)
            x1, x2 = int(sw * 0.18), int(sw * 0.82)
            y_rows = np.where(ymask[:, x1:x2].mean(axis=1) > 0.40)[0]
            if len(y_rows) < int(sh * 0.02):
                continue
            y_top, y_bot = int(y_rows[0]), int(y_rows[-1])
            box_h_pct = (y_bot - y_top) / sh * 100.0
            if box_h_pct < min_box_pct:
                continue

            above = img[max(0, y_top - band_h):max(0, y_top - 2), int(sw * 0.20):int(sw * 0.80)]
            below = img[min(sh, y_bot + 2):min(sh, y_bot + band_h), int(sw * 0.20):int(sw * 0.80)]

            def _has_crisp_text_line(band):
                if band.size == 0 or band.shape[0] < 8:
                    return False
                gray = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
                blur = cv2.GaussianBlur(gray, (9, 9), 0)
                local_diff = blur.astype(np.int16) - gray.astype(np.int16)
                ink = ((gray < 48) & (local_diff > 32)).astype(np.uint8)
                trans = np.abs(np.diff(ink, axis=1)).sum(axis=1)
                return bool((trans >= 12).mean() >= 0.20)

            if _has_crisp_text_line(above) and _has_crisp_text_line(below):
                overflow_hits += 1

        if overflow_hits >= 1:
            return True, f"Lỗi tràn phụ đề ra ngoài khung nền vàng ({overflow_hits}/{checked} mốc bị tràn)"
        return False, ""
    except Exception:
        return False, ""
    finally:
        cap.release()


def _find_goc_mp4_for_viet_video(fp: str) -> str:
    """Tìm file *_goc.mp4 nằm ngay trong cùng thư mục chứa video Việt hóa lỗi."""
    if not fp:
        return ""
    parent = os.path.dirname(fp)
    if not os.path.isdir(parent):
        return ""
    stem = os.path.splitext(os.path.basename(fp))[0]
    exact_goc = os.path.join(parent, f"{stem}_goc.mp4")
    if os.path.isfile(exact_goc):
        return exact_goc
    # Thử so khớp không phân biệt hoa thường / Unicode NFC
    want_norm = _norm_vn_name(f"{stem}_goc.mp4")
    fallback_goc = ""
    try:
        for f in os.listdir(parent):
            full_f = os.path.join(parent, f)
            if not os.path.isfile(full_f):
                continue
            fn = _norm_vn_name(f)
            if fn == want_norm:
                return full_f
            if (fn.endswith("_goc.mp4") or fn == "video_goc.mp4") and not fallback_goc:
                fallback_goc = full_f
    except Exception:
        pass
    return fallback_goc


def _collect_viet_videos(brand_key: str = "", video_type: str = "all", post_status: str = "all") -> list:
    """Thu thập video Việt hóa (chưa đăng & đã đăng, ngắn & dài) theo bộ lọc kênh, loại và trạng thái đăng."""
    brands = _load_brands_dict()
    vtype = (video_type or "all").strip().lower()
    if vtype not in ("all", "short", "long"):
        vtype = "all"
    pstatus = (post_status or "all").strip().lower()
    if pstatus not in ("all", "unposted", "posted"):
        pstatus = "all"

    collected = []
    for bkey, bcfg in brands.items():
        if brand_key and bkey != brand_key:
            continue
        bname = bcfg.get("name") or bkey
        cdir = os.path.join(AFFILIATE_ROOT, bname)
        if not os.path.isdir(cdir):
            continue
        try:
            top_entries = os.listdir(cdir)
        except Exception:
            continue
        for entry in top_entries:
            en = _norm_vn_name(entry)
            if en not in ("video_việt_hóa", "video việt hóa"):
                continue
            vdir = os.path.join(cdir, entry)
            if not os.path.isdir(vdir):
                continue
            try:
                sub_entries = os.listdir(vdir)
            except Exception:
                continue
            for sub in sub_entries:
                sn = _norm_vn_name(sub)
                kind = None
                st_kind = None
                if sn == "video chưa đăng":
                    kind, st_kind = "short", "unposted"
                elif sn == "video dài chưa đăng":
                    kind, st_kind = "long", "unposted"
                elif sn == "video đã đăng":
                    kind, st_kind = "short", "posted"
                elif sn == "video dài đã đăng":
                    kind, st_kind = "long", "posted"
                if not kind or not st_kind:
                    continue
                if vtype != "all" and kind != vtype:
                    continue
                if pstatus != "all" and st_kind != pstatus:
                    continue
                sp = os.path.join(vdir, sub)
                if not os.path.isdir(sp):
                    continue
                for root_dir, dirs, files in os.walk(sp):
                    dirs[:] = [
                        d for d in dirs
                        if not d.startswith(".") and d != "_article_images" and d != "__pycache__"
                    ]
                    for fname in files:
                        if not _is_edited_viet_mp4(fname):
                            continue
                        fp = os.path.join(root_dir, fname)
                        try:
                            st = os.stat(fp)
                            fsize = int(st.st_size)
                            mtime = float(st.st_mtime)
                        except Exception:
                            fsize = 0
                            mtime = 0.0
                        collected.append({
                            "path": fp,
                            "brand_key": bkey,
                            "brand_name": bname,
                            "video_type": kind,
                            "post_status": st_kind,
                            "filename": fname,
                            "rel_path": os.path.relpath(fp, cdir),
                            "size_bytes": fsize,
                            "size_mb": round(fsize / (1024 * 1024), 2),
                            "mtime": mtime,
                            "has_goc": bool(_find_goc_mp4_for_viet_video(fp)),
                        })
    collected.sort(key=lambda x: (x["post_status"], x["brand_name"], x["video_type"], x["rel_path"]))
    return collected


def _is_safe_viet_path(fp: str) -> bool:
    """Chỉ cho phép mở/xóa file nằm trong AFFILIATE_ROOT / Video_việt_hóa / (*chưa đăng* | *đã đăng*)."""
    if not fp:
        return False
    try:
        real_root = os.path.realpath(AFFILIATE_ROOT)
        real_fp = os.path.realpath(fp)
        if not real_fp.startswith(real_root + os.sep):
            return False
        norm_rel = _norm_vn_name(os.path.relpath(real_fp, real_root))
        parts = [p for p in norm_rel.split(os.sep) if p]
        has_vh = any(p in ("video_việt_hóa", "video việt hóa") for p in parts)
        has_bucket = any(
            p in ("video chưa đăng", "video dài chưa đăng", "video đã đăng", "video dài đã đăng", "video đăng sau")
            for p in parts
        )
        return has_vh and has_bucket
    except Exception:
        return False


def _run_viet_broken_scan(brand_key: str, brand_label: str, video_type: str, post_status: str):
    t0 = time.time()
    try:
        items = _collect_viet_videos(brand_key=brand_key, video_type=video_type, post_status=post_status)
        short_total = sum(1 for x in items if x["video_type"] == "short")
        long_total = sum(1 for x in items if x["video_type"] == "long")
        unposted_total = sum(1 for x in items if x["post_status"] == "unposted")
        posted_total = sum(1 for x in items if x["post_status"] == "posted")
        with _VIET_CHECK_LOCK:
            _VIET_CHECK_STATE.update({
                "total": len(items),
                "short_total": short_total,
                "long_total": long_total,
                "unposted_total": unposted_total,
                "posted_total": posted_total,
            })

        if not items:
            with _VIET_CHECK_LOCK:
                _VIET_CHECK_STATE.update({
                    "running": False,
                    "finished_at": datetime.now().strftime("%H:%M:%S %d/%m/%Y"),
                    "elapsed_sec": round(time.time() - t0, 1),
                    "current_file": "",
                })
            return

        def _check_one(item):
            with _VIET_CHECK_LOCK:
                if _VIET_CHECK_STATE.get("stop_requested"):
                    return None
                tag = "Chưa đăng" if item["post_status"] == "unposted" else "Đã đăng"
                _VIET_CHECK_STATE["current_file"] = f"[{tag}] {item['brand_name']} / {item['filename']}"
            ok, reason = _verify_mp4_integrity(item["path"], require_audio=True)
            if not ok:
                return (item, False, reason, "mp4_corrupt")
            is_ov, ov_reason = _check_viet_subtitle_overflow(item["path"])
            if is_ov:
                return (item, False, ov_reason, "subtitle_overflow")
            return (item, True, "OK", "")

        with ThreadPoolExecutor(max_workers=3) as ex:
            futures = [ex.submit(_check_one, it) for it in items]
            for fut in as_completed(futures):
                with _VIET_CHECK_LOCK:
                    if _VIET_CHECK_STATE.get("stop_requested"):
                        break
                try:
                    res = fut.result()
                except Exception as exc:
                    res = None
                    print(f"[CheckViet] Worker error: {exc}")
                if not res:
                    continue
                item, ok, reason, err_kind = res
                with _VIET_CHECK_LOCK:
                    _VIET_CHECK_STATE["checked"] += 1
                    _VIET_CHECK_STATE["elapsed_sec"] = round(time.time() - t0, 1)
                    if ok:
                        _VIET_CHECK_STATE["ok_count"] += 1
                    else:
                        _VIET_CHECK_STATE["broken_count"] += 1
                        if item["video_type"] == "short":
                            _VIET_CHECK_STATE["short_broken"] += 1
                        else:
                            _VIET_CHECK_STATE["long_broken"] += 1
                        if item["post_status"] == "unposted":
                            _VIET_CHECK_STATE["unposted_broken"] += 1
                        else:
                            _VIET_CHECK_STATE["posted_broken"] += 1
                        broken_entry = dict(item)
                        broken_entry["reason"] = reason
                        broken_entry["error_kind"] = err_kind
                        broken_entry["post_status_label"] = (
                            "Chưa đăng bị lỗi" if item["post_status"] == "unposted" else "Đã đăng bị lỗi"
                        )
                        _VIET_CHECK_STATE["broken_items"].append(broken_entry)
                        _VIET_CHECK_STATE["broken_items"].sort(
                            key=lambda x: (0 if x["post_status"] == "unposted" else 1, x["brand_name"], x["video_type"], x["rel_path"])
                        )

        with _VIET_CHECK_LOCK:
            stopped = bool(_VIET_CHECK_STATE.get("stop_requested"))
            b_cnt = _VIET_CHECK_STATE["broken_count"]
            c_cnt = _VIET_CHECK_STATE["checked"]
            ub_cnt = _VIET_CHECK_STATE["unposted_broken"]
            pb_cnt = _VIET_CHECK_STATE["posted_broken"]
            _VIET_CHECK_STATE.update({
                "running": False,
                "finished_at": datetime.now().strftime("%H:%M:%S %d/%m/%Y"),
                "elapsed_sec": round(time.time() - t0, 1),
                "current_file": "",
            })
        if not stopped:
            if b_cnt > 0:
                _send_mac_notification(
                    "🩺 Phát hiện video Việt hóa lỗi",
                    f"Quét {c_cnt} video ({brand_label}): {b_cnt} lỗi (Chưa đăng: {ub_cnt} | Đã đăng: {pb_cnt})!",
                )
            else:
                _send_mac_notification(
                    "✅ Quét video Việt hóa hoàn tất",
                    f"Toàn bộ {c_cnt} video ({brand_label}) đều bình thường, không hỏng/không tràn phụ đề!",
                )
    except Exception as e:
        with _VIET_CHECK_LOCK:
            _VIET_CHECK_STATE.update({
                "running": False,
                "error": str(e),
                "finished_at": datetime.now().strftime("%H:%M:%S %d/%m/%Y"),
                "elapsed_sec": round(time.time() - t0, 1),
                "current_file": "",
            })


@douyin_auto_bp.route("/api/douyin-auto/check-viet-videos/start", methods=["POST"])
def api_check_viet_videos_start():
    data = request.get_json(silent=True) or {}
    brand_key = str(data.get("brand_key") or "").strip()
    video_type = str(data.get("video_type") or "all").strip().lower()
    if video_type not in ("all", "short", "long"):
        video_type = "all"
    post_status = str(data.get("post_status") or "all").strip().lower()
    if post_status not in ("all", "unposted", "posted"):
        post_status = "all"

    brands = _load_brands_dict()
    brand_label = "Tất cả kênh"
    if brand_key:
        if brand_key not in brands:
            return jsonify({"success": False, "message": "Không tìm thấy kênh đã chọn."}), 400
        brand_label = brands[brand_key].get("name") or brand_key

    with _VIET_CHECK_LOCK:
        if _VIET_CHECK_STATE.get("running"):
            return jsonify({"success": False, "message": "Đang có tiến trình kiểm tra chạy. Hãy đợi xong hoặc bấm Dừng!"}), 409
        _VIET_CHECK_STATE.update({
            "running": True,
            "stop_requested": False,
            "brand_key": brand_key,
            "brand_label": brand_label,
            "video_type": video_type,
            "post_status": post_status,
            "total": 0,
            "checked": 0,
            "ok_count": 0,
            "broken_count": 0,
            "short_total": 0,
            "long_total": 0,
            "short_broken": 0,
            "long_broken": 0,
            "unposted_total": 0,
            "posted_total": 0,
            "unposted_broken": 0,
            "posted_broken": 0,
            "broken_items": [],
            "started_at": datetime.now().strftime("%H:%M:%S %d/%m/%Y"),
            "finished_at": "",
            "elapsed_sec": 0.0,
            "current_file": "Đang thu thập danh sách video Việt hóa...",
            "error": "",
        })

    threading.Thread(
        target=_run_viet_broken_scan,
        args=(brand_key, brand_label, video_type, post_status),
        daemon=True,
    ).start()
    return jsonify({"success": True, "message": f"Đã bắt đầu quét video Việt hóa lỗi ({brand_label})!"})


@douyin_auto_bp.route("/api/douyin-auto/check-viet-videos/stop", methods=["POST"])
def api_check_viet_videos_stop():
    with _VIET_CHECK_LOCK:
        _VIET_CHECK_STATE["stop_requested"] = True
    return jsonify({"success": True, "message": "Đã gửi yêu cầu dừng quét."})


@douyin_auto_bp.route("/api/douyin-auto/check-viet-videos/status", methods=["GET"])
def api_check_viet_videos_status():
    with _VIET_CHECK_LOCK:
        snap = dict(_VIET_CHECK_STATE)
        snap["broken_items"] = list(_VIET_CHECK_STATE.get("broken_items") or [])
    return jsonify({"success": True, "state": snap})


@douyin_auto_bp.route("/api/douyin-auto/check-viet-videos/open", methods=["POST"])
def api_check_viet_videos_open():
    data = request.get_json(silent=True) or {}
    fp = str(data.get("path") or "").strip()
    if not _is_safe_viet_path(fp):
        return jsonify({"success": False, "message": "Đường dẫn không hợp lệ."}), 400
    target = fp if os.path.exists(fp) else os.path.dirname(fp)
    if not os.path.exists(target):
        return jsonify({"success": False, "message": "File hoặc thư mục không còn tồn tại."}), 404
    try:
        if sys.platform == "darwin":
            if os.path.isfile(target):
                subprocess.Popen(["open", "-R", target])
            else:
                subprocess.Popen(["open", target])
        elif sys.platform == "win32":
            os.startfile(os.path.dirname(target) if os.path.isfile(target) else target)
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@douyin_auto_bp.route("/api/douyin-auto/check-viet-videos/delete", methods=["POST"])
def api_check_viet_videos_delete():
    """Xóa file video Việt hóa hỏng/lỗi (hoặc thư mục chứa riêng video đó nếu không còn video hợp lệ nào khác)."""
    data = request.get_json(silent=True) or {}
    paths = data.get("paths") or []
    if isinstance(paths, str):
        paths = [paths]
    if not paths:
        return jsonify({"success": False, "message": "Chưa chọn file nào để xóa."}), 400

    deleted = []
    errors = []
    for raw_fp in paths:
        fp = str(raw_fp or "").strip()
        if not _is_safe_viet_path(fp):
            errors.append(f"Bỏ qua đường dẫn không hợp lệ: {fp}")
            continue
        try:
            if not os.path.exists(fp):
                deleted.append(fp)
                continue
            parent = os.path.dirname(fp)
            parent_norm = _norm_vn_name(os.path.basename(parent))
            is_protected_parent = (
                parent_norm in (
                    "video chưa đăng", "video dài chưa đăng",
                    "video đã đăng", "video dài đã đăng",
                    "video_việt_hóa", "video việt hóa",
                )
                or bool(re.match(r"^đợt\s*\d+$", parent_norm))
            )
            delete_whole_clip_dir = False
            if not is_protected_parent and _is_safe_viet_path(parent):
                other_edited = []
                for f in os.listdir(parent):
                    full_f = os.path.join(parent, f)
                    if os.path.abspath(full_f) == os.path.abspath(fp):
                        continue
                    if os.path.isfile(full_f) and _is_edited_viet_mp4(f):
                        other_edited.append(f)
                if not other_edited:
                    delete_whole_clip_dir = True

            if delete_whole_clip_dir:
                shutil.rmtree(parent)
            else:
                os.remove(fp)
            deleted.append(fp)
        except Exception as e:
            errors.append(f"Lỗi xóa {os.path.basename(fp)}: {e}")

    deleted_set = set(deleted)
    with _VIET_CHECK_LOCK:
        remaining = [
            it for it in (_VIET_CHECK_STATE.get("broken_items") or [])
            if it.get("path") not in deleted_set
        ]
        _VIET_CHECK_STATE["broken_items"] = remaining
        _VIET_CHECK_STATE["broken_count"] = len(remaining)
        _VIET_CHECK_STATE["short_broken"] = sum(1 for x in remaining if x.get("video_type") == "short")
        _VIET_CHECK_STATE["long_broken"] = sum(1 for x in remaining if x.get("video_type") == "long")
        _VIET_CHECK_STATE["unposted_broken"] = sum(1 for x in remaining if x.get("post_status") == "unposted")
        _VIET_CHECK_STATE["posted_broken"] = sum(1 for x in remaining if x.get("post_status") == "posted")

    return jsonify({
        "success": len(errors) == 0,
        "deleted_count": len(deleted),
        "errors": errors,
        "message": f"Đã xóa {len(deleted)} video lỗi." + (f" ({len(errors)} lỗi)" if errors else ""),
    })


@douyin_auto_bp.route("/api/douyin-auto/check-viet-videos/reedit", methods=["POST"])
def api_check_viet_videos_reedit():
    """
    Xóa file video Việt hóa lỗi và mở Terminal để Edit lại từ file *_goc.mp4
    nằm ngay trong cùng thư mục clip đó.
    """
    data = request.get_json(silent=True) or {}
    fp = str(data.get("path") or "").strip()
    brand_name = str(data.get("brand_name") or "").strip()
    if not _is_safe_viet_path(fp):
        return jsonify({"success": False, "message": "Đường dẫn video không hợp lệ."}), 400

    goc_path = _find_goc_mp4_for_viet_video(fp)
    if not goc_path or not os.path.isfile(goc_path):
        return jsonify({
            "success": False,
            "message": f"Không tìm thấy file *_goc.mp4 trong thư mục '{os.path.basename(os.path.dirname(fp))}' nên không thể Edit lại!",
        }), 400

    # 1. Xóa file video Việt hóa bị lỗi (giữ nguyên *_goc.mp4, CSV, metadata...)
    if os.path.exists(fp):
        try:
            os.remove(fp)
        except Exception as e:
            return jsonify({"success": False, "message": f"Không xóa được video lỗi cũ: {e}"}), 500

    # 2. Đánh dấu trạng thái đang edit lại trên bảng kết quả
    with _VIET_CHECK_LOCK:
        for it in (_VIET_CHECK_STATE.get("broken_items") or []):
            if it.get("path") == fp:
                it["reedit_status"] = "running"

    # 3. Chạy auto_batch_capcut.py --reedit-inplace trong cửa sổ Terminal trên macOS
    os.makedirs(EDIT_LOGS_DIR, exist_ok=True)
    re_uid = f"reedit_{uuid.uuid4().hex[:8]}"
    done_file = os.path.join(EDIT_LOGS_DIR, f"{re_uid}.done")
    log_file = os.path.join(EDIT_LOGS_DIR, f"{re_uid}.log")
    runner_sh = os.path.join(EDIT_LOGS_DIR, f"{re_uid}.sh")

    import shlex as _shlex
    py_cmd = (
        f"{_shlex.quote(sys.executable)} -u {_shlex.quote(CAPCUT_SCRIPT)} "
        f"--reedit-inplace {_shlex.quote(goc_path)} {_shlex.quote(fp)} {_shlex.quote(brand_name)}"
    )
    sh_content = f"""#!/bin/bash
cd {_shlex.quote(os.path.dirname(CAPCUT_SCRIPT))}
echo "======================================================================"
echo "🎬 ĐANG EDIT LẠI VIDEO LỖI: {os.path.basename(fp)}"
echo "📥 File gốc: {os.path.basename(goc_path)}"
echo "======================================================================"
{py_cmd} 2>&1 | tee {_shlex.quote(log_file)}
RC=${{PIPESTATUS[0]}}
echo "$RC" > {_shlex.quote(done_file)}
echo ""
if [ "$RC" -eq 0 ]; then
  echo "✅ ĐÃ EDIT LẠI XONG! Bạn có thể đóng cửa sổ này."
else
  echo "❌ EDIT LẠI GẶP LỖI (mã $RC). Xem log ở trên."
fi
"""
    with open(runner_sh, "w", encoding="utf-8") as sf:
        sf.write(sh_content)
    os.chmod(runner_sh, 0o755)

    if sys.platform == "darwin":
        escaped_sh = runner_sh.replace("\\", "\\\\").replace('"', '\\"')
        reedit_term_script = f'''
tell application "System Events"
    set frontApp to name of first application process whose frontmost is true
end tell
tell application "Terminal"
    set newTab to do script "{escaped_sh}"
    try
        repeat with w in windows
            if (tabs of w) contains newTab then
                set miniaturized of w to true
                exit repeat
            end if
        end repeat
    end try
end tell
if frontApp is not "Terminal" then
    try
        tell application frontApp to activate
    end try
end if
'''
        subprocess.Popen(
            ["osascript", "-e", reedit_term_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        subprocess.Popen(["bash", runner_sh], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _watch_reedit():
        for _ in range(900):  # tối đa 30 phút
            if os.path.exists(done_file):
                break
            time.sleep(2.0)
        rc = 1
        if os.path.exists(done_file):
            try:
                rc = int(open(done_file).read().strip() or "1")
            except Exception:
                rc = 1
        fname_disp = os.path.basename(fp)
        with _VIET_CHECK_LOCK:
            items = _VIET_CHECK_STATE.get("broken_items") or []
            if rc == 0 and os.path.exists(fp):
                remaining = [it for it in items if it.get("path") != fp]
                _VIET_CHECK_STATE["broken_items"] = remaining
                _VIET_CHECK_STATE["broken_count"] = len(remaining)
                _VIET_CHECK_STATE["short_broken"] = sum(1 for x in remaining if x.get("video_type") == "short")
                _VIET_CHECK_STATE["long_broken"] = sum(1 for x in remaining if x.get("video_type") == "long")
                _VIET_CHECK_STATE["unposted_broken"] = sum(1 for x in remaining if x.get("post_status") == "unposted")
                _VIET_CHECK_STATE["posted_broken"] = sum(1 for x in remaining if x.get("post_status") == "posted")
            else:
                for it in items:
                    if it.get("path") == fp:
                        it["reedit_status"] = "error"
        if rc == 0:
            _send_mac_notification("🎉 Edit lại video thành công", f"Đã Việt hóa lại xong: {fname_disp}")
        else:
            _send_mac_notification("❌ Edit lại video thất bại", f"Lỗi khi edit lại: {fname_disp}")

    threading.Thread(target=_watch_reedit, daemon=True).start()
    return jsonify({
        "success": True,
        "message": f"Đã xóa video lỗi cũ và mở Terminal để Edit lại từ '{os.path.basename(goc_path)}'!",
    })


# ==============================================================================
# 💎 GEMINI API KEY POOL & QUOTA MONITOR ENDPOINTS (THANH NAVBAR + MODAL LUÂN PHIÊN)
# ==============================================================================

@douyin_auto_bp.route("/api/gemini-quota/status", methods=["GET"])
def api_gemini_quota_status():
    try:
        from gemini_quota_monitor import get_pool_quota_status
        st = get_pool_quota_status()
        return jsonify({"success": True, **st})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@douyin_auto_bp.route("/api/gemini-quota/keys/add", methods=["POST"])
def api_gemini_quota_add_key():
    data = request.get_json(silent=True) or {}
    api_key = str(data.get("api_key") or "").strip()
    label = str(data.get("label") or "").strip()
    activate = bool(data.get("activate", True))
    test_now = bool(data.get("test_now", True))
    try:
        from gemini_quota_monitor import add_gemini_key, test_gemini_key_by_hash, get_pool_quota_status
        res = add_gemini_key(api_key, label=label, activate=activate)
        if not res.get("success"):
            return jsonify(res), 400
        test_res = None
        if test_now and res.get("key_hash"):
            test_res = test_gemini_key_by_hash(res["key_hash"])
        st = get_pool_quota_status()
        msg = (
            f"Đã lưu {res.get('label')} ({res.get('masked')}) vào kho luân phiên!"
            if not res.get("already_exists")
            else f"Key {res.get('masked')} đã có trong kho — đã làm mới trạng thái!"
        )
        if test_res and test_res.get("message"):
            msg += f" {test_res['message']}"
        return jsonify({"success": True, "message": msg, "added": res, "test": test_res, "status": st})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@douyin_auto_bp.route("/api/gemini-quota/keys/activate", methods=["POST"])
def api_gemini_quota_activate_key():
    data = request.get_json(silent=True) or {}
    kh = str(data.get("key_hash") or "").strip()
    try:
        from gemini_quota_monitor import activate_gemini_key, get_pool_quota_status
        res = activate_gemini_key(kh)
        st = get_pool_quota_status()
        return jsonify({**res, "status": st}), (200 if res.get("success") else 400)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@douyin_auto_bp.route("/api/gemini-quota/keys/delete", methods=["POST"])
def api_gemini_quota_delete_key():
    data = request.get_json(silent=True) or {}
    kh = str(data.get("key_hash") or "").strip()
    try:
        from gemini_quota_monitor import remove_gemini_key, get_pool_quota_status
        res = remove_gemini_key(kh)
        st = get_pool_quota_status()
        return jsonify({
            "success": bool(res.get("success")),
            "message": "Đã xóa API Key khỏi kho." if res.get("success") else res.get("message", "Lỗi xóa key"),
            "status": st,
        }), (200 if res.get("success") else 400)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@douyin_auto_bp.route("/api/gemini-quota/keys/test", methods=["POST"])
def api_gemini_quota_test_key():
    data = request.get_json(silent=True) or {}
    kh = str(data.get("key_hash") or "").strip()
    try:
        from gemini_quota_monitor import test_gemini_key_by_hash, get_pool_quota_status
        res = test_gemini_key_by_hash(kh)
        st = get_pool_quota_status()
        return jsonify({**res, "status": st}), (200 if res.get("success") else 400)
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500
