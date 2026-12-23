# -*- coding: utf-8 -*-
"""
thumbnail_generator.py
Senior Art Director Skill + Gemini Multimodal Image Generation + 9:16 Safe-Zone Vietnamese Typography Compositor.
- Prompt AI sinh `thumbnail_design` (`visual_description` + `text_overlay_config`) trong khi phân tích video.
- Sinh ảnh minh họa sạch không chữ (tỷ lệ 9:16, giữ chi tiết sản phẩm từ keyframe video) nếu key Gemini có quota tạo ảnh.
- Nếu key Gemini là Free Tier (limit: 0 cho model tạo ảnh), KHÔNG tạo ảnh giả/cắt khung hình; báo rõ và vẫn giữ đầy đủ SEO + prompt ảnh trong `ai_metadata.json`.
"""

import io
import os
import re
import json
import math
import shutil
import tempfile
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

THUMB_WIDTH = 1080
THUMB_HEIGHT = 1920

IMAGE_MODELS_PRIORITY = [
    "gemini-3.1-flash-image-preview",
    "gemini-3.1-flash-image",
    "gemini-3-pro-image-preview",
    "gemini-2.5-flash-image",
    "gemini-nano-banana-2.1",
]


def get_gemini_image_api_key(fallback_key: str = "") -> str:
    """Ưu tiên GEMINI_IMAGE_API_KEY (nếu cấu hình riêng), ngược lại dùng GEMINI_API_KEY / GOOGLE_API_KEY."""
    for env_name in ("GEMINI_IMAGE_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = (os.environ.get(env_name) or "").strip()
        if val:
            return val
    base_dir = os.path.dirname(os.path.abspath(__file__))
    for env_file in (os.path.join(base_dir, ".env"), os.path.join(os.path.dirname(base_dir), ".env")):
        if os.path.exists(env_file):
            try:
                found = {}
                with open(env_file, "r", encoding="utf-8") as f:
                    for raw in f:
                        line = raw.strip()
                        if not line or line.startswith("#") or "=" not in line:
                            continue
                        k, v = line.split("=", 1)
                        found[k.strip()] = v.strip().strip('"').strip("'")
                for env_name in ("GEMINI_IMAGE_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
                    if found.get(env_name):
                        return found[env_name]
            except Exception:
                pass
    return (fallback_key or "").strip()


def build_thumbnail_prompt_section() -> str:
    """Trả về phần Skill Art Director 9:16 để nhúng trực tiếp vào prompt phân tích video của Gemini."""
    return """
4. THIẾT KẾ THUMBNAIL 9:16 CHUẨN ART DIRECTOR (trường "thumbnail_design" trong JSON):
- Vai trò: Bạn đồng thời là Senior Art Director & Chuyên gia Tối ưu CTR cho video dọc 9:16 (YouTube Shorts, Facebook Reels, TikTok).
- Quy tắc tạo `visual_description` (bằng tiếng Anh để AI vẽ ảnh quảng cáo siêu thực):
  * TUYỆT ĐỐI KHÔNG mô tả chụp y hệt khung hình thô của video. Hãy vẽ phiên bản "LÝ TƯỞNG HÓA" của sản phẩm trong video, tập trung mạnh vào LỢI ÍCH / KẾT QUẢ CUỐI CÙNG (ví dụ: đèn sưởi -> phòng khách ấm cúng lung linh; găng tay -> bàn tay cầm vật sắc nhọn an toàn; giày chống trượt -> sải bước vững vàng trên nền ướt).
  * Sản phẩm trong `visual_description` PHẢI giữ đúng ngoại hình, màu sắc, kiểu dáng, nút bấm và logo thực tế quan sát được từ video (nhưng ánh sáng studio quảng cáo lung linh gấp 5 lần).
  * Phong cách: Hyper-realistic commercial advertising photography, vibrant colors, dramatic studio lighting, crisp bokeh.
  * BỐ CỤC SAFE ZONE 9:16: Đặt chủ thể sản phẩm nổi bật ở vùng giữa-hơi-thấp (middle-center, x từ 15%-75%, y từ 42%-72%), chừa vùng KHÔNG GIAN THOÁNG SẠCH & TỐI HƠN (clean negative space) ở vùng trên cùng (upper 30%) để hệ thống chèn chữ tiêu đề, tránh để chi tiết quan trọng sát đáy (25% dưới cùng bị che caption) hoặc sát mép phải (16% bên phải bị che nút Like/Comment).
  * TRONG `visual_description`, BẮT BUỘC ghi rõ: "clean image with absolutely NO text, NO words, NO letters, NO watermark, NO UI overlay" (chữ tiếng Việt sẽ do hệ thống chèn riêng bằng font chuẩn sắc nét).
- Quy tắc tạo `text_overlay_config` (chữ tiếng Việt giật tít & yếu tố bổ trợ sẽ vẽ đè lên Safe Zone):
  * "headline": 3 đến 6 từ tiếng Việt IN HOA cực ngắn gọn, đánh thẳng vào nỗi đau, sự tò mò hoặc kết quả (VD: "ĐỪNG MUA VỘI!", "CỨU TINH MÙA NỒM", "TEST THẬT 7 NGÀY", "CHỐNG TRƯỢT CỰC ĐỈNH").
  * "sub_highlight": (tùy chọn, chuỗi ngắn 2-4 từ IN HOA nhấn mạnh hoặc rỗng "").
  * "position": chỉ chọn "upper_30" (khuyên dùng) hoặc "middle_30".
  * "font_style": ví dụ "Condensed Black" hoặc "Montserrat ExtraBold".
  * "text_color": mã màu HEX tương phản rực rỡ với nền (ví dụ "#FFE600" hoặc "#FFFFFF").
  * "outline_color": "#000000" (viền đen dày dễ đọc trên điện thoại).
  * "badge_text": Tem nhãn ngắn 1-2 từ IN HOA như "REVIEW", "HOT", "THỬ THẬT", "CHÂN ÁI".
  * "badge_color": mã màu HEX nổi bật cho tem (ví dụ "#EF4444" hoặc "#F97316").
  * "arrow_enabled": true hoặc false (vẽ mũi tên trỏ vào điểm nhấn sản phẩm).
  * "arrow_target_x_pct": số thực 0.25 - 0.72 (vị trí X sản phẩm), "arrow_target_y_pct": số thực 0.44 - 0.70 (vị trí Y sản phẩm).

Định dạng trường "thumbnail_design" trong JSON trả về:
  "thumbnail_design": {
    "visual_description": "Hyper-realistic vertical 9:16 advertising product illustration..., no text, no letters, no watermark",
    "text_overlay_config": {
      "headline": "ĐỪNG MUA VỘI!",
      "sub_highlight": "TEST THẬT TẠI NHÀ",
      "position": "upper_30",
      "font_style": "Condensed Black",
      "text_color": "#FFE600",
      "outline_color": "#000000",
      "badge_text": "REVIEW",
      "badge_color": "#EF4444",
      "arrow_enabled": true,
      "arrow_target_x_pct": 0.48,
      "arrow_target_y_pct": 0.56
    }
  }"""


def _probe_video_duration(video_path: str) -> float:
    try:
        res = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", video_path
            ],
            capture_output=True, text=True, timeout=10
        )
        if res.returncode == 0 and res.stdout.strip():
            return max(1.0, float(res.stdout.strip()))
    except Exception:
        pass
    return 12.0


def extract_reference_keyframes(video_path: str, max_frames: int = 3) -> List[bytes]:
    """Trích xuất 2-3 khung hình nét từ video để AI giữ đúng ngoại hình, màu sắc, logo, nút bấm sản phẩm."""
    if not video_path or not os.path.exists(video_path):
        return []
    duration = _probe_video_duration(video_path)
    ratios = [0.18, 0.48, 0.78][:max_frames]
    timestamps = [round(max(0.4, min(duration - 0.4, duration * r)), 2) for r in ratios]
    frames: List[bytes] = []
    tmp_dir = tempfile.mkdtemp(prefix="thumb_kf_")
    try:
        for idx, ts in enumerate(timestamps):
            out_jpg = os.path.join(tmp_dir, f"kf_{idx}.jpg")
            cmd = [
                "ffmpeg", "-y", "-ss", str(ts), "-i", video_path,
                "-frames:v", "1", "-vf", "scale=720:-2", "-q:v", "3", out_jpg
            ]
            try:
                subprocess.run(cmd, capture_output=True, timeout=12)
                if os.path.exists(out_jpg) and os.path.getsize(out_jpg) > 2000:
                    with open(out_jpg, "rb") as f:
                        frames.append(f.read())
            except Exception:
                continue
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return frames


def generate_clean_ai_image(
    visual_description: str,
    ref_frames: Optional[List[bytes]] = None,
    api_key: str = "",
) -> Dict[str, Any]:
    """Gọi Gemini Image models để vẽ ảnh nền quảng cáo 9:16 sạch (không chữ). Báo quota_blocked nếu Free Tier limit=0."""
    resolved_key = get_gemini_image_api_key(fallback_key=api_key)
    if not resolved_key:
        return {
            "success": False,
            "quota_blocked": False,
            "error": "Chưa có GEMINI_API_KEY để gọi tạo ảnh.",
        }
    if not (visual_description or "").strip():
        return {
            "success": False,
            "quota_blocked": False,
            "error": "Thiếu mô tả cảnh vật `visual_description` để AI vẽ thumbnail.",
        }

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=resolved_key)
    art_prompt = (
        "Create a brand-new 9:16 vertical hyper-realistic commercial advertising illustration.\n"
        "REFERENCE PRODUCT RULE: Match the exact physical product, color, shape, buttons, material, and logo "
        "shown in the attached video reference frames, but place it inside a completely new, idealized, "
        "ultra-vibrant studio/lifestyle scene focusing on the final benefit.\n"
        "COMPOSITION SAFE ZONE RULE: Keep the upper 32% cleanly composed with darker/contrasting uncluttered bokeh "
        "space so large headline typography will be readable later; place the hero product in the middle-center area "
        "(away from bottom 24% caption area and far right 16% social icons area).\n"
        "STRICT NO-TEXT RULE: Generate ONLY pure imagery — ABSOLUTELY NO text, NO words, NO Vietnamese/Chinese/English "
        "letters, NO badges, NO stickers, NO logos other than what naturally sits on the physical product itself.\n\n"
        f"ART DIRECTOR BRIEF:\n{visual_description.strip()}"
    )

    contents: List[Any] = []
    for fb in (ref_frames or [])[:3]:
        contents.append(types.Part.from_bytes(data=fb, mime_type="image/jpeg"))
    contents.append(art_prompt)

    last_err = ""
    quota_hits = 0
    for model_name in IMAGE_MODELS_PRIORITY:
        try:
            cfg = types.GenerateContentConfig(
                response_modalities=["IMAGE"],
                image_config=types.ImageConfig(aspect_ratio="9:16"),
            )
            resp = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=cfg,
            )
            for cand in (getattr(resp, "candidates", None) or []):
                content = getattr(cand, "content", None)
                for part in (getattr(content, "parts", None) or []):
                    inline = getattr(part, "inline_data", None)
                    data = getattr(inline, "data", None) if inline else None
                    if data:
                        return {
                            "success": True,
                            "image_bytes": bytes(data),
                            "model": model_name,
                            "mime_type": getattr(inline, "mime_type", None) or "image/png",
                        }
            last_err = f"{model_name} không trả về dữ liệu ảnh"
        except Exception as exc:
            err_s = str(exc)
            last_err = err_s
            if "429" in err_s or "RESOURCE_EXHAUSTED" in err_s or "limit: 0" in err_s or "FreeTier" in err_s:
                quota_hits += 1
            continue

    is_free_tier_blocked = quota_hits > 0 and (
        "limit: 0" in last_err or "FreeTier" in last_err or "RESOURCE_EXHAUSTED" in last_err or "429" in last_err
    )
    if is_free_tier_blocked:
        return {
            "success": False,
            "quota_blocked": True,
            "error": (
                "GEMINI_API_KEY hiện là Free Tier (Google chặn quota tạo ảnh limit: 0). "
                "Hệ thống bỏ qua bước vẽ ảnh (không bật gói trả phí) và vẫn lưu đầy đủ Tiêu đề, Mô tả, Hashtags "
                "cùng Prompt Art Director vào ai_metadata.json."
            ),
            "raw_error": last_err[:300],
        }
    return {
        "success": False,
        "quota_blocked": False,
        "error": f"Không thể sinh ảnh AI ({last_err[:220]})",
    }


def _load_bold_vn_font(size: int) -> ImageFont.FreeTypeFont:
    """Tìm font đậm hỗ trợ đầy đủ dấu tiếng Việt trên macOS/Windows."""
    candidates: List[Tuple[str, int]] = [
        ("/System/Library/Fonts/HelveticaNeue.ttc", 9),         # Condensed Black
        ("/System/Library/Fonts/Avenir Next Condensed.ttc", 8), # Heavy
        ("/System/Library/Fonts/Supplemental/Arial Black.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
        ("/System/Library/Fonts/HelveticaNeue.ttc", 1),         # Bold
        ("C:\\Windows\\Fonts\\arialbd.ttf", 0),
        ("C:\\Windows\\Fonts\\seguibl.ttf", 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0),
    ]
    for path, idx in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size, index=idx)
            except Exception:
                try:
                    return ImageFont.truetype(path, size=size)
                except Exception:
                    continue
    return ImageFont.load_default()


def _parse_hex_rgba(color_str: str, fallback: Tuple[int, int, int, int]) -> Tuple[int, int, int, int]:
    s = (color_str or "").strip().lstrip("#")
    if len(s) == 6 and all(c in "0123456789abcdefABCDEF" for c in s):
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255)
    if len(s) == 3 and all(c in "0123456789abcdefABCDEF" for c in s):
        return (int(s[0] * 2, 16), int(s[1] * 2, 16), int(s[2] * 2, 16), 255)
    return fallback


def _wrap_text_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> List[str]:
    words = [w for w in re.split(r"\s+", (text or "").strip()) if w]
    if not words:
        return []
    lines: List[str] = []
    cur = words[0]
    for w in words[1:]:
        test = f"{cur} {w}"
        bbox = draw.textbbox((0, 0), test, font=font, stroke_width=8)
        if (bbox[2] - bbox[0]) <= max_width:
            cur = test
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def _fit_headline_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_height: int,
    start_size: int = 112,
    min_size: int = 56,
) -> Tuple[ImageFont.FreeTypeFont, List[str], int]:
    for sz in range(start_size, min_size - 1, -4):
        font = _load_bold_vn_font(sz)
        lines = _wrap_text_lines(draw, text, font, max_width)
        if len(lines) > 3:
            continue
        line_h = int(sz * 1.18)
        total_h = line_h * len(lines)
        widest = 0
        for ln in lines:
            bb = draw.textbbox((0, 0), ln, font=font, stroke_width=10)
            widest = max(widest, bb[2] - bb[0])
        if widest <= max_width and total_h <= max_height:
            return font, lines, line_h
    font = _load_bold_vn_font(min_size)
    return font, _wrap_text_lines(draw, text, font, max_width)[:3], int(min_size * 1.18)


def _draw_glow_arrow(
    overlay: Image.Image,
    start_pt: Tuple[float, float],
    end_pt: Tuple[float, float],
    fill_rgba: Tuple[int, int, int, int] = (255, 224, 27, 255),
):
    """Vẽ mũi tên nổi bật có viền đen & đầu nhọn trỏ thẳng vào điểm nhấn sản phẩm."""
    draw = ImageDraw.Draw(overlay)
    sx, sy = start_pt
    ex, ey = end_pt
    dx, dy = ex - sx, ey - sy
    length = math.hypot(dx, dy)
    if length < 40:
        return
    ux, uy = dx / length, dy / length
    px, py = -uy, ux

    # Điểm gập cong nhẹ tạo cảm giác năng động kiểu thumbnail Shorts/Reels
    ctrl_x = (sx + ex) / 2.0 - px * min(85.0, length * 0.18)
    ctrl_y = (sy + ey) / 2.0 - py * min(85.0, length * 0.18)

    pts = []
    steps = 18
    for i in range(steps + 1):
        t = i / steps
        bx = (1 - t) ** 2 * sx + 2 * (1 - t) * t * ctrl_x + t ** 2 * ex
        by = (1 - t) ** 2 * sy + 2 * (1 - t) * t * ctrl_y + t ** 2 * ey
        pts.append((bx, by))

    # Góc tiếp tuyến ở điểm cuối để vẽ đầu mũi tên
    tx = ex - pts[-2][0]
    ty = ey - pts[-2][1]
    t_len = math.hypot(tx, ty) or 1.0
    tux, tuy = tx / t_len, ty / t_len
    tpx, tpy = -tuy, tux

    head_len = 46.0
    head_half_w = 28.0
    base_x, base_y = ex - tux * head_len, ey - tuy * head_len
    tri = [
        (ex, ey),
        (base_x + tpx * head_half_w, base_y + tpy * head_half_w),
        (base_x - tpx * head_half_w, base_y - tpy * head_half_w),
    ]

    # Viền đen bên ngoài
    draw.line(pts[:-1], fill=(0, 0, 0, 235), width=22, joint="curve")
    draw.polygon(tri, fill=(0, 0, 0, 235), outline=(0, 0, 0, 235))
    # Lõi mũi tên sáng
    draw.line(pts[:-1], fill=fill_rgba, width=12, joint="curve")
    draw.polygon(
        [
            (ex - tux * 5, ey - tuy * 5),
            (base_x + tpx * (head_half_w - 6) + tux * 3, base_y + tpy * (head_half_w - 6) + tuy * 3),
            (base_x - tpx * (head_half_w - 6) + tux * 3, base_y - tpy * (head_half_w - 6) + tuy * 3),
        ],
        fill=fill_rgba,
    )


def render_safe_zone_thumbnail(
    base_image_bytes: bytes,
    text_overlay_config: Optional[Dict[str, Any]],
    out_path: str,
) -> str:
    """
    Chuẩn hóa ảnh về đúng 1080x1920 (9:16), phủ gradient dễ đọc ở Safe Zone,
    vẽ chữ tiếng Việt IN HOA đúng dấu + viền/đổ bóng dày + Tem REVIEW/HOT + mũi tên, rồi lưu JPEG < 2MB.
    """
    cfg = text_overlay_config if isinstance(text_overlay_config, dict) else {}
    img = Image.open(io.BytesIO(base_image_bytes))
    img = ImageOps.exif_transpose(img).convert("RGBA")
    img = ImageOps.fit(img, (THUMB_WIDTH, THUMB_HEIGHT), method=Image.Resampling.LANCZOS)

    pos_mode = str(cfg.get("position") or "upper_30").strip().lower()
    is_middle = "middle" in pos_mode

    # Gradient dịu tối ở vùng Safe Zone chứa chữ để tăng độ tương phản mà không che sản phẩm
    grad = Image.new("RGBA", (THUMB_WIDTH, THUMB_HEIGHT), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(grad)
    if not is_middle:
        for y in range(0, int(THUMB_HEIGHT * 0.38)):
            ratio = 1.0 - (y / (THUMB_HEIGHT * 0.38))
            alpha = int(165 * (ratio ** 1.15))
            g_draw.line([(0, y), (THUMB_WIDTH, y)], fill=(8, 10, 18, alpha))
    else:
        mid_top = int(THUMB_HEIGHT * 0.28)
        mid_bot = int(THUMB_HEIGHT * 0.60)
        mid_c = (mid_top + mid_bot) / 2.0
        half_span = (mid_bot - mid_top) / 2.0
        for y in range(mid_top, mid_bot):
            dist = abs(y - mid_c) / half_span
            alpha = int(150 * max(0.0, 1.0 - dist ** 1.6))
            g_draw.line([(0, y), (THUMB_WIDTH, y)], fill=(8, 10, 18, alpha))
    img = Image.alpha_composite(img, grad)

    # Vùng Safe Zone 9:16: tránh top status notch (y < 140), tránh rìa phải 17% (Like/Comment) & đáy 25% (Caption)
    safe_left = 68
    safe_right = int(THUMB_WIDTH * 0.83)  # 896px -> tránh hoàn toàn cụm nút phải
    safe_width = safe_right - safe_left

    y_cursor = 155 if not is_middle else int(THUMB_HEIGHT * 0.34)
    overlay = Image.new("RGBA", (THUMB_WIDTH, THUMB_HEIGHT), (0, 0, 0, 0))
    shadow_layer = Image.new("RGBA", (THUMB_WIDTH, THUMB_HEIGHT), (0, 0, 0, 0))
    o_draw = ImageDraw.Draw(overlay)
    s_draw = ImageDraw.Draw(shadow_layer)

    # 1. Tem nhãn ("REVIEW", "HOT", "THỬ THẬT"...)
    badge_text = str(cfg.get("badge_text") or cfg.get("badge") or "REVIEW").strip().upper()
    if badge_text:
        badge_words = badge_text.split()[:3]
        badge_text = " ".join(badge_words)
        badge_font = _load_bold_vn_font(36)
        b_bb = o_draw.textbbox((0, 0), badge_text, font=badge_font)
        bw = (b_bb[2] - b_bb[0]) + 44
        bh = (b_bb[3] - b_bb[1]) + 26
        badge_rgb = _parse_hex_rgba(str(cfg.get("badge_color") or ""), (239, 68, 68, 255))
        pill_box = [safe_left, y_cursor, safe_left + bw, y_cursor + bh]
        s_draw.rounded_rectangle(
            [pill_box[0] + 6, pill_box[1] + 8, pill_box[2] + 6, pill_box[3] + 8],
            radius=16, fill=(0, 0, 0, 190)
        )
        o_draw.rounded_rectangle(pill_box, radius=16, fill=badge_rgb, outline=(255, 255, 255, 245), width=4)
        tx = safe_left + (bw - (b_bb[2] - b_bb[0])) / 2 - b_bb[0]
        ty = y_cursor + (bh - (b_bb[3] - b_bb[1])) / 2 - b_bb[1]
        o_draw.text((tx, ty), badge_text, font=badge_font, fill=(255, 255, 255, 255))
        y_cursor += bh + 22

    # 2. Headline tiếng Việt IN HOA (3-6 từ)
    headline = str(cfg.get("headline") or cfg.get("text") or "ĐỪNG MUA VỘI!").strip().upper()
    headline_words = headline.split()
    if len(headline_words) > 7:
        headline = " ".join(headline_words[:6])
    primary_rgba = _parse_hex_rgba(str(cfg.get("text_color") or ""), (255, 230, 0, 255))
    outline_rgba = _parse_hex_rgba(str(cfg.get("outline_color") or ""), (0, 0, 0, 255))

    max_headline_h = 350 if not is_middle else 320
    h_font, h_lines, h_line_h = _fit_headline_lines(o_draw, headline, safe_width, max_headline_h, start_size=108, min_size=54)
    text_bottom_y = y_cursor
    for idx, line in enumerate(h_lines):
        line_fill = primary_rgba if idx == 0 else ((255, 255, 255, 255) if primary_rgba[:3] != (255, 255, 255) else (255, 230, 0, 255))
        ly = y_cursor + idx * h_line_h
        s_draw.text((safe_left + 7, ly + 9), line, font=h_font, fill=(0, 0, 0, 230), stroke_width=12, stroke_fill=(0, 0, 0, 230))
        o_draw.text((safe_left, ly), line, font=h_font, fill=line_fill, stroke_width=10, stroke_fill=outline_rgba)
        text_bottom_y = ly + h_line_h

    # 3. Sub-highlight ngắn (nếu có) vẫn giữ gọn trong Safe Zone
    sub_hl = str(cfg.get("sub_highlight") or "").strip().upper()
    if sub_hl:
        sub_hl = " ".join(sub_hl.split()[:5])
        sub_font = _load_bold_vn_font(46)
        s_bb = o_draw.textbbox((0, 0), sub_hl, font=sub_font, stroke_width=6)
        if (s_bb[2] - s_bb[0]) <= safe_width and text_bottom_y + 70 <= int(THUMB_HEIGHT * (0.37 if not is_middle else 0.58)):
            sy = text_bottom_y + 10
            s_draw.text((safe_left + 5, sy + 6), sub_hl, font=sub_font, fill=(0, 0, 0, 220), stroke_width=8, stroke_fill=(0, 0, 0, 220))
            o_draw.text((safe_left, sy), sub_hl, font=sub_font, fill=(255, 255, 255, 255), stroke_width=7, stroke_fill=(15, 23, 42, 255))
            text_bottom_y = sy + 58

    # 4. Mũi tên chỉ vào điểm nhấn sản phẩm
    def _safe_pct(val: Any, default_v: float) -> float:
        try:
            num = float(val) if val is not None and str(val).strip() != "" else default_v
            if num > 1.0:
                num = num / 100.0
            return num
        except (ValueError, TypeError):
            return default_v

    if cfg.get("arrow_enabled", True):
        tx_pct = max(0.22, min(0.74, _safe_pct(cfg.get("arrow_target_x_pct"), 0.48)))
        ty_pct = max(0.42, min(0.70, _safe_pct(cfg.get("arrow_target_y_pct"), 0.56)))
        arrow_start = (min(safe_right - 40, safe_left + 210), min(text_bottom_y + 18, int(THUMB_HEIGHT * 0.52)))
        arrow_end = (int(THUMB_WIDTH * tx_pct), int(THUMB_HEIGHT * ty_pct))
        if arrow_end[1] > arrow_start[1] + 55:
            _draw_glow_arrow(overlay, arrow_start, arrow_end, fill_rgba=primary_rgba)

    shadow_blurred = shadow_layer.filter(ImageFilter.GaussianBlur(radius=6))
    combined = Image.alpha_composite(img, shadow_blurred)
    combined = Image.alpha_composite(combined, overlay)
    final_rgb = combined.convert("RGB")

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    # Bảo đảm kích thước file < 1.9MB để tương thích cả YouTube (<2MB) lẫn Facebook Reels
    for q in (92, 86, 80):
        buf = io.BytesIO()
        final_rgb.save(buf, format="JPEG", quality=q, optimize=True)
        raw = buf.getvalue()
        if len(raw) <= 1_900_000 or q == 80:
            with open(out_path, "wb") as f:
                f.write(raw)
            break
    return out_path


def generate_and_save_thumbnail(
    video_path: str,
    target_dir: str,
    thumbnail_design: Optional[Dict[str, Any]],
    api_key: str = "",
    filename: str = "thumb.jpg",
) -> Dict[str, Any]:
    """
    Toàn bộ quy trình vẽ Thumbnail AI 9:16 & lưu trực tiếp vào thư mục chứa video:
    1. Trích xuất keyframe sản phẩm từ video để giữ đúng ngoại hình/màu/logo/nút bấm.
    2. Gọi Gemini Image vẽ ảnh quảng cáo sạch không chữ theo `visual_description`.
    3. Vẽ chữ tiếng Việt IN HOA + Tem REVIEW/HOT + Mũi tên vào Safe Zone 9:16.
    4. Lưu thẳng vào `<target_dir>/thumb.jpg`.
    """
    design = thumbnail_design if isinstance(thumbnail_design, dict) else {}
    visual_desc = str(design.get("visual_description") or "").strip()
    overlay_cfg = design.get("text_overlay_config") if isinstance(design.get("text_overlay_config"), dict) else {}

    if not target_dir or not os.path.exists(target_dir):
        return {"success": False, "quota_blocked": False, "error": f"Không tìm thấy thư mục lưu thumbnail: {target_dir}"}
    if not visual_desc:
        return {"success": False, "quota_blocked": False, "error": "Gemini chưa trả về visual_description để vẽ thumbnail."}

    ref_frames = extract_reference_keyframes(video_path, max_frames=3)
    gen_res = generate_clean_ai_image(visual_desc, ref_frames=ref_frames, api_key=api_key)
    if not gen_res.get("success"):
        return gen_res

    out_path = os.path.join(target_dir, filename)
    saved_path = render_safe_zone_thumbnail(gen_res["image_bytes"], overlay_cfg, out_path)
    return {
        "success": True,
        "thumb_path": saved_path,
        "model": gen_res.get("model", ""),
        "thumbnail_design": design,
    }
