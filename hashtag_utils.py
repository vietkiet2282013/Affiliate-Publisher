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
