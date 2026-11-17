# -*- coding: utf-8 -*-
"""
Tự động quét và cập nhật link Affiliate vào mô tả (description) của tất cả video YouTube
cho 9 kênh phân phối (loại trừ kênh Nói Thật Dùng Thật).
"""
import sys, os, json, re, time
from typing import Dict, List, Any

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

BASE_DIR = r"c:\Affiliate\post1\POST"
BRANDS_FILE = os.path.join(BASE_DIR, "config", "brands.json")
HISTORY_FILE = os.path.join(BASE_DIR, "config", "upload_tasks_history.json")
REPORT_FILE = os.path.join(r"c:\Affiliate\post1\scratch", "updated_yt_videos_report.json")

# 9 kênh cần kiểm tra (đảm bảo loại trừ noi_that_dung_that)
TARGET_CHANNELS = [
    "dung_roi_moi_noi",
    "setup_phong_xinh",
    "tu_do_mua_moi",
    "cham_cong_nghe",
    "goc_tap_luyen",
    "cham_da_tiet_kiem",
    "quan_ao_gia_hoi",
    "yeu_da_hon_bo",
    "review_that_viec_that"
]

def load_data():
    with open(BRANDS_FILE, "r", encoding="utf-8") as f:
        brands = json.load(f)
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        history = json.load(f)
    return brands, history

def has_aff_link(desc: str) -> bool:
    if not desc:
        return False
    d = desc.lower()
    return any(k in d for k in ["shopee.vn", "s.shopee.vn", "shope.ee", "shorten.asia"])

def build_history_lookup(history: dict):
    yt_to_task = {}
    title_to_task = {}
    for tid, task in history.items():
        if not isinstance(task, dict):
            continue
        results = task.get("results", {})
        yt_val = results.get("YouTube") or results.get("youtube") or ""
        if yt_val and isinstance(yt_val, str) and "youtu" in yt_val:
            vid = yt_val.rstrip("/").split("/")[-1]
            yt_to_task[vid] = task
        
        t1 = (task.get("title") or "").strip().lower()
        if t1:
            title_to_task[t1] = task
        t2 = (task.get("params", {}).get("title") or "").strip().lower()
        if t2:
            title_to_task[t2] = task
            
    return yt_to_task, title_to_task

def get_products_for_video(vid: str, title: str, yt_to_task: dict, title_to_task: dict) -> List[tuple]:
    task = yt_to_task.get(vid)
    if not task:
        t_clean = title.strip().lower()
        for ht, tval in title_to_task.items():
            if ht in t_clean or t_clean in ht or (len(ht) > 15 and ht[:15] in t_clean):
                task = tval
                break
    
    if not task:
        return []

    params = task.get("params", {})
    prods = params.get("products") or task.get("products") or []
    if not prods:
        return []

    # Ưu tiên lấy link cho platform YouTube
    yt_prods = [p for p in prods if p.get("platform") == "youtube" and p.get("link")]
    if not yt_prods:
        yt_prods = [p for p in prods if p.get("link")]

    # Deduplicate theo link & tên
    seen = set()
    clean_prods = []
    for p in yt_prods:
        name = p.get("name") or "Sản phẩm"
        link = p.get("link") or p.get("link_goc") or ""
        u_clean = link.rstrip("/?#&").lower()
        if link and u_clean not in seen and ("shopee" in u_clean or "shorten.asia" in u_clean):
            seen.add(u_clean)
            clean_prods.append((name.strip(), link.strip()))

    return clean_prods

def build_new_description(old_desc: str, products: List[tuple]) -> str:
    desc_clean = (old_desc or "").strip()
    hashtag_match = re.search(r'(\n\s*#[^\n]+)+\s*$', desc_clean)
    if hashtag_match:
        body = desc_clean[:hashtag_match.start()].strip()
        tags = hashtag_match.group(0).strip()
    else:
        body = desc_clean.strip()
        tags = "#Shorts"

    link_items = [f"👉 {name}:\n{link}" for name, link in products]
    links_block = "\n\n".join(link_items)
    
    if body:
        new_desc = f"{body}\n\n🛒 MUA SẢN PHẨM CHÍNH HÃNG TẠI ĐÂY:\n\n{links_block}\n\n{tags}".strip()
    else:
        new_desc = f"🛒 MUA SẢN PHẨM CHÍNH HÃNG TẠI ĐÂY:\n\n{links_block}\n\n{tags}".strip()

    return new_desc

def main():
    print("=" * 70)
    print("🚀 BẮT ĐẦU CẬP NHẬT LINK AFFILIATE CHO 9 KÊNH YOUTUBE")
    print("=" * 70)

    brands, history = load_data()
    yt_to_task, title_to_task = build_history_lookup(history)

    overall_stats = {
        "channels_processed": 0,
        "total_missing_found": 0,
        "total_updated_success": 0,
        "total_failed": 0,
        "channels": {}
    }

    for bkey in TARGET_CHANNELS:
        if bkey not in brands:
            print(f"\n⚠️ Bỏ qua kênh '{bkey}' (không có trong brands.json)")
            continue
        
        bdata = brands[bkey]
        bname = bdata.get("name", bkey)
        yt_cfg = bdata.get("youtube", {})
        tok_file = yt_cfg.get("token_file")
        if not tok_file:
            print(f"\n⚠️ Bỏ qua {bname} (chưa cấu hình token_file)")
            continue

        full_tok = os.path.join(BASE_DIR, tok_file) if not os.path.isabs(tok_file) else tok_file
        if not os.path.exists(full_tok):
            print(f"\n❌ Không tìm thấy file token cho {bname}: {full_tok}")
            continue

        print(f"\n{'='*60}")
        print(f"🎬 KÊNH: {bname} (Key: {bkey})")
        print(f"{'='*60}")

        try:
            creds = Credentials.from_authorized_user_file(full_tok, [
                "https://www.googleapis.com/auth/youtube.upload",
                "https://www.googleapis.com/auth/youtube.force-ssl"
            ])
            if not creds.valid:
                if creds.expired and creds.refresh_token:
                    print(f"🔄 Đang làm mới access token cho {bname}...")
                    creds.refresh(Request())
                    with open(full_tok, "w", encoding="utf-8") as tf:
                        tf.write(creds.to_json())
            
            yt = build("youtube", "v3", credentials=creds)

            # Lấy uploads playlist ID
            ch_resp = yt.channels().list(part="contentDetails,snippet", mine=True).execute()
            if not ch_resp.get("items"):
                print(f"❌ Không tìm thấy thông tin kênh cho token {bname}")
                continue
            uploads_id = ch_resp["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]

            # Quét tối đa 30 video gần đây nhất
            pl_resp = yt.playlistItems().list(
                part="snippet",
                playlistId=uploads_id,
                maxResults=30
            ).execute()

            channel_stat = {
                "name": bname,
                "scanned": len(pl_resp.get("items", [])),
                "updated": [],
                "skipped_has_link": 0,
                "no_products_found": 0,
                "errors": []
            }

            for item in pl_resp.get("items", []):
                sn = item.get("snippet", {})
                vid = sn.get("resourceId", {}).get("videoId")
                title = sn.get("title", "")
                desc = sn.get("description", "")
                pub = sn.get("publishedAt", "")

                if not vid:
                    continue

                if has_aff_link(desc):
                    channel_stat["skipped_has_link"] += 1
                    continue

                # Video thiếu link -> Tìm product links
                overall_stats["total_missing_found"] += 1
                products = get_products_for_video(vid, title, yt_to_task, title_to_task)
                if not products:
                    print(f"  ⚠️ [Không tìm thấy link SP] {vid} | {title[:40]}...")
                    channel_stat["no_products_found"] += 1
                    continue

                # Format new description
                new_desc = build_new_description(desc, products)

                # Fetch full snippet to preserve categoryId, tags, title, etc.
                try:
                    time.sleep(0.4)
                    v_detail = yt.videos().list(part="snippet", id=vid).execute()
                    if not v_detail.get("items"):
                        print(f"  ❌ Không lấy được detail video {vid}")
                        channel_stat["errors"].append({"id": vid, "error": "No snippet"})
                        continue

                    full_snippet = v_detail["items"][0]["snippet"]
                    full_snippet["description"] = new_desc

                    time.sleep(0.4)
                    yt.videos().update(
                        part="snippet",
                        body={"id": vid, "snippet": full_snippet}
                    ).execute()

                    print(f"  ✅ [ĐÃ THÊM {len(products)} LINK] {vid} | {pub[:10]} | {title[:45]}...")
                    channel_stat["updated"].append({
                        "id": vid,
                        "title": title,
                        "publishedAt": pub,
                        "links_count": len(products),
                        "sample_link": products[0][1]
                    })
                    overall_stats["total_updated_success"] += 1

                except HttpError as he:
                    if "quotaExceeded" in str(he):
                        print(f"\n🚨 HẾT QUOTA YOUTUBE API TRONG NGÀY (403 quotaExceeded)!")
                        channel_stat["errors"].append({"id": vid, "error": "quotaExceeded"})
                        overall_stats["channels"][bkey] = channel_stat
                        # Lưu report và dừng
                        with open(REPORT_FILE, "w", encoding="utf-8") as rf:
                            json.dump(overall_stats, rf, ensure_ascii=False, indent=2)
                        return
                    else:
                        print(f"  ❌ Lỗi cập nhật {vid}: {he}")
                        channel_stat["errors"].append({"id": vid, "error": str(he)})
                        overall_stats["total_failed"] += 1
                except Exception as ex:
                    print(f"  ❌ Lỗi ngoại lệ {vid}: {ex}")
                    channel_stat["errors"].append({"id": vid, "error": str(ex)})
                    overall_stats["total_failed"] += 1

            overall_stats["channels"][bkey] = channel_stat
            overall_stats["channels_processed"] += 1

        except Exception as e:
            print(f"❌ Lỗi kênh {bname}: {e}")

    # Ghi báo cáo kết quả
    os.makedirs(os.path.dirname(REPORT_FILE), exist_ok=True)
    with open(REPORT_FILE, "w", encoding="utf-8") as rf:
        json.dump(overall_stats, rf, ensure_ascii=False, indent=2)

    print("\n" + "=" * 70)
    print("🎉 HOÀN THÀNH KIỂM TRA & CẬP NHẬT 9 KÊNH YOUTUBE!")
    print(f"📊 Tổng video thiếu link được tìm thấy: {overall_stats['total_missing_found']}")
    print(f"✅ Đã thêm link thành công: {overall_stats['total_updated_success']}")
    print(f"❌ Thất bại: {overall_stats['total_failed']}")
    print(f"📁 Báo cáo chi tiết đã lưu tại: {REPORT_FILE}")
    print("=" * 70)

if __name__ == "__main__":
    main()
