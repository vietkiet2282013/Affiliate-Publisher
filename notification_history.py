"""
Lưu trữ & truy vấn lịch sử toàn bộ thông báo (macOS Notification Center / hệ thống)
vào SQLite affiliate.db để Dashboard có thể xem lại ở mọi tab.
"""

import os
import sqlite3
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(_BASE_DIR, "affiliate.db")
_LOCK = threading.RLock()
_INITIALIZED = False
MAX_HISTORY_ROWS = 500


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
    except Exception:
        pass
    return conn


def ensure_table() -> None:
    global _INITIALIZED
    if _INITIALIZED:
        return
    with _LOCK:
        if _INITIALIZED:
            return
        try:
            conn = _get_conn()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS notification_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        created_at TEXT NOT NULL,
                        ts REAL NOT NULL,
                        title TEXT NOT NULL,
                        body TEXT NOT NULL,
                        level TEXT NOT NULL DEFAULT 'info',
                        source TEXT NOT NULL DEFAULT 'system',
                        sound TEXT DEFAULT '',
                        is_read INTEGER NOT NULL DEFAULT 0
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_noti_ts ON notification_history(ts DESC)"
                )
                conn.commit()
                _INITIALIZED = True
            finally:
                conn.close()
        except Exception:
            pass


def _infer_level(title: str, body: str, sound: str = "") -> str:
    txt = f"{title} {body}".lower()
    if any(k in txt for k in ("❌", "💥", "🛑", "thất bại", "đăng lỗi", "lỗi ", "hết hạn mức", "cạn hạn mức", "429", "quota exceeded")):
        return "error"
    if any(k in txt for k in ("⚠️", "cảnh báo", "captcha", "còn 15%", "còn 50%", "một nửa", "tạm dừng", "giới hạn")):
        return "warning"
    if any(k in txt for k in ("✅", "🎉", "thành công", "đã đăng xong", "hoàn tất", "kết thúc edit")):
        return "success"
    if (sound or "").lower() in ("basso", "sosumi"):
        return "error"
    return "info"


def record_notification(
    title: str,
    body: str = "",
    level: Optional[str] = None,
    source: str = "system",
    sound: str = "",
) -> Optional[int]:
    """Ghi 1 thông báo mới vào bảng notification_history (an toàn đa luồng / đa tiến trình)."""
    t = str(title or "").strip()[:240]
    b = str(body or "").strip()[:1000]
    if not t and not b:
        return None
    lv = (level or _infer_level(t, b, sound)).strip().lower()
    if lv not in ("success", "error", "warning", "info"):
        lv = "info"
    src = str(source or "system").strip()[:60]
    snd = str(sound or "").strip()[:40]
    now_ts = time.time()
    created_at = datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d %H:%M:%S")

    ensure_table()
    with _LOCK:
        try:
            conn = _get_conn()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO notification_history (created_at, ts, title, body, level, source, sound, is_read)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (created_at, now_ts, t, b, lv, src, snd),
                )
                row_id = cur.lastrowid
                # Tự dọn giữ tối đa MAX_HISTORY_ROWS bản ghi gần nhất
                conn.execute(
                    """
                    DELETE FROM notification_history
                    WHERE id NOT IN (
                        SELECT id FROM notification_history ORDER BY ts DESC, id DESC LIMIT ?
                    )
                    """,
                    (MAX_HISTORY_ROWS,),
                )
                conn.commit()
                return row_id
            finally:
                conn.close()
        except Exception:
            return None


def list_notifications(limit: int = 150, level: str = "all", q: str = "") -> Dict[str, Any]:
    ensure_table()
    lim = max(1, min(int(limit or 150), 500))
    lv = str(level or "all").strip().lower()
    query = str(q or "").strip()

    with _LOCK:
        try:
            conn = _get_conn()
            try:
                total = conn.execute("SELECT COUNT(*) FROM notification_history").fetchone()[0]
                unread = conn.execute("SELECT COUNT(*) FROM notification_history WHERE is_read = 0").fetchone()[0]

                where_clauses: List[str] = []
                params: List[Any] = []
                if lv in ("success", "error", "warning", "info"):
                    where_clauses.append("level = ?")
                    params.append(lv)
                if query:
                    where_clauses.append("(title LIKE ? OR body LIKE ? OR source LIKE ?)")
                    like_q = f"%{query}%"
                    params.extend([like_q, like_q, like_q])

                where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
                sql = f"""
                    SELECT id, created_at, ts, title, body, level, source, sound, is_read
                    FROM notification_history
                    {where_sql}
                    ORDER BY ts DESC, id DESC
                    LIMIT ?
                """
                params.append(lim)
                rows = conn.execute(sql, params).fetchall()
                items = [dict(r) for r in rows]
                return {"items": items, "total": total, "unread": unread}
            finally:
                conn.close()
        except Exception as e:
            return {"items": [], "total": 0, "unread": 0, "error": str(e)}


def mark_all_read() -> int:
    ensure_table()
    with _LOCK:
        try:
            conn = _get_conn()
            try:
                cur = conn.execute("UPDATE notification_history SET is_read = 1 WHERE is_read = 0")
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()
        except Exception:
            return 0


def delete_notification(noti_id: int) -> bool:
    ensure_table()
    with _LOCK:
        try:
            conn = _get_conn()
            try:
                cur = conn.execute("DELETE FROM notification_history WHERE id = ?", (int(noti_id),))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()
        except Exception:
            return False


def clear_notifications() -> int:
    ensure_table()
    with _LOCK:
        try:
            conn = _get_conn()
            try:
                cur = conn.execute("DELETE FROM notification_history")
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()
        except Exception:
            return 0
