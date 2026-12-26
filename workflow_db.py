# -*- coding: utf-8 -*-
"""
workflow_db.py
SQLite database gọn nhẹ, thread-safe (WAL mode) để lưu toàn bộ quy trình:
- douyin_downloaded_videos: Chống trùng tuyệt đối video Douyin theo brand_key, aweme_id, vid
- download_jobs: Theo dõi tiến trình tải từng kênh, từ khóa Gemini, đợt lưu, trạng thái CAPTCHA, trạng thái Edit
- process_logs: Lưu nhật ký từng bước của quy trình (dễ mở rộng cho các tác vụ tự động khác)
"""

import os
import re
import json
import sqlite3
import threading
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "affiliate_workflow.db")

_DB_LOCK = threading.RLock()


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_conn() -> sqlite3.Connection:
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_db():
    with _DB_LOCK:
        conn = get_conn()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS douyin_downloaded_videos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    brand_key TEXT NOT NULL,
                    aweme_id TEXT DEFAULT '',
                    vid TEXT DEFAULT '',
                    title_cn TEXT DEFAULT '',
                    title_vi TEXT DEFAULT '',
                    search_keyword TEXT DEFAULT '',
                    batch_name TEXT DEFAULT '',
                    file_path TEXT DEFAULT '',
                    file_size INTEGER DEFAULT 0,
                    downloaded_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ddv_brand_aweme ON douyin_downloaded_videos(brand_key, aweme_id);
                CREATE INDEX IF NOT EXISTS idx_ddv_brand_vid ON douyin_downloaded_videos(brand_key, vid);
                CREATE INDEX IF NOT EXISTS idx_ddv_aweme ON douyin_downloaded_videos(aweme_id);
                CREATE INDEX IF NOT EXISTS idx_ddv_vid ON douyin_downloaded_videos(vid);

                CREATE TABLE IF NOT EXISTS download_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_uid TEXT UNIQUE NOT NULL,
                    brand_key TEXT NOT NULL,
                    brand_name TEXT NOT NULL,
                    target_count INTEGER NOT NULL DEFAULT 10,
                    downloaded_count INTEGER NOT NULL DEFAULT 0,
                    batch_name TEXT DEFAULT '',
                    batch_dir TEXT DEFAULT '',
                    keywords_json TEXT DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'queued',
                    captcha_detected INTEGER NOT NULL DEFAULT 0,
                    error_msg TEXT DEFAULT '',
                    auto_edit INTEGER NOT NULL DEFAULT 0,
                    edit_status TEXT DEFAULT 'idle',
                    edit_pid INTEGER DEFAULT 0,
                    edit_log_path TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    finished_at TEXT DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_dj_brand_created ON download_jobs(brand_key, created_at DESC);

                CREATE TABLE IF NOT EXISTS process_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_uid TEXT NOT NULL,
                    step_type TEXT NOT NULL DEFAULT 'info',
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pl_job_uid ON process_logs(job_uid, id DESC);

                CREATE TABLE IF NOT EXISTS published_stories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    platform TEXT NOT NULL,
                    story_id TEXT NOT NULL,
                    brand_key TEXT NOT NULL,
                    brand_name TEXT DEFAULT '',
                    media_type TEXT DEFAULT '',
                    media_id TEXT DEFAULT '',
                    thumbnail_url TEXT DEFAULT '',
                    permalink TEXT DEFAULT '',
                    caption TEXT DEFAULT '',
                    posted_ts INTEGER NOT NULL DEFAULT 0,
                    posted_at TEXT DEFAULT '',
                    views INTEGER DEFAULT 0,
                    unique_viewers INTEGER DEFAULT 0,
                    skip_rate REAL,
                    skip_detail TEXT DEFAULT '',
                    interactions INTEGER DEFAULT 0,
                    insights_status TEXT DEFAULT 'ok',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    last_synced_at TEXT NOT NULL,
                    UNIQUE(platform, story_id)
                );
                CREATE INDEX IF NOT EXISTS idx_ps_brand_plat_ts ON published_stories(brand_key, platform, posted_ts DESC);
                CREATE INDEX IF NOT EXISTS idx_ps_posted_ts ON published_stories(posted_ts DESC);
                """
            )
            conn.commit()
        finally:
            conn.close()


def add_process_log(job_uid: str, message: str, step_type: str = "info"):
    if not job_uid:
        return
    with _DB_LOCK:
        conn = get_conn()
        try:
            conn.execute(
                "INSERT INTO process_logs (job_uid, step_type, message, created_at) VALUES (?, ?, ?, ?)",
                (str(job_uid), str(step_type), str(message), _now_str()),
            )
            conn.commit()
        finally:
            conn.close()


def create_download_job(
    job_uid: str,
    brand_key: str,
    brand_name: str,
    target_count: int,
    batch_name: str,
    batch_dir: str,
    auto_edit: bool = False,
) -> dict:
    now = _now_str()
    with _DB_LOCK:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO download_jobs (
                    job_uid, brand_key, brand_name, target_count, downloaded_count,
                    batch_name, batch_dir, keywords_json, status, captcha_detected,
                    error_msg, auto_edit, edit_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 0, ?, ?, '[]', 'queued', 0, '', ?, 'idle', ?, ?)
                """,
                (
                    job_uid,
                    brand_key,
                    brand_name,
                    int(target_count),
                    batch_name,
                    batch_dir,
                    1 if auto_edit else 0,
                    now,
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return get_download_job(job_uid)


def update_download_job(job_uid: str, **fields):
    if not fields:
        return
    fields["updated_at"] = _now_str()
    cols = ", ".join(f"{k} = ?" for k in fields.keys())
    vals = list(fields.values()) + [job_uid]
    with _DB_LOCK:
        conn = get_conn()
        try:
            conn.execute(f"UPDATE download_jobs SET {cols} WHERE job_uid = ?", vals)
            conn.commit()
        finally:
            conn.close()


def get_download_job(job_uid: str) -> dict:
    with _DB_LOCK:
        conn = get_conn()
        try:
            row = conn.execute("SELECT * FROM download_jobs WHERE job_uid = ?", (job_uid,)).fetchone()
            return dict(row) if row else {}
        finally:
            conn.close()


def list_download_jobs(limit: int = 60) -> list:
    with _DB_LOCK:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM download_jobs ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["keywords"] = json.loads(d.get("keywords_json") or "[]")
                except Exception:
                    d["keywords"] = []
                logs = conn.execute(
                    "SELECT step_type, message, created_at FROM process_logs WHERE job_uid = ? ORDER BY id DESC LIMIT 8",
                    (d["job_uid"],),
                ).fetchall()
                d["recent_logs"] = [dict(x) for x in reversed(logs)]
                out.append(d)
            return out
        finally:
            conn.close()


_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT_BY_AWEME = {}
_INFLIGHT_BY_VID = {}
_INFLIGHT_BY_TITLE = {}


def is_real_douyin_vid(vid: str) -> bool:
    """Kiểm tra có đúng định dạng ID gốc Douyin (vid:v0200.../v0300.../v1e00.../v2800...) hay không."""
    v = str(vid or "").strip()
    return bool(re.match(r"^v[0-9a-zA-Z_]{20,40}$", v))


def _normalize_dedup_title(title: str) -> str:
    """Chuẩn hóa tiêu đề video đầy đủ (KHÔNG cắt cụt 40 ký tự gây chặn nhầm tập khác trong cùng series)."""
    s = str(title or "").strip()
    s = re.sub(r"\.mp4$", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"^\d{8}_\d+_", "", s)
    s = re.sub(r"^\d+_", "", s)
    low = s.strip().lower()
    if not low or re.match(r"^\d+$", low) or re.match(r"^video[_\s-]?d[aà]i", low):
        return ""
    if low in {"video", "video_douyin", "khong_co_tieu_de", "không có tiêu đề"}:
        return ""
    s_no_hash = re.sub(r"#[^\s#]+", "", low)
    norm = re.sub(r"[\s\\/:*?\"<>|\r\n\[\]()【】《》「」『』.,!?;:'\"~`@#$%^&+=_\-—…·•！？：；，。、～]+", "", s_no_hash)
    if norm in {"rednotedownloadercomvideo", "khongcotieude", "videodouyin", "video"}:
        return ""
    has_cjk = bool(re.search(r"[\u4e00-\u9fff\u3400-\u4dbf]", norm))
    min_len = 10 if has_cjk else 24
    if len(norm) < min_len:
        return ""
    return norm[:160]


def _collect_title_keys(title_cn: str = "", title_vi: str = "") -> list:
    out = []
    for raw in (title_cn, title_vi):
        k = _normalize_dedup_title(raw)
        if k and k not in out:
            out.append(k)
    return out


def find_duplicate_video_info(
    aweme_id: str = "",
    vid: str = "",
    vids=None,
    title_cn: str = "",
    title_vi: str = "",
    check_inflight: bool = True,
) -> dict:
    """
    Kiểm tra video đã tồn tại ở CHÍNH KÊNH NÀY, BẤT KỲ KÊNH NÀO KHÁC (kể cả kênh đã tắt),
    đang được kênh khác tải song song (in-flight), HOẶC đã tải trên máy kia (Google Drive shared dedup).
    Trả về dict mô tả nguồn trùng (reason, matched_brand, matched_batch, key) hoặc {} nếu video hoàn toàn mới.
    """
    aid = str(aweme_id or "").strip()
    vid_list = []
    for v in ([vid] + list(vids or [])):
        vs = str(v or "").strip()
        if vs and vs not in vid_list:
            vid_list.append(vs)
    tkeys = _collect_title_keys(title_cn, title_vi)

    if not aid and not vid_list and not tkeys:
        return {}

    # 1. Kiểm tra các kênh đang tải SONG SONG trong cùng phiên (chống race-condition khi tải đồng thời nhiều kênh)
    if check_inflight:
        with _INFLIGHT_LOCK:
            if aid and aid in _INFLIGHT_BY_AWEME:
                return {"reason": "inflight_aweme", "matched_brand": _INFLIGHT_BY_AWEME[aid], "key": aid}
            for vs in vid_list:
                if vs in _INFLIGHT_BY_VID:
                    return {"reason": "inflight_vid", "matched_brand": _INFLIGHT_BY_VID[vs], "key": vs}
            for tk in tkeys:
                if tk in _INFLIGHT_BY_TITLE:
                    return {"reason": "inflight_title", "matched_brand": _INFLIGHT_BY_TITLE[tk], "key": tk[:40]}

    # 2. Kiểm tra SQLite local (TOÀN BỘ các kênh trên máy này — cả kênh đang bật lẫn kênh cũ/tắt)
    with _DB_LOCK:
        conn = get_conn()
        try:
            if aid:
                row = conn.execute(
                    "SELECT brand_key, batch_name FROM douyin_downloaded_videos WHERE aweme_id = ? LIMIT 1",
                    (aid,),
                ).fetchone()
                if row:
                    return {
                        "reason": "db_aweme",
                        "matched_brand": row["brand_key"],
                        "matched_batch": row["batch_name"] or "",
                        "key": aid,
                    }
            for vs in vid_list:
                row = conn.execute(
                    "SELECT brand_key, batch_name FROM douyin_downloaded_videos WHERE vid = ? LIMIT 1",
                    (vs,),
                ).fetchone()
                if row:
                    return {
                        "reason": "db_vid",
                        "matched_brand": row["brand_key"],
                        "matched_batch": row["batch_name"] or "",
                        "key": vs,
                    }
            if tkeys:
                # Nếu ứng viên đã có real Douyin vid, chỉ coi là trùng tiêu đề nếu dòng DB kia KHÔNG có real vid khác
                cand_real_vids = {v for v in vid_list if is_real_douyin_vid(v)}
                tkey_set = set(tkeys)
                rows = conn.execute(
                    "SELECT brand_key, batch_name, vid, title_cn, title_vi FROM douyin_downloaded_videos WHERE title_cn != '' OR title_vi != ''"
                ).fetchall()
                for r in rows:
                    k_cn = _normalize_dedup_title(r["title_cn"])
                    k_vi = _normalize_dedup_title(r["title_vi"])
                    if (k_cn and k_cn in tkey_set) or (k_vi and k_vi in tkey_set):
                        db_vid = str(r["vid"] or "").strip()
                        if cand_real_vids and is_real_douyin_vid(db_vid) and db_vid not in cand_real_vids:
                            continue
                        return {
                            "reason": "db_title",
                            "matched_brand": r["brand_key"],
                            "matched_batch": r["batch_name"] or "",
                            "key": (k_cn or k_vi)[:40],
                        }
        finally:
            conn.close()

    # 3. Kiểm tra cache chống trùng đồng bộ Google Drive (Mac <-> Windows)
    _ensure_shared_dedup_loaded()
    with _SHARED_DEDUP_LOCK:
        if aid and aid in _SHARED_AWEME_IDS:
            return {"reason": "drive_aweme", "matched_brand": "Drive (máy khác/tất cả kênh)", "key": aid}
        for vs in vid_list:
            if vs in _SHARED_VIDS:
                return {"reason": "drive_vid", "matched_brand": "Drive (máy khác/tất cả kênh)", "key": vs}
        # Chỉ so tiêu đề trên shared Drive nếu không có real vid hoặc tiêu đề khớp chính xác bản chuẩn hóa đầy đủ
        for tk in tkeys:
            if tk in _SHARED_TITLE_KEYS:
                return {"reason": "drive_title", "matched_brand": "Drive (máy khác/tất cả kênh)", "key": tk[:40]}

    return {}


def try_claim_inflight_video(
    brand_key: str,
    aweme_id: str = "",
    vid: str = "",
    vids=None,
    title_cn: str = "",
    title_vi: str = "",
) -> tuple:
    """
    Kiểm tra chống trùng TOÀN HỆ THỐNG và giữ chỗ nguyên tử (atomic) cho video sắp tải,
    ngăn tuyệt đối 2 kênh chạy song song cùng tải 1 video Douyin.
    Trả về (claimed: bool, dup_info: dict).
    """
    aid = str(aweme_id or "").strip()
    vid_list = []
    for v in ([vid] + list(vids or [])):
        vs = str(v or "").strip()
        if vs and vs not in vid_list:
            vid_list.append(vs)
    tkeys = _collect_title_keys(title_cn, title_vi)

    with _INFLIGHT_LOCK:
        if aid and aid in _INFLIGHT_BY_AWEME:
            return False, {"reason": "inflight_aweme", "matched_brand": _INFLIGHT_BY_AWEME[aid], "key": aid}
        for vs in vid_list:
            if vs in _INFLIGHT_BY_VID:
                return False, {"reason": "inflight_vid", "matched_brand": _INFLIGHT_BY_VID[vs], "key": vs}
        for tk in tkeys:
            if tk in _INFLIGHT_BY_TITLE:
                return False, {"reason": "inflight_title", "matched_brand": _INFLIGHT_BY_TITLE[tk], "key": tk[:40]}

        dup = find_duplicate_video_info(
            aweme_id=aid,
            vids=vid_list,
            title_cn=title_cn,
            title_vi=title_vi,
            check_inflight=False,
        )
        if dup:
            return False, dup

        if aid:
            _INFLIGHT_BY_AWEME[aid] = brand_key
        for vs in vid_list:
            _INFLIGHT_BY_VID[vs] = brand_key
        for tk in tkeys:
            _INFLIGHT_BY_TITLE[tk] = brand_key
        return True, {}


def claim_inflight_vid_after_download(brand_key: str, mp4_vid: str, own_vids=None) -> tuple:
    """
    Kiểm tra thêm 1 lần nữa bằng ID thật (vid:v0200...) đọc trực tiếp từ file MP4 vừa tải về
    (trước khi lưu chính thức vào thư mục đợt & tăng bộ đếm).
    """
    vs = str(mp4_vid or "").strip()
    if not vs:
        return True, {}
    own_set = {str(x).strip() for x in (own_vids or []) if str(x).strip()}
    with _INFLIGHT_LOCK:
        owner = _INFLIGHT_BY_VID.get(vs)
        if owner and (vs not in own_set or owner != brand_key):
            return False, {"reason": "inflight_vid", "matched_brand": owner, "key": vs}
        dup = find_duplicate_video_info(vid=vs, check_inflight=False)
        if dup:
            return False, dup
        _INFLIGHT_BY_VID[vs] = brand_key
        return True, {}


def release_inflight_video(
    aweme_id: str = "",
    vid: str = "",
    vids=None,
    title_cn: str = "",
    title_vi: str = "",
):
    aid = str(aweme_id or "").strip()
    vid_list = [str(v).strip() for v in ([vid] + list(vids or [])) if str(v or "").strip()]
    tkeys = _collect_title_keys(title_cn, title_vi)
    with _INFLIGHT_LOCK:
        if aid:
            _INFLIGHT_BY_AWEME.pop(aid, None)
        for vs in vid_list:
            _INFLIGHT_BY_VID.pop(vs, None)
        for tk in tkeys:
            _INFLIGHT_BY_TITLE.pop(tk, None)


def is_video_already_downloaded(brand_key: str = "", aweme_id: str = "", vid: str = "") -> bool:
    """Kiểm tra video đã tồn tại ở BẤT KỲ kênh nào trong DB local, đang tải song song, HOẶC cache đồng bộ Google Drive."""
    return bool(find_duplicate_video_info(aweme_id=aweme_id, vid=vid))


def is_title_already_downloaded(title: str = "") -> bool:
    """Kiểm tra tiêu đề video đã tồn tại ở BẤT KỲ kênh nào trong DB local, đang tải song song, HOẶC cache đồng bộ Google Drive."""
    return bool(find_duplicate_video_info(title_cn=title))


def record_downloaded_video(
    brand_key: str,
    aweme_id: str = "",
    vid: str = "",
    title_cn: str = "",
    title_vi: str = "",
    search_keyword: str = "",
    batch_name: str = "",
    file_path: str = "",
    file_size: int = 0,
):
    aweme_id = str(aweme_id or "").strip()
    vid = str(vid or "").strip()
    # Nếu có file trên đĩa và vid chưa phải real Douyin vid -> đọc trực tiếp từ byte MP4
    if file_path and os.path.isfile(file_path) and not is_real_douyin_vid(vid):
        extracted = _extract_vid_fast(file_path)
        if extracted:
            vid = extracted
    with _DB_LOCK:
        conn = get_conn()
        try:
            if aweme_id:
                exists = conn.execute(
                    "SELECT id, vid FROM douyin_downloaded_videos WHERE aweme_id = ? LIMIT 1",
                    (aweme_id,),
                ).fetchone()
                if exists:
                    if is_real_douyin_vid(vid) and not is_real_douyin_vid(exists["vid"]):
                        conn.execute(
                            "UPDATE douyin_downloaded_videos SET vid = ? WHERE id = ?",
                            (vid, exists["id"]),
                        )
                        conn.commit()
                    return
            if vid:
                exists = conn.execute(
                    "SELECT id, aweme_id FROM douyin_downloaded_videos WHERE vid = ? LIMIT 1",
                    (vid,),
                ).fetchone()
                if exists:
                    if aweme_id and not (exists["aweme_id"] or "").strip():
                        conn.execute(
                            "UPDATE douyin_downloaded_videos SET aweme_id = ? WHERE id = ?",
                            (aweme_id, exists["id"]),
                        )
                        conn.commit()
                    return
            conn.execute(
                """
                INSERT INTO douyin_downloaded_videos (
                    brand_key, aweme_id, vid, title_cn, title_vi,
                    search_keyword, batch_name, file_path, file_size, downloaded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    brand_key,
                    aweme_id,
                    vid,
                    title_cn or "",
                    title_vi or "",
                    search_keyword or "",
                    batch_name or "",
                    file_path or "",
                    int(file_size or 0),
                    _now_str(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

    # Cập nhật ngay bộ nhớ shared dedup để các kênh chạy song song thấy tức thì
    _ensure_shared_dedup_loaded()
    with _SHARED_DEDUP_LOCK:
        if aweme_id:
            _SHARED_AWEME_IDS.add(aweme_id)
        if vid:
            _SHARED_VIDS.add(vid)
        for tk in _collect_title_keys(title_cn, title_vi):
            _SHARED_TITLE_KEYS.add(tk)


def _extract_vid_fast(mp4_path: str) -> str:
    try:
        sz = os.path.getsize(mp4_path)
        with open(mp4_path, "rb") as f:
            head = f.read(min(sz, 1024 * 1024))
            m = re.search(rb"vid:(v[0-9a-zA-Z_]+)", head) or re.search(rb"\b(v[0-3][0-9a-zA-Z_]{24,36})\b", head)
            if m:
                return m.group(1).decode("ascii", errors="ignore")
            if sz > 1024 * 1024:
                f.seek(max(0, sz - 1024 * 1024))
                tail = f.read()
                m2 = re.search(rb"vid:(v[0-9a-zA-Z_]+)", tail) or re.search(rb"\b(v[0-3][0-9a-zA-Z_]{24,36})\b", tail)
                if m2:
                    return m2.group(1).decode("ascii", errors="ignore")
    except Exception:
        pass
    return ""


def repair_invalid_vids_in_db() -> int:
    """Sửa lại các dòng cũ trong SQLite đang lưu sai vid (CDN TOS hash hoặc rỗng) bằng vid: thật đọc từ file MP4 trên đĩa."""
    repaired = 0
    with _DB_LOCK:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT id, vid, file_path FROM douyin_downloaded_videos WHERE file_path != '' AND NOT (vid LIKE 'v%' AND length(vid) >= 25)"
            ).fetchall()
        finally:
            conn.close()

    updates = []
    for r in rows:
        fp = r["file_path"] or ""
        if not fp or not os.path.isfile(fp):
            continue
        real_vid = _extract_vid_fast(fp)
        if is_real_douyin_vid(real_vid):
            updates.append((real_vid, r["id"]))

    if updates:
        with _DB_LOCK:
            conn = get_conn()
            try:
                conn.executemany(
                    "UPDATE douyin_downloaded_videos SET vid = ? WHERE id = ?",
                    updates,
                )
                conn.commit()
                repaired = len(updates)
            finally:
                conn.close()
    return repaired


def sync_brand_douyin_folder_to_db(brand_key: str, douyin_root: str, only_goc: bool = False) -> int:
    """Quét nhanh toàn bộ Video_douyin (hoặc *_goc.mp4 trong Video_việt_hóa) của kênh và đồng bộ vào SQLite để không bao giờ tải trùng."""
    if not douyin_root or not os.path.isdir(douyin_root):
        return 0
    existing_paths = set()
    with _DB_LOCK:
        conn = get_conn()
        try:
            for r in conn.execute(
                "SELECT file_path FROM douyin_downloaded_videos WHERE file_path != ''"
            ).fetchall():
                if r["file_path"]:
                    existing_paths.add(r["file_path"])
        finally:
            conn.close()

    added = 0
    for dirpath, _, filenames in os.walk(douyin_root):
        batch_name = os.path.basename(dirpath)
        for fn in filenames:
            low_fn = fn.lower()
            if not low_fn.endswith(".mp4") or fn.startswith("."):
                continue
            if low_fn.endswith((".v.mp4", ".a.mp4", ".part.mp4")):
                continue
            if only_goc and not low_fn.endswith("_goc.mp4"):
                continue
            fp = os.path.join(dirpath, fn)
            if fp in existing_paths:
                continue
            try:
                sz = os.path.getsize(fp)
            except Exception:
                sz = 0
            if sz < 50 * 1024:
                continue
            vid = _extract_vid_fast(fp)
            m_aid = re.search(r"\b(\d{18,20})\b", fn)
            aid = m_aid.group(1) if m_aid else ""
            if not vid and not aid:
                continue
            if not find_duplicate_video_info(aweme_id=aid, vid=vid, check_inflight=False):
                record_downloaded_video(
                    brand_key=brand_key,
                    aweme_id=aid,
                    vid=vid,
                    title_vi=fn,
                    batch_name=batch_name,
                    file_path=fp,
                    file_size=sz,
                )
                added += 1
    return added


_LAST_ALL_BRANDS_SYNC_TS = 0.0
_REPAIR_DONE_ONCE = False


def sync_all_brands_douyin_folders_to_db(affiliate_root: str, brands_dict: dict, force: bool = False) -> int:
    """
    Đồng bộ Video_douyin (và *_goc.mp4 trong Video_việt_hóa) của TẤT CẢ các kênh trên ổ đĩa
    — bao gồm cả kênh đang bật, kênh đã tắt (disabled) và thư mục kênh chưa khai báo — vào SQLite
    để chống trùng tuyệt đối trong cùng kênh và chéo tất cả các kênh!
    """
    global _LAST_ALL_BRANDS_SYNC_TS, _REPAIR_DONE_ONCE
    import time as _t
    now_ts = _t.time()
    if not force and _LAST_ALL_BRANDS_SYNC_TS > 0 and (now_ts - _LAST_ALL_BRANDS_SYNC_TS) < 25.0:
        return 0

    if not _REPAIR_DONE_ONCE or force:
        try:
            repair_invalid_vids_in_db()
        except Exception:
            pass
        _REPAIR_DONE_ONCE = True

    total_added = 0
    seen_dirs = set()
    name_to_key = {}
    for bkey, bcfg in (brands_dict or {}).items():
        if not isinstance(bcfg, dict):
            continue
        for cand_n in (bcfg.get("folder"), bcfg.get("name"), bkey):
            if cand_n:
                name_to_key[str(cand_n).strip().lower()] = bkey

    def _scan_channel_dir(bkey: str, ch_dir: str):
        nonlocal total_added
        if not os.path.isdir(ch_dir):
            return
        real_ch = os.path.normcase(os.path.realpath(ch_dir))
        if real_ch in seen_dirs:
            return
        seen_dirs.add(real_ch)
        try:
            entries = os.listdir(ch_dir)
        except Exception:
            return
        for ent in entries:
            el = ent.lower()
            ep = os.path.join(ch_dir, ent)
            if not os.path.isdir(ep):
                continue
            if el in ("video_douyin", "video douyin"):
                total_added += sync_brand_douyin_folder_to_db(bkey, ep, only_goc=False)
            elif el in ("video_việt_hóa", "video việt hóa", "video_viet_hoa"):
                total_added += sync_brand_douyin_folder_to_db(bkey, ep, only_goc=True)

    # 1. Quét theo danh sách brands_dict trước
    for bkey, bcfg in (brands_dict or {}).items():
        if not isinstance(bcfg, dict):
            continue
        bname = bcfg.get("folder") or bcfg.get("name") or bkey
        _scan_channel_dir(bkey, os.path.join(affiliate_root, bname))

    # 2. Quét TẤT CẢ thư mục kênh thực tế trong affiliate_root (không bỏ sót kênh đã tắt / Nghiện Sắp Xếp / Tiệm Ăn Vặt Lạ...)
    try:
        for entry in sorted(os.listdir(affiliate_root)):
            if entry.startswith((".", "_")):
                continue
            ep = os.path.join(affiliate_root, entry)
            if not os.path.isdir(ep):
                continue
            bkey = name_to_key.get(entry.strip().lower()) or entry.strip()
            _scan_channel_dir(bkey, ep)
    except Exception:
        pass

    _LAST_ALL_BRANDS_SYNC_TS = _t.time()
    return total_added


def get_brand_db_stats(brand_key: str) -> dict:
    with _DB_LOCK:
        conn = get_conn()
        try:
            cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM douyin_downloaded_videos WHERE brand_key = ?", (brand_key,)
            ).fetchone()["c"]
            last_job = conn.execute(
                "SELECT * FROM download_jobs WHERE brand_key = ? ORDER BY id DESC LIMIT 1", (brand_key,)
            ).fetchone()
            used_kws = []
            for r in conn.execute(
                "SELECT DISTINCT search_keyword FROM douyin_downloaded_videos WHERE brand_key = ? AND search_keyword != '' ORDER BY id DESC LIMIT 20",
                (brand_key,),
            ).fetchall():
                used_kws.append(r["search_keyword"])
            return {
                "db_video_count": cnt,
                "last_job": dict(last_job) if last_job else None,
                "recent_keywords": used_kws,
            }
        finally:
            conn.close()


def upsert_published_stories(stories: list) -> int:
    if not stories:
        return 0
    now = _now_str()
    saved = 0
    with _DB_LOCK:
        conn = get_conn()
        try:
            for st in stories:
                plat = str(st.get("platform") or "").strip().lower()
                sid = str(st.get("story_id") or "").strip()
                bkey = str(st.get("brand_key") or "").strip()
                if not plat or not sid or not bkey:
                    continue
                views = int(st.get("views") or 0)
                unique_viewers = int(st.get("unique_viewers") or 0)
                interactions = int(st.get("interactions") or 0)
                skip_rate = st.get("skip_rate")
                if skip_rate is not None:
                    try:
                        skip_rate = float(skip_rate)
                    except Exception:
                        skip_rate = None
                conn.execute(
                    """
                    INSERT INTO published_stories (
                        platform, story_id, brand_key, brand_name, media_type, media_id,
                        thumbnail_url, permalink, caption, posted_ts, posted_at,
                        views, unique_viewers, skip_rate, skip_detail, interactions,
                        insights_status, is_active, last_synced_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(platform, story_id) DO UPDATE SET
                        brand_name = CASE WHEN excluded.brand_name != '' THEN excluded.brand_name ELSE published_stories.brand_name END,
                        media_type = CASE WHEN excluded.media_type != '' THEN excluded.media_type ELSE published_stories.media_type END,
                        media_id = CASE WHEN excluded.media_id != '' THEN excluded.media_id ELSE published_stories.media_id END,
                        thumbnail_url = CASE WHEN excluded.thumbnail_url != '' THEN excluded.thumbnail_url ELSE published_stories.thumbnail_url END,
                        permalink = CASE WHEN excluded.permalink != '' THEN excluded.permalink ELSE published_stories.permalink END,
                        caption = CASE WHEN excluded.caption != '' THEN excluded.caption ELSE published_stories.caption END,
                        posted_ts = CASE WHEN excluded.posted_ts > 0 THEN excluded.posted_ts ELSE published_stories.posted_ts END,
                        posted_at = CASE WHEN excluded.posted_at != '' THEN excluded.posted_at ELSE published_stories.posted_at END,
                        views = CASE WHEN excluded.views > published_stories.views THEN excluded.views ELSE published_stories.views END,
                        unique_viewers = CASE WHEN excluded.unique_viewers > published_stories.unique_viewers THEN excluded.unique_viewers ELSE published_stories.unique_viewers END,
                        skip_rate = CASE WHEN excluded.skip_rate IS NOT NULL THEN excluded.skip_rate ELSE published_stories.skip_rate END,
                        skip_detail = CASE WHEN excluded.skip_detail != '' THEN excluded.skip_detail ELSE published_stories.skip_detail END,
                        interactions = CASE WHEN excluded.interactions > published_stories.interactions THEN excluded.interactions ELSE published_stories.interactions END,
                        insights_status = CASE WHEN excluded.insights_status != '' THEN excluded.insights_status ELSE published_stories.insights_status END,
                        is_active = excluded.is_active,
                        last_synced_at = excluded.last_synced_at
                    """,
                    (
                        plat,
                        sid,
                        bkey,
                        str(st.get("brand_name") or bkey),
                        str(st.get("media_type") or ""),
                        str(st.get("media_id") or ""),
                        str(st.get("thumbnail_url") or ""),
                        str(st.get("permalink") or ""),
                        str(st.get("caption") or ""),
                        int(st.get("posted_ts") or 0),
                        str(st.get("posted_at") or ""),
                        views,
                        unique_viewers,
                        skip_rate,
                        str(st.get("skip_detail") or ""),
                        interactions,
                        str(st.get("insights_status") or "ok"),
                        1 if st.get("is_active", True) else 0,
                        now,
                    ),
                )
                saved += 1
            conn.commit()
        finally:
            conn.close()
    return saved


def mark_expired_stories(brand_key: str, platform: str, active_story_ids: list):
    plat = str(platform or "").strip().lower()
    bkey = str(brand_key or "").strip()
    if not plat or not bkey:
        return
    with _DB_LOCK:
        conn = get_conn()
        try:
            active_set = [str(x) for x in (active_story_ids or []) if x]
            if active_set:
                placeholders = ",".join(["?"] * len(active_set))
                conn.execute(
                    f"UPDATE published_stories SET is_active = 0 WHERE brand_key = ? AND platform = ? AND story_id NOT IN ({placeholders})",
                    [bkey, plat] + active_set,
                )
            else:
                conn.execute(
                    "UPDATE published_stories SET is_active = 0 WHERE brand_key = ? AND platform = ?",
                    (bkey, plat),
                )
            conn.commit()
        finally:
            conn.close()


def query_published_stories(brand_key: str = "", platform: str = "", page: int = 1, page_size: int = 20) -> dict:
    bkey = str(brand_key or "").strip()
    plat = str(platform or "").strip().lower()
    page = max(1, int(page or 1))
    page_size = max(1, min(100, int(page_size or 20)))

    where_base = []
    params_base = []
    if bkey and bkey.lower() not in ("all", "tất cả"):
        where_base.append("brand_key = ?")
        params_base.append(bkey)

    where_all = list(where_base)
    params_all = list(params_base)
    if plat and plat not in ("all", "tất cả"):
        if plat in ("facebook", "instagram"):
            where_all.append("platform = ?")
            params_all.append(plat)
        else:
            # Platform like youtube/threads doesn't have stories
            where_all.append("1 = 0")

    where_sql = ("WHERE " + " AND ".join(where_all)) if where_all else ""
    where_base_sql = ("WHERE " + " AND ".join(where_base)) if where_base else ""

    with _DB_LOCK:
        conn = get_conn()
        try:
            total = conn.execute(
                f"SELECT COUNT(*) AS c FROM published_stories {where_sql}", params_all
            ).fetchone()["c"]
            fb_count = conn.execute(
                f"SELECT COUNT(*) AS c FROM published_stories {where_base_sql} {'AND' if where_base_sql else 'WHERE'} platform = 'facebook'",
                params_base,
            ).fetchone()["c"]
            ig_count = conn.execute(
                f"SELECT COUNT(*) AS c FROM published_stories {where_base_sql} {'AND' if where_base_sql else 'WHERE'} platform = 'instagram'",
                params_base,
            ).fetchone()["c"]
            agg = conn.execute(
                f"""
                SELECT
                    COALESCE(SUM(CASE WHEN unique_viewers > 0 THEN unique_viewers ELSE views END), 0) AS total_viewers,
                    COALESCE(SUM(views), 0) AS total_views,
                    AVG(CASE WHEN skip_rate IS NOT NULL THEN skip_rate END) AS avg_skip_rate,
                    MAX(last_synced_at) AS last_synced_at
                FROM published_stories {where_sql}
                """,
                params_all,
            ).fetchone()

            total_pages = max(1, (total + page_size - 1) // page_size)
            if page > total_pages:
                page = total_pages
            offset = (page - 1) * page_size

            rows = conn.execute(
                f"""
                SELECT * FROM published_stories
                {where_sql}
                ORDER BY posted_ts DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                params_all + [page_size, offset],
            ).fetchall()

            return {
                "stories": [dict(r) for r in rows],
                "total": int(total),
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
                "fb_count": int(fb_count),
                "ig_count": int(ig_count),
                "total_viewers": int(agg["total_viewers"] or 0),
                "total_views": int(agg["total_views"] or 0),
                "avg_skip_rate": round(float(agg["avg_skip_rate"]), 1) if agg["avg_skip_rate"] is not None else None,
                "last_synced_at": agg["last_synced_at"] or "",
            }
        finally:
            conn.close()


# ═══════════════════════════════════════════════════════════════════════════
# CHỐNG TRÙNG CHÉO MAC <-> WINDOWS QUA FILE NHẸ data/douyin_dedup_shared.json
# ═══════════════════════════════════════════════════════════════════════════
SHARED_DEDUP_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "douyin_dedup_shared.json")
_SHARED_DEDUP_LOCK = threading.Lock()
_SHARED_DEDUP_LOADED = False
_SHARED_AWEME_IDS = set()
_SHARED_VIDS = set()
_SHARED_TITLE_KEYS = set()


def _ensure_shared_dedup_loaded():
    global _SHARED_DEDUP_LOADED
    with _SHARED_DEDUP_LOCK:
        if _SHARED_DEDUP_LOADED:
            return
        _SHARED_DEDUP_LOADED = True
        try:
            if os.path.exists(SHARED_DEDUP_PATH):
                with open(SHARED_DEDUP_PATH, "r", encoding="utf-8") as f:
                    d = json.load(f) or {}
                _SHARED_AWEME_IDS.update(str(x).strip() for x in (d.get("aweme_ids") or []) if str(x).strip())
                _SHARED_VIDS.update(str(x).strip() for x in (d.get("vids") or []) if str(x).strip())
                _SHARED_TITLE_KEYS.update(str(x).strip() for x in (d.get("title_keys") or []) if str(x).strip())
        except Exception:
            pass


def export_local_dedup_snapshot() -> dict:
    """Xuất toàn bộ aweme_id, vid, title_key đã có trong SQLite local."""
    aweme_ids = set()
    vids = set()
    title_keys = set()
    with _DB_LOCK:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT aweme_id, vid, title_cn, title_vi FROM douyin_downloaded_videos"
            ).fetchall()
            for r in rows:
                a = str(r["aweme_id"] or "").strip()
                v = str(r["vid"] or "").strip()
                if a:
                    aweme_ids.add(a)
                if v:
                    vids.add(v)
                tc = _normalize_dedup_title(r["title_cn"])
                tv = _normalize_dedup_title(r["title_vi"])
                if tc:
                    title_keys.add(tc)
                if tv:
                    title_keys.add(tv)
        finally:
            conn.close()
    return {
        "aweme_ids": sorted(aweme_ids),
        "vids": sorted(vids),
        "title_keys": sorted(title_keys),
    }


def merge_and_save_shared_dedup(remote_data: dict = None, machine_name: str = "") -> dict:
    """Hợp nhất (set-union) snapshot local + cache cũ + remote Drive rồi lưu xuống data/douyin_dedup_shared.json."""
    import sys as _sys
    _ensure_shared_dedup_loaded()
    local_snap = export_local_dedup_snapshot()
    m_name = machine_name or ("windows" if _sys.platform == "win32" else "mac")
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    remote_d = remote_data if isinstance(remote_data, dict) else {}
    rem_aw = {str(x).strip() for x in (remote_d.get("aweme_ids") or []) if str(x).strip()}
    rem_vi = {str(x).strip() for x in (remote_d.get("vids") or []) if str(x).strip()}
    rem_tk = {str(x).strip() for x in (remote_d.get("title_keys") or []) if str(x).strip()}

    with _SHARED_DEDUP_LOCK:
        merged_aw = set(_SHARED_AWEME_IDS) | set(local_snap["aweme_ids"]) | rem_aw
        merged_vi = set(_SHARED_VIDS) | set(local_snap["vids"]) | rem_vi
        merged_tk = set(_SHARED_TITLE_KEYS) | set(local_snap["title_keys"]) | rem_tk

        has_new_for_remote = (
            not remote_data
            or not merged_aw.issubset(rem_aw)
            or not merged_vi.issubset(rem_vi)
            or not merged_tk.issubset(rem_tk)
        )

        _SHARED_AWEME_IDS.clear()
        _SHARED_AWEME_IDS.update(merged_aw)
        _SHARED_VIDS.clear()
        _SHARED_VIDS.update(merged_vi)
        _SHARED_TITLE_KEYS.clear()
        _SHARED_TITLE_KEYS.update(merged_tk)

        machines = dict(remote_d.get("machines") or {})
        machines[m_name] = {
            "updated_at": now_iso,
            "aweme_count": len(local_snap["aweme_ids"]),
            "vid_count": len(local_snap["vids"]),
            "title_count": len(local_snap["title_keys"]),
        }

        merged_payload = {
            "version": 1,
            "updated_at": now_iso,
            "aweme_ids": sorted(merged_aw),
            "vids": sorted(merged_vi),
            "title_keys": sorted(merged_tk),
            "machines": machines,
        }

        try:
            os.makedirs(os.path.dirname(SHARED_DEDUP_PATH), exist_ok=True)
            with open(SHARED_DEDUP_PATH, "w", encoding="utf-8") as f:
                json.dump(merged_payload, f, ensure_ascii=False)
        except Exception:
            pass

    return {
        "payload": merged_payload,
        "has_new_for_remote": has_new_for_remote,
        "added_from_remote": len((rem_aw - set(local_snap["aweme_ids"])) | (rem_vi - set(local_snap["vids"]))),
        "total_aweme_ids": len(merged_aw),
        "total_vids": len(merged_vi),
        "total_title_keys": len(merged_tk),
    }


init_db()
