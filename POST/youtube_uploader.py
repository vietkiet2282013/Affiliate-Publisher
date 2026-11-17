import re
"""
===================================================================
YOUTUBE SHORTS UPLOADER (Google YouTube Data API v3)
Tác giả: Antigravity AI
Chức năng: Upload video lên YouTube Shorts tự động với OAuth 2.0
===================================================================
"""

import os
import sys
import time
import pickle
from typing import Optional, Dict, Any, List
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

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
    """
    Class xử lý upload video lên YouTube Shorts
    """
    def __init__(
        self,
        client_secret_file: str = "client_secret.json",
        token_pickle_file: str = "youtube_token.pickle"
    ):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        if not os.path.isabs(client_secret_file):
            self.client_secret_file = os.path.join(base_dir, client_secret_file)
        else:
            self.client_secret_file = client_secret_file

        if not os.path.isabs(token_pickle_file):
            self.token_pickle_file = os.path.join(base_dir, token_pickle_file)
        else:
            self.token_pickle_file = token_pickle_file

        self.youtube = None

    def authenticate(self):
        """Xác thực OAuth 2.0 với Google và lưu Token tự động"""
        credentials = None

        if os.path.exists(self.token_pickle_file):
            try:
                with open(self.token_pickle_file, "rb") as token:
                    credentials = pickle.load(token)
            except Exception as e:
                print(f"⚠️ Không đọc được token cũ: {e}")

        if not credentials or not credentials.valid:
            if credentials and credentials.expired and credentials.refresh_token:
                try:
                    print("🔄 Đang tự động làm mới (refresh) YouTube Token...")
                    credentials.refresh(Request())
                except Exception as e:
                    print(f"⚠️ Lỗi làm mới token: {e}, yêu cầu đăng nhập lại...")
                    credentials = None

            if not credentials or not credentials.valid:
                if not os.path.exists(self.client_secret_file):
                    print(f"\n❌ [THIẾU FILE CẤU HÌNH GOOGLE]")
                    print(f"Không tìm thấy file: {self.client_secret_file}")
                    print("👉 Vui lòng tải file 'client_secret.json' từ Google Cloud Console và bỏ vào thư mục này!")
                    return False

                print("\n🌐 Đang mở trình duyệt để xác thực tài khoản Google kênh YouTube của bạn...")
                flow = InstalledAppFlow.from_client_secrets_file(self.client_secret_file, SCOPES)
                credentials = flow.run_local_server(port=0)

            with open(self.token_pickle_file, "wb") as token:
                pickle.dump(credentials, token)
                print("💾 Đã lưu phiên đăng nhập vào 'youtube_token.pickle' (lần sau sẽ không cần đăng nhập lại).")

        self.youtube = build("youtube", "v3", credentials=credentials)
        print("✅ Kết nối thành công với YouTube Data API!")
        return True

    def upload_short(
        self,
        video_path: str,
        title: str,
        description: str = "",
        tags: Optional[List[str]] = None,
        privacy_status: str = "public",
        category_id: str = "22"
    ) -> Optional[Dict[str, Any]]:
        """
        Upload video lên YouTube Shorts
        :param video_path: Đường dẫn file video (.mp4, .mov)
        :param title: Tiêu đề video (sẽ tự động gắn #Shorts nếu chưa có)
        :param description: Mô tả video
        :param tags: Danh sách thẻ tags
        :param privacy_status: 'public', 'private', hoặc 'unlisted'
        :param category_id: ID danh mục (mặc định '22': People & Blogs)
        """
        if not os.path.exists(video_path):
            print(f"❌ Không tìm thấy file video: {video_path}")
            return None

        if not self.youtube:
            if not self.authenticate():
                return None

        clean_title = clean_yt_comment_ctas(title)
        if "#Shorts" not in clean_title and "#shorts" not in clean_title:
            clean_title = f"{clean_title} #Shorts"

        tags = tags or ["Shorts", "Viral", "Review"]

        clean_desc = clean_yt_comment_ctas(description)

        body = {
            "snippet": {
                "title": clean_title,
                "description": clean_desc,
                "tags": tags,
                "categoryId": category_id
            },
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": False
            }
        }

        file_size = os.path.getsize(video_path)
        print(f"\n==================================================")
        print(f"📁 Tệp tin Shorts: {os.path.basename(video_path)}")
        print(f"📦 Dung lượng: {file_size / (1024*1024):.2f} MB")
        print(f"🎯 Quyền riêng tư: {privacy_status}")
        print(f"==================================================")

        try:
            media = MediaFileUpload(video_path, chunksize=1024*1024*2, resumable=True)
            request = self.youtube.videos().insert(
                part="snippet,status",
                body=body,
                media_body=media
            )

            print("\n🚀 Đang truyền tải video lên máy chủ YouTube...")
            response = None
            while response is None:
                status, response = request.next_chunk()
                if status:
                    percent = int(status.progress() * 100)
                    print(f"  ⏳ Tiến trình tải lên: {percent}%")

            video_id = response.get("id")
            shorts_url = f"https://youtube.com/shorts/{video_id}"

            print(f"\n==================================================")
            print(f"🎊 CHÚC MỪNG! BẠN ĐÃ ĐĂNG YOUTUBE SHORTS THÀNH CÔNG!")
            print(f"🆔 Video ID: {video_id}")
            print(f"🔗 Link xem Shorts: {shorts_url}")
            print(f"==================================================")

            return {
                "success": True,
                "video_id": video_id,
                "shorts_url": shorts_url
            }

        except Exception as e:
            print(f"❌ Lỗi khi upload video lên YouTube: {e}")
            return None
