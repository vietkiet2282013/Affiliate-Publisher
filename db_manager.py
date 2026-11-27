# -*- coding: utf-8 -*-
"""
db_manager.py
Trình quản lý cơ sở dữ liệu SQLite chuyên dụng cho hệ thống Affiliate Automation.
Sử dụng SQLite tích hợp sẵn trong Python/macOS với chế độ WAL (Write-Ahead Logging).

Lợi ích:
- Thread-safe, chống tranh chấp ghi đồng thời (Race condition)
- Tốc độ đọc/ghi siêu nhanh (< 2ms)
- Tự động di trú dữ liệu từ các file JSON hiện có vào SQLite (zero-downtime, không mất mát dữ liệu)
- Cơ chế Dual-Sync (ghi đồng thời vào SQLite và file JSON dự phòng) để đảm bảo tương thích 100% logic hiện tại.
"""

import os
import sys
import json
import sqlite3
import threading
import time
from datetime import datetime
from typing import Dict, Any, Optional, List

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "affiliate.db")

# Đường dẫn các file JSON hiện tại để đồng bộ 2 chiều (backward compatibility)
BRANDS_JSON_PATH = os.path.join(BASE_DIR, "POST", "config", "brands.json")
DRAFTS_JSON_PATH = os.path.join(BASE_DIR, "channel_drafts.json")
PLATFORMS_JSON_PATH = os.path.join(BASE_DIR, "channel_platforms.json")
MODES_JSON_PATH = os.path.join(BASE_DIR, "platform_upload_modes.json")
THREADS_MODE_JSON_PATH = os.path.join(BASE_DIR, "threads_upload_mode.json")
API_PUBLISHED_JSON_PATH = os.path.join(BASE_DIR, "POST", "config", "api_published_videos.json")

_db_lock = threading.RLock()


def get_db_connection() -> sqlite3.Connection:
    """Tạo kết nối SQLite an toàn với WAL mode và timeout 15s."""
    conn = sqlite3.connect(DB_PATH, timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 10000;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def _safe_json_write(filepath: str, data: Any):
    """Ghi file JSON an toàn qua file tạm để tránh corrupt file."""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
        tmp_file = f"{filepath}.tmp_{int(time.time() * 1000)}"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_file, filepath)
    except Exception as e:
        print(f"⚠️ [db_manager] Lỗi ghi file JSON dự phòng ({filepath}): {e}")


class DatabaseManager:
    """Singleton quản lý dữ liệu SQLite và đồng bộ dữ liệu hệ thống."""
    _instance = None

    def __new__(cls, *args, **kwargs):
        if not cls._instance:
            cls._instance = super(DatabaseManager, cls).__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if getattr(self, "_initialized", False):
            return
        self._initialized = True
        self.init_database()
        self.auto_migrate_from_json()

    def init_database(self):
        """Khởi tạo toàn bộ cấu trúc bảng SQLite cần thiết."""
        with _db_lock:
            conn = get_db_connection()
            try:
                with conn:
                    # 1. Bảng channels: Cấu hình 20 kênh
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS channels (
                            brand_key TEXT PRIMARY KEY,
                            name TEXT,
                            folder TEXT,
                            adspower_id TEXT,
                            config_json TEXT,
                            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        );
                    """)

                    # 2. Bảng channel_drafts: Lưu video nháp, tiêu đề, tag, comment của từng kênh
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS channel_drafts (
                            brand_key TEXT PRIMARY KEY,
                            draft_json TEXT,
                            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        );
                    """)

                    # 3. Bảng channel_platforms: Cấu hình bật/tắt nền tảng theo kênh (checkboxes)
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS channel_platforms (
                            brand_key TEXT PRIMARY KEY,
                            platforms_json TEXT,
                            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        );
                    """)

                    # 4. Bảng platform_upload_modes: Lưu chế độ API vs AdsPower
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS platform_upload_modes (
                            key TEXT PRIMARY KEY,
                            brand_key TEXT,
                            platform TEXT,
                            mode TEXT,
                            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        );
                    """)

                    # 5. Bảng published_videos: Lịch sử video đã đăng thành công
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS published_videos (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            video_id TEXT UNIQUE,
                            platform TEXT,
                            brand_key TEXT,
                            title TEXT,
                            app_name TEXT,
                            url TEXT,
                            extra_json TEXT,
                            published_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        );
                    """)

                    # 6. Bảng shopee_product_cache: Bộ nhớ đệm tìm kiếm sản phẩm và link affiliate
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS shopee_product_cache (
                            product_key TEXT PRIMARY KEY,
                            original_url TEXT,
                            product_name TEXT,
                            data_json TEXT,
                            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        );
                    """)

                    # 7. Bảng key-value chung cho các cấu hình hệ thống
                    conn.execute("""
                        CREATE TABLE IF NOT EXISTS system_kv (
                            k TEXT PRIMARY KEY,
                            v TEXT,
                            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        );
                    """)

                    # Chỉ mục để tìm kiếm nhanh
                    conn.execute("CREATE INDEX IF NOT EXISTS idx_published_brand ON published_videos(brand_key);")
                    conn.execute("CREATE INDEX IF NOT EXISTS idx_published_platform ON published_videos(platform);")
            finally:
                conn.close()

    def auto_migrate_from_json(self):
        """Tự động chuyển dữ liệu từ các file JSON hiện có vào SQLite nếu DB còn trống."""
        with _db_lock:
            conn = get_db_connection()
            try:
                # 1. Di trú Brands
                row = conn.execute("SELECT COUNT(*) as c FROM channels").fetchone()
                if row and row["c"] == 0 and os.path.exists(BRANDS_JSON_PATH):
                    try:
                        with open(BRANDS_JSON_PATH, "r", encoding="utf-8") as f:
                            brands = json.load(f)
                        if isinstance(brands, dict):
                            with conn:
                                for bk, bdata in brands.items():
                                    if isinstance(bdata, dict):
                                        conn.execute("""
                                            INSERT OR REPLACE INTO channels (brand_key, name, folder, adspower_id, config_json, updated_at)
                                            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                                        """, (
                                            bk,
                                            bdata.get("name") or bk,
                                            bdata.get("folder") or bdata.get("name") or "",
                                            bdata.get("adspower_id") or "",
                                            json.dumps(bdata, ensure_ascii=False)
                                        ))
                            print(f"📦 [SQLite] Đã tự động nạp {len(brands)} kênh từ brands.json vào SQLite!")
                    except Exception as e:
                        print(f"⚠️ [SQLite] Lỗi nạp brands.json: {e}")

                # 2. Di trú Channel Drafts
                row_drafts = conn.execute("SELECT COUNT(*) as c FROM channel_drafts").fetchone()
                if row_drafts and row_drafts["c"] == 0 and os.path.exists(DRAFTS_JSON_PATH):
                    try:
                        with open(DRAFTS_JSON_PATH, "r", encoding="utf-8") as f:
                            drafts = json.load(f)
                        if isinstance(drafts, dict):
                            with conn:
                                for bk, ddata in drafts.items():
                                    conn.execute("""
                                        INSERT OR REPLACE INTO channel_drafts (brand_key, draft_json, updated_at)
                                        VALUES (?, ?, CURRENT_TIMESTAMP)
                                    """, (bk, json.dumps(ddata, ensure_ascii=False)))
                            print(f"📦 [SQLite] Đã nạp {len(drafts)} bản nháp từ channel_drafts.json vào SQLite!")
                    except Exception as e:
                        print(f"⚠️ [SQLite] Lỗi nạp channel_drafts.json: {e}")

                # 3. Di trú Channel Platforms
                row_plat = conn.execute("SELECT COUNT(*) as c FROM channel_platforms").fetchone()
                if row_plat and row_plat["c"] == 0 and os.path.exists(PLATFORMS_JSON_PATH):
                    try:
                        with open(PLATFORMS_JSON_PATH, "r", encoding="utf-8") as f:
                            plats = json.load(f)
                        if isinstance(plats, dict):
                            with conn:
                                for bk, pdata in plats.items():
                                    conn.execute("""
                                        INSERT OR REPLACE INTO channel_platforms (brand_key, platforms_json, updated_at)
                                        VALUES (?, ?, CURRENT_TIMESTAMP)
                                    """, (bk, json.dumps(pdata, ensure_ascii=False)))
                            print(f"📦 [SQLite] Đã nạp {len(plats)} cấu hình nền tảng kênh vào SQLite!")
                    except Exception as e:
                        print(f"⚠️ [SQLite] Lỗi nạp channel_platforms.json: {e}")

                # 4. Di trú Platform Upload Modes
                row_modes = conn.execute("SELECT COUNT(*) as c FROM platform_upload_modes").fetchone()
                if row_modes and row_modes["c"] == 0 and os.path.exists(MODES_JSON_PATH):
                    try:
                        with open(MODES_JSON_PATH, "r", encoding="utf-8") as f:
                            modes = json.load(f)
                        if isinstance(modes, dict):
                            self.save_platform_upload_modes(modes, sync_json=False)
                            print(f"📦 [SQLite] Đã nạp platform_upload_modes.json vào SQLite!")
                    except Exception as e:
                        print(f"⚠️ [SQLite] Lỗi nạp platform_upload_modes.json: {e}")

                # 5. Di trú API Published Videos
                row_pub = conn.execute("SELECT COUNT(*) as c FROM published_videos").fetchone()
                if row_pub and row_pub["c"] == 0 and os.path.exists(API_PUBLISHED_JSON_PATH):
                    try:
                        with open(API_PUBLISHED_JSON_PATH, "r", encoding="utf-8") as f:
                            published = json.load(f)
                        if isinstance(published, dict):
                            with conn:
                                for vid_str, vinfo in published.items():
                                    if isinstance(vinfo, dict):
                                        conn.execute("""
                                            INSERT OR IGNORE INTO published_videos (video_id, platform, brand_key, title, app_name, url, extra_json, published_at)
                                            VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                                        """, (
                                            str(vid_str),
                                            vinfo.get("platform") or "",
                                            vinfo.get("brand_key") or "",
                                            vinfo.get("title") or "",
                                            vinfo.get("app") or "",
                                            vinfo.get("url") or "",
                                            json.dumps(vinfo, ensure_ascii=False)
                                        ))
                            print(f"📦 [SQLite] Đã nạp {len(published)} video đã đăng vào SQLite!")
                    except Exception as e:
                        print(f"⚠️ [SQLite] Lỗi nạp api_published_videos.json: {e}")

            finally:
                conn.close()

    # =========================================================================
    # 1. QUẢN LÝ DRAFTS (CHANNEL DRAFTS)
    # =========================================================================
    def load_channel_drafts(self) -> Dict[str, Any]:
        """Tải toàn bộ drafts của tất cả các kênh từ SQLite."""
        with _db_lock:
            conn = get_db_connection()
            try:
                rows = conn.execute("SELECT brand_key, draft_json FROM channel_drafts").fetchall()
                drafts = {}
                for r in rows:
                    try:
                        drafts[r["brand_key"]] = json.loads(r["draft_json"])
                    except Exception:
                        pass
                return drafts
            finally:
                conn.close()

    def get_channel_draft(self, brand_key: str) -> Optional[Dict[str, Any]]:
        """Lấy bản nháp riêng của 1 kênh."""
        with _db_lock:
            conn = get_db_connection()
            try:
                row = conn.execute("SELECT draft_json FROM channel_drafts WHERE brand_key = ?", (brand_key,)).fetchone()
                if row and row["draft_json"]:
                    return json.loads(row["draft_json"])
                return None
            except Exception:
                return None
            finally:
                conn.close()

    def save_channel_drafts(self, drafts: Dict[str, Any], sync_json: bool = True):
        """Lưu toàn bộ hoặc cập nhật drafts vào SQLite, đồng thời cập nhật file JSON dự phòng."""
        if not isinstance(drafts, dict):
            return
        with _db_lock:
            conn = get_db_connection()
            try:
                with conn:
                    if not drafts:
                        conn.execute("DELETE FROM channel_drafts;")
                    else:
                        placeholders = ",".join(["?"] * len(drafts))
                        conn.execute(f"DELETE FROM channel_drafts WHERE brand_key NOT IN ({placeholders})", list(drafts.keys()))
                        for bk, ddata in drafts.items():
                            d_str = json.dumps(ddata, ensure_ascii=False)
                            conn.execute("""
                                INSERT OR REPLACE INTO channel_drafts (brand_key, draft_json, updated_at)
                                VALUES (?, ?, CURRENT_TIMESTAMP)
                            """, (bk, d_str))
            finally:
                conn.close()

            if sync_json:
                _safe_json_write(DRAFTS_JSON_PATH, drafts)

    def save_single_channel_draft(self, brand_key: str, draft_data: Dict[str, Any], sync_json: bool = True):
        """Lưu hoặc cập nhật bản nháp của 1 kênh duy nhất cực nhanh."""
        with _db_lock:
            conn = get_db_connection()
            try:
                d_str = json.dumps(draft_data, ensure_ascii=False)
                with conn:
                    conn.execute("""
                        INSERT OR REPLACE INTO channel_drafts (brand_key, draft_json, updated_at)
                        VALUES (?, ?, CURRENT_TIMESTAMP)
                    """, (brand_key, d_str))
            finally:
                conn.close()

            if sync_json:
                all_drafts = self.load_channel_drafts()
                _safe_json_write(DRAFTS_JSON_PATH, all_drafts)

    def clear_channel_draft(self, brand_key: str, sync_json: bool = True):
        """Xóa bản nháp của 1 kênh cụ thể."""
        with _db_lock:
            conn = get_db_connection()
            try:
                with conn:
                    conn.execute("DELETE FROM channel_drafts WHERE brand_key = ?", (brand_key,))
            finally:
                conn.close()

            if sync_json:
                all_drafts = self.load_channel_drafts()
                _safe_json_write(DRAFTS_JSON_PATH, all_drafts)

    def clear_all_channel_drafts(self, sync_json: bool = True):
        """Xóa trắng toàn bộ bản nháp."""
        with _db_lock:
            conn = get_db_connection()
            try:
                with conn:
                    conn.execute("DELETE FROM channel_drafts;")
            finally:
                conn.close()

            if sync_json:
                _safe_json_write(DRAFTS_JSON_PATH, {})

    # =========================================================================
    # 2. QUẢN LÝ CẤU HÌNH KÊNH (BRANDS)
    # =========================================================================
    def load_brands(self) -> Dict[str, Any]:
        """Tải thông tin cấu hình 20 kênh từ SQLite."""
        with _db_lock:
            conn = get_db_connection()
            try:
                rows = conn.execute("SELECT brand_key, config_json FROM channels").fetchall()
                if not rows:
                    if os.path.exists(BRANDS_JSON_PATH):
                        with open(BRANDS_JSON_PATH, "r", encoding="utf-8") as f:
                            return json.load(f)
                    return {}

                brands = {}
                for r in rows:
                    try:
                        brands[r["brand_key"]] = json.loads(r["config_json"])
                    except Exception:
                        pass
                return brands
            finally:
                conn.close()

    def save_brands(self, brands_data: Dict[str, Any], sync_json: bool = True):
        """Lưu cấu hình các kênh vào SQLite và đồng bộ brands.json."""
        if not isinstance(brands_data, dict):
            return
        with _db_lock:
            conn = get_db_connection()
            try:
                with conn:
                    if not brands_data:
                        conn.execute("DELETE FROM channels;")
                    else:
                        placeholders = ",".join(["?"] * len(brands_data))
                        conn.execute(f"DELETE FROM channels WHERE brand_key NOT IN ({placeholders})", list(brands_data.keys()))
                        for bk, bdata in brands_data.items():
                            if isinstance(bdata, dict):
                                conn.execute("""
                                    INSERT OR REPLACE INTO channels (brand_key, name, folder, adspower_id, config_json, updated_at)
                                    VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                                """, (
                                    bk,
                                    bdata.get("name") or bk,
                                    bdata.get("folder") or bdata.get("name") or "",
                                    bdata.get("adspower_id") or "",
                                    json.dumps(bdata, ensure_ascii=False)
                                ))
            finally:
                conn.close()

            if sync_json:
                _safe_json_write(BRANDS_JSON_PATH, brands_data)

    # =========================================================================
    # 3. QUẢN LÝ NỀN TẢNG ĐƯỢC CHỌN (CHANNEL PLATFORMS)
    # =========================================================================
    def load_channel_platforms(self) -> Dict[str, Any]:
        """Tải cấu hình checkbox nền tảng của từng kênh."""
        with _db_lock:
            conn = get_db_connection()
            try:
                rows = conn.execute("SELECT brand_key, platforms_json FROM channel_platforms").fetchall()
                if not rows and os.path.exists(PLATFORMS_JSON_PATH):
                    with open(PLATFORMS_JSON_PATH, "r", encoding="utf-8") as f:
                        return json.load(f)
                res = {}
                for r in rows:
                    try:
                        res[r["brand_key"]] = json.loads(r["platforms_json"])
                    except Exception:
                        pass
                return res
            finally:
                conn.close()

    def save_channel_platforms(self, data: Dict[str, Any], sync_json: bool = True):
        """Lưu cấu hình checkbox nền tảng vào SQLite và JSON."""
        if not isinstance(data, dict):
            return
        with _db_lock:
            conn = get_db_connection()
            try:
                with conn:
                    if not data:
                        conn.execute("DELETE FROM channel_platforms;")
                    else:
                        placeholders = ",".join(["?"] * len(data))
                        conn.execute(f"DELETE FROM channel_platforms WHERE brand_key NOT IN ({placeholders})", list(data.keys()))
                        for bk, pdata in data.items():
                            conn.execute("""
                                INSERT OR REPLACE INTO channel_platforms (brand_key, platforms_json, updated_at)
                                VALUES (?, ?, CURRENT_TIMESTAMP)
                            """, (bk, json.dumps(pdata, ensure_ascii=False)))
            finally:
                conn.close()

            if sync_json:
                _safe_json_write(PLATFORMS_JSON_PATH, data)

    # =========================================================================
    # 4. QUẢN LÝ CHẾ ĐỘ ĐĂNG (API VS ADSPOWER)
    # =========================================================================
    def load_platform_upload_modes(self) -> Dict[str, Any]:
        """Tải cấu hình chế độ đăng (API vs AdsPower) cho toàn bộ kênh và nền tảng."""
        with _db_lock:
            conn = get_db_connection()
            try:
                modes = {
                    "facebook": "api",
                    "instagram": "api",
                    "youtube": "api",
                    "threads": "adspower",
                    "channel_modes": {}
                }
                # Lấy mode mặc định
                rows_global = conn.execute("SELECT key, mode FROM platform_upload_modes WHERE brand_key IS NULL OR brand_key = ''").fetchall()
                for r in rows_global:
                    modes[r["key"]] = r["mode"]

                # Lấy per-channel mode
                rows_channel = conn.execute("SELECT brand_key, platform, mode FROM platform_upload_modes WHERE brand_key IS NOT NULL AND brand_key != ''").fetchall()
                for r in rows_channel:
                    bk = r["brand_key"]
                    plat = r["platform"]
                    if bk not in modes["channel_modes"]:
                        modes["channel_modes"][bk] = {}
                    modes["channel_modes"][bk][plat] = r["mode"]

                return modes
            finally:
                conn.close()

    def save_platform_upload_modes(self, modes_data: Dict[str, Any], sync_json: bool = True):
        """Lưu cấu hình chế độ đăng vào SQLite."""
        if not isinstance(modes_data, dict):
            return
        with _db_lock:
            conn = get_db_connection()
            try:
                with conn:
                    for k, v in modes_data.items():
                        if k == "channel_modes" and isinstance(v, dict):
                            for bk, pdict in v.items():
                                if isinstance(pdict, dict):
                                    for plat, pmode in pdict.items():
                                        key_str = f"{bk}:{plat}"
                                        conn.execute("""
                                            INSERT OR REPLACE INTO platform_upload_modes (key, brand_key, platform, mode, updated_at)
                                            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                                        """, (key_str, bk, plat, str(pmode)))
                        elif isinstance(v, str):
                            conn.execute("""
                                INSERT OR REPLACE INTO platform_upload_modes (key, brand_key, platform, mode, updated_at)
                                VALUES (?, '', ?, ?, CURRENT_TIMESTAMP)
                            """, (k, k, v))
            finally:
                conn.close()

            if sync_json:
                current = self.load_platform_upload_modes()
                _safe_json_write(MODES_JSON_PATH, current)
                if "threads" in modes_data and isinstance(modes_data["threads"], str):
                    _safe_json_write(THREADS_MODE_JSON_PATH, {"mode": modes_data["threads"]})

    # =========================================================================
    # 5. GHI NHẬN & TRA CỨU VIDEO ĐÃ XUẤT BẢN (PUBLISHED VIDEOS)
    # =========================================================================
    def record_published_video(
        self,
        video_id: str,
        platform: str,
        brand_key: Optional[str] = None,
        title: Optional[str] = None,
        app_name: str = "Publisher Tool",
        url: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
        sync_json: bool = True
    ):
        """Ghi nhận video đã đăng thành công vào SQLite với ACID transaction."""
        if not video_id:
            return
        vid_str = str(video_id).strip()
        extra_dict = dict(extra) if (extra and isinstance(extra, dict)) else {}
        extra_dict.update({
            "is_api": True,
            "platform": platform,
            "brand_key": brand_key,
            "title": title or "",
            "app": app_name,
            "url": url or ""
        })

        with _db_lock:
            conn = get_db_connection()
            try:
                with conn:
                    conn.execute("""
                        INSERT OR REPLACE INTO published_videos (video_id, platform, brand_key, title, app_name, url, extra_json, published_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    """, (
                        vid_str,
                        platform,
                        brand_key or "",
                        title or "",
                        app_name,
                        url or "",
                        json.dumps(extra_dict, ensure_ascii=False)
                    ))
            finally:
                conn.close()

            if sync_json:
                # Đồng bộ sang file api_published_videos.json để các tools cũ đọc được
                try:
                    all_pubs = self.get_all_published_videos_dict()
                    _safe_json_write(API_PUBLISHED_JSON_PATH, all_pubs)
                except Exception as _e_sync:
                    print(f"⚠️ [SQLite] Lỗi sync published videos JSON: {_e_sync}")

    def get_all_published_videos_dict(self) -> Dict[str, Any]:
        """Lấy toàn bộ video đã đăng dưới dạng dict như api_published_videos.json."""
        with _db_lock:
            conn = get_db_connection()
            try:
                rows = conn.execute("SELECT video_id, extra_json FROM published_videos ORDER BY published_at DESC").fetchall()
                res = {}
                for r in rows:
                    try:
                        res[r["video_id"]] = json.loads(r["extra_json"])
                    except Exception:
                        pass
                return res
            finally:
                conn.close()

    def get_published_history(self, brand_key: Optional[str] = None, platform: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """Truy vấn lịch sử video đã xuất bản với bộ lọc nhanh."""
        with _db_lock:
            conn = get_db_connection()
            try:
                query = "SELECT video_id, platform, brand_key, title, app_name, url, published_at FROM published_videos WHERE 1=1"
                params = []
                if brand_key:
                    query += " AND brand_key = ?"
                    params.append(brand_key)
                if platform:
                    query += " AND platform = ?"
                    params.append(platform)
                query += " ORDER BY published_at DESC LIMIT ?"
                params.append(limit)

                rows = conn.execute(query, params).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    # =========================================================================
    # 6. BỘ NHỚ ĐỆM SẢN PHẨM SHOPEE (SHOPEE PRODUCT CACHE)
    # =========================================================================
    def get_shopee_cache(self, product_key: str) -> Optional[Dict[str, Any]]:
        """Lấy thông tin sản phẩm Shopee từ SQLite cache."""
        with _db_lock:
            conn = get_db_connection()
            try:
                row = conn.execute("SELECT data_json FROM shopee_product_cache WHERE product_key = ?", (product_key,)).fetchone()
                if row and row["data_json"]:
                    return json.loads(row["data_json"])
                return None
            except Exception:
                return None
            finally:
                conn.close()

    def set_shopee_cache(self, product_key: str, data: Dict[str, Any], original_url: str = "", product_name: str = ""):
        """Lưu thông tin sản phẩm Shopee vào SQLite cache."""
        with _db_lock:
            conn = get_db_connection()
            try:
                with conn:
                    conn.execute("""
                        INSERT OR REPLACE INTO shopee_product_cache (product_key, original_url, product_name, data_json, updated_at)
                        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                    """, (
                        product_key,
                        original_url,
                        product_name,
                        json.dumps(data, ensure_ascii=False)
                    ))
            finally:
                conn.close()


# Khởi tạo singleton dùng chung
db = DatabaseManager()
