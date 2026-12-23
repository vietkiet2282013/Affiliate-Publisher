# -*- coding: utf-8 -*-
"""
gdrive_video_uploader.py
Module đẩy video đã đăng từ máy Mac lên Google Drive (folder Affiliate: 1leEzebqAK5Cs5lMZaEHyL_9pbFgjZo4_)
dùng trực tiếp Google Drive API v3 (google-api-python-client + client_secret.json) —
chạy độc lập 24/7 trên máy Mac không phụ thuộc gdrive CLI, hạn mức cao (12.000 req/phút), hỗ trợ upload resumable 16MB/chunk.

Cấu trúc thư mục 1:1 y hệt trên máy Mac:
  Affiliate / <Tên Kênh> / Video_việt_hóa / video đã đăng / <đợt X> / <Tên thư mục video> / *.mp4
"""

import os
import sys
import json
import time
import uuid
import shutil
import threading
import subprocess
from datetime import datetime
from typing import Dict, Any, List, Optional, Tuple

MAC_DEFAULT_ROOT_FOLDER_ID = "1leEzebqAK5Cs5lMZaEHyL_9pbFgjZo4_"
MAC_DEFAULT_ROOT_FOLDER_NAME = "Affiliate"
WIN_DEFAULT_ROOT_FOLDER_ID = "1VZAsGhi671TlsVL9yAd-Tj51SfIxq6DP"
WIN_DEFAULT_ROOT_FOLDER_NAME = "Affiliate Window"

DRIVE_ROOT_FOLDER_ID = WIN_DEFAULT_ROOT_FOLDER_ID if sys.platform == "win32" else MAC_DEFAULT_ROOT_FOLDER_ID
DRIVE_ROOT_FOLDER_NAME = WIN_DEFAULT_ROOT_FOLDER_NAME if sys.platform == "win32" else MAC_DEFAULT_ROOT_FOLDER_NAME
DRIVE_ROOT_URL = f"https://drive.google.com/drive/folders/{DRIVE_ROOT_FOLDER_ID}"
DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive"]

POST1_DIR = os.path.dirname(os.path.abspath(__file__))
AFFILIATE_ROOT = os.path.dirname(POST1_DIR)
CLIENT_SECRET_PATH = os.path.join(POST1_DIR, "client_secret.json")
DRIVE_TOKEN_PATH = os.path.join(POST1_DIR, "data", "google_drive_token.json")
GDRIVE_REGISTRY_PATH = os.path.join(POST1_DIR, "data", "gdrive_uploaded_registry.json")
GDRIVE_FOLDER_CACHE_PATH = os.path.join(POST1_DIR, "data", "gdrive_folder_cache.json")
GDRIVE_CONFIG_PATH = os.path.join(POST1_DIR, "data", "gdrive_config.json")
_REGISTRY_LOCK = threading.Lock()
_AUTH_LOCK = threading.Lock()
_CONFIG_LOCK = threading.Lock()

# Trạng thái các job upload chạy ngầm
DRIVE_JOBS: Dict[str, Dict[str, Any]] = {}
DRIVE_JOBS_LOCK = threading.Lock()
DRIVE_CANCELLED = set()

# Cache (parent_id, folder_name) -> folder_id & danh sách thư mục con đã quét (dùng RLock tránh self-deadlock!)
_FOLDER_CACHE: Dict[Tuple[str, str], str] = {}
_LISTED_PARENTS: set = set()
_FOLDER_CACHE_LOCK = threading.RLock()

# Lưu tạm OAuth Flow PKCE theo state để hỗ trợ callback 1-click
_PENDING_OAUTH_FLOWS: Dict[str, Any] = {}


def _load_folder_cache_from_disk():
    with _FOLDER_CACHE_LOCK:
        if _FOLDER_CACHE:
            return
        try:
            if os.path.exists(GDRIVE_FOLDER_CACHE_PATH):
                with open(GDRIVE_FOLDER_CACHE_PATH, "r", encoding="utf-8") as f:
                    raw = json.load(f) or {}
                for k, v in raw.items():
                    if "||" in k and v:
                        pid, name = k.split("||", 1)
                        _FOLDER_CACHE[(pid, name)] = str(v)
        except Exception:
            pass


def _save_folder_cache_to_disk():
    with _FOLDER_CACHE_LOCK:
        try:
            os.makedirs(os.path.dirname(GDRIVE_FOLDER_CACHE_PATH), exist_ok=True)
            data = {f"{pid}||{name}": fid for (pid, name), fid in _FOLDER_CACHE.items()}
            with open(GDRIVE_FOLDER_CACHE_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════════════════════
# OAUTH & GOOGLE DRIVE API V3 CLIENT (CHẠY ĐỘC LẬP 100% KHÔNG CẦN CLI)
# ═══════════════════════════════════════════════════════════════════════════
def _load_drive_credentials():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request

    with _AUTH_LOCK:
        if not os.path.exists(DRIVE_TOKEN_PATH):
            return None
        try:
            creds = Credentials.from_authorized_user_file(DRIVE_TOKEN_PATH, DRIVE_SCOPES)
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
                os.makedirs(os.path.dirname(DRIVE_TOKEN_PATH), exist_ok=True)
                with open(DRIVE_TOKEN_PATH, "w", encoding="utf-8") as f:
                    f.write(creds.to_json())
            if creds and creds.valid:
                return creds
        except Exception:
            return None
    return None


def _build_drive_service():
    from googleapiclient.discovery import build
    creds = _load_drive_credentials()
    if not creds:
        raise RuntimeError("Chưa kết nối Google Drive! Vui lòng bấm nút '🔑 Kết nối Google Drive' (1 lần duy nhất) ngay phía trên.")
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def get_drive_auth_url(redirect_uri: str = "http://localhost:5001/api/gdrive/oauth-callback") -> str:
    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
    from google_auth_oauthlib.flow import Flow
    if not os.path.exists(CLIENT_SECRET_PATH):
        raise FileNotFoundError(f"Không tìm thấy {CLIENT_SECRET_PATH}")
    flow = Flow.from_client_secrets_file(
        CLIENT_SECRET_PATH,
        scopes=DRIVE_SCOPES,
        redirect_uri=redirect_uri,
        autogenerate_code_verifier=False,
    )
    auth_url, state = flow.authorization_url(
        access_type="offline",
        prompt="consent",
    )
    with _AUTH_LOCK:
        _PENDING_OAUTH_FLOWS[state] = (flow, redirect_uri)
        while len(_PENDING_OAUTH_FLOWS) > 10:
            _PENDING_OAUTH_FLOWS.pop(next(iter(_PENDING_OAUTH_FLOWS)), None)
    return auth_url


def exchange_drive_oauth_code(
    code: str,
    state: str = "",
    redirect_uri: str = "http://localhost:5001/api/gdrive/oauth-callback",
) -> Dict[str, Any]:
    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
    from google_auth_oauthlib.flow import Flow
    from googleapiclient.discovery import build

    flow = None
    with _AUTH_LOCK:
        entry = _PENDING_OAUTH_FLOWS.pop(state, None) if state else None
        if entry:
            flow, redirect_uri = entry
    if flow is None:
        flow = Flow.from_client_secrets_file(
            CLIENT_SECRET_PATH,
            scopes=DRIVE_SCOPES,
            redirect_uri=redirect_uri,
            autogenerate_code_verifier=False,
        )
    flow.fetch_token(code=code)
    creds = flow.credentials
    os.makedirs(os.path.dirname(DRIVE_TOKEN_PATH), exist_ok=True)
    with open(DRIVE_TOKEN_PATH, "w", encoding="utf-8") as f:
        f.write(creds.to_json())

    email = ""
    try:
        svc = build("drive", "v3", credentials=creds, cache_discovery=False)
        about = svc.about().get(fields="user(emailAddress,displayName)").execute()
        email = (about.get("user") or {}).get("emailAddress") or ""
    except Exception:
        pass
    return {"success": True, "email": email}


def get_drive_auth_status(redirect_uri: str = "http://localhost:5001/api/gdrive/oauth-callback") -> Dict[str, Any]:
    creds = _load_drive_credentials()
    if creds and creds.valid:
        email = ""
        api_error = ""
        try:
            from googleapiclient.discovery import build
            svc = build("drive", "v3", credentials=creds, cache_discovery=False)
            about = svc.about().get(fields="user(emailAddress,displayName)").execute()
            email = (about.get("user") or {}).get("emailAddress") or ""
        except Exception as e:
            api_error = str(e)
        return {
            "success": True,
            "connected": True,
            "email": email,
            "api_error": api_error,
            "drive_url": DRIVE_ROOT_URL,
        }
    auth_url = ""
    try:
        auth_url = get_drive_auth_url(redirect_uri=redirect_uri)
    except Exception:
        pass
    return {
        "success": True,
        "connected": False,
        "email": "",
        "auth_url": auth_url,
        "drive_url": DRIVE_ROOT_URL,
    }


def get_selected_drive_folder() -> Dict[str, str]:
    """Trả về thư mục đích hiện tại trên Google Drive (ưu tiên config đã lưu, mặc định Affiliate trên Mac / Affiliate Window trên Windows)."""
    default_id = DRIVE_ROOT_FOLDER_ID
    default_name = DRIVE_ROOT_FOLDER_NAME
    with _CONFIG_LOCK:
        try:
            if os.path.exists(GDRIVE_CONFIG_PATH):
                with open(GDRIVE_CONFIG_PATH, "r", encoding="utf-8") as f:
                    cfg = json.load(f) or {}
                fid = str(cfg.get("root_folder_id") or "").strip()
                fname = str(cfg.get("root_folder_name") or "").strip()
                if fid:
                    return {
                        "id": fid,
                        "name": fname or default_name,
                        "url": f"https://drive.google.com/drive/folders/{fid}",
                    }
        except Exception:
            pass
    return {
        "id": default_id,
        "name": default_name,
        "url": f"https://drive.google.com/drive/folders/{default_id}",
    }


def set_selected_drive_folder(folder_id: str, folder_name: str = "") -> Dict[str, str]:
    """Lưu thư mục đích Google Drive mặc định xuống data/gdrive_config.json."""
    fid = str(folder_id or "").strip() or DRIVE_ROOT_FOLDER_ID
    fname = str(folder_name or "").strip()
    if not fname:
        if fid == MAC_DEFAULT_ROOT_FOLDER_ID:
            fname = MAC_DEFAULT_ROOT_FOLDER_NAME
        elif fid == WIN_DEFAULT_ROOT_FOLDER_ID:
            fname = WIN_DEFAULT_ROOT_FOLDER_NAME
        else:
            fname = "Google Drive"
    with _CONFIG_LOCK:
        os.makedirs(os.path.dirname(GDRIVE_CONFIG_PATH), exist_ok=True)
        with open(GDRIVE_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "root_folder_id": fid,
                    "root_folder_name": fname,
                    "updated_at": datetime.now().strftime("%H:%M:%S %d/%m/%Y"),
                },
                f,
                ensure_ascii=False,
                indent=2,
            )
    return {
        "id": fid,
        "name": fname,
        "url": f"https://drive.google.com/drive/folders/{fid}",
    }


def list_drive_root_folders() -> Dict[str, Any]:
    """Liệt kê tất cả thư mục cấp gốc trong My Drive để người dùng chọn làm đích upload."""
    selected = get_selected_drive_folder()
    creds = _load_drive_credentials()
    if not creds:
        return {
            "success": True,
            "connected": False,
            "folders": [selected],
            "selected_folder": selected,
            "drive_url": selected["url"],
        }
    try:
        service = _build_drive_service()
        folders: List[Dict[str, str]] = []
        page_token = None
        while True:
            resp = _execute_with_retry(
                lambda pt=page_token: service.files().list(
                    q="'root' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false",
                    spaces="drive",
                    fields="nextPageToken, files(id, name)",
                    pageSize=200,
                    orderBy="name",
                    pageToken=pt,
                ).execute()
            )
            for item in (resp.get("files") or []):
                fid = str(item.get("id") or "").strip()
                fname = str(item.get("name") or "").strip()
                if fid and fname:
                    folders.append({
                        "id": fid,
                        "name": fname,
                        "url": f"https://drive.google.com/drive/folders/{fid}",
                    })
            page_token = resp.get("nextPageToken")
            if not page_token:
                break

        # Nếu thư mục đang chọn tồn tại trong list thì cập nhật lại tên chuẩn nhất
        matched = next((x for x in folders if x["id"] == selected["id"]), None)
        if matched:
            selected = matched
        elif selected["id"]:
            folders.insert(0, selected)

        return {
            "success": True,
            "connected": True,
            "folders": folders,
            "selected_folder": selected,
            "drive_url": selected["url"],
        }
    except Exception as e:
        return {
            "success": False,
            "connected": True,
            "message": str(e),
            "folders": [selected],
            "selected_folder": selected,
            "drive_url": selected["url"],
        }


def create_drive_root_folder(folder_name: str, select_as_default: bool = True) -> Dict[str, Any]:
    """Tạo thư mục mới ngay trong My Drive (nếu đã tồn tại cùng tên thì dùng lại) và tự chọn làm thư mục đích."""
    clean_name = str(folder_name or "").strip()
    if not clean_name:
        return {"success": False, "message": "Vui lòng nhập tên thư mục Google Drive."}
    if len(clean_name) > 120:
        return {"success": False, "message": "Tên thư mục quá dài (tối đa 120 ký tự)."}
    try:
        service = _build_drive_service()
        # Kiểm tra xem đã có thư mục cùng tên trong root chưa
        escaped = clean_name.replace("\\", "\\\\").replace("'", "\\'")
        q = f"'root' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false and name = '{escaped}'"
        existing = _execute_with_retry(
            lambda: service.files().list(q=q, spaces="drive", fields="files(id, name)", pageSize=5).execute()
        )
        ex_files = existing.get("files") or []
        existed = False
        if ex_files:
            fid = str(ex_files[0]["id"])
            fname = str(ex_files[0]["name"])
            existed = True
        else:
            meta = {
                "name": clean_name,
                "mimeType": "application/vnd.google-apps.folder",
                "parents": ["root"],
            }
            created = _execute_with_retry(
                lambda: service.files().create(body=meta, fields="id, name").execute()
            )
            fid = str(created.get("id") or "")
            fname = str(created.get("name") or clean_name)
            if not fid:
                return {"success": False, "message": "Không nhận được ID thư mục từ Google Drive."}

        folder_info = {
            "id": fid,
            "name": fname,
            "url": f"https://drive.google.com/drive/folders/{fid}",
        }
        if select_as_default:
            set_selected_drive_folder(fid, fname)
        return {
            "success": True,
            "existed": existed,
            "folder": folder_info,
            "message": f"Đã chọn thư mục có sẵn '{fname}'" if existed else f"Đã tạo thư mục mới '{fname}' trên Google Drive!",
        }
    except Exception as e:
        return {"success": False, "message": f"Lỗi tạo thư mục Google Drive: {e}"}


def _execute_with_retry(fn, log_cb=None, job_id: Optional[str] = None):
    backoff_waits = (10, 20, 35, 50, 60)
    for attempt in range(len(backoff_waits) + 1):
        if job_id and job_id in DRIVE_CANCELLED:
            raise RuntimeError("Cancelled")
        try:
            return fn()
        except Exception as e:
            es = str(e).lower()
            is_retryable = (
                "quota exceeded" in es
                or "rate limit" in es
                or "userratelimitexceeded" in es
                or " 429" in es
                or " 500" in es
                or " 502" in es
                or " 503" in es
                or "timed out" in es
                or "connection reset" in es
            )
            if is_retryable and attempt < len(backoff_waits):
                wait_s = backoff_waits[attempt]
                if log_cb:
                    log_cb(f"⏳ Google Drive tạm nghẽn/giới hạn tốc độ — tự nghỉ {wait_s}s rồi thử lại (lần {attempt + 1}/{len(backoff_waits)})...")
                for _ in range(wait_s):
                    if job_id and job_id in DRIVE_CANCELLED:
                        raise RuntimeError("Cancelled")
                    time.sleep(1.0)
                continue
            raise


def _list_drive_children(service, parent_id: str, log_cb=None, job_id: Optional[str] = None) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    page_token = None
    while True:
        def _call():
            return service.files().list(
                q=f"'{parent_id}' in parents and trashed = false",
                spaces="drive",
                fields="nextPageToken, files(id, name, mimeType, size)",
                pageSize=200,
                pageToken=page_token,
            ).execute()
        res = _execute_with_retry(_call, log_cb=log_cb, job_id=job_id)
        items.extend(res.get("files") or [])
        page_token = res.get("nextPageToken")
        if not page_token:
            break
    return items


def _ensure_drive_folder(
    service,
    parent_id: str,
    folder_name: str,
    log_cb=None,
    job_id: Optional[str] = None,
) -> Tuple[str, bool]:
    """Đảm bảo thư mục tồn tại trên Drive. Trả về (folder_id, created_new)."""
    _load_folder_cache_from_disk()
    clean_name = str(folder_name or "").strip()
    key = (parent_id, clean_name)
    with _FOLDER_CACHE_LOCK:
        if key in _FOLDER_CACHE:
            return _FOLDER_CACHE[key], False
        already_listed = parent_id in _LISTED_PARENTS

    if not already_listed:
        children = _list_drive_children(service, parent_id, log_cb=log_cb, job_id=job_id)
        with _FOLDER_CACHE_LOCK:
            for item in children:
                if (isinstance(item, dict)
                        and item.get("mimeType") == "application/vnd.google-apps.folder"
                        and item.get("name")
                        and item.get("id")):
                    _FOLDER_CACHE[(parent_id, str(item["name"]).strip())] = str(item["id"])
            _LISTED_PARENTS.add(parent_id)
            if key in _FOLDER_CACHE:
                fid = _FOLDER_CACHE[key]
                _save_folder_cache_to_disk()
                return fid, False

    def _create():
        return service.files().create(
            body={
                "name": clean_name,
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [parent_id],
            },
            fields="id",
        ).execute()

    created = _execute_with_retry(_create, log_cb=log_cb, job_id=job_id)
    fid = str((created or {}).get("id") or "")
    if not fid:
        raise RuntimeError(f"Đã tạo thư mục '{clean_name}' nhưng không lấy được Folder ID.")

    with _FOLDER_CACHE_LOCK:
        _FOLDER_CACHE[key] = fid
        _LISTED_PARENTS.add(fid)
    _save_folder_cache_to_disk()
    return fid, True


def _upload_file_to_drive(
    service,
    local_path: str,
    parent_id: str,
    existing_map: Dict[str, int],
    log_cb=None,
    job_id: Optional[str] = None,
    chunk_progress_cb=None,
) -> Tuple[str, bool]:
    """
    Upload 1 file .mp4 lên Drive folder `parent_id` bằng Resumable Chunked Upload (8MB/chunk).
    Trả về (file_id, skipped_because_exists).
    """
    from googleapiclient.http import MediaFileUpload

    fname = os.path.basename(local_path)
    local_sz = os.path.getsize(local_path)

    if fname in existing_map and existing_map[fname] == local_sz and local_sz > 0:
        return "EXISTING", True

    media = MediaFileUpload(
        local_path,
        mimetype="video/mp4",
        chunksize=8 * 1024 * 1024,
        resumable=True,
    )
    request = service.files().create(
        body={"name": fname, "parents": [parent_id]},
        media_body=media,
        fields="id, size",
    )

    response = None
    while response is None:
        if job_id and job_id in DRIVE_CANCELLED:
            raise RuntimeError("Cancelled")
        def _next_chunk():
            return request.next_chunk()
        status, response = _execute_with_retry(_next_chunk, log_cb=log_cb, job_id=job_id)
        if status and chunk_progress_cb:
            try:
                chunk_progress_cb(int(status.progress() * 100))
            except Exception:
                pass

    fid = str((response or {}).get("id") or "UPLOADED")
    existing_map[fname] = local_sz
    return fid, False


# ═══════════════════════════════════════════════════════════════════════════
# QUẢN LÝ THÙNG RÁC macOS & LỊCH SỬ VIDEO ĐÃ UPLOAD LÊN DRIVE
# ═══════════════════════════════════════════════════════════════════════════
def _move_file_to_macos_trash(file_path: str) -> Tuple[bool, str]:
    """
    Chuyển an toàn 1 file video (.mp4) vào Thùng rác (macOS Trash hoặc Windows Recycle Bin),
    TUYỆT ĐỐI KHÔNG xóa vĩnh viễn!
    """
    if not file_path or not os.path.exists(file_path):
        return False, "File không còn tồn tại"
    if not file_path.lower().endswith(".mp4"):
        return False, "Chỉ cho phép chuyển file video .mp4 vào Thùng rác"
    abs_p = os.path.abspath(file_path)

    # Nhánh Windows: Chuyển vào Windows Recycle Bin (có thể khôi phục lại bất kỳ lúc nào)
    if sys.platform == "win32":
        try:
            ps_path = abs_p.replace("'", "''")
            ps_cmd = (
                "Add-Type -AssemblyName Microsoft.VisualBasic; "
                f"[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile('{ps_path}', "
                "'OnlyErrorDialogs', 'SendToRecycleBin')"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if proc.returncode == 0 and not os.path.exists(abs_p):
                return True, "Đã chuyển vào Thùng rác Windows (Recycle Bin)"
            return False, (proc.stderr or proc.stdout or "Lỗi PowerShell Recycle Bin").strip()[:200]
        except Exception as e:
            return False, str(e)

    # Nhánh macOS: Ưu tiên Finder AppleScript (giữ tính năng Put Back), fallback sang ~/.Trash/
    try:
        escaped = abs_p.replace("\\", "\\\\").replace('"', '\\"')
        sc = f'tell application "Finder" to delete (POSIX file "{escaped}" as alias)'
        proc = subprocess.run(["osascript", "-e", sc], capture_output=True, text=True, timeout=15)
        if proc.returncode == 0 and not os.path.exists(abs_p):
            return True, "Đã chuyển vào Thùng rác macOS"
    except Exception:
        pass
    try:
        trash_dir = os.path.expanduser("~/.Trash")
        os.makedirs(trash_dir, exist_ok=True)
        base = os.path.basename(abs_p)
        stem, ext = os.path.splitext(base)
        dest = os.path.join(trash_dir, base)
        idx = 1
        while os.path.exists(dest):
            dest = os.path.join(trash_dir, f"{stem}_{idx}{ext}")
            idx += 1
        shutil.move(abs_p, dest)
        return True, "Đã chuyển vào Thùng rác (~/.Trash)"
    except Exception as e:
        return False, str(e)


def _load_gdrive_registry() -> Dict[str, Dict[str, Any]]:
    with _REGISTRY_LOCK:
        try:
            if os.path.exists(GDRIVE_REGISTRY_PATH):
                with open(GDRIVE_REGISTRY_PATH, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                    if isinstance(raw, dict):
                        return raw
        except Exception:
            pass
        return {}


def _save_gdrive_registry(reg: Dict[str, Dict[str, Any]]):
    with _REGISTRY_LOCK:
        try:
            os.makedirs(os.path.dirname(GDRIVE_REGISTRY_PATH), exist_ok=True)
            with open(GDRIVE_REGISTRY_PATH, "w", encoding="utf-8") as f:
                json.dump(reg, f, ensure_ascii=False, indent=2)
        except Exception:
            pass


def _record_uploaded_video_folder(
    folder_path: str,
    brand_key: str,
    brand_name: str,
    rel_parts: List[str],
    drive_folder_id: str,
    mp4_paths: List[str],
):
    reg = _load_gdrive_registry()
    abs_folder = os.path.abspath(folder_path)
    reg[abs_folder] = {
        "folder_path": abs_folder,
        "brand_key": brand_key,
        "brand_name": brand_name,
        "rel_parts": list(rel_parts or []),
        "video_folder_name": rel_parts[-1] if rel_parts else os.path.basename(abs_folder),
        "batch_name": rel_parts[-2] if len(rel_parts) >= 2 else "",
        "drive_folder_id": drive_folder_id,
        "drive_folder_url": f"https://drive.google.com/drive/folders/{drive_folder_id}",
        "mp4_files": [os.path.abspath(p) for p in (mp4_paths or []) if p.lower().endswith(".mp4")],
        "uploaded_at": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "uploaded_ts": time.time(),
    }
    _save_gdrive_registry(reg)


def list_uploaded_not_deleted_videos() -> List[Dict[str, Any]]:
    """Danh sách các video ĐÃ upload thành công lên Google Drive nhưng vẫn còn file .mp4 trên ổ cứng Mac."""
    reg = _load_gdrive_registry()
    pending = []
    for fpath, info in reg.items():
        if not isinstance(info, dict):
            continue
        existing_mp4s = []
        total_b = 0
        cand_files = list(info.get("mp4_files") or [])
        if os.path.isdir(fpath):
            for fn in sorted(os.listdir(fpath)):
                if not fn.startswith(".") and fn.lower().endswith(".mp4"):
                    ap = os.path.abspath(os.path.join(fpath, fn))
                    if ap not in cand_files:
                        cand_files.append(ap)
        for mp in cand_files:
            if mp and mp.lower().endswith(".mp4") and os.path.isfile(mp):
                try:
                    total_b += os.path.getsize(mp)
                    existing_mp4s.append(mp)
                except Exception:
                    pass
        if existing_mp4s:
            pending.append({
                "folder_path": fpath,
                "brand_key": info.get("brand_key") or "",
                "brand_name": info.get("brand_name") or "",
                "batch_name": info.get("batch_name") or "",
                "video_folder_name": info.get("video_folder_name") or os.path.basename(fpath),
                "drive_folder_url": info.get("drive_folder_url") or DRIVE_ROOT_URL,
                "uploaded_at": info.get("uploaded_at") or "",
                "uploaded_ts": float(info.get("uploaded_ts") or 0),
                "mp4_count": len(existing_mp4s),
                "mp4_names": [os.path.basename(p) for p in existing_mp4s],
                "size_mb": round(total_b / (1024 ** 2), 1),
            })
    pending.sort(key=lambda x: x["uploaded_ts"], reverse=True)
    return pending


def trash_uploaded_video_mp4s(folder_paths: List[str]) -> Dict[str, Any]:
    """Chuyển toàn bộ file .mp4 của các thư mục video đã upload lên Drive vào Thùng rác macOS (Trash)."""
    reg = _load_gdrive_registry()
    trashed_files = []
    freed_bytes = 0
    errors = []

    for fp in (folder_paths or []):
        abs_fp = os.path.abspath(str(fp or "").strip())
        if not abs_fp:
            continue
        info = reg.get(abs_fp)
        if not info:
            errors.append(f"Thư mục chưa có xác nhận đã upload lên Drive: {os.path.basename(abs_fp)}")
            continue
        cand_files = list(info.get("mp4_files") or [])
        if os.path.isdir(abs_fp):
            for fn in sorted(os.listdir(abs_fp)):
                if not fn.startswith(".") and fn.lower().endswith(".mp4"):
                    ap = os.path.abspath(os.path.join(abs_fp, fn))
                    if ap not in cand_files:
                        cand_files.append(ap)
        for mp in cand_files:
            if mp and mp.lower().endswith(".mp4") and os.path.isfile(mp):
                sz = 0
                try:
                    sz = os.path.getsize(mp)
                except Exception:
                    pass
                ok, msg = _move_file_to_macos_trash(mp)
                if ok:
                    freed_bytes += sz
                    trashed_files.append(os.path.basename(mp))
                else:
                    errors.append(f"{os.path.basename(mp)}: {msg}")

    return {
        "success": len(trashed_files) > 0 or not errors,
        "trashed_count": len(trashed_files),
        "trashed_files": trashed_files,
        "freed_mb": round(freed_bytes / (1024 ** 2), 1),
        "errors": errors,
    }


def _resolve_brand_root_dir(brand_cfg: dict) -> Optional[str]:
    if not isinstance(brand_cfg, dict):
        return None
    name = (brand_cfg.get("name") or "").strip()
    candidates = []
    if brand_cfg.get("folder"):
        candidates.append(str(brand_cfg["folder"]))
    if name:
        candidates.append(os.path.join(AFFILIATE_ROOT, name))
    for c in candidates:
        if c and os.path.isdir(c):
            return c
    if name and os.path.isdir(AFFILIATE_ROOT):
        nl = name.lower()
        for entry in os.listdir(AFFILIATE_ROOT):
            ep = os.path.join(AFFILIATE_ROOT, entry)
            if os.path.isdir(ep) and entry.lower() == nl:
                return ep
    return None


def list_published_video_folders_for_brand(brand_cfg: dict) -> List[Dict[str, Any]]:
    brand_dir = _resolve_brand_root_dir(brand_cfg)
    if not brand_dir:
        return []

    pub_roots = []
    seen_inos = set()
    for rel in ("Video_việt_hóa/video đã đăng", "Video_dài_đã_đăng"):
        p = os.path.join(brand_dir, rel)
        if os.path.isdir(p):
            try:
                ino = os.stat(p).st_ino
                if ino not in seen_inos:
                    seen_inos.add(ino)
                    pub_roots.append((rel, p))
            except Exception:
                pass

    results: List[Dict[str, Any]] = []
    for rel_label, pub_root in pub_roots:
        is_long = "dài" in rel_label.lower()
        for dp, dirnames, filenames in os.walk(pub_root):
            valid_files = []
            for fn in sorted(filenames):
                if fn.startswith(".") or not fn.lower().endswith(".mp4"):
                    continue
                fp = os.path.join(dp, fn)
                if os.path.isfile(fp):
                    valid_files.append(fp)
            if not valid_files:
                continue

            rel_from_brand = os.path.relpath(dp, brand_dir)
            rel_path_parts = [pt for pt in rel_from_brand.split(os.sep) if pt and pt != "."]

            rel_from_pub = os.path.relpath(dp, pub_root)
            parts = [pt for pt in rel_from_pub.split(os.sep) if pt and pt != "."]
            if is_long:
                batch_name = parts[0] if len(parts) >= 2 else "Video_dài_đã_đăng"
                video_folder_name = parts[-1] if parts else os.path.basename(dp)
            elif len(parts) >= 2:
                batch_name = parts[0]
                video_folder_name = "/".join(parts[1:])
            elif len(parts) == 1:
                batch_name = "Chung"
                video_folder_name = parts[0]
            else:
                batch_name = "Chung"
                video_folder_name = os.path.basename(dp)

            try:
                dir_mtime = os.path.getmtime(dp)
            except Exception:
                dir_mtime = 0.0
            max_file_mtime = dir_mtime
            total_b = 0
            for fp in valid_files:
                try:
                    st = os.stat(fp)
                    total_b += st.st_size
                    if st.st_mtime > max_file_mtime:
                        max_file_mtime = st.st_mtime
                except Exception:
                    pass

            results.append({
                "folder_path": dp,
                "rel_path_parts": rel_path_parts,
                "batch_name": batch_name,
                "video_folder_name": video_folder_name,
                "is_long": is_long,
                "mtime": max_file_mtime,
                "mtime_str": datetime.fromtimestamp(max_file_mtime).strftime("%d/%m/%Y %H:%M") if max_file_mtime > 0 else "",
                "total_bytes": total_b,
                "mp4_bytes": total_b,
                "files": valid_files,
            })

    results.sort(key=lambda x: x["mtime"], reverse=True)
    return results


def _is_folder_already_uploaded(vf: Dict[str, Any], reg: Dict[str, Dict[str, Any]]) -> bool:
    abs_fp = os.path.abspath(vf.get("folder_path") or "")
    info = reg.get(abs_fp)
    if not isinstance(info, dict):
        return False
    uploaded_set = set(os.path.basename(p) for p in (info.get("mp4_files") or []))
    cur_files = [os.path.basename(p) for p in (vf.get("files") or []) if p.lower().endswith(".mp4")]
    if not cur_files:
        return True
    return all(fn in uploaded_set for fn in cur_files)


def list_douyin_video_items_for_brand(brand_cfg: dict) -> List[Dict[str, Any]]:
    """
    Quét toàn bộ file .mp4 trong thư mục '<Kênh>/Video_douyin' (kể cả các thư mục con 'đợt X'),
    sắp xếp từ mới nhất -> cũ nhất theo thời gian sửa đổi (mtime).
    Giữ nguyên cấu trúc 1:1 trên Drive: <Root>/<Kênh>/Video_douyin/<đợt X>/<file>.mp4
    """
    brand_dir = _resolve_brand_root_dir(brand_cfg)
    if not brand_dir:
        return []

    douyin_dir = None
    try:
        for entry in os.listdir(brand_dir):
            ep = os.path.join(brand_dir, entry)
            if os.path.isdir(ep) and entry.lower().replace(" ", "_") in ("video_douyin", "douyin"):
                douyin_dir = ep
                break
    except Exception:
        return []

    if not douyin_dir or not os.path.isdir(douyin_dir):
        return []

    items: List[Dict[str, Any]] = []
    for root, dirs, files in os.walk(douyin_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        mp4s = [
            f for f in sorted(files)
            if not f.startswith(".")
            and not f.startswith(".rendering")
            and f.lower().endswith(".mp4")
        ]
        for fn in mp4s:
            fp = os.path.abspath(os.path.join(root, fn))
            try:
                st = os.stat(fp)
                fsize = st.st_size
                mtime = st.st_mtime
            except Exception:
                continue
            if fsize <= 0:
                continue
            rel_dir_from_brand = os.path.relpath(root, brand_dir)
            rel_path_parts = [pt for pt in rel_dir_from_brand.split(os.sep) if pt and pt != "."]
            rel_from_dy = os.path.relpath(root, douyin_dir)
            dy_parts = [pt for pt in rel_from_dy.split(os.sep) if pt and pt != "."]
            batch_name = dy_parts[0] if dy_parts else "Video_douyin"
            items.append({
                "folder_path": fp,
                "batch_name": batch_name,
                "video_folder_name": os.path.splitext(fn)[0],
                "rel_path_parts": rel_path_parts,
                "files": [fp],
                "total_bytes": fsize,
                "mtime": mtime,
                "mtime_str": datetime.fromtimestamp(mtime).strftime("%d/%m/%Y %H:%M"),
            })

    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items


def get_channels_drive_summary(brands_dict: Dict[str, dict], source_type: str = "published") -> List[Dict[str, Any]]:
    reg = _load_gdrive_registry()
    src = "douyin" if str(source_type or "").strip().lower() == "douyin" else "published"
    summary = []
    for bk, bcfg in (brands_dict or {}).items():
        if not isinstance(bcfg, dict) or bcfg.get("disabled"):
            continue
        folders = list_douyin_video_items_for_brand(bcfg) if src == "douyin" else list_published_video_folders_for_brand(bcfg)
        unuploaded = [f for f in folders if not _is_folder_already_uploaded(f, reg)]
        total_bytes = sum(f["total_bytes"] for f in unuploaded)
        next_vid = unuploaded[0] if unuploaded else None
        summary.append({
            "brand_key": bk,
            "brand_name": bcfg.get("name") or bk,
            "source_type": src,
            "published_count": len(unuploaded),
            "total_published_all": len(folders),
            "already_uploaded_count": len(folders) - len(unuploaded),
            "total_gb": round(total_bytes / (1024 ** 3), 2),
            "total_mb": round(total_bytes / (1024 ** 2), 1),
            "latest_video_name": next_vid["video_folder_name"] if next_vid else "",
            "latest_batch": next_vid["batch_name"] if next_vid else "",
            "latest_mtime_str": next_vid["mtime_str"] if next_vid else "",
        })
    return summary


def start_drive_upload_job(
    brands_dict: Dict[str, dict],
    brand_keys: List[str],
    count_per_channel: int = 1,
    upload_all: bool = False,
    delete_mp4_after_upload: bool = False,
    target_root_folder_id: Optional[str] = None,
    target_root_folder_name: Optional[str] = None,
    source_type: str = "published",
) -> Dict[str, Any]:
    src = "douyin" if str(source_type or "").strip().lower() == "douyin" else "published"
    src_label = "Video Douyin" if src == "douyin" else "Video đã đăng"
    creds = _load_drive_credentials()
    if not creds:
        return {
            "success": False,
            "needs_auth": True,
            "message": "Chưa kết nối tài khoản Google Drive! Vui lòng bấm nút '🔑 Kết nối Google Drive' ở phía trên (chỉ cần bấm 1 lần duy nhất).",
        }

    job_id = str(uuid.uuid4())[:8]
    selected_keys = [bk for bk in (brand_keys or []) if bk in (brands_dict or {})]
    if not selected_keys:
        return {"success": False, "message": "Chưa chọn kênh nào hợp lệ để upload lên Google Drive."}

    sel_folder = get_selected_drive_folder()
    root_folder_id = str(target_root_folder_id or "").strip() or sel_folder["id"]
    root_folder_name = str(target_root_folder_name or "").strip() or sel_folder["name"]
    root_folder_url = f"https://drive.google.com/drive/folders/{root_folder_id}"

    job = {
        "job_id": job_id,
        "status": "RUNNING",
        "progress": 0,
        "progress_detail": "Đang chuẩn bị danh sách video đã đăng...",
        "brand_keys": selected_keys,
        "count_per_channel": "all" if upload_all else max(1, int(count_per_channel or 1)),
        "delete_mp4_after_upload": bool(delete_mp4_after_upload),
        "total_videos": 0,
        "done_videos": 0,
        "total_files": 0,
        "uploaded_files": 0,
        "skipped_files": 0,
        "failed_files": 0,
        "freed_mb": 0.0,
        "target_folder_id": root_folder_id,
        "target_folder_name": root_folder_name,
        "drive_url": root_folder_url,
        "logs": [],
        "created_at": datetime.now().strftime("%H:%M:%S %d/%m/%Y"),
    }
    with DRIVE_JOBS_LOCK:
        DRIVE_JOBS[job_id] = job
        while len(DRIVE_JOBS) > 30:
            oldest_k = next(iter(DRIVE_JOBS))
            if oldest_k != job_id:
                DRIVE_JOBS.pop(oldest_k, None)
            else:
                break

    def _log(msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        with DRIVE_JOBS_LOCK:
            job["logs"].append(f"[{ts}] {msg}")
            if len(job["logs"]) > 600:
                job["logs"] = job["logs"][-600:]

    def _worker():
        try:
            service = _build_drive_service()
            reg = _load_gdrive_registry()
            plan = []
            for bk in selected_keys:
                bcfg = brands_dict.get(bk) or {}
                bname = bcfg.get("name") or bk
                folders = list_douyin_video_items_for_brand(bcfg) if src == "douyin" else list_published_video_folders_for_brand(bcfg)
                if not folders:
                    _log(f"ℹ️ [{bname}] Chưa có video nào trong thư mục '{src_label}'.")
                    continue
                unuploaded = [f for f in folders if not _is_folder_already_uploaded(f, reg)]
                if not unuploaded:
                    _log(f"✅ [{bname}] Tất cả {len(folders)} {src_label} đều đã có trên Google Drive rồi!")
                    continue
                skipped_already = len(folders) - len(unuploaded)
                chosen = unuploaded if upload_all else unuploaded[: max(1, int(count_per_channel or 1))]
                if skipped_already > 0:
                    _log(f"⏭️ [{bname}] Đã tự bỏ qua {skipped_already} video đã lên Drive — chọn tiếp {len(chosen)} video mới nhất tiếp theo.")
                for vf in chosen:
                    plan.append((bk, bname, vf))

            if not plan:
                with DRIVE_JOBS_LOCK:
                    job["status"] = "COMPLETED"
                    job["progress"] = 100
                    job["progress_detail"] = "Tất cả video đã chọn đều đã được upload lên Drive."
                _log("✅ Không còn video mới nào cần upload.")
                return

            total_files = sum(len(x[2]["files"]) for x in plan)
            with DRIVE_JOBS_LOCK:
                job["total_videos"] = len(plan)
                job["total_files"] = total_files
                job["progress_detail"] = f"Đang upload {len(plan)} video ({total_files} file .mp4) lên Google Drive..."

            _log(f"☁️ Bắt đầu upload {len(plan)} video ({total_files} file .mp4) từ {len(selected_keys)} kênh lên thư mục '{root_folder_name}' (Google Drive API v3)...")

            processed_files = 0
            for v_idx, (bk, bname, vf) in enumerate(plan, 1):
                if job_id in DRIVE_CANCELLED:
                    with DRIVE_JOBS_LOCK:
                        job["status"] = "CANCELLED"
                        job["progress_detail"] = "Đã hủy theo yêu cầu người dùng."
                    _log("🛑 Đã dừng tiến trình upload Google Drive theo yêu cầu.")
                    return

                rel_parts = vf.get("rel_path_parts") or ["Video_việt_hóa", "video đã đăng", vf["batch_name"], vf["video_folder_name"]]
                vfolder_name = rel_parts[-1]
                v_mb = vf["total_bytes"] / (1024 ** 2)
                rel_display = " / ".join([bname] + rel_parts)
                _log(f"📁 [{v_idx}/{len(plan)}] {rel_display} ({len(vf['files'])} file .mp4, {v_mb:.1f} MB)...")
                with DRIVE_JOBS_LOCK:
                    job["progress_detail"] = f"[{v_idx}/{len(plan)}] {bname}: {vfolder_name}..."

                try:
                    cur_parent_id, _ = _ensure_drive_folder(service, root_folder_id, bname, log_cb=_log, job_id=job_id)
                    vid_created_new = False
                    for seg in rel_parts:
                        cur_parent_id, vid_created_new = _ensure_drive_folder(service, cur_parent_id, seg, log_cb=_log, job_id=job_id)
                    vid_drive_id = cur_parent_id

                    existing_map: Dict[str, int] = {}
                    if not vid_created_new:
                        existing_children = _list_drive_children(service, vid_drive_id, log_cb=_log, job_id=job_id)
                        for item in existing_children:
                            if isinstance(item, dict) and item.get("name"):
                                try:
                                    existing_map[str(item["name"])] = int(item.get("size") or 0)
                                except Exception:
                                    existing_map[str(item["name"])] = 0

                    video_had_error = False
                    mp4_uploaded_paths: List[str] = []

                    for fp in vf["files"]:
                        if job_id in DRIVE_CANCELLED:
                            break
                        fn = os.path.basename(fp)
                        f_mb = os.path.getsize(fp) / (1024 ** 2)
                        with DRIVE_JOBS_LOCK:
                            job["progress_detail"] = f"[{v_idx}/{len(plan)}] {bname}: Đang tải {fn} ({f_mb:.1f} MB)..."

                        def _on_chunk_pct(p_val, _fn=fn, _mb=f_mb, _vi=v_idx, _pl=len(plan), _bn=bname):
                            with DRIVE_JOBS_LOCK:
                                job["progress_detail"] = f"[{_vi}/{_pl}] {_bn}: Đang tải {_fn} ({p_val}% của {_mb:.1f} MB)..."

                        try:
                            fid, skipped = _upload_file_to_drive(
                                service, fp, vid_drive_id, existing_map,
                                log_cb=_log, job_id=job_id, chunk_progress_cb=_on_chunk_pct,
                            )
                            processed_files += 1
                            with DRIVE_JOBS_LOCK:
                                if skipped:
                                    job["skipped_files"] += 1
                                else:
                                    job["uploaded_files"] += 1
                                job["progress"] = min(99, int((processed_files / max(1, total_files)) * 100))
                            if skipped:
                                _log(f"   ⏭️ Đã có trên Drive (bỏ qua): {fn} ({f_mb:.1f} MB)")
                            else:
                                _log(f"   ✅ Đã upload: {fn} ({f_mb:.1f} MB)")
                            if fp.lower().endswith(".mp4"):
                                mp4_uploaded_paths.append(fp)
                        except Exception as e_f:
                            video_had_error = True
                            processed_files += 1
                            with DRIVE_JOBS_LOCK:
                                job["failed_files"] += 1
                                job["progress"] = min(99, int((processed_files / max(1, total_files)) * 100))
                            _log(f"   ❌ Lỗi upload {fn}: {e_f}")

                    if not video_had_error and mp4_uploaded_paths and job_id not in DRIVE_CANCELLED:
                        _record_uploaded_video_folder(
                            folder_path=vf["folder_path"],
                            brand_key=bk,
                            brand_name=bname,
                            rel_parts=rel_parts,
                            drive_folder_id=vid_drive_id,
                            mp4_paths=mp4_uploaded_paths,
                        )

                    if delete_mp4_after_upload and not video_had_error and mp4_uploaded_paths and job_id not in DRIVE_CANCELLED:
                        for mp4_p in mp4_uploaded_paths:
                            try:
                                sz_mb = os.path.getsize(mp4_p) / (1024 ** 2)
                                ok_tr, msg_tr = _move_file_to_macos_trash(mp4_p)
                                if ok_tr:
                                    with DRIVE_JOBS_LOCK:
                                        job["freed_mb"] = round(job["freed_mb"] + sz_mb, 1)
                                    _log(f"   🗑️ Đã chuyển {os.path.basename(mp4_p)} vào Thùng rác ({sz_mb:.1f} MB, giữ nguyên CSV/JSON)")
                                else:
                                    _log(f"   ⚠️ Không thể chuyển {os.path.basename(mp4_p)} vào Thùng rác: {msg_tr}")
                            except Exception as e_rm:
                                _log(f"   ⚠️ Lỗi chuyển {os.path.basename(mp4_p)} vào Thùng rác: {e_rm}")

                    with DRIVE_JOBS_LOCK:
                        job["done_videos"] += 1
                except Exception as e_v:
                    _log(f"   ❌ Lỗi xử lý thư mục {vfolder_name}: {e_v}")
                    with DRIVE_JOBS_LOCK:
                        job["failed_files"] += len(vf["files"])

            with DRIVE_JOBS_LOCK:
                job["progress"] = 100
                if job["failed_files"] > 0 and job["uploaded_files"] == 0 and job["skipped_files"] == 0:
                    job["status"] = "FAILED"
                    job["progress_detail"] = f"Thất bại ({job['failed_files']} file lỗi)"
                else:
                    job["status"] = "COMPLETED"
                    freed_txt = f" · Đã chuyển vào Thùng rác {job['freed_mb']:.1f} MB" if job["freed_mb"] > 0 else ""
                    job["progress_detail"] = (
                        f"Hoàn tất {job['done_videos']}/{job['total_videos']} video "
                        f"({job['uploaded_files']} file mới, {job['skipped_files']} đã có, {job['failed_files']} lỗi){freed_txt}"
                    )
            _log(f"🎉 {job['progress_detail']}")
        except Exception as e_main:
            with DRIVE_JOBS_LOCK:
                job["status"] = "FAILED"
                job["progress_detail"] = f"Lỗi: {e_main}"
            _log(f"💥 Lỗi ngoại lệ: {e_main}")

    threading.Thread(target=_worker, daemon=True).start()
    return {"success": True, "job_id": job_id, "drive_url": root_folder_url, "target_folder_id": root_folder_id, "target_folder_name": root_folder_name}


def get_drive_job_status(job_id: str) -> Optional[Dict[str, Any]]:
    with DRIVE_JOBS_LOCK:
        j = DRIVE_JOBS.get(job_id)
        if not j:
            return None
        return dict(j, logs=list(j.get("logs") or []))


def cancel_drive_job(job_id: str) -> bool:
    DRIVE_CANCELLED.add(job_id)
    with DRIVE_JOBS_LOCK:
        if job_id in DRIVE_JOBS:
            DRIVE_JOBS[job_id]["progress_detail"] = "Đang hủy tiến trình upload..."
            return True
    return False


# ═══════════════════════════════════════════════════════════════════════════
# ĐỒNG BỘ FILE CHỐNG TRÙNG DOUYIN (douyin_dedup_shared.json) GIỮA MAC <-> WINDOWS
# Luôn lưu tại folder gốc cố định 'Affiliate' (MAC_DEFAULT_ROOT_FOLDER_ID)
# để cả 2 máy đọc/ghi chung 1 file dù khác folder upload video.
# ═══════════════════════════════════════════════════════════════════════════
DOUYIN_DEDUP_DRIVE_FILENAME = "douyin_dedup_shared.json"
_DEDUP_SYNC_LOCK = threading.Lock()


def sync_douyin_dedup_with_drive(pull_only: bool = False) -> Dict[str, Any]:
    """
    1. Tìm & tải douyin_dedup_shared.json trong thư mục 'Affiliate' trên Google Drive (nếu có).
    2. Hợp nhất (set-union) với SQLite DB của máy hiện tại + cache cục bộ.
    3. Nếu có ID mới (hoặc chưa có file trên Drive) và pull_only=False thì upload bản hợp nhất lên lại Drive.
    """
    import io
    import workflow_db as wdb
    from googleapiclient.http import MediaIoBaseDownload, MediaInMemoryUpload

    with _DEDUP_SYNC_LOCK:
        creds = _load_drive_credentials()
        if not creds:
            # Không có token Drive thì vẫn merge nội bộ
            m = wdb.merge_and_save_shared_dedup(None)
            return {
                "success": False,
                "message": "Chưa kết nối Google Drive API — chỉ dùng cache cục bộ.",
                "total_aweme_ids": m["total_aweme_ids"],
                "total_vids": m["total_vids"],
                "total_title_keys": m["total_title_keys"],
            }

        try:
            service = _build_drive_service()
            parent_id = MAC_DEFAULT_ROOT_FOLDER_ID
            q = (
                f"'{parent_id}' in parents and name = '{DOUYIN_DEDUP_DRIVE_FILENAME}' "
                "and trashed = false"
            )
            found = _execute_with_retry(
                lambda: service.files().list(q=q, spaces="drive", fields="files(id, name, modifiedTime)", pageSize=5).execute()
            )
            files = found.get("files") or []
            remote_file_id = str(files[0]["id"]) if files else ""
            remote_data = None

            if remote_file_id:
                req = service.files().get_media(fileId=remote_file_id)
                buf = io.BytesIO()
                downloader = MediaIoBaseDownload(buf, req)
                done = False
                while not done:
                    _, done = downloader.next_chunk()
                raw_txt = buf.getvalue().decode("utf-8", errors="ignore").strip()
                if raw_txt:
                    try:
                        remote_data = json.loads(raw_txt)
                    except Exception:
                        remote_data = None

            merged = wdb.merge_and_save_shared_dedup(remote_data)
            uploaded = False

            if (not pull_only) and merged["has_new_for_remote"]:
                raw_bytes = json.dumps(merged["payload"], ensure_ascii=False).encode("utf-8")
                media = MediaInMemoryUpload(raw_bytes, mimetype="application/json", resumable=False)
                if remote_file_id:
                    _execute_with_retry(
                        lambda: service.files().update(fileId=remote_file_id, media_body=media, fields="id").execute()
                    )
                else:
                    meta = {
                        "name": DOUYIN_DEDUP_DRIVE_FILENAME,
                        "parents": [parent_id],
                    }
                    created = _execute_with_retry(
                        lambda: service.files().create(body=meta, media_body=media, fields="id").execute()
                    )
                    remote_file_id = str(created.get("id") or "")
                uploaded = True

            return {
                "success": True,
                "file_id": remote_file_id,
                "uploaded": uploaded,
                "added_from_remote": merged["added_from_remote"],
                "total_aweme_ids": merged["total_aweme_ids"],
                "total_vids": merged["total_vids"],
                "total_title_keys": merged["total_title_keys"],
                "message": (
                    f"Đã đồng bộ chống trùng Drive: {merged['total_aweme_ids']} ID, "
                    f"{merged['total_vids']} vid, {merged['total_title_keys']} tiêu đề"
                    + (f" (nhận thêm {merged['added_from_remote']} từ máy kia)" if merged["added_from_remote"] else "")
                    + (" · đã đẩy bản mới lên Drive" if uploaded else "")
                ),
            }
        except Exception as e:
            return {"success": False, "message": f"Lỗi đồng bộ douyin_dedup_shared.json: {e}"}
