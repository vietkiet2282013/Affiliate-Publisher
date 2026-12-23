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


def is_video_already_downloaded(brand_key: str = "", aweme_id: str = "", vid: str = "") -> bool:
    """Kiểm tra video đã tồn tại ở BẤT KỲ kênh nào trong DB local HOẶC cache đồng bộ Google Drive (Mac + Windows)."""
    aweme_id = str(aweme_id or "").strip()
    vid = str(vid or "").strip()
    if not aweme_id and not vid:
        return False
    _ensure_shared_dedup_loaded()
    with _SHARED_DEDUP_LOCK:
        if aweme_id and aweme_id in _SHARED_AWEME_IDS:
            return True
        if vid and vid in _SHARED_VIDS:
            return True
    with _DB_LOCK:
        conn = get_conn()
        try:
            if aweme_id:
                row = conn.execute(
                    "SELECT 1 FROM douyin_downloaded_videos WHERE aweme_id = ? LIMIT 1",
                    (aweme_id,),
                ).fetchone()
                if row:
                    return True
            if vid:
                row = conn.execute(
                    "SELECT 1 FROM douyin_downloaded_videos WHERE vid = ? LIMIT 1",
                    (vid,),
                ).fetchone()
                if row:
                    return True
            return False
        finally:
            conn.close()


def _normalize_dedup_title(title: str) -> str:
    """Chuẩn hóa tiêu đề video để chống trùng chéo giữa các kênh kể cả khi Douyin đổi aweme_id/vid."""
    import re as _re
    s = str(title or "").strip().lower()
    s = _re.sub(r"#[^\s#]+", "", s)
    s = _re.sub(r"[\s\\/:*?\"<>|\r\n\[\]()【】《》「」『』.,!?;:'\"~`@#$%^&+=_\-—…·•！？：；，。、～]+", "", s)
    has_cjk = bool(_re.search(r"[\u4e00-\u9fff\u3400-\u4dbf]", s))
    min_len = 8 if has_cjk else 18
    if len(s) < min_len:
        return ""
    return s[:40]


def is_title_already_downloaded(title: str = "") -> bool:
    """Kiểm tra tiêu đề video đã tồn tại ở BẤT KỲ kênh nào trong DB local HOẶC cache đồng bộ Google Drive (Mac + Windows)."""
    key = _normalize_dedup_title(title)
    if not key:
        return False
    _ensure_shared_dedup_loaded()
    with _SHARED_DEDUP_LOCK:
        if key in _SHARED_TITLE_KEYS:
            return True
    with _DB_LOCK:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT title_cn, title_vi FROM douyin_downloaded_videos WHERE title_cn != '' OR title_vi != ''"
            ).fetchall()
            for r in rows:
                if _normalize_dedup_title(r["title_cn"]) == key or _normalize_dedup_title(r["title_vi"]) == key:
                    return True
            return False
        finally:
            conn.close()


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
    with _DB_LOCK:
        conn = get_conn()
        try:
            if aweme_id:
                exists = conn.execute(
                    "SELECT id FROM douyin_downloaded_videos WHERE aweme_id = ? LIMIT 1",
                    (aweme_id,),
                ).fetchone()
                if exists:
                    return
            if vid:
                exists = conn.execute(
                    "SELECT id FROM douyin_downloaded_videos WHERE vid = ? LIMIT 1",
                    (vid,),
                ).fetchone()
                if exists:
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


def _extract_vid_fast(mp4_path: str) -> str:
    try:
        sz = os.path.getsize(mp4_path)
        with open(mp4_path, "rb") as f:
            head = f.read(min(sz, 1024 * 1024))
            m = re.search(rb"vid:(v[0-9a-zA-Z_]+)", head)
            if m:
                return m.group(1).decode("ascii", errors="ignore")
            if sz > 1024 * 1024:
                f.seek(max(0, sz - 1024 * 1024))
                tail = f.read()
                m2 = re.search(rb"vid:(v[0-9a-zA-Z_]+)", tail)
                if m2:
                    return m2.group(1).decode("ascii", errors="ignore")
    except Exception:
        pass
    return ""


def sync_brand_douyin_folder_to_db(brand_key: str, douyin_root: str) -> int:
    """Quét nhanh toàn bộ Video_douyin của kênh và đồng bộ vào SQLite để không bao giờ tải trùng."""
    if not douyin_root or not os.path.isdir(douyin_root):
        return 0
    existing_paths = set()
    with _DB_LOCK:
        conn = get_conn()
        try:
            for r in conn.execute(
                "SELECT file_path FROM douyin_downloaded_videos WHERE brand_key = ?", (brand_key,)
            ).fetchall():
                if r["file_path"]:
                    existing_paths.add(r["file_path"])
        finally:
            conn.close()

    added = 0
    for dirpath, _, filenames in os.walk(douyin_root):
        batch_name = os.path.basename(dirpath)
        for fn in filenames:
            if not fn.lower().endswith(".mp4") or fn.startswith("."):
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
            if not is_video_already_downloaded(brand_key, aweme_id=aid, vid=vid):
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


_ALL_BRANDS_SYNCED = False


def sync_all_brands_douyin_folders_to_db(affiliate_root: str, brands_dict: dict, force: bool = False) -> int:
    """Đồng bộ Video_douyin của TẤT CẢ các kênh vào SQLite để chống trùng chéo giữa các kênh."""
    global _ALL_BRANDS_SYNCED
    if _ALL_BRANDS_SYNCED and not force:
        return 0
    total_added = 0
    for bkey, bcfg in (brands_dict or {}).items():
        bname = bcfg.get("name") or bkey
        d_root = os.path.join(affiliate_root, bname, "Video_douyin")
        if os.path.isdir(d_root):
            total_added += sync_brand_douyin_folder_to_db(bkey, d_root)
    _ALL_BRANDS_SYNCED = True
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
