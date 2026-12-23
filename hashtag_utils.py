# -*- coding: utf-8 -*-
"""
Hashtag Utilities:
Chuẩn hóa 100% hashtag không dấu (tiếng Việt không dấu / ASCII alphanumeric).
Đảm bảo tất cả nền tảng (Facebook, Instagram, YouTube, Threads, TikTok, Zalo)
đều đăng hashtag KHÔNG DẤU, không lỗi font, không trùng lặp.
"""

import re
import unicodedata
from typing import List, Optional

def remove_accents_str(input_str: str) -> str:
    """Xóa toàn bộ dấu tiếng Việt, chuyển về ký tự ASCII không dấu."""
    if not input_str:
        return ""
    # Chuyển đổi đ/Đ thành d/D
    s = str(input_str).replace('đ', 'd').replace('Đ', 'D')
    # Tách các ký tự kết hợp (combining marks) trong Unicode
    nfkd = unicodedata.normalize('NFKD', s)
    return "".join([c for c in nfkd if not unicodedata.combining(c)])

def to_clean_hashtag(text: str, keep_case: bool = False) -> str:
    """
    Chuyển đổi bất kỳ văn bản/cụm từ/tag nào thành hashtag sạch chuẩn 100% không dấu (ASCII):
    - Xóa toàn bộ dấu tiếng Việt (đ/Đ -> d/D, sắc, huyền, hỏi, ngã, nặng, mũ, móc)
    - Loại bỏ ký tự đặc biệt, khoảng cách
    - Giữ lại ký tự chữ cái và số [a-zA-Z0-9]
    - Bỏ dấu '#' ở đầu nếu có
    """
    if not text:
        return ""
    s = str(text).strip()
    s = re.sub(r'^#+', '', s).strip()
    if not s:
        return ""
    s = remove_accents_str(s)
    slug = re.sub(r'[^a-zA-Z0-9]', '', s)
    if not keep_case:
        slug = slug.lower()
    return slug

def sanitize_caption_hashtags(text: str) -> str:
    """
    Tìm tất cả hashtags trong đoạn văn bản (kể cả có dấu tiếng Việt như #SetupPhòngXinh, #đồgia dụng)
    và thay thế bằng hashtag chuẩn 100% KHÔNG DẤU (#SetupPhongXinh, #dogiadung).
    Loại bỏ trùng lặp hashtag trong cùng một bài đăng.
    """
    if not text:
        return ""
    
    seen_tags = set()
    
    def _replace_tag(match):
        raw_tag = match.group(0)
        clean = to_clean_hashtag(raw_tag)
        if not clean:
            return ""
        clean_lower = clean.lower()
        if clean_lower in seen_tags:
            return ""  # Bỏ tag trùng
        seen_tags.add(clean_lower)
        return f"#{clean}"

    # Match # theo sau là bất kỳ ký tự chữ cái unicode, số hoặc gạch dưới
    replaced = re.sub(r'#[\w\u0080-\uffff]+', _replace_tag, text)
    
    # Dọn dẹp khoảng trắng dư thừa giữa các hashtag hoặc trên từng dòng
    lines = replaced.split('\n')
    cleaned_lines = []
    for line in lines:
        cleaned_line = re.sub(r'[ \t]+', ' ', line).strip()
        cleaned_lines.append(cleaned_line)
    
    return '\n'.join(cleaned_lines)

def build_clean_hashtags_string(tags: List[str], max_tags: Optional[int] = None) -> str:
    """Gom danh sách tags thành chuỗi '#tag1 #tag2 ...' 100% không dấu và không trùng."""
    if not tags:
        return ""
    selected = []
    seen = set()
    for t in tags:
        clean = to_clean_hashtag(t)
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            selected.append(f"#{clean}")
            if max_tags and len(selected) >= max_tags:
                break
    return " ".join(selected)


def fit_caption_preserving_hashtags(text: str, max_len: int) -> str:
    """
    Rút gọn caption về <= max_len ký tự NHƯNG LUÔN GIỮ NGUYÊN toàn bộ dòng hashtag ở cuối.
    Nếu caption đã ngắn hơn hoặc bằng max_len thì giữ nguyên 100%.
    """
    s = str(text or "").strip()
    if not s or max_len <= 0 or len(s) <= max_len:
        return s

    # Tách tất cả hashtag ở cuối (hoặc trong bài) để không bao giờ bị cắt mất
    lines = s.splitlines()
    tail_tag_lines = []
    while lines:
        last_ln = lines[-1].strip()
        if not last_ln:
            lines.pop()
            continue
        tokens = last_ln.split()
        if tokens and all(tok.startswith("#") for tok in tokens):
            tail_tag_lines.insert(0, last_ln)
            lines.pop()
        else:
            break

    if tail_tag_lines:
        tags_block = " ".join(tail_tag_lines).strip()
        body = "\n".join(lines).strip()
    else:
        # Không nằm riêng dòng cuối -> gom toàn bộ hashtag hiện có trong bài
        found_tags = re.findall(r"#[^\s#]+", s)
        tags_block = " ".join(dict.fromkeys(found_tags)) if found_tags else ""
        body = re.sub(r"(?:^|\s)#[^\s#]+", "", s).strip() if tags_block else s

    if not tags_block:
        cut = s[: max(1, max_len - 3)].rstrip()
        if " " in cut and len(cut) > 20:
            cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-•")
        return f"{cut}..."

    # Nếu bản thân tags_block đã quá dài, cắt theo từng hashtag nguyên vẹn
    if len(tags_block) >= max_len - 10:
        kept = []
        for tg in tags_block.split():
            cand = " ".join(kept + [tg])
            if len(cand) <= max_len:
                kept.append(tg)
        return " ".join(kept) if kept else tags_block[:max_len]

    sep = "\n\n"
    avail_body = max_len - len(tags_block) - len(sep)
    if avail_body <= 10:
        return tags_block[:max_len]

    if len(body) <= avail_body:
        return f"{body}{sep}{tags_block}"

    # Cắt body gọn ở cuối từ hoặc cuối dòng rồi nối '...' + dòng hashtag nguyên vẹn
    trimmed = body[: max(1, avail_body - 3)].rstrip()
    if " " in trimmed and len(trimmed) > 20:
        trimmed = trimmed.rsplit(" ", 1)[0].rstrip(" ,;:-•")
    return f"{trimmed}...{sep}{tags_block}"


def strip_comment_cta_phrases(text: str) -> str:
    """
    Loại bỏ hoàn toàn các câu CTA kiểu 'Link ở dưới phần bình luận nha',
    'Xem chi tiết và link mua sản phẩm dưới bình luận nhé', 'Link ở comment/bio...'
    khỏi caption Facebook (nhưng vẫn giữ nguyên nội dung chính và toàn bộ hashtag).
    """
    if not text:
        return ""
    cta_keywords = (
        "ở phần bình luận", "dưới phần bình luận", "trong phần bình luận", "tại phần bình luận", "phần bình luận",
        "ở bình luận", "dưới bình luận", "trong bình luận", "tại bình luận",
        "mục bình luận", "bình luận nhé", "bình luận nha", "bình luận nè", "bình luận bên dưới",
        "ở comment", "dưới comment", "trong comment", "tại comment", "phần comment", "mục comment",
        "comment nhé", "comment nha", "comment nè",
        "ở cmt", "dưới cmt", "trong cmt", "tại cmt", "cmt nhé", "cmt nha", "cmt nè",
        "link ở cmt", "link ở comment", "link dưới comment", "link dưới cmt", "link dưới bình luận", "link ở bình luận",
        "link sản phẩm ở", "link sản phẩm dưới", "link sp ở", "link sp dưới",
        "link mua ở", "link mua dưới", "link mua sản phẩm dưới", "link săn sale chính hãng",
        "xem chi tiết và link mua", "bình luận/bio", "comment/bio", "dưới bio", "ở bio", "link ở bio", "link trên bio",
        "ghim dưới comment", "ghim ở comment", "ghim dưới bình luận", "ghim ở bình luận",
        "ghim đầu comment", "ghim đầu bình luận", "để ngay dưới bình luận", "để sẵn dưới bình luận",
    )
    out_lines = []
    for raw_line in str(text).splitlines():
        st = raw_line.strip()
        if not st:
            out_lines.append("")
            continue
        low = st.lower()
        if not any(kw in low for kw in cta_keywords):
            out_lines.append(raw_line)
            continue
        # Tách câu để giữ lại câu không phải CTA (ví dụ nếu hashtag hoặc câu review nằm cùng dòng)
        parts = re.split(r"([.!?\n])", raw_line)
        kept = []
        for i in range(0, len(parts), 2):
            sent = parts[i]
            punct = parts[i + 1] if i + 1 < len(parts) else ""
            full_s = sent + punct
            if any(kw in full_s.lower() for kw in cta_keywords):
                # Nếu trong câu bị xóa có chứa hashtag thì vẫn cứu các hashtag đó
                tags_in_sent = re.findall(r"#[^\s#]+", full_s)
                if tags_in_sent:
                    kept.append(" ".join(tags_in_sent))
                continue
            if full_s.strip():
                kept.append(full_s.strip())
        rebuilt = " ".join(kept).strip()
        rebuilt = re.sub(r"^[👉👇🔗📌📍\-\*]+\s*", "", rebuilt).strip()
        rebuilt = re.sub(r"\s*[👉👇🔗]+$", "", rebuilt).strip()
        if rebuilt:
            out_lines.append(rebuilt)
    res = "\n".join(out_lines)
    res = re.sub(r"\n{3,}", "\n\n", res).strip()
    return res
