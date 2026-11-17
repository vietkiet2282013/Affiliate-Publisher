import os
import sys
import time
import json
import socket

# Force IPv4 to prevent IPv6 routing timeout on Google APIs
_orig_getaddrinfo = socket.getaddrinfo
def _getaddrinfo_ipv4(host, port, family=0, type=0, proto=0, flags=0):
    return _orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)
socket.getaddrinfo = _getaddrinfo_ipv4

import re
import datetime
from typing import Optional, Dict, Any, List, Callable
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl"
]

def clean_yt_comment_ctas(text: str) -> str:
    """
    Loại bỏ hoàn toàn các câu kêu gọi xem link ở phần bình luận / comment / cmt / bio cho YouTube.
    Bảo đảm 100% không còn bất kỳ đoạn text nào như 'link sản phẩm ở comment nhé',
    'xem link dưới bình luận nhé', 'mua hàng ở comment nha', v.v.
    NHƯNG TUYỆT ĐỐI BẢO VỆ VÀ GIỮ NGUYÊN 100% CÁC LINK SẢN PHẨM (Shopee / Affiliate URLs).
    """
    if not text:
        return ""

    comment_keywords = [
        "ở comment", "o comment", "dưới comment", "trong comment", "tại comment", "comment nhé", "comment nha", "comment nè",
        "ở bình luận", "dưới bình luận", "trong bình luận", "tại bình luận", "bình luận nhé", "bình luận nha", "bình luận nè",
        "phần bình luận", "mục bình luận", "phần comment", "mục comment",
        "ở cmt", "o cmt", "dưới cmt", "trong cmt", "tại cmt", "cmt nhé", "cmt nha", "cmt nè",
        "link ở cmt", "link ở comment", "link dưới comment", "link dưới cmt", "link dưới bình luận",
        "link sản phẩm ở comment", "link sản phẩm dưới comment", "link sản phẩm ở bình luận", "link sản phẩm dưới bình luận",
        "link sp ở comment", "link sp dưới comment", "link sp ở bình luận", "link sp dưới bình luận",
        "link mua ở comment", "link mua dưới comment", "link mua ở bình luận", "link mua dưới bình luận",
        "link mua sản phẩm ở comment", "link mua sản phẩm dưới bình luận",
        "xem chi tiết và link mua sản phẩm dưới bình luận", "xem chi tiết và link mua", "xem chi tiết và link",
        "dưới bio", "ở bio", "trong bio", "link ở bio", "link trên bio", "bình luận/bio", "comment/bio",
        "ghim dưới comment", "ghim ở comment", "ghim dưới bình luận", "ghim ở bình luận", "ghim đầu comment", "ghim đầu bình luận"
    ]

    # Bước 1: Bảo vệ toàn bộ URL bằng placeholder an toàn không chứa dấu chấm
    url_map = {}
    def mask_url(m):
        tok = f"__AFF_URL_TOKEN_{len(url_map)}__"
        url_map[tok] = m.group(0)
        return tok

    masked_text = re.sub(r'https?://[^\s<>"\']+', mask_url, text)

    lines = masked_text.splitlines()
    clean_lines = []

    for line in lines:
        line_strip = line.strip()
        if not line_strip:
            clean_lines.append("")
            continue

        lower_line = line_strip.lower()
        if any(kw in lower_line for kw in comment_keywords):
            # Tách thành các câu con bằng dấu ngắt câu [.!?\n]
            sub_sentences = re.split(r'([.!?\n])', line)
            preserved = []
            for idx in range(0, len(sub_sentences), 2):
                sent = sub_sentences[idx]
                punct = sub_sentences[idx+1] if idx+1 < len(sub_sentences) else ""
                sent_full = sent + punct
                sent_lower = sent_full.lower()

                # Nếu câu này chứa keyword comment
                if any(kw in sent_lower for kw in comment_keywords):
                    # Kiểm tra xem câu này có chứa URL token nào không
                    toks_in_sent = [tok for tok in url_map if tok in sent_full]
                    if toks_in_sent:
                        # Câu này có chứa URL! Ta giữ lại URL và chỉ xóa bỏ cụm từ comment
                        cleaned_sent = sent_full
                        for kw in sorted(comment_keywords, key=len, reverse=True):
                            cleaned_sent = re.sub(re.escape(kw), '', cleaned_sent, flags=re.IGNORECASE)
                        # Dọn dẹp các từ nối mồ côi
                        cleaned_sent = re.sub(r'\b(nhé|nha|nè|mng|ơi|bên dưới|phía dưới|bên trên|đây nè)\b', '', cleaned_sent, flags=re.IGNORECASE)
                        cleaned_sent = re.sub(r'^\s*[:\-\s👉👇🔗]+\s*', '', cleaned_sent)
                        cleaned_sent = re.sub(r'\s*[:\-\s👉👇🔗]+\s*$', '', cleaned_sent)
                        if cleaned_sent.strip():
                            preserved.append(cleaned_sent.strip())
                    else:
                        # Không chứa URL -> xóa hoàn toàn câu này
                        continue
                else:
                    preserved.append(sent_full)

            line_rebuilt = " ".join(p for p in preserved if p.strip()).strip()
            line_rebuilt = re.sub(r'^[👉👇🔗📌📍\-\*]+\s*', '', line_rebuilt).strip()
            line_rebuilt = re.sub(r'\s*[👉👇🔗]+$', '', line_rebuilt).strip()
            if line_rebuilt:
                clean_lines.append(line_rebuilt)
        else:
            clean_lines.append(line)

    result = "\n".join(clean_lines)
    # Bước 2: Khôi phục lại toàn bộ URL gốc
    for tok, orig_url in url_map.items():
        result = result.replace(tok, orig_url)

    result = re.sub(r'\n{3,}', '\n\n', result).strip()
    return result



class YouTubeShortsUploader:
    def __init__(
        self,
        client_secret_file: str = "client_secret.json",
        token_file: str = "token.json"
    ):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.client_secret_file = os.path.join(base_dir, client_secret_file) if not os.path.isabs(client_secret_file) else client_secret_file
        self.token_file = os.path.join(base_dir, token_file) if not os.path.isabs(token_file) else token_file
        self.youtube = None
        self.last_error = ""

    def _log(self, msg: str, log_cb: Optional[Callable[[str], None]] = None):
        print(msg, flush=True)
        if log_cb and callable(log_cb):
            try:
                log_cb(msg)
            except Exception:
                pass

    def authenticate(self):
        creds = None
        if os.path.exists(self.token_file):
            try:
                creds = Credentials.from_authorized_user_file(self.token_file, SCOPES)
            except Exception as e:
                self.last_error = f"Lỗi đọc token: {e}"
                print(f"⚠️ {self.last_error}")

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                try:
                    creds.refresh(Request())
                except Exception as e:
                    self.last_error = f"Lỗi refresh token: {e}"
                    print(f"⚠️ {self.last_error}")
                    creds = None

            if not creds or not creds.valid:
                if not os.path.exists(self.client_secret_file):
                    self.last_error = f"Không tìm thấy client_secret tại: {self.client_secret_file}"
                    print(f"❌ {self.last_error}")
                    return False

                print("\n🌐 Đang mở trình duyệt để xác thực kênh YouTube...")
                flow = InstalledAppFlow.from_client_secrets_file(self.client_secret_file, SCOPES)
                creds = flow.run_local_server(port=0, prompt="consent")

            os.makedirs(os.path.dirname(self.token_file), exist_ok=True)
            with open(self.token_file, "w", encoding="utf-8") as f:
                f.write(creds.to_json())

        self.youtube = build("youtube", "v3", credentials=creds)
        return True

    @staticmethod
    def clean_and_space_description(desc: str, comments_to_post: Optional[List[str]] = None) -> str:
        full_desc = clean_yt_comment_ctas(desc or "")

        if comments_to_post and "shopee.vn" not in full_desc.lower() and "s.shopee.vn" not in full_desc.lower():
            formatted_blocks = []
            seen_urls = set()
            for c in comments_to_post:
                c_clean = c.strip()
                if not c_clean:
                    continue
                urls = re.findall(r'https?://[^\s<>"\']+', c_clean)
                if not urls:
                    continue
                u = urls[0]
                u_key = u.rstrip("/?#&").lower()
                if u_key in seen_urls:
                    continue
                seen_urls.add(u_key)
                prefix = c_clean.replace(u, "").strip()
                prefix = re.sub(r"^[👉👇🔗\-*\s]+", "", prefix).strip()
                if prefix:
                    formatted_blocks.append(f"{prefix}\n{u}")
                else:
                    formatted_blocks.append(u)
            if formatted_blocks:
                links_block = "\n\n".join(formatted_blocks)
                full_desc = f"{full_desc}\n\n🛒 MUA SẢN PHẨM TẠI ĐÂY:\n\n{links_block}".strip()
                return clean_yt_comment_ctas(full_desc)

        header_patterns = [
            r"🛒\s*(?:LINK\s*)?MUA SẢN PHẨM CHÍNH HÃNG TẠI ĐÂY:?",
            r"🛒\s*(?:LINK\s*)?MUA SẢN PHẨM TẠI ĐÂY:?",
            r"🛒\s*MUA SẢN PHẨM TẠI ĐÂY:?",
            r"🛒\s*Mua sản phẩm chính hãng.*?:?"
        ]

        for pat in header_patterns:
            match = re.search(pat, full_desc, flags=re.IGNORECASE)
            if match:
                start_pos = match.start()
                header_str = match.group(0).strip()
                if not header_str.endswith(":"):
                    header_str += ":"
                main_part = full_desc[:start_pos].strip()
                tail_part = full_desc[match.end():].strip()

                hashtag_match = re.search(r'(\n\s*#[^\n]+)+\s*$', tail_part)
                hashtags = ""
                if hashtag_match:
                    hashtags = hashtag_match.group(0).strip()
                    tail_part = tail_part[:hashtag_match.start()].strip()

                raw_lines = [l.strip() for l in tail_part.split("\n") if l.strip()]
                items = []
                seen_urls = set()
                curr_prefix = []
                for line in raw_lines:
                    line_urls = re.findall(r'https?://[^\s<>"\']+', line)
                    if line_urls:
                        u = line_urls[0]
                        u_key = u.rstrip("/?#&").lower()
                        if u_key not in seen_urls:
                            seen_urls.add(u_key)
                            p_line = line.replace(u, "").strip()
                            if p_line:
                                curr_prefix.append(p_line)
                            p_text = " ".join(curr_prefix).strip()
                            if p_text:
                                items.append(f"{p_text}\n{u}")
                            else:
                                items.append(u)
                        curr_prefix = []
                    else:
                        curr_prefix.append(line)
                if curr_prefix:
                    items.append(" ".join(curr_prefix).strip())

                if items:
                    formatted_tail = "\n\n".join(items)
                    res = f"{main_part}\n\n{header_str}\n\n{formatted_tail}"
                    if hashtags:
                        res += f"\n\n{hashtags}"
                    return clean_yt_comment_ctas(res.strip())

        return clean_yt_comment_ctas(full_desc)

    def upload_short(
        self,
        video_path: str,
        title: str,
        description: str = "",
        tags: Optional[List[str]] = None,
        comment_text: Optional[str] = None,
        privacy_status: str = "public",
        publish_at: Optional[str] = None,
        log_cb: Optional[Callable[[str], None]] = None
    ) -> Dict[str, Any]:
        self.last_error = ""

        if not os.path.exists(video_path):
            self.last_error = f"Không tìm thấy file video: {video_path}"
            self._log(f"❌ {self.last_error}", log_cb)
            return {"success": False, "error": self.last_error}

        if not self.youtube:
            if not self.authenticate():
                if not self.last_error:
                    self.last_error = "Không thể xác thực YouTube OAuth2 token"
                self._log(f"❌ {self.last_error}", log_cb)
                return {"success": False, "error": self.last_error}

        clean_title = clean_yt_comment_ctas(title)
        if "#Shorts" not in clean_title and "#shorts" not in clean_title:
            clean_title = f"{clean_title} #Shorts"

        tags = tags or ["Shorts", "Review", "Viral", "Trending"]

        full_desc = clean_yt_comment_ctas(self.clean_and_space_description(description, None))

        status_dict = {
            "selfDeclaredMadeForKids": False
        }

        if publish_at:
            status_dict["privacyStatus"] = "private"
            status_dict["publishAt"] = publish_at
            self._log(f"⏰ Chế độ: HẸN GIỜ XUẤT BẢN YOUTUBE VÀO LÚC: {publish_at}", log_cb)
        else:
            status_dict["privacyStatus"] = privacy_status

        body = {
            "snippet": {
                "title": clean_title,
                "description": full_desc,
                "tags": tags,
                "categoryId": "22"
            },
            "status": status_dict
        }

        file_size = os.path.getsize(video_path)
        self._log(f"[YouTube Shorts] 📁 Tệp: {os.path.basename(video_path)} | {file_size / (1024*1024):.2f} MB", log_cb)

        try:
            media = MediaFileUpload(video_path, chunksize=1024*1024*16, resumable=True)
            request = self.youtube.videos().insert(
                part="snippet,status",
                body=body,
                media_body=media
            )

            self._log("🚀 [YouTube] Đang truyền tải video lên máy chủ YouTube...", log_cb)
            response = None
            retries = 0
            while response is None:
                try:
                    status, response = request.next_chunk(num_retries=10)
                    if status:
                        pct = int(status.progress() * 100)
                        self._log(f"  ⏳ Tiến trình tải lên YouTube: {pct}%", log_cb)
                    retries = 0
                except Exception as e:
                    retries += 1
                    err_str = str(e).lower()
                    if "quotaexceeded" in err_str or "quota" in err_str or "403" in err_str:
                        self.last_error = "Tài khoản YouTube đã hết hạn ngạch (quota) upload trong ngày!"
                        self._log(f"❌ {self.last_error}", log_cb)
                        return {"success": False, "error": self.last_error}
                    if retries > 10:
                        raise e
                    self._log(f"  ⚠️ Mạng gián đoạn ({e}), tự động kết nối lại lần {retries}/10 sau 3s...", log_cb)
                    time.sleep(3)

            video_id = response.get("id")
            shorts_url = f"https://youtube.com/shorts/{video_id}"
            
            if publish_at:
                self._log(f"✅ ĐÃ TẢI LÊN & LÊN LỊCH YOUTUBE THÀNH CÔNG: {shorts_url}", log_cb)
            else:
                self._log(f"✅ ĐÃ ĐĂNG YOUTUBE SHORTS THÀNH CÔNG: {shorts_url}", log_cb)

            return {"success": True, "video_id": video_id, "shorts_url": shorts_url, "publish_at": publish_at}

        except Exception as e:
            err_str = str(e).lower()
            if "quotaexceeded" in err_str or "quota" in err_str or "403" in err_str:
                self.last_error = "Tài khoản YouTube đã hết hạn ngạch (quota) upload trong ngày!"
            else:
                self.last_error = f"Lỗi đăng video lên YouTube: {e}"
            self._log(f"❌ {self.last_error}", log_cb)
            return {"success": False, "error": self.last_error}
