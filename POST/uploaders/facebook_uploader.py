import os
import sys
import time
import json
import re
import datetime
import requests
from typing import Optional, Dict, Any, List, Callable

try:
    from hashtag_utils import to_clean_hashtag, sanitize_caption_hashtags, strip_comment_cta_phrases
except ImportError:
    try:
        from .hashtag_utils import to_clean_hashtag, sanitize_caption_hashtags, strip_comment_cta_phrases
    except ImportError:
        import unicodedata
        def strip_comment_cta_phrases(text: str) -> str:
            return text
        def to_clean_hashtag(text: str, keep_case: bool = True) -> str:
            if not text: return ""
            s = re.sub(r'^#+', '', str(text).strip())
            s = s.replace('đ', 'd').replace('Đ', 'D')
            nfkd = unicodedata.normalize('NFKD', s)
            s = "".join([c for c in nfkd if not unicodedata.combining(c)])
            s = re.sub(r'[^a-zA-Z0-9]', '', s)
            return s if keep_case else s.lower()
        def sanitize_caption_hashtags(text: str) -> str:
            if not text: return ""
            seen = set()
            def _r(m):
                c = to_clean_hashtag(m.group(0))
                if not c or c.lower() in seen: return ""
                seen.add(c.lower())
                return f"#{c}"
            return re.sub(r'#[\w\u0080-\uffff]+', _r, text)

class FacebookReelsUploader:
    def __init__(self, page_id: str, access_token: str, api_version: str = "v19.0"):
        self.page_id = str(page_id).strip()
        self.access_token = str(access_token).strip()
        self.api_version = api_version
        self.base_url = f"https://graph.facebook.com/{self.api_version}"
        self.last_error = ""

    def _log(self, msg: str, log_cb: Optional[Callable[[str], None]] = None):
        try:
            print(msg, flush=True)
        except Exception:
            pass
        if log_cb and callable(log_cb):
            try:
                log_cb(msg)
            except Exception:
                pass

    def check_permissions(self):
        if not self.page_id or not self.access_token:
            return False, "Thiếu PAGE_ID hoặc ACCESS_TOKEN"
        url = f"{self.base_url}/{self.page_id}"
        params = {"fields": "id,name", "access_token": self.access_token}
        try:
            res = requests.get(url, params=params, timeout=15)
            data = res.json()
            if "error" in data:
                return False, data["error"]
            return True, data
        except Exception as e:
            return False, str(e)

    def upload_reel(
        self,
        video_path: str,
        caption: str = "",
        title: str = "",
        comment_text: Optional[str] = None,
        scheduled_time: Optional[int] = None,
        log_cb: Optional[Callable[[str], None]] = None
    ) -> Dict[str, Any]:
        self.last_error = ""

        if not os.path.exists(video_path):
            self.last_error = f"Không tìm thấy file video: {video_path}"
            self._log(f"❌ {self.last_error}", log_cb)
            return {"success": False, "error": self.last_error}

        file_size = os.path.getsize(video_path)
        self._log(f"[Facebook Reels] 📁 Tệp: {os.path.basename(video_path)} | {file_size / (1024*1024):.2f} MB", log_cb)

        # Helper khởi tạo phiên upload mới (khi Meta trả về retriable:false / ProcessingFailedError bắt buộc tạo phiên mới!)
        init_url = f"{self.base_url}/{self.page_id}/video_reels"

        def _start_upload_session(label_prefix: str = "⏳ [Facebook 1/3] Khởi tạo phiên upload..."):
            self._log(label_prefix, log_cb)
            last_res = {}
            for init_attempt in range(1, 4):
                try:
                    r = requests.post(
                        init_url,
                        data={"upload_phase": "start", "access_token": self.access_token},
                        timeout=25,
                    )
                    last_res = r.json()
                except Exception as ie:
                    self.last_error = f"Không thể kết nối API Facebook khởi tạo (lần {init_attempt}): {ie}"
                    self._log(f"⚠️ {self.last_error}", log_cb)
                    time.sleep(4)
                    continue

                if "error" in last_res:
                    err_info = last_res["error"]
                    err_code = err_info.get("code")
                    err_msg = err_info.get("message") or str(err_info)
                    if err_code == 4 or "request limit" in err_msg.lower():
                        self._log("⏳ Meta đang giới hạn tạm thời (App request limit), đợi 12s rồi thử lại...", log_cb)
                        time.sleep(12)
                        continue
                    self.last_error = f"Lỗi khởi tạo Facebook: {err_msg}"
                    self._log(f"❌ {self.last_error}", log_cb)
                    return None, None, True  # fatal

                if last_res.get("video_id") and last_res.get("upload_url"):
                    return last_res.get("video_id"), last_res.get("upload_url"), False
                time.sleep(3)

            self.last_error = f"Facebook không trả về video_id hoặc upload_url: {last_res}"
            self._log(f"❌ {self.last_error}", log_cb)
            return None, None, True

        # Bước 1: Start session lần đầu
        video_id, upload_url, is_fatal = _start_upload_session()
        if not video_id or not upload_url:
            return {"success": False, "error": self.last_error}

        # Bước 2: Binary transfer (tự tạo phiên mới nếu Meta báo ProcessingFailedError / retriable:false,
        # và tự động remux -movflags +faststart nếu cần để tránh Meta từ chối cấu trúc MP4)
        self._log("🚀 [Facebook 2/3] Đang tải dữ liệu video lên Meta...", log_cb)
        upload_success = False
        max_retries = 4
        active_video_path = video_path
        active_file_size = file_size
        temp_faststart_path = None
        need_new_session = False

        try:
            for attempt in range(1, max_retries + 1):
                if attempt > 1:
                    time.sleep(3 * attempt)
                    # Từ lần 3 trở đi nếu vẫn gặp ProcessingFailedError -> remux nhanh +faststart (không re-encode)
                    if attempt == 3 and not temp_faststart_path:
                        try:
                            import subprocess, tempfile
                            tmp_fd, tmp_mp4 = tempfile.mkstemp(prefix="fb_reel_faststart_", suffix=".mp4")
                            os.close(tmp_fd)
                            self._log("🔧 [Facebook 2/3] Đang chuẩn hóa nhanh cấu trúc MP4 (+faststart) trước khi tải lại...", log_cb)
                            p_ff = subprocess.run(
                                ["ffmpeg", "-y", "-i", video_path, "-c", "copy", "-movflags", "+faststart", tmp_mp4],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                timeout=60,
                            )
                            if p_ff.returncode == 0 and os.path.exists(tmp_mp4) and os.path.getsize(tmp_mp4) > 10000:
                                temp_faststart_path = tmp_mp4
                                active_video_path = tmp_mp4
                                active_file_size = os.path.getsize(tmp_mp4)
                                need_new_session = True
                                self._log(f"  ✅ Đã chuẩn hóa MP4 (+faststart): {active_file_size / (1024*1024):.2f} MB", log_cb)
                            else:
                                try:
                                    os.remove(tmp_mp4)
                                except Exception:
                                    pass
                        except Exception:
                            pass

                    if need_new_session:
                        new_vid, new_u_url, fatal_s = _start_upload_session(
                            f"🔄 [Facebook 2/3] Meta đã hủy phiên cũ — khởi tạo phiên upload mới (Lần {attempt}/{max_retries})..."
                        )
                        if fatal_s or not new_vid or not new_u_url:
                            return {"success": False, "error": self.last_error}
                        video_id, upload_url = new_vid, new_u_url
                        need_new_session = False
                    else:
                        self._log(f"🔄 [Facebook 2/3] Đang thử tải lại video lên Meta (Lần {attempt}/{max_retries})...", log_cb)

                headers = {
                    "Authorization": f"OAuth {self.access_token}",
                    "offset": "0",
                    "file_size": str(active_file_size),
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(active_file_size),
                }
                try:
                    with open(active_video_path, "rb") as f:
                        upload_res = requests.post(upload_url, headers=headers, data=f, timeout=(30, 600))

                    if upload_res.status_code in [200, 201]:
                        upload_success = True
                        break
                    else:
                        err_txt = (upload_res.text or "")[:220]
                        self.last_error = f"Lỗi khi tải dữ liệu video lên Facebook (HTTP {upload_res.status_code}): {err_txt}"
                        self._log(f"⚠️ {self.last_error}", log_cb)
                        # Khi HTTP 400 / ProcessingFailedError / retriable:false -> phiên cũ đã chết, BẮT BUỘC khởi tạo phiên mới ở lần thử kế tiếp!
                        if upload_res.status_code == 400 or "ProcessingFailedError" in err_txt or '"retriable":false' in err_txt.replace(" ", ""):
                            need_new_session = True
                except Exception as ue:
                    self.last_error = f"Ngoại lệ khi upload video lên Facebook (lần {attempt}): {ue}"
                    self._log(f"⚠️ {self.last_error}", log_cb)
                    # Lỗi kết nối giữa chừng có thể làm server offset lệch -> tạo phiên mới sạch để tránh HTTP 400
                    need_new_session = True
                    if attempt == max_retries:
                        return {"success": False, "error": self.last_error}
        finally:
            if temp_faststart_path and os.path.exists(temp_faststart_path):
                try:
                    os.remove(temp_faststart_path)
                except Exception:
                    pass

        if not upload_success:
            return {"success": False, "error": self.last_error}

        # Bước 3: Finish & Publish
        self._log("🎉 [Facebook 3/3] Hoàn tất và xuất bản Reel...", log_cb)
        
        # ── Quy tắc chuẩn hóa Facebook Reels Caption qua API ──
        # 1. Lấy TIÊU ĐỀ VIDEO (title) làm nội dung chính của Reel.
        # 2. Giãn cách dòng thoáng mắt (\n\n) trước danh sách hashtags.
        # 3. Tuyệt đối không chèn link hay câu CTA thừa vào caption Reels (link đã được ghim tự động vào bình luận).
        clean_title = (title or "").strip()
        if not clean_title and caption:
            # Fallback nếu caller không truyền title riêng: lấy dòng đầu tiên của caption mô tả (loại bỏ hashtag)
            c_first = caption.strip().split("\n")[0].strip()
            c_first_clean = re.sub(r'#[\w\u0080-\uffff]+', '', c_first).strip()
            clean_title = c_first_clean or "Video mới"

        # Trích xuất toàn bộ hashtags từ cả caption và title, chuẩn hóa 100% KHÔNG DẤU và loại bỏ trùng lặp
        combined_text = f"{caption or ''} {title or ''}"
        raw_tags = re.findall(r'#[\w\u0080-\uffff]+', combined_text)
        seen_tags = set()
        unique_tags = []
        for t in raw_tags:
            c = to_clean_hashtag(t)
            if c:
                tl = c.lower()
                if tl not in seen_tags:
                    seen_tags.add(tl)
                    unique_tags.append(f"#{c}")
        hashtags_str = " ".join(unique_tags)

        # Tạo caption chuẩn theo đúng định dạng user yêu cầu
        if clean_title and hashtags_str:
            reel_description = f"{clean_title}\n\n{hashtags_str}"
        elif clean_title:
            reel_description = clean_title
        elif hashtags_str:
            reel_description = hashtags_str
        else:
            reel_description = "Video mới"
        reel_description = strip_comment_cta_phrases(reel_description)
        reel_description = sanitize_caption_hashtags(reel_description)

        self._log(f"[Facebook Reels] 📝 Caption chuẩn: {reel_description.replace(chr(10), ' ')}", log_cb)

        finish_payload = {
            "upload_phase": "finish",
            "access_token": self.access_token,
            "video_id": video_id,
            "description": reel_description,
            "title": clean_title
        }
        if scheduled_time:
            finish_payload["video_state"] = "SCHEDULED"
            finish_payload["scheduled_publish_time"] = scheduled_time
        else:
            finish_payload["video_state"] = "PUBLISHED"

        finish_res = {}
        for finish_attempt in range(1, 4):
            try:
                r = requests.post(f"{self.base_url}/{self.page_id}/video_reels", data=finish_payload, timeout=30)
                finish_res = r.json()
            except Exception as fe:
                self.last_error = f"Ngoại lệ khi xuất bản Facebook Reel (lần {finish_attempt}): {fe}"
                self._log(f"⚠️ {self.last_error}", log_cb)
                time.sleep(4)
                continue

            if "error" in finish_res:
                err_info = finish_res.get("error", {})
                err_code = err_info.get("code")
                err_msg = err_info.get("message", "")
                if err_code == 4 or "request limit" in err_msg.lower():
                    self._log(f"⏳ Meta đang giới hạn request tạm thời, đợi 12s rồi thử lại...", log_cb)
                    time.sleep(12)
                    continue
                else:
                    self.last_error = f"Lỗi xuất bản Facebook Reel: {err_msg}"
                    self._log(f"❌ {self.last_error}", log_cb)
                    return {"success": False, "error": self.last_error}

            if finish_res.get("success", False):
                break
            time.sleep(3)

        if not finish_res.get("success", False):
            err_msg = finish_res.get("error", {}).get("message") if isinstance(finish_res.get("error"), dict) else str(finish_res)
            self.last_error = f"Lỗi xuất bản Facebook Reel: {err_msg}"
            self._log(f"❌ {self.last_error}", log_cb)
            return {"success": False, "error": self.last_error}

        post_id = finish_res.get("post_id")
        reel_url = f"https://www.facebook.com/reel/{video_id}"
        self._log(f"✅ ĐÃ ĐĂNG FACEBOOK REEL THÀNH CÔNG: {reel_url}", log_cb)

        # Bước 4: Bình luận tự động
        comments_to_post = []
        if comment_text:
            if isinstance(comment_text, list):
                comments_to_post = [c.strip() for c in comment_text if c.strip()]
            elif isinstance(comment_text, str):
                lines = [line.strip() for line in comment_text.split("\n") if line.strip()]
                current_block = []
                for line in lines:
                    current_block.append(line)
                    if "http://" in line or "https://" in line:
                        comments_to_post.append("\n".join(current_block))
                        current_block = []
                if current_block:
                    comments_to_post.append("\n".join(current_block))
            if not comments_to_post and isinstance(comment_text, str) and comment_text.strip():
                comments_to_post = [comment_text.strip()]

        if scheduled_time:
            self._log("⏰ [Facebook] Video ở trạng thái HẸN GIỜ (chưa công khai). Meta API không hỗ trợ bình luận trực tiếp trước khi xuất bản.", log_cb)
            if comments_to_post:
                try:
                    queue_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "schedule_queue.json")
                    q_data = []
                    if os.path.exists(queue_file):
                        with open(queue_file, "r", encoding="utf-8") as _qf:
                            q_data = json.load(_qf)
                    q_data.append({
                        "id": f"fb_comment_{video_id}",
                        "type": "fb_scheduled_comment",
                        "video_id": video_id,
                        "page_id": self.page_id,
                        "access_token": self.access_token,
                        "comments": comments_to_post,
                        "scheduled_timestamp": scheduled_time + 45,
                        "scheduled_time_str": datetime.datetime.fromtimestamp(scheduled_time + 45).strftime("%Y-%m-%d %H:%M:%S"),
                        "status": "PENDING"
                    })
                    os.makedirs(os.path.dirname(queue_file), exist_ok=True)
                    with open(queue_file, "w", encoding="utf-8") as _qf:
                        json.dump(q_data, _qf, indent=4, ensure_ascii=False)
                    self._log(f"  📌 Đã lưu {len(comments_to_post)} bình luận affiliate vào hàng đợi hẹn giờ!", log_cb)
                except Exception as _e_q:
                    self._log(f"  ⚠️ Không thể lưu queue bình luận Facebook hẹn giờ: {_e_q}", log_cb)
        elif comments_to_post:
            target_comment_id = video_id
            self._log(f"💬 [Facebook] Đang đăng {len(comments_to_post)} bình luận tự động chứa link Shopee...", log_cb)
            time.sleep(3)
            for idx, c in enumerate(comments_to_post, 1):
                comment_posted = False
                for attempt in range(1, 4):
                    try:
                        time.sleep(2)
                        c_res = requests.post(
                            f"{self.base_url}/{target_comment_id}/comments",
                            data={"message": c, "access_token": self.access_token},
                            timeout=25
                        ).json()
                        if "id" in c_res:
                            self._log(f"  ✅ Đã thêm bình luận Facebook {idx}: '{c[:45]}...' (ID: {c_res['id']})", log_cb)
                            comment_posted = True
                            break
                        else:
                            self._log(f"  ⚠️ Lỗi thêm bình luận {idx} lần {attempt}: {c_res}", log_cb)
                    except Exception as e:
                        self._log(f"  ⚠️ Thử lại bình luận Facebook {idx} lần {attempt} thất bại: {e}", log_cb)
                    time.sleep(3)
                if not comment_posted:
                    self._log(f"  ❌ Thất bại gửi bình luận Facebook {idx} sau 3 lần thử!", log_cb)

        return {"success": True, "video_id": video_id, "post_id": post_id, "reel_url": reel_url}

    def share_to_story(self, video_id: str) -> Optional[Dict[str, Any]]:
        try:
            print(f"📖 [Facebook Story] Đang share Reel lên Story (video_id: {video_id})...", flush=True)
            res = requests.post(
                f"{self.base_url}/{self.page_id}/video_stories",
                data={
                    "upload_phase": "finish",
                    "video_id": video_id,
                    "access_token": self.access_token
                },
                timeout=20
            ).json()
            if res.get("success"):
                print("✅ [Facebook Story] Đã share lên Story thành công!", flush=True)
                return {"success": True, "story_id": res.get("post_id", "")}
            else:
                print(f"⚠️ [Facebook Story] Không share được lên Story: {res}", flush=True)
                return None
        except Exception as e:
            print(f"⚠️ [Facebook Story] Lỗi: {e}", flush=True)
            return None
