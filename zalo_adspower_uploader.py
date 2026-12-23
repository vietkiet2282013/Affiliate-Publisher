import os
import sys
import subprocess
import json
import random
from typing import Optional, Dict, Any, List

def record_zalo_post_history(brand_key: str, video_path: str, title: str, products: list, result_msg: str, schedule_time: Optional[str] = None):
    """Lưu lịch sử đăng Zalo Video vào file cấu hình độc lập để tra cứu."""
    import datetime
    post1_dir = os.path.dirname(os.path.abspath(__file__))
    hist_path = os.path.join(post1_dir, "POST", "config", "zalo_posted_history.json")
    d_dir = os.path.dirname(hist_path)
    if d_dir:
        os.makedirs(d_dir, exist_ok=True)
    history = {}
    if os.path.exists(hist_path):
        try:
            with open(hist_path, "r", encoding="utf-8") as f:
                history = json.load(f)
        except Exception:
            history = {}

    v_name = os.path.basename(video_path) if video_path else "video"
    b_key = brand_key or "unknown"
    key = f"{b_key}_{v_name}"
    
    prods_info = []
    for p in (products or []):
        prods_info.append({
            "title": p.get("title") or "",
            "link": p.get("zalo_link") or "",
            "image": p.get("image_path") or ""
        })

    history[key] = {
        "brand_key": b_key,
        "video_name": v_name,
        "video_path": video_path,
        "title": title or v_name,
        "posted_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "SCHEDULED" if schedule_time else "COMPLETED",
        "schedule_time": schedule_time or "",
        "result": result_msg,
        "products": prods_info
    }

    try:
        with open(hist_path, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"⚠️ Lỗi ghi zalo_posted_history.json: {e}")

# -*- coding: utf-8 -*-
"""
zalo_adspower_uploader.py
Hỗ trợ upload video, tự động tạo sản phẩm tiếp thị (nếu chưa có),
điền tiêu đề/mô tả và gắn nhãn sản phẩm lên Zalo Video Creator Center qua AdsPower (CDP).

Đặc biệt:
- Mở tab hoặc sử dụng tab Zalo Video đang có trong AdsPower.
- Tự động lấy link tiếp thị Zalo Video từ AffiliateBatchCustomLinks.csv và ảnh sản phẩm (product_1.jpg).
- Tự động thêm sản phẩm vào Trang sản phẩm (https://video.zalo.me/creator/trang-thong-tin) nếu chưa tồn tại.
- Tự động nạp file video, điền tiêu đề/mô tả vào khung biên tập Zalo Video.
- Tự động click Gắn nhãn -> Trang sản phẩm -> Chọn sản phẩm tương ứng.
- TUYỆT ĐỐI KHÔNG BẤM NÚT ĐĂNG VIDEO: Giữ nguyên tab Zalo Video để người dùng tự kiểm tra và ấn Đăng.
"""

import os
import re
import sys
import time
import json
import csv
import urllib.parse
import urllib.request
import requests
import asyncio
import base64
from typing import Dict, Any, Optional
import unicodedata

# ==============================================================================
# BẢNG ÁNH XẠ HASHTAG KÊNH CHUẨN ZALO VIDEO (100% KHÔNG DẤU, CHỮ THƯỜNG)
# ==============================================================================
CHANNEL_SLUG_MAP = {
    # 3 Kênh chỉ định:
    "noi_that_dung_that": "#noithatdungthat",
    "dung_roi_moi_noi": "#dungroimoinoi",
    "review_that_viec_that": "#reviewthatviecthat",
    "nói thật dùng thật": "#noithatdungthat",
    "dùng rồi mới nói": "#dungroimoinoi",
    "review thật việc thật": "#reviewthatviecthat",
    # Toàn bộ kênh khác trong hệ thống:
    "khua_nay_hay_an": "#khuanayhayan",
    "khứa này hay ăn": "#khuanayhayan",
    "boc_phot_my_pham": "#bocphotmypham",
    "bóc phốt mỹ phẩm": "#bocphotmypham",
    "tram_cong_nghe": "#tramcongnghe",
    "trạm công nghệ": "#tramcongnghe",
    "cham_cong_nghe": "#tramcongnghe",
    "khua_me_cong_nghe": "#khuamecongnghe",
    "khứa mê công nghệ": "#khuamecongnghe",
    "an_cung_khua": "#ancungkhua",
    "ăn cùng khứa": "#ancungkhua",
    "khua_nghien_nha": "#khuanghiennha",
    "khứa nghiện nhà": "#khuanghiennha",
    "khua_di_dau": "#khuadidau",
    "khứa đi đâu": "#khuadidau",
    "khua_me_xe": "#khuamexe",
    "khứa mê xe": "#khuamexe",
    "cham_da_tiet_kiem": "#chamdatietkiem",
    "chăm da tiết kiệm": "#chamdatietkiem",
    "kheo_tay_hay_lam": "#kheotayhaylam",
    "khéo tay hay làm": "#kheotayhaylam",
    "me_me_be_be": "#mememebe",
    "mẹ mẹ bé bé": "#mememebe",
    "goc_me_bim": "#gocmebim",
    "chuyen_nha_minh": "#chuyennhaminh",
    "review_do_gia_dung": "#reviewdogiadung",
    "meo_vat_cuoc_song": "#meovatcuocsong",
    "yeu_bep_nghien_nha": "#yeubepnghiennha",
    "an_ngon_mac_dep": "#anngonmacdep",
    "song_khoe_moi_ngay": "#songkhoemoingay",
    "setup_phong_xinh": "#setupphongxinh",
    "tu_do_mua_moi": "#tudomuamoi",
    "goc_tap_luyen": "#goctapluyen",
    "quan_ao_gia_hoi": "#quanaogiahoi",
    "yeu_da_hon_bo": "#yeudahonbo",
    "che_that_khen_that": "#chethatkhenthat",
    "do_choi_cho_be": "#dochoichobe",
    "chua_lanh_cai_chuong": "#chualanhcaichuong",
    "chữa lành cái chuồng": "#chualanhcaichuong",
    "dung_tin_quang_cao": "#dungtinquangcao",
    "đừng tin quảng cáo": "#dungtinquangcao",
    "hoc_cach_dep_trai": "#hoccachdeptrai",
    "cam_nang_me_bim": "#camnangmebim",
    "tiem_an_vat_la": "#tiemanvatla",
    "me_do_an_vat": "#medoanvat",
    "nghien_sap_xep": "#nghiensapxep",
    "tram_sac_tam_hon": "#tramsactamhon",
    "trạm sạc tâm hồn": "#tramsactamhon"
}

def to_clean_zalo_hashtag(text: str) -> str:
    """
    Chuyển đổi bất kỳ văn bản/cụm từ nào thành hashtag chuẩn Zalo Video:
    - Bỏ toàn bộ dấu tiếng Việt (đ/Đ -> d/D, bỏ dấu thanh sắc huyền hỏi ngã nặng)
    - Viết liền, chữ thường, không khoảng cách, không ký tự đặc biệt
    - Có tiền tố '#'
    """
    if not text:
        return ""
    s = str(text).strip()
    if s.startswith('#'):
        s = s[1:].strip()
    if not s:
        return ""
    s = s.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize('NFKD', s)
    s_no_acc = "".join([c for c in nfkd if not unicodedata.combining(c)])
    slug = re.sub(r'[^a-zA-Z0-9]', '', s_no_acc).lower()
    if len(slug) < 2:
        return ""
    return f"#{slug}"


if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

AFFILIATE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if AFFILIATE_ROOT not in sys.path:
    sys.path.insert(0, AFFILIATE_ROOT)

try:
    from post1.tiktok_adspower_uploader import get_adspower_cdp_port
except ImportError:
    try:
        from tiktok_adspower_uploader import get_adspower_cdp_port
    except Exception:
        get_adspower_cdp_port = None

try:
    import websockets
except ImportError:
    websockets = None


class CDPClient:
    """Lightweight direct CDP client over WebSocket."""
    def __init__(self, ws):
        self.ws = ws
        self._cur_id = 0

    async def call(self, method: str, params: Optional[dict] = None) -> dict:
        self._cur_id += 1
        req_id = self._cur_id
        payload = {"id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        await self.ws.send(json.dumps(payload))
        while True:
            resp_raw = await self.ws.recv()
            resp = json.loads(resp_raw)
            if resp.get("id") == req_id:
                if "error" in resp:
                    raise Exception(f"CDP Error in {method}: {resp['error']}")
                return resp.get("result", {})

    async def eval(self, expr: str, await_promise: bool = False) -> Any:
        res = await self.call("Runtime.evaluate", {
            "expression": expr,
            "returnByValue": True,
            "awaitPromise": await_promise
        })
        val = res.get("result", {})
        if val.get("subtype") == "error":
            raise Exception(f"JS Error: {val.get('description')}")
        return val.get("value")

    async def click_xy(self, x: float, y: float):
        req_id = int(time.time() * 1000) % 100000
        await self.ws.send(json.dumps({"id": req_id, "method": "Input.dispatchMouseEvent", "params": {"type": "mouseMoved", "x": x, "y": y}}))
        await self.ws.recv()
        await self.ws.send(json.dumps({"id": req_id + 1, "method": "Input.dispatchMouseEvent", "params": {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1}}))
        await self.ws.recv()
        await self.ws.send(json.dumps({"id": req_id + 2, "method": "Input.dispatchMouseEvent", "params": {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1}}))
        await self.ws.recv()

    async def human_type(self, text: str):
        """Gõ nội dung theo từng từ/cụm tự nhiên qua CDP Input.insertText để tránh bị Zalo đánh dấu bot."""
        if not text:
            return
        tokens = re.findall(r'\S+\s*|\n', text)
        if not tokens:
            tokens = [text]
        for tok in tokens:
            if tok == '\n':
                await self.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
                await self.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
            else:
                await self.call("Input.insertText", {"text": tok})
            await asyncio.sleep(random.uniform(0.035, 0.085))

    async def set_file(self, selector: str, file_paths: list, timeout: float = 12.0) -> bool:
        await self.call("DOM.enable")
        start = time.time()
        last_err = None
        while time.time() - start < timeout:
            try:
                doc = await self.call("DOM.getDocument", {"depth": -1, "pierce": True})
                root_id = doc.get("root", {}).get("nodeId", 0)
                if root_id:
                    q = await self.call("DOM.querySelector", {"nodeId": root_id, "selector": selector})
                    node_id = q.get("nodeId", 0)
                    if node_id:
                        await self.call("DOM.setFileInputFiles", {
                            "nodeId": node_id,
                            "files": file_paths if isinstance(file_paths, list) else [file_paths]
                        })
                        return True
            except Exception as e:
                last_err = e
            await asyncio.sleep(0.5)
        raise Exception(f"Node not found for selector: {selector} (sau {timeout}s: {last_err})")

    async def screenshot(self, path: str, quality: int = 80) -> str:
        res = await self.call("Page.captureScreenshot", {"format": "jpeg", "quality": quality})
        img_b64 = res.get("data")
        with open(path, "wb") as f:
            f.write(base64.b64decode(img_b64))
        return path


def get_or_create_page(cdp_port: int, url_substr: str, fallback_url: str) -> dict:
    """Tìm tab đã mở khớp url_substr, hoặc tạo tab mới."""
    try:
        pages = requests.get(f"http://127.0.0.1:{cdp_port}/json/list", timeout=3).json()
        for p in pages:
            if url_substr in p.get("url", "") and p.get("type") == "page":
                return p
    except Exception:
        pass
    created = requests.put(f"http://127.0.0.1:{cdp_port}/json/new?{fallback_url}", timeout=5).json()
    return created


def extract_product_metadata(video_path: str, cdp_port: Optional[int] = None) -> Dict[str, str]:
    """
    Trích xuất link affiliate Zalo Video, tên sản phẩm và ảnh sản phẩm
    từ thư mục chứa video (AffiliateBatchCustomLinks.csv hoặc product_1.jpg).
    """
    folder = os.path.dirname(os.path.abspath(video_path))
    zalo_link = ""
    raw_link = ""
    product_name = ""

    # 1. Tìm trong file CSV
    csv_candidates = [
        os.path.join(folder, "AffiliateBatchCustomLinks.csv"),
        os.path.join(folder, "link_zalo_video.csv")
    ]
    for cpath in csv_candidates:
        if os.path.exists(cpath):
            try:
                with open(cpath, "r", encoding="utf-8-sig", errors="replace") as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        sub1 = (row.get("Sub_id1") or row.get("sub_id1") or "").strip().lower()
                        if sub1 in ["zalovideo", "zalo_video", "zalo"]:
                            zalo_link = (row.get("Liên kết chuyển đổi") or row.get("Shortlink") or "").strip()
                            raw_link = (row.get("Liên kết gốc") or row.get("Original_link") or "").strip()
                            break
                        elif not zalo_link:
                            zalo_link = (row.get("Liên kết chuyển đổi") or "").strip()
                            raw_link = (row.get("Liên kết gốc") or "").strip()
                if zalo_link:
                    break
            except Exception:
                pass

    # 2. Trích xuất tên sản phẩm từ Shopee URL
    if raw_link and "shopee.vn" in raw_link:
        m = re.search(r"shopee\.vn/([^/?]+)-i\.", raw_link)
        if m:
            slug = m.group(1)
            decoded = urllib.parse.unquote(slug).replace("-", " ").strip()
            if decoded:
                product_name = decoded[:180]

    if not product_name:
        base_title = os.path.splitext(os.path.basename(video_path))[0]
        # Bỏ prefix dạng 012_
        base_title = re.sub(r"^\d+_", "", base_title).strip()
        product_name = base_title[:180]

    # 3. Tìm ảnh sản phẩm Shopee chính thức (loại bỏ hoàn toàn video frame & thumb)
    product_img = ""
    for fn in os.listdir(folder):
        fl = fn.lower()
        if fl.startswith("product_") and fl.endswith((".jpg", ".png", ".jpeg", ".webp")):
            if "frame" not in fl and "thumb" not in fl:
                product_img = os.path.join(folder, fn)
                break
    if not product_img:
        for fn in os.listdir(folder):
            fl = fn.lower()
            if fl in ["product.jpg", "product.png", "shopee_product_1.jpg"]:
                product_img = os.path.join(folder, fn)
                break

    # Nếu chưa có ảnh, tự động tải ảnh HD từ Shopee bằng shopee_image_helper đa tầng
    if not product_img and (raw_link or zalo_link):
        fetch_u = raw_link or zalo_link
        try:
            from shopee_image_helper import fetch_shopee_image_with_fallbacks
            res_dl = fetch_shopee_image_with_fallbacks(fetch_u, save_dir=folder, file_prefix="product_1", title_hint=product_name, cdp_port=cdp_port)
            if res_dl and res_dl.get("saved_path") and os.path.exists(res_dl["saved_path"]):
                product_img = res_dl["saved_path"]
        except Exception:
            pass

    return {
        "zalo_link": zalo_link,
        "raw_link": raw_link,
        "product_name": product_name,
        "product_img": product_img
    }


async def _async_upload_zalo_flow(
    cdp_port: int,
    video_path: str,
    title: str,
    caption: str,
    tags: list,
    log_func,
    brand_key: Optional[str] = None,
    auto_publish: bool = True,
    schedule_time: Optional[str] = None,
    products: Optional[list] = None
) -> Dict[str, Any]:
    """
    Thực thi toàn bộ luồng đăng Zalo Video qua CDP WebSocket:
    1. Quét link affiliate trong file CSV của folder chứa video đăng.
       (Nếu > 3 sản phẩm, chỉ lấy 3 sản phẩm đầu tiên).
    2. Vào Trang sản phẩm (trang-thong-tin) thêm sản phẩm vào Zalo Shop.
    3. Vào giao diện đăng video (creator/video), nạp video, chờ 100%, tắt AI, điền mô tả.
    4. Gắn nhãn dán sản phẩm (Trang sản phẩm) cho các sản phẩm đó.
    5. Nhấn 'Đăng video' hoàn tất!
    """
    def log(m):
        log_func(m)

    folder_path = os.path.dirname(os.path.abspath(video_path))
    if products is None:
        log(f"🔍 [Zalo Video] Đang quét link affiliate từ file CSV trong folder: {os.path.basename(folder_path)}...")
        all_products = extract_all_zalo_products(folder_path, video_path=video_path, cdp_port=cdp_port)
        if not all_products:
            single = extract_product_metadata(video_path, cdp_port=cdp_port)
            if single.get("zalo_link") and single.get("product_name"):
                all_products = [{
                    "index": 1,
                    "title": single["product_name"],
                    "zalo_link": single["zalo_link"],
                    "image_path": single.get("product_img", ""),
                    "orig_link": single.get("raw_link", ""),
                    "folder_path": folder_path,
                }]

        if len(all_products) > 3:
            products = all_products[:3]
            log(f"📌 [Zalo Video] Phát hiện {len(all_products)} sản phẩm. Quy định: CHỈ LẤY TỐI ĐA 3 SẢN PHẨM ĐẦU TIÊN!")
        else:
            products = all_products

    log(f"📦 [Sản phẩm Zalo Video] Sẽ thêm vào Shop & gắn nhãn {len(products)} sản phẩm:")
    for idx, p in enumerate(products, 1):
        if isinstance(p, dict) and not p.get("folder_path"):
            p["folder_path"] = folder_path
        log(f"  #{idx}: {p.get('title', '')[:45]}... | Link: {p.get('zalo_link', '')}")

    # ─────────────────────────────────────────────────────────────
    # BƯỚC 1: THÊM SẢN PHẨM VÀO TRANG SẢN PHẨM (trang-thong-tin)
    # ─────────────────────────────────────────────────────────────
    if products and len(products) > 0:
        log("🛒 [Bước 1: Trang sản phẩm] Đang vào Zalo Shop (https://video.zalo.me/creator/trang-thong-tin) để thêm sản phẩm...")
        try:
            sync_res = await _async_sync_zalo_shop(cdp_port, products, log_func=log)
        except Exception as e_sp:
            return {"success": False, "error": f"Lỗi đồng bộ Trang sản phẩm Zalo: {e_sp}"}

        if not sync_res or not sync_res.get("success") or sync_res.get("failed"):
            failed_names = ", ".join(sync_res.get("failed") or []) if isinstance(sync_res, dict) else "không xác định"
            err_detail = (sync_res or {}).get("error") or f"Không thêm được sản phẩm vào Trang sản phẩm Zalo ({failed_names}) — thiếu ảnh sản phẩm hoặc bị kẹt form!"
            log(f"  ❌ {err_detail}")
            return {"success": False, "error": err_detail}

        add_cnt = sync_res.get("count_added", 0)
        ex_cnt = sync_res.get("count_existing", 0)
        log(f"  ✅ Đã đồng bộ Zalo Shop: {add_cnt} sản phẩm mới, {ex_cnt} sản phẩm đã có sẵn.")

    # ─────────────────────────────────────────────────────────────
    # BƯỚC 2: MỞ GIAO DIỆN ĐĂNG VIDEO & TẢI VIDEO LÊN (creator/video)
    # ─────────────────────────────────────────────────────────────
    log("🎬 [Bước 2: Đăng video] Đang mở giao diện Đăng Video trên Zalo Video Creator...")
    tab_vid = get_or_create_page(cdp_port, "creator/video", "https://video.zalo.me/creator/video")
    ws_vid_url = tab_vid.get("webSocketDebuggerUrl")
    if not ws_vid_url:
        return {"success": False, "error": "Không lấy được WebSocket Debugger URL của tab Zalo Video!"}

    async with websockets.connect(ws_vid_url, max_size=20 * 1024 * 1024, ping_interval=None, ping_timeout=None) as ws:
        c_vid = CDPClient(ws)
        await asyncio.sleep(1.5)

        # 1. Luôn điều hướng sạch tới https://video.zalo.me/creator/video để reset hoàn toàn tab (tránh kẹt bản nháp/modal cũ)
        log("  🌐 Đang điều hướng sạch tới https://video.zalo.me/creator/video...")
        await c_vid.call("Page.navigate", {"url": "https://video.zalo.me/creator/video"})
        
        # Chờ trang tải hoàn tất và nút Đăng video xuất hiện (tối đa 15s)
        for _ in range(30):
            await asyncio.sleep(0.5)
            ready_st = await c_vid.eval("""
            (() => {
                const btn = Array.from(document.querySelectorAll('button')).find(b => (b.innerText||'').trim() === 'Đăng video');
                const hasTable = !!document.querySelector('table');
                return !!btn || hasTable;
            })()
            """)
            if ready_st:
                break
        await asyncio.sleep(0.5)

        cur_url = await c_vid.eval("window.location.href")
        if cur_url and ("/register" in cur_url or "id.zalo.me" in cur_url):
            return {"success": False, "error": "Chưa đăng nhập Zalo Video Creator hoặc phiên đăng nhập đã hết hạn! Vui lòng kiểm tra lại profile AdsPower."}

        # 2. Bấm nút '+ Đăng video' trên danh sách để mở Modal tải video
        log("  📤 Đang bấm '+ Đăng video' để mở khung nạp video...")
        await c_vid.eval("""
        (() => {
            const btn = Array.from(document.querySelectorAll('button')).find(b => (b.innerText||'').trim() === 'Đăng video');
            if (btn) btn.click();
        })()
        """)
        await asyncio.sleep(1.0)

        # 3. Nạp file video vào input trong modal qua CDP
        log(f"  📁 Đang nạp file video: {os.path.basename(video_path)}...")
        await c_vid.call("DOM.enable")
        doc = await c_vid.call("DOM.getDocument", {"depth": 1})
        root_id = doc["root"]["nodeId"]
        
        node = await c_vid.call("DOM.querySelector", {
            "nodeId": root_id,
            "selector": ".ant-modal input[type='file'], input[name='file'], input[type='file']"
        })
        if not node or not node.get("nodeId"):
            return {"success": False, "error": "Không tìm thấy thẻ input[type='file'] tải video trên Zalo!"}
            
        await c_vid.call("DOM.setFileInputFiles", {
            "nodeId": node["nodeId"],
            "files": [os.path.abspath(video_path)]
        })
        
        # Kích hoạt sự kiện input & change
        await c_vid.eval("""
        (() => {
            const inp = document.querySelector(".ant-modal input[type='file'], input[name='file'], input[type='file']");
            if (inp) {
                inp.dispatchEvent(new Event('input', { bubbles: true }));
                inp.dispatchEvent(new Event('change', { bubbles: true }));
            }
        })()
        """)

        # 4. Chờ video tải lên hoàn tất và Editor sẵn sàng
        log("  ⏳ Đang chờ video tải lên và hiển thị trên Zalo Video Creator...")
        upload_success = False
        sec = 0
        max_base_wait = 120
        max_upload_wait = 240
        while sec < max_upload_wait:
            await asyncio.sleep(1.0)
            sec += 1
            st = await c_vid.eval("""
            (() => {
                const txt = document.body.innerText;
                const v = document.querySelector('video');
                const editor = document.querySelector('.input-conteneditable, [contenteditable="true"]');
                const modal = document.querySelector('.ant-modal');
                const modalDisp = modal ? window.getComputedStyle(modal).display : 'none';
                const prog = document.querySelector('.ant-progress-text, .ant-progress-bg')?.innerText;
                const m = txt.match(/(?:Đang tải lên|Tải lên|Đang đăng tải|Đang xử lý)\s*(\d+)?%?/i);
                return {
                    duration: (v && !isNaN(v.duration)) ? v.duration : 0,
                    hasEditor: !!editor,
                    modalDisp: modalDisp,
                    prog: prog,
                    uploadTxt: m ? m[0] : null
                };
            })()
            """)
            if not isinstance(st, dict):
                st = {}

            prog_str = str(st.get("prog") or "").strip()
            upload_in_prog = bool(st.get("uploadTxt") or (prog_str and "100%" not in prog_str))
            is_still_uploading = bool(upload_in_prog or (st.get("modalDisp") not in (None, "none")))
            if st.get("uploadTxt") and sec % 8 == 0:
                log(f"    {st.get('uploadTxt')} (đã chờ {sec}s)...")

            if st.get("hasEditor") and st.get("duration", 0) > 0 and sec >= 3 and not upload_in_prog and (st.get("modalDisp") in (None, "none") or sec >= 15):
                upload_success = True
                dur = st.get("duration")
                mins = int(dur // 60)
                secs = int(dur % 60)
                log(f"    🎉 Video đã tải lên hoàn tất 100%! Thời lượng: {mins:02d}:{secs:02d}")

                # Đóng modal nạp file nếu vẫn còn hiển thị che phủ editor
                if st.get("modalDisp") != "none":
                    await c_vid.eval("document.querySelector('.ant-modal-close')?.click()")
                    await asyncio.sleep(0.5)
                break

            if sec >= max_base_wait and not is_still_uploading:
                break
        else:
            log("  ⚠️ Hết thời gian chờ thanh tiến trình, tiếp tục kiểm tra Editor...")
            # Cố gắng đóng modal nếu còn mở
            await c_vid.eval("document.querySelector('.ant-modal-close')?.click()")
            await asyncio.sleep(0.8)

        await asyncio.sleep(1.0)

        # 2. Đảm bảo 'Nội dung do AI tạo' LUÔN LUÔN LÀ OFF 100%
        ai_status = await c_vid.eval("""
        (() => {
            const sw = document.querySelector('.ant-switch');
            if (!sw) return 'no switch';
            const checked = sw.getAttribute('aria-checked');
            if (checked === 'true') {
                sw.click();
                return 'toggled to false';
            }
            return checked;
        })()
        """)
        log(f"  🛡️ Trạng thái 'Nội dung do AI tạo': OFF ({ai_status})")
        await asyncio.sleep(0.5)

        # 3. Xử lý Tiêu đề + Hashtags Zalo Video (TỐI ĐA ĐÚNG 4 HASHTAG, 100% KHÔNG DẤU)
        candidate_tags = []

        # Tag 1: Luôn là hashtag của Kênh (chuẩn không dấu: #noithatdungthat, #dungroimoinoi, #reviewthatviecthat...)
        channel_tag = ""
        if brand_key:
            bk_clean = str(brand_key).lower().strip()
            channel_tag = CHANNEL_SLUG_MAP.get(bk_clean) or to_clean_zalo_hashtag(bk_clean)

        if not channel_tag and video_path:
            v_lower = video_path.lower()
            for k, tag in CHANNEL_SLUG_MAP.items():
                if k in v_lower:
                    channel_tag = tag
                    break

        if not channel_tag and tags:
            first_t = str(tags[0]).lower().strip()
            if first_t in CHANNEL_SLUG_MAP:
                channel_tag = CHANNEL_SLUG_MAP[first_t]

        if channel_tag:
            candidate_tags.append(channel_tag)

        # Tag 2-4: Thu thập các hashtag sản phẩm (từ Gemini gen / tags / title / caption)
        raw_candidates = []
        if tags:
            raw_candidates.extend(tags)
        if title:
            raw_candidates.extend(re.findall(r'#[\w\u0080-\uffff]+', title))
        if caption:
            raw_candidates.extend(re.findall(r'#[\w\u0080-\uffff]+', caption))

        for raw in raw_candidates:
            if not raw:
                continue
            raw_str = str(raw).strip()
            # Bỏ qua nếu là tên kênh (đã có ở Tag 1)
            raw_lower = raw_str.lower().replace('#', '').strip()
            if raw_lower in CHANNEL_SLUG_MAP or (channel_tag and to_clean_zalo_hashtag(raw_str) == channel_tag):
                continue

            cleaned = to_clean_zalo_hashtag(raw_str)
            if not cleaned:
                continue
            if cleaned.lower() in [x.lower() for x in candidate_tags]:
                continue

            # Chống hashtag siêu dài (do dính nguyên chuỗi tên sản phẩm Shopee dài ngoằng 80-100 ký tự)
            if len(cleaned) > 23:
                s_norm = raw_str.replace('#', '').replace('đ', 'd').replace('Đ', 'D')
                nfkd = unicodedata.normalize('NFKD', s_norm)
                s_no_acc = ''.join([ch for ch in nfkd if not unicodedata.combining(ch)])
                words = re.findall(r'[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|\d|\W|$)|\d+', s_no_acc)
                if not words:
                    words = s_no_acc.split()
                stop_kw = {'chat', 'lieu', 'thep', 'carbon', 'toi', 'san', 'chiu', 'nhiet', 'cao', 'an', 'toan', 'mmhouse', 'chinh', 'hang', 'cao', 'cap', 'loai', 'tot', 'chiec', 'san', 'pham', 'va', 'cho', 'voi'}
                core_words = [w.lower() for w in words if len(w) > 1 and w.lower() not in stop_kw]
                if len(core_words) >= 2:
                    sub_tag = f"#{core_words[0]}{core_words[1]}"
                    if sub_tag not in [x.lower() for x in candidate_tags] and len(sub_tag) <= 22:
                        candidate_tags.append(sub_tag)
                continue

            candidate_tags.append(cleaned)

        # Fallback bổ sung nếu chưa đủ 4 tag
        fallbacks = ['#review', '#giadung', '#meovat', '#tienich']
        for fb in fallbacks:
            if len(candidate_tags) >= 4:
                break
            if fb not in [x.lower() for x in candidate_tags]:
                candidate_tags.append(fb)

        # Giới hạn ĐÚNG TỐI ĐA 4 HASHTAGS
        final_tags = candidate_tags[:4]

        # Làm sạch title (xóa triệt để mọi hashtag cũ kể cả có dấu hay không dấu để không bị lặp lại)
        clean_title = re.sub(r'#[\w\u0080-\uffff]+', '', title or '').strip()
        clean_title = re.sub(r'\s+', ' ', clean_title).strip()
        if not clean_title:
            clean_title = (title or '').strip()

        tag_part = ' '.join(final_tags)
        full_content = f"{clean_title} {tag_part}".strip() if tag_part else clean_title

        log(f"✍️ Đang điền nội dung mô tả video ({len(full_content)} ký tự, chế độ gõ tự nhiên)...")
        ed_pos = await c_vid.eval("""
        (() => {
            const el = document.querySelector('.input-conteneditable, [contenteditable="true"]');
            if (!el) return null;
            el.scrollIntoView({ behavior: 'instant', block: 'center' });
            el.focus();
            document.execCommand('selectAll', false, null);
            document.execCommand('delete', false, null);
            const r = el.getBoundingClientRect();
            return { x: r.x + Math.min(80, r.width / 2), y: r.y + Math.min(30, r.height / 2) };
        })()
        """)
        if ed_pos:
            await c_vid.click_xy(ed_pos["x"], ed_pos["y"])
            await asyncio.sleep(random.uniform(0.2, 0.4))
            await c_vid.human_type(full_content)
            await asyncio.sleep(0.4)
            fill_res = await c_vid.eval("""
            (() => {
                const el = document.querySelector('.input-conteneditable, [contenteditable="true"]');
                if (!el) return { success: false, textLen: 0 };
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
                return { success: (el.innerText || '').trim().length > 0, textLen: (el.innerText || '').trim().length };
            })()
            """)
        else:
            fill_res = "Editor not found"
        if not isinstance(fill_res, dict) or not fill_res.get("success"):
            fill_res = await c_vid.eval(f"""
            (() => {{
                const el = document.querySelector('.input-conteneditable, [contenteditable="true"]');
                if (!el) return 'Editor not found';
                el.focus();
                document.execCommand('selectAll', false, null);
                document.execCommand('delete', false, null);
                document.execCommand('insertText', false, {json.dumps(full_content)});
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                return {{ success: (el.innerText || '').trim().length > 0, textLen: (el.innerText || '').trim().length }};
            }})()
            """)
        log(f"  ✅ Đã điền xong mô tả: {fill_res}")
        await asyncio.sleep(1.0)

        # 4. Gắn nhãn dán sản phẩm vào video (gắn tối đa 3 sản phẩm)
        target_count = len(products)
        if target_count > 0:
            log(f"🏷️ [Gắn nhãn Zalo Video] Bắt đầu gắn {target_count} nhãn sản phẩm vào video...")

            # Kiểm tra xem đã có nhãn cũ chưa, nếu có thì xóa
            label_info = await c_vid.eval("""
            (() => {
                const els = Array.from(document.querySelectorAll('*'));
                const spLabel = els.find(e => e.innerText && e.innerText.trim().startsWith('Trang sản phẩm ('));
                if (!spLabel) return { has_label: false, count: 0 };
                const m = spLabel.innerText.match(/Trang sản phẩm \((\d+)\)/);
                return { has_label: true, count: m ? parseInt(m[1]) : 1 };
            })()
            """)

            if label_info.get("has_label"):
                log("  🔄 Đang xóa nhãn cũ để gắn chuẩn xác các sản phẩm mới...")
                await c_vid.eval("""
                (() => {
                    const del = document.querySelector('.anticon-delete');
                    if (del) del.click();
                })()
                """)
                await asyncio.sleep(0.8)
                await c_vid.eval("""
                (() => {
                    const btns = Array.from(document.querySelectorAll('.ant-popover button'));
                    const xoaBtn = btns.find(b => b.innerText.trim() === 'Xóa');
                    if (xoaBtn) xoaBtn.click();
                })()
                """)
                await asyncio.sleep(1.2)

            # B1: Lấy toạ độ nút + Thêm nhãn (a.ant-dropdown-trigger) & click mở dropdown
            pos_trigger = await c_vid.eval("""
            (() => {
                const a = document.querySelector('a.ant-dropdown-trigger') ||
                          Array.from(document.querySelectorAll('*')).find(e => (e.innerText||'').trim() === '+ Thêm nhãn' || (e.innerText||'').trim() === 'Thêm nhãn');
                if (!a) return null;
                a.scrollIntoView({ behavior: 'instant', block: 'center' });
                const r = a.getBoundingClientRect();
                return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
            })()
            """)

            if pos_trigger:
                await c_vid.click_xy(pos_trigger["x"], pos_trigger["y"])
                await asyncio.sleep(0.8)

                # B2: Click 'Trang sản phẩm' trong dropdown menu
                pos_sp = await c_vid.eval("""
                (() => {
                    const btns = Array.from(document.querySelectorAll('.ant-dropdown:not(.ant-dropdown-hidden) button, .ant-dropdown-menu button, .ant-dropdown-menu li, .ant-dropdown:not(.ant-dropdown-hidden) li')).filter(b => (b.innerText||'').trim() === 'Trang sản phẩm');
                    if (btns.length === 0) return null;
                    const b = btns[0];
                    const r = b.getBoundingClientRect();
                    return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
                })()
                """)
                if pos_sp:
                    await c_vid.click_xy(pos_sp["x"], pos_sp["y"])

                log("  👉 Đã mở popup 'Chọn nội dung trưng bày'...")
                await asyncio.sleep(2.0)

                target_titles = [p.get("title", "").strip() for p in products if p.get("title")]

                select_res = await c_vid.eval(f"""
                (() => {{
                    const modal = Array.from(document.querySelectorAll('.ant-modal')).find(m => m.offsetParent !== null && m.innerText.includes('Chọn nội dung trưng bày'));
                    if (!modal) return {{ error: 'modal not found' }};

                    const targetNames = {json.dumps(target_titles)};
                    const cbs = Array.from(modal.querySelectorAll('.ant-checkbox'));
                    if (cbs.length === 0) return {{ error: 'no checkboxes found' }};

                    const cards = cbs.map((cb, idx) => {{
                        let p = cb.closest('.cursor-pointer') || cb.parentElement.parentElement;
                        return {{
                            idx: idx,
                            cb: cb,
                            input: cb.querySelector('input') || cb,
                            text: p ? p.innerText.replace(/\s+/g, ' ').trim() : ''
                        }};
                    }});

                    // 1. Bỏ chọn tất cả checkbox đang được tích sẵn
                    let uncheckCount = 0;
                    cards.forEach(c => {{
                        const isChecked = c.cb.classList.contains('ant-checkbox-checked') || !!c.cb.querySelector('input:checked');
                        if (isChecked) {{
                            c.input.click();
                            uncheckCount++;
                        }}
                    }});

                    // Hàm chuẩn hóa chuỗi không dấu, chữ thường
                    function cleanStr(s) {{
                        if (!s) return '';
                        return s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9\s]/g, ' ').replace(/\s+/g, ' ').trim();
                    }}

                    // 2. Tìm đúng card khớp với từng sản phẩm của video này
                    const selectedIndices = new Set();
                    const matchedLog = [];

                    targetNames.forEach(tName => {{
                        if (!tName || selectedIndices.size >= 4) return;
                        const cleanT = cleanStr(tName);
                        const tWords = cleanT.split(' ').filter(w => w.length > 2);

                        let bestCard = null;
                        let bestScore = 0;

                        cards.forEach(c => {{
                            if (selectedIndices.has(c.idx) || !c.text) return;
                            const cleanC = cleanStr(c.text);

                            // So khớp chuỗi con trực tiếp
                            if (cleanC.includes(cleanT) || (cleanT.length > 15 && cleanC.includes(cleanT.slice(0, 25)))) {{
                                bestCard = c;
                                bestScore = 100;
                                return;
                            }}
                            if (cleanT.includes(cleanC) && cleanC.length > 15) {{
                                bestCard = c;
                                bestScore = 95;
                                return;
                            }}

                            // So khớp các từ khóa chính
                            if (tWords.length > 0) {{
                                const cWords = new Set(cleanC.split(' ').filter(w => w.length > 2));
                                let matchWords = 0;
                                tWords.forEach(w => {{
                                    if (cWords.has(w)) matchWords++;
                                }});
                                const ratio = matchWords / tWords.length;
                                if (matchWords >= 3 && ratio >= 0.5 && matchWords > bestScore) {{
                                    bestScore = matchWords;
                                    bestCard = c;
                                }}
                            }}
                        }});

                        if (bestCard) {{
                            selectedIndices.add(bestCard.idx);
                            matchedLog.push('Card #' + bestCard.idx + ': ' + bestCard.text.slice(0, 40));
                        }}
                    }});

                    // 3. Tích chọn duy nhất các card khớp chính xác (TUYỆT ĐỐI KHÔNG TÍCH FALLBACK)
                    cards.forEach(c => {{
                        if (selectedIndices.has(c.idx)) {{
                            const isChecked = c.cb.classList.contains('ant-checkbox-checked') || !!c.cb.querySelector('input:checked');
                            if (!isChecked) {{
                                c.input.click();
                            }}
                        }}
                    }});

                    return {{ success: true, count: selectedIndices.size, uncheckCount: uncheckCount, matched: matchedLog }};
                }})()
                """)
                if not isinstance(select_res, dict) or select_res.get("error") or int(select_res.get("count", 0)) <= 0:
                    err_sel = (select_res or {}).get("error") if isinstance(select_res, dict) else "không khớp sản phẩm"
                    await c_vid.eval("document.querySelector('.ant-modal-close')?.click()")
                    return {
                        "success": False,
                        "error": f"Không chọn được sản phẩm nào trong popup Zalo ({err_sel}) — dừng đăng để tránh video thiếu nhãn sản phẩm!"
                    }

                log(f"  👉 Đã tích chọn {select_res.get('count', 0)}/{target_count} sản phẩm chính xác: {select_res.get('matched')}")
                await asyncio.sleep(1.0)

                # Bấm nút 'Chọn' để áp dụng nhãn
                await c_vid.eval("""
                (() => {
                    const modal = Array.from(document.querySelectorAll('.ant-modal')).find(m => m.offsetParent !== null && m.innerText.includes('Chọn nội dung trưng bày'));
                    if (!modal) return;
                    const btn = Array.from(modal.querySelectorAll('button')).find(b => b.innerText.trim() === 'Chọn');
                    if (btn) btn.click();
                })()
                """)
                await asyncio.sleep(2.0)

                verify_label = await c_vid.eval("""
                (() => {
                    const els = Array.from(document.querySelectorAll('*'));
                    const spLabel = els.find(e => e.innerText && e.innerText.trim().startsWith('Trang sản phẩm ('));
                    if (!spLabel) return { has_label: false, count: 0 };
                    const m = spLabel.innerText.match(/Trang sản phẩm \((\d+)\)/);
                    return { has_label: true, count: m ? parseInt(m[1]) : 1 };
                })()
                """)
                attached_cnt = int(verify_label.get("count", 0)) if isinstance(verify_label, dict) else 0
                if attached_cnt <= 0:
                    return {
                        "success": False,
                        "error": f"Đã bấm Chọn nhưng không thấy nhãn 'Trang sản phẩm (...)' gắn lên video (0/{target_count})!"
                    }
                log(f"  🎉 Đã xác nhận gắn xong {attached_cnt}/{target_count} nhãn dán sản phẩm lên video!")
            else:
                return {
                    "success": False,
                    "error": "Không tìm thấy nút '+ Thêm nhãn' trên giao diện Zalo Video Creator!"
                }

        # ─────────────────────────────────────────────────────────────
        # BƯỚC 4.5: HẸN GIỜ ĐĂNG VIDEO (NẾU CÓ THAM SỐ schedule_time)
        # ─────────────────────────────────────────────────────────────
        if schedule_time:
            log(f"⏰ [Hẹn giờ Zalo Video] Đang thiết lập hẹn giờ đăng lúc: {schedule_time}...")
            st_clean = schedule_time.strip()
            parts = st_clean.split()
            if len(parts) >= 2:
                target_date = parts[0]
                time_parts = parts[1].split(':')
                target_hour = f"{int(time_parts[0]):02d}"
                target_minute = f"{int(time_parts[1]):02d}"
            else:
                target_date = ""
                target_hour = ""
                target_minute = ""

            if target_date and target_hour and target_minute:
                # 1. Click input datepicker để mở popup
                pos_picker = await c_vid.eval("""
                (() => {
                    const inp = document.querySelector('input[placeholder="Chọn thời điểm"]');
                    if (!inp) return null;
                    inp.scrollIntoView({ behavior: 'instant', block: 'center' });
                    const r = inp.getBoundingClientRect();
                    return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
                })()
                """)
                if pos_picker:
                    await c_vid.click_xy(pos_picker["x"], pos_picker["y"])
                    await asyncio.sleep(0.8)

                    # 2. Chọn ngày, giờ, phút và ấn OK
                    pick_res = await c_vid.eval(f"""
                    (() => {{
                        const dropdown = document.querySelector('.ant-picker-dropdown:not(.ant-picker-dropdown-hidden)');
                        if (!dropdown) return {{ error: 'Dropdown không mở' }};

                        // Tìm cell ngày
                        let targetCell = dropdown.querySelector(`td.ant-picker-cell[title="{target_date}"]`);
                        if (!targetCell) {{
                            for (let i = 0; i < 3; i++) {{
                                const nextBtn = dropdown.querySelector('button.ant-picker-header-next-btn') || dropdown.querySelector('.ant-picker-next-icon');
                                if (nextBtn) nextBtn.click();
                                targetCell = dropdown.querySelector(`td.ant-picker-cell[title="{target_date}"]`);
                                if (targetCell) break;
                            }}
                        }}
                        if (!targetCell) return {{ error: 'Không tìm thấy ngày: {target_date}' }};
                        const innerDate = targetCell.querySelector('.ant-picker-cell-inner') || targetCell;
                        innerDate.click();

                        // Chọn giờ & phút
                        const timeCols = Array.from(dropdown.querySelectorAll('ul.ant-picker-time-panel-column'));
                        if (timeCols.length >= 2) {{
                            const hourCol = timeCols[0];
                            const minCol = timeCols[1];

                            const hourLi = Array.from(hourCol.querySelectorAll('li')).find(li => li.innerText.trim() === "{target_hour}");
                            if (hourLi) {{
                                hourLi.scrollIntoView({{ block: 'nearest' }});
                                const innerH = hourLi.querySelector('.ant-picker-time-panel-cell-inner') || hourLi;
                                innerH.click();
                            }}

                            const minLi = Array.from(minCol.querySelectorAll('li')).find(li => li.innerText.trim() === "{target_minute}");
                            if (minLi) {{
                                minLi.scrollIntoView({{ block: 'nearest' }});
                                const innerM = minLi.querySelector('.ant-picker-time-panel-cell-inner') || minLi;
                                innerM.click();
                            }}
                        }}

                        // Click OK button
                        const okBtn = dropdown.querySelector('button.ant-btn-primary') ||
                                      Array.from(dropdown.querySelectorAll('button')).find(b => b.innerText.trim() === 'OK');
                        if (okBtn) {{
                            okBtn.click();
                        }}

                        return {{ success: true }};
                    }})()
                    """)
                    await asyncio.sleep(1.0)
                    sched_val = await c_vid.eval("""
                    (() => {
                        const inp = document.querySelector('input[placeholder="Chọn thời điểm"]');
                        return inp ? inp.value : '';
                    })()
                    """)
                    log(f"  📅 Đã chọn thời điểm hẹn giờ: {sched_val} (Target: {schedule_time})")

        # ─────────────────────────────────────────────────────────────
        # BƯỚC 5: GIỮ NGUYÊN TAB ĐỂ KIỂM TRA HOẶC NHẤN 'ĐĂNG VIDEO'
        # ─────────────────────────────────────────────────────────────
        if not auto_publish:
            log(f"🎉 [Hoàn tất chuẩn bị] Đã tải video, điền mô tả, tắt AI và gắn xong {target_count} nhãn dán sản phẩm!")
            log("⏸️ Theo yêu cầu, hệ thống GIỮ NGUYÊN tab Zalo Creator để bạn kiểm tra (TUYỆT ĐỐI KHÔNG ẤN ĐĂNG VIDEO)!")
            return {
                "success": True,
                "mode": "ready_to_publish",
                "message": f"Đã thêm vào Zalo Shop & gắn {target_count} nhãn sản phẩm thành công (chờ duyệt)! ",
                "products_count": target_count
            }

        log("🚀 Đang bấm 'Đăng video' trên Zalo Video Creator Center...")
        btn_pos = await c_vid.eval("""
        (() => {
            const btns = Array.from(document.querySelectorAll('button')).filter(b => (b.innerText||'').trim() === 'Đăng video');
            if (btns.length === 0) return null;
            const b = btns[btns.length - 1];
            b.scrollIntoView({ behavior: 'instant', block: 'center' });
            const r = b.getBoundingClientRect();
            return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
        })()
        """)
        if btn_pos:
            await c_vid.click_xy(btn_pos["x"], btn_pos["y"])
        else:
            await c_vid.eval("""
            (() => {
                const submitBtn = document.querySelector('button.bg-color-5.mt-6, button.ant-btn-primary.mt-6') || 
                                  Array.from(document.querySelectorAll('button')).find(b => (b.innerText||'').trim() === 'Đăng video');
                if (submitBtn) submitBtn.click();
            })()
            """)
        await asyncio.sleep(1.5)

        # Xác nhận modal nếu có
        await c_vid.eval("""
        (() => {
            const confirmBtn = Array.from(document.querySelectorAll('.ant-modal button')).find(b => {
                const t = (b.innerText || '').trim();
                return t === 'Xác nhận' || t === 'Đăng' || t === 'Đồng ý';
            });
            if (confirmBtn) confirmBtn.click();
        })()
        """)

        # Chờ điều hướng về bảng video list
        published = False
        for _ in range(35):
            await asyncio.sleep(1.0)
            res_st = await c_vid.eval("""
            (() => {
                const hasEditor = !!document.querySelector('.input-conteneditable, [contenteditable="true"]');
                const hasTable = !!document.querySelector('table tbody tr');
                const toast = document.querySelector('.ant-message, .ant-notification')?.innerText || '';
                return { hasEditor, hasTable, toast };
            })()
            """)
            if res_st.get("toast") and "thất bại" in res_st.get("toast").lower():
                log(f"  ❌ Zalo báo lỗi: {res_st.get('toast')}")
                break
            if not res_st.get("hasEditor") and res_st.get("hasTable"):
                await asyncio.sleep(3.5)
                row_st = await c_vid.eval("""
                (() => {
                    const rowTxt = (document.querySelector('table tbody tr:first-child')?.innerText || '').toLowerCase();
                    const toast = (document.querySelector('.ant-message, .ant-notification')?.innerText || '').toLowerCase();
                    return { rowTxt, toast };
                })()
                """) or {}
                if "thất bại" in str(row_st.get("toast") or "") or "đăng thất bại" in str(row_st.get("rowTxt") or ""):
                    err_z = row_st.get("toast") or row_st.get("rowTxt") or "Zalo báo đăng thất bại"
                    log(f"  ❌ Zalo báo đăng thất bại sau khi chuyển bảng: {err_z}")
                    return {"success": False, "error": f"Zalo Creator báo đăng thất bại: {err_z[:180]}"}
                published = True
                result_text = f"Đã hẹn giờ đăng video lúc {schedule_time} thành công!" if schedule_time else "Đã đăng video thành công!"
                record_zalo_post_history(brand_key, video_path, title, products, result_text, schedule_time=schedule_time)
                log(f"  🎉 {result_text.upper()} VỀ BẢNG VIDEO ZALO CREATOR!")
                break

        if not published:
            return {
                "success": False,
                "error": "Zalo Creator chưa xác nhận đăng video thành công sau 35 giây"
            }

        mode_val = "scheduled" if schedule_time else "published"
        msg_val = f"Đã thêm vào Zalo Shop & hẹn giờ video lúc {schedule_time} với {target_count} nhãn sản phẩm thành công!" if schedule_time else f"Đã thêm vào Zalo Shop & đăng video với {target_count} nhãn sản phẩm thành công!"
        return {
            "success": True,
            "mode": mode_val,
            "message": msg_val,
            "products_count": target_count,
            "schedule_time": schedule_time or ""
        }


CHANNEL_NATIVE_BROWSERS = {
    "review_that_viec_that": "Google Chrome",
    "noi_that_dung_that": "Firefox",
    "dung_roi_moi_noi": "Microsoft Edge"
}

class NativeZaloBrowserClient:
    def __init__(self, browser_name: str, url_substr: str = "video.zalo.me"):
        self.browser_name = browser_name
        self.url_substr = url_substr
        self._m = None
        if self.browser_name == "Firefox":
            self._ensure_firefox_marionette()

    def _ensure_firefox_marionette(self):
        """Đảm bảo kết nối Marionette tới Firefox trên port 2828."""
        try:
            from marionette_driver.marionette import Marionette
            m = Marionette('127.0.0.1', port=2828)
            m.start_session()
            m.set_context(m.CONTEXT_CONTENT)
            self._m = m
            return
        except Exception:
            pass

        try:
            subprocess.run(["pkill", "-9", "-f", "firefox"], check=False)
            time.sleep(1)
            env = os.environ.copy()
            env["MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"] = "1"
            subprocess.Popen([
                "/Applications/Firefox.app/Contents/MacOS/firefox",
                "-marionette",
                "--remote-debugging-port", "9222",
                "--remote-allow-system-access"
            ], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(3)
            from marionette_driver.marionette import Marionette
            m = Marionette('127.0.0.1', port=2828)
            m.start_session()
            m.set_context(m.CONTEXT_CONTENT)
            self._m = m
        except Exception as e:
            print(f"⚠️ Không thể kết nối Firefox Marionette: {e}")

    def get_url(self) -> str:
        """Lấy URL của tab Zalo hiện tại mà không cần gọi JavaScript."""
        if self.browser_name == "Firefox":
            try:
                if not self._m:
                    self._ensure_firefox_marionette()
                return self._m.get_url() or ""
            except Exception:
                return ""

        script = f'''
        tell application "{self.browser_name}"
            set matchedUrl to ""
            repeat with w in windows
                repeat with t in tabs of w
                    if (URL of t) contains "{self.url_substr}" then
                        set matchedUrl to URL of t
                        exit repeat
                    end if
                end repeat
                if matchedUrl is not "" then exit repeat
            end repeat
            return matchedUrl
        end tell
        '''
        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=5)
            return res.stdout.strip()
        except Exception:
            return ""

    def navigate(self, url: str) -> bool:
        """Điều hướng tab Zalo sang URL mới (không timeout)."""
        if self.browser_name == "Firefox":
            try:
                if not self._m:
                    self._ensure_firefox_marionette()
                current = self._m.get_url() or ""
                if url.rstrip('/') in current or current.rstrip('/') in url:
                    return True
                self._m.navigate(url)
                time.sleep(1.5)
                return True
            except Exception:
                return False

        current = self.get_url()
        # Nếu đã ở đúng trang rồi thì không reload lại để tránh làm mới lại DOM/WebKit
        if current and (url.rstrip('/') in current or current.rstrip('/') in url):
            return True

        if not current:
            # Chưa có cửa sổ/tab nào, mở mới
            script_open = f'''
            tell application "{self.browser_name}"
                open location "{url}"
            end tell
            '''
            try:
                subprocess.run(["osascript", "-e", script_open], capture_output=True, text=True, timeout=10)
                time.sleep(2.5)
                return True
            except Exception:
                return False

        if self.browser_name == "Safari":
            script = f'''
            tell application "Safari"
                repeat with w in windows
                    repeat with t in tabs of w
                        if (URL of t) contains "{self.url_substr}" then
                            set URL of t to "{url}"
                            return "ok"
                        end if
                    end repeat
                end repeat
            end tell
            '''
        else:
            script = f'''
            tell application "{self.browser_name}"
                repeat with w in windows
                    repeat with t in tabs of w
                        if (URL of t) contains "{self.url_substr}" then
                            set URL of t to "{url}"
                            return "ok"
                        end if
                    end repeat
                end repeat
            end tell
            '''
        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
            time.sleep(1.8)
            return res.stdout.strip() == "ok"
        except Exception:
            return False

    def eval(self, js_code: str) -> str:
        """Thực thi JavaScript ngầm trên tab Zalo mà KHÔNG BAO GIỜ gọi activate hay chiếm màn hình."""
        if self.browser_name == "Firefox":
            try:
                if not self._m:
                    self._ensure_firefox_marionette()
                js_to_run = js_code.strip()
                if not js_to_run.startswith("return"):
                    js_to_run = f"return ({js_to_run});"
                try:
                    res = self._m.execute_script(js_to_run)
                except Exception:
                    res = self._m.execute_script(js_code.strip())
                if res is None:
                    return ""
                if isinstance(res, bool):
                    return "true" if res else "false"
                if isinstance(res, (dict, list)):
                    return json.dumps(res, ensure_ascii=False)
                return str(res)
            except Exception as e:
                return f"ERR: {e}"

        clean_js = js_code.strip()
        escaped_js = clean_js.replace("\\", "\\\\").replace('"', '\\"')
        
        if self.browser_name == "Safari":
            script = f'''
            tell application "Safari"
                repeat with w in windows
                    repeat with t in tabs of w
                        if URL of t contains "{self.url_substr}" then
                            return do JavaScript "{escaped_js}" in t
                        end if
                    end repeat
                end repeat
            end tell
            '''
        else: # Google Chrome or Microsoft Edge
            script = f'''
            tell application "{self.browser_name}"
                repeat with w in windows
                    repeat with t in tabs of w
                        if URL of t contains "{self.url_substr}" then
                            return execute t javascript "{escaped_js}"
                        end if
                    end repeat
                end repeat
            end tell
            '''
        
        try:
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=15)
            return res.stdout.strip()
        except Exception as e:
            return f"ERR: {e}"

    def upload_file_flash(self, video_path: str, log_cb=print) -> bool:
        """Nạp file video siêu tốc và phục hồi ngay lập tức cửa sổ đang làm việc của người dùng."""
        abs_path = os.path.abspath(video_path)
        if not os.path.exists(abs_path):
            log_cb(f"❌ File không tồn tại: {abs_path}")
            return False

        if self.browser_name == "Firefox":
            log_cb("  📤 Đang nạp video trực tiếp vào Firefox (chạy ngầm 100%)...")
            try:
                if not self._m:
                    self._ensure_firefox_marionette()
                self._m.execute_script('''
                    const b = Array.from(document.querySelectorAll("button")).find(x => (x.innerText||"").trim() === "Đăng video" && x.offsetWidth > 0);
                    if (b) b.click();
                ''')
                time.sleep(1.0)
                self._m.execute_script('''
                    const inp = document.querySelector('input[type="file"]');
                    if (inp) {
                        inp.style.display = 'block';
                        inp.style.visibility = 'visible';
                        inp.style.opacity = '1';
                        inp.style.width = '100px';
                        inp.style.height = '100px';
                    }
                ''')
                time.sleep(0.5)
                inp = self._m.find_element('css selector', 'input[type="file"]')
                inp.send_keys(abs_path)
                log_cb("  ⚡ Đã nạp file video trực tiếp vào Firefox (không popup, không chiếm màn hình)!")
                return True
            except Exception as e:
                log_cb(f"  ❌ Lỗi nạp video Firefox: {e}")
                return False

        # Đưa đường dẫn vào clipboard
        subprocess.run(["pbcopy"], input=abs_path.encode("utf-8"))

        # Bước 1: Mở modal tải video hoàn toàn ngầm nếu chưa mở
        log_cb(f"  📤 Đang mở khung nạp video trên {self.browser_name} (chạy ngầm)...")
        self.eval("""
        (() => {
            const chonBtn = Array.from(document.querySelectorAll("button")).find(b => (b.innerText||"").trim() === "Chọn video" && b.offsetWidth > 0);
            if (chonBtn) return "already_open";
            const b = Array.from(document.querySelectorAll("button")).find(x => (x.innerText||"").trim() === "Đăng video" && x.offsetWidth > 0);
            if (b) {
                b.click();
                return "clicked";
            }
            return "not_found";
        })()
        """)
        time.sleep(1.2)

        # Bước 2: Kích hoạt file picker bằng cách focus nút 'Chọn video'
        log_cb(f"  🎯 Đang focus nút 'Chọn video' trên {self.browser_name}...")
        focus_ok = False
        for _ in range(10):
            res_focus = self.eval("""
            (() => {
                const btn = Array.from(document.querySelectorAll("button")).find(b => (b.innerText||"").trim() === "Chọn video" && b.offsetWidth > 0);
                if (btn) {
                    btn.focus();
                    return true;
                }
                return false;
            })()
            """)
            if res_focus == "true":
                focus_ok = True
                break
            time.sleep(0.4)

        if not focus_ok:
            log_cb(f"  ⚠️ Không tìm thấy nút 'Chọn video' hiển thị trên {self.browser_name}!")
            return False

        time.sleep(0.5)

        # Bước 3: Nạp đường dẫn và phục hồi ngay lập tức ứng dụng người dùng đang dùng
        script_paste = f'''
        tell application "System Events"
            set prevApp to name of first process whose frontmost is true
        end tell

        tell application "{self.browser_name}" to activate
        delay 0.3
        tell application "System Events"
            tell process "{self.browser_name}"
                key code 49 -- Space để click nút Chọn video đã được focus
                delay 0.8
                keystroke "g" using {{command down, shift down}}
                delay 0.5
                keystroke "v" using {{command down}}
                delay 0.5
                key code 36 -- Return vào folder
                delay 0.6
                key code 36 -- Return chọn file
            end tell
        end tell

        -- Phục hồi lại ngay ứng dụng đang làm việc của người dùng
        try
            tell application prevApp to activate
        end try
        '''
        subprocess.run(["osascript", "-e", script_paste], timeout=12)
        log_cb("  ⚡ Đã truyền file video và giữ nguyên màn hình làm việc của bạn!")
        return True


def sync_zalo_shop_native(client: NativeZaloBrowserClient, products: list, log_cb=print) -> bool:
    """Đồng bộ sản phẩm vào Trang sản phẩm (Zalo Shop) hoàn toàn ngầm qua Native Client trước khi nạp video."""
    if not products:
        return True

    log_cb(f"🛒 [Bước 1: Trang sản phẩm] Đang vào Zalo Shop (https://video.zalo.me/creator/trang-thong-tin) để kiểm tra {len(products)} sản phẩm...")
    client.navigate("https://video.zalo.me/creator/trang-thong-tin")

    # Chờ trang tải hoàn tất
    for _ in range(25):
        time.sleep(0.6)
        ready = client.eval("!!document.querySelector('button, table, .ant-table')")
        if ready == "true":
            break
    time.sleep(1.0)

    for prod in products:
        p_name = (prod.get("title") or "").strip()
        z_link = (prod.get("zalo_link") or "").strip()
        p_img = prod.get("image_path") or ""
        orig_u = prod.get("orig_link") or ""
        p_dir = prod.get("folder_path") or AFFILIATE_ROOT
        p_idx = prod.get("index", 1)
        if not z_link:
            continue
        if not p_name:
            p_name = f"Sản phẩm {p_idx}"

        # Kiểm tra sản phẩm đã có trong bảng chưa
        check_js = f"""
        (() => {{
            function cleanStr(s) {{
                if (!s) return '';
                return s.normalize('NFD').replace(/[\\u0300-\\u036f]/g, '').toLowerCase().replace(/[^a-z0-9\\s]/g, ' ').replace(/\\s+/g, ' ').trim();
            }}
            const cleanT = cleanStr({json.dumps(p_name)});
            const tWords = cleanT.split(' ').filter(w => w.length > 2);
            const rows = Array.from(document.querySelectorAll('tr, .ant-table-row, table tbody tr'));
            return rows.some(r => {{
                const cleanR = cleanStr(r.innerText || '');
                if (cleanR.includes(cleanT) || (cleanT.length > 20 && cleanR.includes(cleanT.slice(0, 30)))) return true;
                if (tWords.length >= 3) {{
                    const rWords = new Set(cleanR.split(' ').filter(w => w.length > 2));
                    let m = 0;
                    tWords.forEach(w => {{ if (rWords.has(w)) m++; }});
                    if (m >= 4 && (m / tWords.length) >= 0.75) return true;
                }}
                return false;
            }});
        }})()
        """
        exists = client.eval(check_js)
        if exists == "true":
            log_cb(f"  ✅ Sản phẩm '{p_name[:35]}...' đã có sẵn trên Zalo Shop!")
            continue

        if not p_img or not os.path.exists(p_img) or os.path.getsize(p_img) < 3000:
            log_cb(f"  📸 Thiếu ảnh local cho '{p_name[:35]}...', đang thử tải từ Shopee...")
            try:
                from shopee_image_helper import fetch_shopee_image_with_fallbacks
                dl_res = fetch_shopee_image_with_fallbacks(
                    orig_u or z_link,
                    save_dir=p_dir,
                    file_prefix=f"product_{p_idx}",
                    title_hint=p_name,
                )
                if dl_res and dl_res.get("saved_path") and os.path.exists(dl_res["saved_path"]):
                    p_img = dl_res["saved_path"]
                    prod["image_path"] = p_img
                    log_cb(f"  ✅ Đã tải được ảnh sản phẩm Shopee: {os.path.basename(p_img)}")
            except Exception as _e_dl:
                log_cb(f"  ⚠️ Lỗi tải ảnh Shopee dự phòng: {_e_dl}")

        if not p_img or not os.path.exists(p_img) or os.path.getsize(p_img) < 3000:
            log_cb(f"  ❌ Không có ảnh sản phẩm cho '{p_name[:35]}...' -> Không thể tạo mới trên Trang sản phẩm Zalo!")
            return False

        log_cb(f"  ➕ Đang thêm sản phẩm mới vào Zalo Shop: '{p_name[:35]}...'")
        btn_ok = client.eval("""
        (() => {
            const btn = Array.from(document.querySelectorAll('button')).find(b => (b.innerText||'').includes('Thêm mới'));
            if (btn) { btn.click(); return "ok"; }
            return "";
        })()
        """)
        if btn_ok != "ok":
            log_cb(f"  ❌ Không tìm thấy nút 'Thêm mới' trên Zalo Shop cho '{p_name[:30]}'!")
            return False
        time.sleep(1.2)

        # Nạp ảnh qua base64 DataTransfer ngầm 100% không cần popup hệ thống
        img_ok = False
        try:
            with open(p_img, "rb") as f_img:
                b64_img = base64.b64encode(f_img.read()).decode("utf-8")
            img_js = f"""
            (() => {{
                const b64 = "{b64_img}";
                const byteChars = atob(b64);
                const byteNums = new Array(byteChars.length);
                for (let i = 0; i < byteChars.length; i++) {{
                    byteNums[i] = byteChars.charCodeAt(i);
                }}
                const byteArray = new Uint8Array(byteNums);
                const blob = new Blob([byteArray], {{ type: "image/jpeg" }});
                const file = new File([blob], "product_1.jpg", {{ type: "image/jpeg" }});
                const inp = document.querySelector(".ant-modal input[type='file']");
                if (inp) {{
                    const dt = new DataTransfer();
                    dt.items.add(file);
                    inp.files = dt.files;
                    inp.dispatchEvent(new Event("change", {{ bubbles: true }}));
                    inp.dispatchEvent(new Event("input", {{ bubbles: true }}));
                    return "ok";
                }}
                return "";
            }})()
            """
            img_res = client.eval(img_js)
            img_ok = (img_res == "ok" or img_res is True)
            time.sleep(1.2)
        except Exception as _e_img:
            log_cb(f"  ❌ Lỗi nạp ảnh: {_e_img}")

        if not img_ok:
            client.eval("document.querySelector('.ant-modal-close')?.click()")
            log_cb(f"  ❌ Không nạp được ảnh vào modal Zalo Shop cho '{p_name[:35]}...'!")
            return False

        # Điền tên (giới hạn <= 80 ký tự tránh vượt maxLength Zalo) và chọn radio ngoài nền tảng trước
        safe_p_name = (p_name or "").strip()[:80]
        fill_step1_js = f"""
        (() => {{
            function setInput(el, val) {{
                if (!el) return false;
                const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                setter.call(el, val);
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                return true;
            }}
            const modal = Array.from(document.querySelectorAll('.ant-modal')).find(m => window.getComputedStyle(m).display !== 'none' && m.offsetParent !== null);
            if (!modal) return false;
            setInput(modal.querySelector('input[name="name"]'), {json.dumps(safe_p_name)});
            const radios = Array.from(modal.querySelectorAll('.ant-radio-wrapper'));
            const outRadio = radios.find(r => (r.innerText || '').includes('ngoài nền tảng'));
            if (outRadio && !outRadio.classList.contains('ant-radio-wrapper-checked')) {{
                outRadio.click();
            }}
            return true;
        }})()
        """
        client.eval(fill_step1_js)
        time.sleep(0.5)

        # Điền link sản phẩm sau khi radio đã render xong input[name="link"]
        fill_step2_js = f"""
        (() => {{
            function setInput(el, val) {{
                if (!el) return false;
                const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                setter.call(el, val);
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                return true;
            }}
            const modal = Array.from(document.querySelectorAll('.ant-modal')).find(m => window.getComputedStyle(m).display !== 'none' && m.offsetParent !== null);
            if (!modal) return false;
            setInput(modal.querySelector('input[name="link"]'), {json.dumps(z_link)});
            return true;
        }})()
        """
        client.eval(fill_step2_js)
        time.sleep(0.5)

        # Bấm Hoàn tất trên đúng modal đang hiển thị + tự bấm lại nếu ảnh vừa mới tải xong
        click_done_js = """
        (() => {
            const modals = Array.from(document.querySelectorAll('.ant-modal')).filter(m => window.getComputedStyle(m).display !== 'none' && m.offsetParent !== null);
            const modal = modals.find(m => (m.innerText || '').includes('Thông tin cơ bản')) || modals[0];
            if (!modal) return "no_modal";
            const btn = Array.from(modal.querySelectorAll('button')).find(b => (b.innerText || '').includes('Hoàn tất'));
            if (!btn) return "no_btn";
            if (btn.disabled || btn.classList.contains('ant-btn-loading')) return "loading";
            btn.click();
            return "clicked";
        })()
        """
        client.eval(click_done_js)

        saved_ok = False
        modal_err = ""
        for step_i in range(16):
            time.sleep(1.0)
            st_raw = client.eval("""
            JSON.stringify((() => {
                const modals = Array.from(document.querySelectorAll('.ant-modal')).filter(m => window.getComputedStyle(m).display !== 'none' && m.offsetParent !== null);
                const mainModal = modals.find(m => (m.innerText || '').includes('Thông tin cơ bản')) || modals[0];
                const errEl = document.querySelector('.ant-form-item-explain-error, .ant-message-error');
                const errTxt = errEl ? (errEl.innerText || '').trim() : '';
                return { modalOpen: !!mainModal, errTxt };
            })())
            """)
            try:
                st_save = json.loads(st_raw) if st_raw and str(st_raw).startswith("{") else {}
            except Exception:
                st_save = {}
            if st_save.get("errTxt"):
                modal_err = st_save["errTxt"]
            if st_save and not st_save.get("modalOpen"):
                saved_ok = True
                break
            # Nếu sau 2s, 5s, 8s modal vẫn mở và chưa có lỗi validate -> bấm lại Hoàn tất (phòng lúc đầu ảnh đang upload)
            if step_i in (2, 5, 8) and not modal_err:
                client.eval(click_done_js)

        if not saved_ok:
            # Đóng gọn modal + bấm 'Đóng' nếu hiện popup 'Xác nhận đóng' để không kẹt các sản phẩm sau
            client.eval("""
            (() => {
                const modals = Array.from(document.querySelectorAll('.ant-modal')).filter(m => window.getComputedStyle(m).display !== 'none' && m.offsetParent !== null);
                const topModal = modals[modals.length - 1];
                if (topModal) topModal.querySelector('.ant-modal-close')?.click();
            })()
            """)
            time.sleep(0.5)
            client.eval("""
            (() => {
                const confirmBtn = Array.from(document.querySelectorAll('.ant-modal button')).find(b => (b.innerText || '').trim() === 'Đóng');
                if (confirmBtn) confirmBtn.click();
            })()
            """)
            log_cb(f"  ❌ Thêm sản phẩm '{p_name[:35]}...' bị khựng/lỗi trên Trang sản phẩm Zalo: {modal_err or 'Modal không đóng sau 16s'}")
            return False

        log_cb(f"  🎉 Đã lưu sản phẩm '{p_name[:35]}...' vào Trang sản phẩm Zalo!")

    # Quay về trang creator/video để đăng video
    log_cb("🎬 [Bước 2: Đăng video] Đang quay lại https://video.zalo.me/creator/video để đăng video...")
    client.navigate("https://video.zalo.me/creator/video")
    for _ in range(25):
        time.sleep(0.5)
        ready = client.eval("!!document.querySelector('button')")
        if ready == "true":
            break
    time.sleep(1.0)
    return True


def upload_zalo_native_browser(
    video_path: str,
    title: str = "",
    caption: str = "",
    tags: list = None,
    brand_key: Optional[str] = None,
    browser_name: str = "Google Chrome",
    log_cb=None,
    auto_publish: bool = True,
    schedule_time: Optional[str] = None,
    products: Optional[list] = None
) -> Dict[str, Any]:
    def log(msg):
        if log_cb:
            log_cb(msg)
        else:
            print(msg)

    if sys.platform != "darwin":
        return {
            "success": False,
            "error": "Chế độ Zalo Native Browser hiện chỉ hỗ trợ macOS; trên Windows vui lòng dùng chế độ AdsPower."
        }

    log(f"🚀 [Zalo Video Native] Bắt đầu tự động hóa ngầm trên trình duyệt '{browser_name}' cho kênh '{brand_key}'...")
    client = NativeZaloBrowserClient(browser_name)

    # Kiểm tra xem Zalo tab có đang mở không
    cur_title = client.eval("document.title")
    if not cur_title or "zalo" not in cur_title.lower():
        log(f"⚠️ Chưa thấy tab Zalo Video Creator trên {browser_name}, đang mở ngầm...")
        subprocess.run(["open", "-g", "-a", browser_name, "https://video.zalo.me/creator/video"])
        for _ in range(15):
            time.sleep(1)
            if "zalo" in (client.eval("document.title") or "").lower():
                break

    # Lấy danh sách sản phẩm
    folder_path = os.path.dirname(os.path.abspath(video_path))
    if products is None:
        all_products = extract_all_zalo_products(folder_path, video_path=video_path)
        if not all_products:
            single = extract_product_metadata(video_path)
            if single.get("zalo_link") and single.get("product_name"):
                all_products = [{
                    "index": 1,
                    "title": single["product_name"],
                    "zalo_link": single["zalo_link"],
                    "image_path": single.get("product_img", ""),
                    "orig_link": single.get("raw_link", ""),
                    "folder_path": folder_path,
                }]
        products = all_products[:3] if len(all_products) > 3 else all_products

    for _p in (products or []):
        if isinstance(_p, dict) and not _p.get("folder_path"):
            _p["folder_path"] = folder_path

    target_count = len(products)
    log(f"📦 [Sản phẩm Zalo] Có {target_count} sản phẩm cho video này.")

    # 1. BƯỚC 1: ĐỒNG BỘ SẢN PHẨM VÀO TRANG SẢN PHẨM TRƯỚC TIÊN
    if products and len(products) > 0:
        try:
            sync_ok = sync_zalo_shop_native(client, products, log_cb=log)
        except Exception as _e_sync:
            return {"success": False, "error": f"Lỗi đồng bộ Trang sản phẩm: {_e_sync}"}
        if not sync_ok:
            return {
                "success": False,
                "error": "Không thêm được sản phẩm vào Trang sản phẩm Zalo (thiếu ảnh sản phẩm hoặc lỗi lưu form)."
            }

    # Đảm bảo ở trang https://video.zalo.me/creator/video
    cur_href = client.eval("window.location.href")
    if "creator/video" not in (cur_href or ""):
        client.navigate("https://video.zalo.me/creator/video")
        for _ in range(25):
            time.sleep(0.5)
            if "creator/video" in (client.eval("window.location.href") or ""):
                break
    time.sleep(1.0)

    # 2. Upload video file qua upload_file_flash
    ok = client.upload_file_flash(video_path, log_cb=log)
    if not ok:
        return {"success": False, "error": "Không thể nạp file video"}

    # 3. Chờ video upload hoàn tất
    log("⏳ Đang chờ video tải lên và hoàn tất xử lý (chạy ngầm)...")
    upload_done = False
    for sec in range(90):
        time.sleep(1.0)
        st_raw = client.eval("""
        (() => {
            const v = document.querySelector('video');
            const editor = document.querySelector('.input-conteneditable, [contenteditable="true"]');
            const modal = document.querySelector('.ant-modal');
            const modalDisp = modal ? window.getComputedStyle(modal).display : 'none';
            const txt = document.body.innerText;
            const m = txt.match(/(?:Đang tải lên|Tải lên|Đang đăng tải|Đang xử lý)\\s*(\\d+)?%?/i);
            return JSON.stringify({
                duration: (v && !isNaN(v.duration)) ? v.duration : 0,
                hasEditor: !!editor,
                modalDisp: modalDisp,
                uploadTxt: m ? m[0] : null
            });
        })()
        """)
        try:
            st = json.loads(st_raw) if st_raw and st_raw.startswith("{") else {}
        except Exception:
            st = {}

        if st.get("uploadTxt") and sec % 5 == 0:
            log(f"   {st.get('uploadTxt')} (đã chờ {sec}s)...")

        upload_in_prog = bool(st.get("uploadTxt"))
        if st.get("hasEditor") and st.get("duration", 0) > 0 and sec >= 3 and not upload_in_prog and (st.get("modalDisp") in (None, "none") or sec >= 15):
            upload_done = True
            dur = st.get("duration")
            mins = int(dur // 60)
            secs = int(dur % 60)
            log(f"  🎉 Video đã tải lên hoàn tất! Thời lượng: {mins:02d}:{secs:02d}")
            if st.get("modalDisp") != "none":
                client.eval("document.querySelector('.ant-modal-close')?.click()")
            break
    else:
        client.eval("document.querySelector('.ant-modal-close')?.click()")

    if not upload_done:
        log("❌ [Zalo Video Native] Video tải lên thất bại hoặc quá thời gian xử lý (90s). Đã hủy tiến trình đăng!")
        return {
            "success": False,
            "error": "Tải video lên Zalo Creator thất bại hoặc quá thời gian xử lý (90s)"
        }

    time.sleep(1.0)

    # 4. Tắt AI 100%
    ai_status = client.eval("""
    (() => {
        const sw = document.querySelector('.ant-switch');
        if (!sw) return 'no switch';
        const checked = sw.getAttribute('aria-checked');
        if (checked === 'true') {
            sw.click();
            return 'toggled to false';
        }
        return checked;
    })()
    """)
    log(f"  🛡️ Trạng thái 'Nội dung do AI tạo': OFF ({ai_status})")
    time.sleep(0.5)

    # 5. Xử lý Tiêu đề + Hashtags
    candidate_tags = []
    channel_tag = ""
    if brand_key:
        bk_clean = str(brand_key).lower().strip()
        channel_tag = CHANNEL_SLUG_MAP.get(bk_clean) or to_clean_zalo_hashtag(bk_clean)
    if channel_tag:
        candidate_tags.append(channel_tag)

    raw_candidates = []
    if tags:
        raw_candidates.extend(tags)
    if title:
        raw_candidates.extend(re.findall(r'#[\w\u0080-\uffff]+', title))
    if caption:
        raw_candidates.extend(re.findall(r'#[\w\u0080-\uffff]+', caption))

    for raw in raw_candidates:
        if not raw:
            continue
        raw_str = str(raw).strip()
        raw_lower = raw_str.lower().replace('#', '').strip()
        if raw_lower in CHANNEL_SLUG_MAP or (channel_tag and to_clean_zalo_hashtag(raw_str) == channel_tag):
            continue
        cleaned = to_clean_zalo_hashtag(raw_str)
        if not cleaned or cleaned.lower() in [x.lower() for x in candidate_tags]:
            continue
        candidate_tags.append(cleaned)

    fallbacks = ['#review', '#giadung', '#meovat', '#tienich']
    for fb in fallbacks:
        if len(candidate_tags) >= 4:
            break
        if fb not in [x.lower() for x in candidate_tags]:
            candidate_tags.append(fb)

    final_tags = candidate_tags[:4]
    clean_title = re.sub(r'#[\w\u0080-\uffff]+', '', title or '').strip()
    clean_title = re.sub(r'\s+', ' ', clean_title).strip()
    if not clean_title:
        clean_title = (title or '').strip()

    tag_part = ' '.join(final_tags)
    full_content = f"{clean_title} {tag_part}".strip() if tag_part else clean_title

    log(f"✍️ Đang điền nội dung mô tả video ({len(full_content)} ký tự, chế độ gõ tự nhiên)...")
    client.eval("""
    (() => {
        const el = document.querySelector('.input-conteneditable, [contenteditable="true"]');
        if (!el) return 'Editor not found';
        el.focus();
        document.execCommand('selectAll', false, null);
        document.execCommand('delete', false, null);
    })()
    """)
    tokens_nat = re.findall(r'\S+\s*|\n', full_content) or [full_content]
    for tok_n in tokens_nat:
        client.eval(f"""
        (() => {{
            const el = document.querySelector('.input-conteneditable, [contenteditable="true"]');
            if (el) {{
                el.focus();
                document.execCommand('insertText', false, {json.dumps(tok_n)});
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
            }}
        }})()
        """)
        time.sleep(random.uniform(0.04, 0.095))
    client.eval("""
    (() => {
        const el = document.querySelector('.input-conteneditable, [contenteditable="true"]');
        if (el) el.dispatchEvent(new Event('change', { bubbles: true }));
    })()
    """)
    log("  ✅ Đã điền xong mô tả & hashtag Zalo!")
    time.sleep(1.0)

    # 6. Gắn nhãn sản phẩm
    if target_count > 0:
        log(f"🏷️ Đang gắn {target_count} nhãn sản phẩm vào video...")
        # Xóa nhãn cũ nếu có
        client.eval("""
        (() => {
            const del = document.querySelector('.anticon-delete');
            if (del) del.click();
        })()
        """)
        time.sleep(0.5)
        client.eval("""
        (() => {
            const btns = Array.from(document.querySelectorAll('.ant-popover button'));
            const xoaBtn = btns.find(b => b.innerText.trim() === 'Xóa');
            if (xoaBtn) xoaBtn.click();
        })()
        """)
        time.sleep(0.8)

        # Click Thêm nhãn & Click Trang sản phẩm trong dropdown hoàn toàn ngầm (có retry)
        modal_opened = False
        for attempt in range(4):
            check_modal = client.eval("""
            (() => {
                const modal = Array.from(document.querySelectorAll('.ant-modal')).find(m => m.offsetParent !== null && m.innerText.includes('Chọn nội dung trưng bày'));
                return !!modal;
            })()
            """)
            if check_modal == "true" or check_modal is True:
                modal_opened = True
                break

            if browser_name == "Firefox" and getattr(client, "_m", None):
                try:
                    trigger = client._m.find_element('css selector', 'a.ant-dropdown-trigger')
                    trigger.click()
                    time.sleep(0.8)
                    items = client._m.find_elements('css selector', '.ant-dropdown:not(.ant-dropdown-hidden) li, .ant-dropdown:not(.ant-dropdown-hidden) div')
                    for it in items:
                        if 'Trang sản phẩm' in it.text:
                            it.click()
                            time.sleep(1.5)
                            break
                    continue
                except Exception:
                    pass

            client.eval("""
            (() => {
                const dd = document.querySelector('.ant-dropdown:not(.ant-dropdown-hidden)');
                if (dd) {
                    const btn = Array.from(dd.querySelectorAll('button, li, a')).find(b => (b.innerText||'').trim() === 'Trang sản phẩm');
                    if (btn) {
                        btn.click();
                        return;
                    }
                }
                const a = document.querySelector('a.ant-dropdown-trigger') ||
                          Array.from(document.querySelectorAll('*')).find(e => (e.innerText||'').trim() === '+ Thêm nhãn' || (e.innerText||'').trim() === 'Thêm nhãn');
                if (a) {
                    ['mouseenter', 'mouseover', 'mousedown', 'mouseup', 'click'].forEach(type => {
                        a.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window }));
                    });
                }
            })()
            """)
            time.sleep(1.0)
            client.eval("""
            (() => {
                const dd = document.querySelector('.ant-dropdown:not(.ant-dropdown-hidden)');
                if (dd) {
                    const btn = Array.from(dd.querySelectorAll('button, li, a')).find(b => (b.innerText||'').trim() === 'Trang sản phẩm');
                    if (btn) btn.click();
                }
            })()
            """)
            time.sleep(1.0)

        log("  👉 Đã mở popup 'Chọn nội dung trưng bày'...")

        # Tích chọn sản phẩm trong popup
        target_titles = [p.get("title", "").strip() for p in products if p.get("title")]
        select_js = f"""
        (() => {{
            const modal = Array.from(document.querySelectorAll('.ant-modal')).find(m => m.offsetParent !== null && m.innerText.includes('Chọn nội dung trưng bày'));
            if (!modal) return JSON.stringify({{ error: 'modal not found' }});

            const targetNames = {json.dumps(target_titles)};
            const cbs = Array.from(modal.querySelectorAll('.ant-checkbox'));
            if (cbs.length === 0) return JSON.stringify({{ error: 'no checkboxes found' }});

            const cards = cbs.map((cb, idx) => {{
                let p = cb.closest('.cursor-pointer') || cb.parentElement.parentElement;
                return {{
                    idx: idx,
                    cb: cb,
                    input: cb.querySelector('input') || cb,
                    text: p ? p.innerText.replace(/\\s+/g, ' ').trim() : ''
                }};
            }});

            // Bỏ chọn tất cả
            cards.forEach(c => {{
                const isChecked = c.cb.classList.contains('ant-checkbox-checked') || !!c.cb.querySelector('input:checked');
                if (isChecked) c.input.click();
            }});

            function cleanStr(s) {{
                if (!s) return '';
                return s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9\\s]/g, ' ').replace(/\\s+/g, ' ').trim();
            }}

            const selectedIndices = new Set();
            targetNames.forEach(tName => {{
                if (!tName || selectedIndices.size >= 4) return;
                const cleanT = cleanStr(tName);
                const tWords = cleanT.split(' ').filter(w => w.length > 2);

                let bestCard = null;
                let bestScore = 0;

                cards.forEach(c => {{
                    if (selectedIndices.has(c.idx) || !c.text) return;
                    const cleanC = cleanStr(c.text);
                    if (cleanC.includes(cleanT) || (cleanT.length > 15 && cleanC.includes(cleanT.slice(0, 25)))) {{
                        bestCard = c;
                        bestScore = 100;
                        return;
                    }}
                    if (cleanT.includes(cleanC) && cleanC.length > 15) {{
                        bestCard = c;
                        bestScore = 95;
                        return;
                    }}
                    if (tWords.length > 0) {{
                        const cWords = new Set(cleanC.split(' ').filter(w => w.length > 2));
                        let matchWords = 0;
                        tWords.forEach(w => {{ if (cWords.has(w)) matchWords++; }});
                        const ratio = matchWords / tWords.length;
                        if (matchWords >= 3 && ratio >= 0.5 && matchWords > bestScore) {{
                            bestScore = matchWords;
                            bestCard = c;
                        }}
                    }}
                }});

                if (bestCard) selectedIndices.add(bestCard.idx);
            }});

            cards.forEach(c => {{
                if (selectedIndices.has(c.idx)) {{
                    const isChecked = c.cb.classList.contains('ant-checkbox-checked') || !!c.cb.querySelector('input:checked');
                    if (!isChecked) c.input.click();
                }}
            }});

            return JSON.stringify({{ success: true, count: selectedIndices.size }});
        }})()
        """
        sel_raw = client.eval(select_js)
        try:
            sel_obj = json.loads(sel_raw) if sel_raw and str(sel_raw).startswith("{") else {}
        except Exception:
            sel_obj = {}
        if sel_obj.get("error") or int(sel_obj.get("count", 0)) <= 0:
            client.eval("document.querySelector('.ant-modal-close')?.click()")
            return {
                "success": False,
                "error": f"Không chọn được sản phẩm nào trong popup Zalo ({sel_obj.get('error') or 'không khớp sản phẩm'})!"
            }
        time.sleep(1.0)

        # Click Chọn để áp dụng
        client.eval("""
        (() => {
            const modal = Array.from(document.querySelectorAll('.ant-modal')).find(m => m.offsetParent !== null && m.innerText.includes('Chọn nội dung trưng bày'));
            if (!modal) return;
            const btn = Array.from(modal.querySelectorAll('button')).find(b => b.innerText.trim() === 'Chọn');
            if (btn) btn.click();
        })()
        """)
        time.sleep(1.5)
        verify_raw = client.eval("""
        (() => {
            const els = Array.from(document.querySelectorAll('*'));
            const spLabel = els.find(e => e.innerText && e.innerText.trim().startsWith('Trang sản phẩm ('));
            return spLabel ? spLabel.innerText.trim() : '';
        })()
        """)
        if not verify_raw or "Trang sản phẩm (" not in str(verify_raw):
            return {
                "success": False,
                "error": f"Không thấy nhãn 'Trang sản phẩm' gắn vào video (0/{target_count})!"
            }
        log(f"  🎉 Đã gắn xong nhãn sản phẩm: {verify_raw}!")

    # 7. Hẹn giờ nếu có schedule_time
    if schedule_time:
        log(f"⏰ Đang thiết lập hẹn giờ đăng lúc {schedule_time}...")
        parts = schedule_time.strip().split()
        if len(parts) >= 2:
            target_date = parts[0]
            time_parts = parts[1].split(':')
            target_hour = f"{int(time_parts[0]):02d}"
            target_minute = f"{int(time_parts[1]):02d}"

            sched_js = f"""
            (() => {{
                const inp = document.querySelector('input[placeholder="Chọn thời điểm"]');
                if (inp) inp.click();
            }})()
            """
            client.eval(sched_js)
            time.sleep(0.8)

            pick_js = f"""
            (() => {{
                const dropdown = document.querySelector('.ant-picker-dropdown:not(.ant-picker-dropdown-hidden)');
                if (!dropdown) return JSON.stringify({{ error: 'Dropdown không mở' }});

                let targetCell = dropdown.querySelector(`td.ant-picker-cell[title="{target_date}"]`);
                if (!targetCell) {{
                    for (let i = 0; i < 3; i++) {{
                        const nextBtn = dropdown.querySelector('button.ant-picker-header-next-btn') || dropdown.querySelector('.ant-picker-next-icon');
                        if (nextBtn) nextBtn.click();
                        targetCell = dropdown.querySelector(`td.ant-picker-cell[title="{target_date}"]`);
                        if (targetCell) break;
                    }}
                }}
                if (targetCell) {{
                    const innerDate = targetCell.querySelector('.ant-picker-cell-inner') || targetCell;
                    innerDate.click();
                }}

                const timeCols = Array.from(dropdown.querySelectorAll('ul.ant-picker-time-panel-column'));
                if (timeCols.length >= 2) {{
                    const hourCol = timeCols[0];
                    const minCol = timeCols[1];
                    const hourLi = Array.from(hourCol.querySelectorAll('li')).find(li => li.innerText.trim() === "{target_hour}");
                    if (hourLi) {{
                        const innerH = hourLi.querySelector('.ant-picker-time-panel-cell-inner') || hourLi;
                        innerH.click();
                    }}
                    const minLi = Array.from(minCol.querySelectorAll('li')).find(li => li.innerText.trim() === "{target_minute}");
                    if (minLi) {{
                        const innerM = minLi.querySelector('.ant-picker-time-panel-cell-inner') || minLi;
                        innerM.click();
                    }}
                }}

                const okBtn = dropdown.querySelector('button.ant-btn-primary') ||
                              Array.from(dropdown.querySelectorAll('button')).find(b => b.innerText.trim() === 'OK');
                if (okBtn) okBtn.click();
                return JSON.stringify({{ success: true }});
            }})()
            """
            client.eval(pick_js)
            time.sleep(1.0)

    # 8. Hoàn tất hoặc Đăng video
    if not auto_publish:
        log("⏸️ Đã nạp video, gắn nhãn sản phẩm, giữ nguyên tab để kiểm tra!")
        return {
            "success": True,
            "mode": "ready_to_publish",
            "message": f"Đã chuẩn bị video trên {browser_name} thành công (chờ duyệt)!",
            "products_count": target_count
        }

    log(f"🚀 Đang bấm 'Đăng video' trên {browser_name} (chạy ngầm)...")
    client.eval("""
    (() => {
        const btns = Array.from(document.querySelectorAll('button')).filter(b => (b.innerText||'').trim() === 'Đăng video' && b.offsetWidth > 0);
        if (btns.length > 0) {
            const b = btns[btns.length - 1];
            b.scrollIntoView({ behavior: 'instant', block: 'center' });
            b.click();
        }
    })()
    """)
    time.sleep(1.5)

    # Xác nhận modal nếu có (ví dụ: 'Xác nhận' || 'Đăng' || 'Đồng ý')
    client.eval("""
    (() => {
        const confirmBtn = Array.from(document.querySelectorAll('.ant-modal button')).find(b => {
            const t = (b.innerText || '').trim();
            return t === 'Xác nhận' || t === 'Đăng' || t === 'Đồng ý';
        });
        if (confirmBtn) confirmBtn.click();
    })()
    """)

    # Chờ Zalo xác nhận xuất bản video thành công (tối đa 35 giây)
    log("⏳ Đang chờ Zalo Creator xác nhận xuất bản video...")
    published = False
    for wait_s in range(35):
        time.sleep(1.0)
        res_st_raw = client.eval("""
        (() => {
            const hasEditor = !!document.querySelector('.input-conteneditable, [contenteditable="true"]');
            const hasTable = !!document.querySelector('table tbody tr');
            const toast = document.querySelector('.ant-message, .ant-notification')?.innerText || '';
            const confirmBtn = Array.from(document.querySelectorAll('.ant-modal button')).find(b => {
                const t = (b.innerText || '').trim();
                return t === 'Xác nhận' || t === 'Đăng' || t === 'Đồng ý';
            });
            if (confirmBtn) confirmBtn.click();
            return JSON.stringify({ hasEditor, hasTable, toast });
        })()
        """)
        try:
            res_st = json.loads(res_st_raw) if res_st_raw and res_st_raw.startswith("{") else {}
        except Exception:
            res_st = {}

        toast_msg = res_st.get("toast", "")
        if toast_msg and "thất bại" in toast_msg.lower():
            log(f"  ❌ Zalo báo lỗi: {toast_msg}")
            break

        if not res_st.get("hasEditor") and res_st.get("hasTable"):
            time.sleep(3.5)
            row_chk = client.eval("((document.querySelector('table tbody tr:first-child')?.innerText || '') + ' ' + (document.querySelector('.ant-message, .ant-notification')?.innerText || '')).toLowerCase()") or ""
            if "đăng thất bại" in row_chk or "thất bại" in row_chk:
                log(f"  ❌ Zalo báo đăng thất bại: {row_chk[:160]}")
                break
            published = True
            log("  🎉 Trình soạn thảo đã đóng, video đã xuất hiện trong danh sách video Zalo!")
            break

        if toast_msg and ("thành công" in toast_msg.lower() or "đã tải lên" in toast_msg.lower()):
            published = True
            log(f"  🎉 Zalo thông báo: {toast_msg}")
            break

    if not published:
        st_check = client.eval("!document.querySelector('.input-conteneditable, [contenteditable=\"true\"]')")
        if st_check == "true":
            published = True

    if not published:
        log("❌ [Zalo Video Native] Chưa nhận được xác nhận đăng thành công từ Zalo Creator sau 35s. Không ghi nhận thành công ảo!")
        return {
            "success": False,
            "error": "Zalo Creator chưa xác nhận đăng video thành công sau 35 giây"
        }

    result_msg = f"Đã hẹn giờ đăng video lúc {schedule_time} với {target_count} nhãn sản phẩm thành công!" if schedule_time else f"Đã đăng video lên Zalo Creator qua {browser_name} với {target_count} nhãn sản phẩm thành công!"
    record_zalo_post_history(brand_key or "", video_path, title, products, result_msg, schedule_time=schedule_time)
    log(f"✅ [Zalo Video Native] {result_msg}")
    return {
        "success": True,
        "mode": "scheduled" if schedule_time else "published",
        "message": result_msg,
        "products_count": target_count
    }


def upload_zalo_info_adspower(
    video_path: str,
    title: str = "",
    caption: str = "",
    tags: list = None,
    adspower_id: Optional[str] = None,
    brand_key: Optional[str] = None,
    log_cb=None,
    auto_publish: bool = True,
    schedule_time: Optional[str] = None
) -> Dict[str, Any]:
    """
    Hàm entry point đồng bộ gọi từ luồng nền run_upload_task của app.py.
    """
    def log(msg):
        if log_cb:
            log_cb(msg)
        else:
            print(msg)

    # 0. Chuẩn hóa & Tự động tìm đúng đường dẫn file video (kể cả video cũ trong 'video đã đăng' hoặc file '_goc.mp4')
    if video_path:
        video_path = os.path.abspath(video_path.strip())
        
        # Nếu truyền nhầm file _goc.mp4, ưu tiên tìm file đã việt hóa (.mp4) trong cùng folder
        if video_path.lower().endswith("_goc.mp4"):
            candidate_edit = re.sub(r'_goc\.mp4$', '.mp4', video_path, flags=re.IGNORECASE)
            if os.path.exists(candidate_edit):
                log(f"ℹ️ Phát hiện video gốc ({os.path.basename(video_path)}), tự động dùng video đã edit: {os.path.basename(candidate_edit)}")
                video_path = candidate_edit

        # Nếu file không tồn tại, thử tìm đổi chỗ giữa 'Video chưa đăng' và 'video đã đăng'
        if not os.path.exists(video_path):
            alt_path = None
            if "video chưa đăng" in video_path.lower():
                alt_path = re.sub(r'video chưa đăng', 'video đã đăng', video_path, flags=re.IGNORECASE)
            elif "video đã đăng" in video_path.lower():
                alt_path = re.sub(r'video đã đăng', 'Video chưa đăng', video_path, flags=re.IGNORECASE)
            if alt_path and os.path.exists(alt_path):
                log(f"ℹ️ Đã tự động cập nhật đường dẫn video mới: {alt_path}")
                video_path = alt_path

        # Nếu vẫn chưa thấy, quét tìm theo tên file trong toàn bộ thư mục kênh
        if not os.path.exists(video_path):
            fname = os.path.basename(video_path)
            for root_dir, dirs, files in os.walk(AFFILIATE_ROOT):
                for f in files:
                    if f.lower() == fname.lower():
                        resolved = os.path.join(root_dir, f)
                        log(f"ℹ️ Đã quét tìm thấy video tại: {resolved}")
                        video_path = resolved
                        break
                if os.path.exists(video_path):
                    break

    if not video_path or not os.path.exists(video_path):
        return {"success": False, "error": f"Không tìm thấy file video: {video_path}"}

    # Tự động nén nếu video vượt quá 480MB (Zalo Creator giới hạn tối đa 500MB)
    if os.path.exists(video_path) and os.path.getsize(video_path) > 480 * 1024 * 1024:
        sz_mb = os.path.getsize(video_path) / (1024 * 1024)
        log(f"⚠️ Video '{os.path.basename(video_path)}' dung lượng {sz_mb:.1f}MB vượt giới hạn 500MB của Zalo Creator!")
        v_dir = os.path.dirname(video_path)
        v_base = os.path.splitext(os.path.basename(video_path))[0]
        c_path = os.path.join(v_dir, f"{v_base}_zalo.mp4")
        if os.path.exists(c_path) and os.path.getsize(c_path) > 10000 and os.path.getsize(c_path) <= 480 * 1024 * 1024:
            log(f"  ✅ Đã có sẵn file nén tối ưu: {os.path.basename(c_path)} ({os.path.getsize(c_path)/(1024*1024):.1f}MB)")
            video_path = c_path
        else:
            log(f"  🎬 Đang kích hoạt nén siêu tốc bằng AMD AMF GPU...")
            import subprocess
            cmd_amf = ['ffmpeg', '-y', '-i', video_path, '-c:v', 'h264_amf', '-b:v', '3.5M', '-c:a', 'copy', c_path]
            res_comp = subprocess.run(cmd_amf, capture_output=True, text=True)
            if res_comp.returncode != 0 or not os.path.exists(c_path) or os.path.getsize(c_path) < 10000:
                cmd_cpu = ['ffmpeg', '-y', '-i', video_path, '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '24', '-c:a', 'copy', c_path]
                subprocess.run(cmd_cpu, capture_output=True, text=True)
            if os.path.exists(c_path) and os.path.getsize(c_path) > 10000:
                new_mb = os.path.getsize(c_path) / (1024 * 1024)
                log(f"  🎉 Đã nén thành công từ {sz_mb:.1f}MB -> {new_mb:.1f}MB! Tiếp tục tải lên...")
                video_path = c_path
            else:
                log(f"  ⚠️ Nén không thành công, tiếp tục dùng file gốc...")

    bk_norm = str(brand_key or "").lower().strip()
    if sys.platform == "darwin" and bk_norm in CHANNEL_NATIVE_BROWSERS:
        native_app = CHANNEL_NATIVE_BROWSERS[bk_norm]
        log(f"🌐 [Zalo Video] Kênh '{brand_key}' -> Tự động chuyển sang trình duyệt native '{native_app}' (Chạy ngầm hoàn toàn, không chiếm màn hình Chrome)...")
        return upload_zalo_native_browser(
            video_path=video_path,
            title=title,
            caption=caption,
            tags=tags or [],
            brand_key=brand_key,
            browser_name=native_app,
            log_cb=log,
            auto_publish=auto_publish,
            schedule_time=schedule_time
        )
    elif sys.platform != "darwin" and bk_norm in CHANNEL_NATIVE_BROWSERS:
        log(f"🪟 [Zalo Video Windows] Chuyển sang AdsPower CDP cho kênh '{brand_key}' (Profile: {adspower_id or 'mặc định'})...")

    if not adspower_id and brand_key:
        adspower_id = {
            "noi_that_dung_that": "k1grxqdq",
            "dung_roi_moi_noi": "k1gue5tx",
            "review_that_viec_that": "k1iha8q0"
        }.get(bk_norm)
    log(f"🔍 Đang kết nối AdsPower cho kênh Zalo '{brand_key or ''}' (Profile: {adspower_id or 'mặc định'})...")
    cdp_port = None
    if get_adspower_cdp_port:
        cdp_port = get_adspower_cdp_port(adspower_id=adspower_id, log_cb=log)
    if not cdp_port:
        return {
            "success": False,
            "error": f"Không tìm thấy profile AdsPower ({adspower_id or 'đang mở'})! Hãy đảm bảo app AdsPower đang bật."
        }

    log(f"⚡ Đã kết nối cổng CDP AdsPower: {cdp_port}. Bắt đầu tự động hóa Zalo Video...")

    # Trích xuất sản phẩm & tải ảnh Shopee đồng bộ TRƯỚC KHI vào asyncio loop (truyền sẵn cdp_port để cào bằng AdsPower nếu thiếu ảnh)
    folder_path = os.path.dirname(os.path.abspath(video_path))
    log(f"🔍 [Zalo Video] Đang quét link affiliate từ file CSV trong folder: {os.path.basename(folder_path)}...")
    all_products = extract_all_zalo_products(folder_path, video_path=video_path, cdp_port=cdp_port)
    if not all_products:
        single = extract_product_metadata(video_path, cdp_port=cdp_port)
        if single.get("zalo_link") and single.get("product_name"):
            all_products = [{
                "index": 1,
                "title": single["product_name"],
                "zalo_link": single["zalo_link"],
                "image_path": single.get("product_img", ""),
                "orig_link": single.get("raw_link", ""),
                "folder_path": folder_path,
            }]

    if len(all_products) > 3:
        prods_to_attach = all_products[:3]
        log(f"📌 [Zalo Video] Phát hiện {len(all_products)} sản phẩm. Quy định: CHỈ LẤY TỐI ĐA 3 SẢN PHẨM ĐẦU TIÊN!")
    else:
        prods_to_attach = all_products

    for _p in prods_to_attach:
        if isinstance(_p, dict) and not _p.get("folder_path"):
            _p["folder_path"] = folder_path

    try:
        return asyncio.run(_async_upload_zalo_flow(
            cdp_port=cdp_port,
            video_path=video_path,
            title=title,
            caption=caption,
            tags=tags or [],
            log_func=log,
            brand_key=brand_key,
            auto_publish=auto_publish,
            schedule_time=schedule_time,
            products=prods_to_attach
        ))
    except Exception as e:
        log(f"❌ Lỗi tự động hóa Zalo Video qua AdsPower: {e}")
        return {"success": False, "error": str(e)}


def extract_all_zalo_products(folder_path: str, csv_path: Optional[str] = None, video_path: Optional[str] = None, cdp_port: Optional[int] = None) -> list:
    """
    Trích xuất toàn bộ sản phẩm Zalo Video từ file CSV trong thư mục hoặc đường dẫn csv_path.
    Hỗ trợ mọi định dạng:
      1. Batch Shopee: Cột 'Liên kết gốc', 'Sub_id1', 'Liên kết chuyển đổi'
      2. Đơn giản: Cột 'Link Shopee' / 'Link' / 'Liên kết' và 'Tên sản phẩm'
    Đảm bảo luôn có link Zalo, tên sản phẩm chuẩn (tự giải mã shortlink nếu tên bị rút gọn)
    và ảnh đại diện (product_*.jpg hoặc tự tải HD từ Shopee).
    """
    import glob
    import csv as _csv
    import re
    import urllib.parse
    import requests

    csv_file = csv_path if (csv_path and os.path.exists(csv_path)) else None
    if not csv_file:
        csv_candidates = [
            os.path.join(folder_path, "AffiliateBatchCustomLinks.csv"),
            os.path.join(folder_path, "link_zalo_video.csv")
        ]
        csv_file = next((f for f in csv_candidates if os.path.exists(f)), None)
    if not csv_file:
        for f in glob.glob(os.path.join(folder_path, "*.csv")):
            fl = os.path.basename(f).lower()
            if any(k in fl for k in ["affiliate", "batch", "custom", "link", "shopee"]):
                csv_file = f
                break
    if not csv_file:
        return []

    # Đọc cache Shopee nếu có
    cache = {}
    cache_path = os.path.join(AFFILIATE_ROOT, "shopee_product_cache.json")
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as cf:
                cache = json.load(cf)
        except Exception:
            pass

    reader = []
    encodings = ["utf-8-sig", "utf-8", "cp1258", "latin1"]
    for enc in encodings:
        try:
            with open(csv_file, "r", encoding=enc, errors="replace") as f:
                reader = list(_csv.DictReader(f))
            if reader:
                break
        except Exception:
            pass

    if not reader:
        return []

    first_row = reader[0]
    has_sub1 = any("sub_id1" in k.lower() or "sub1" in k.lower() for k in first_row.keys())
    has_orig = any("liên kết gốc" in k.lower() or "original_link" in k.lower() for k in first_row.keys())

    raw_items = []
    if has_sub1 or has_orig:
        # Case A: Format Batch Shopee có Sub_id1 hoặc Liên kết gốc
        grouped = {}
        for r in reader:
            sub1 = (r.get("Sub_id1") or r.get("sub_id1") or "").strip().lower()
            orig = (r.get("Liên kết gốc") or r.get("Original_link") or "").strip()
            short = (r.get("Liên kết chuyển đổi") or r.get("Shortlink") or "").strip()
            sub2 = (r.get("Sub_id2") or "").strip()
            key = orig or sub2 or short
            if not key:
                continue
            if key not in grouped:
                grouped[key] = {"orig": orig, "sub2": sub2, "zalo_link": "", "first_short": "", "name": ""}
            if not grouped[key]["first_short"] and short:
                grouped[key]["first_short"] = short
            if sub1 in ["zalovideo", "zalo_video", "zalo"] and short:
                grouped[key]["zalo_link"] = short
            if not grouped[key]["name"]:
                grouped[key]["name"] = (r.get("Tên sản phẩm") or r.get("Title") or "").strip()

        for key, g in grouped.items():
            zlink = g["zalo_link"] or g["first_short"] or g["orig"]
            if zlink:
                raw_items.append({"orig": g["orig"] or zlink, "zlink": zlink, "title": g["name"]})
    else:
        # Case B: Format có 'Link Shopee', 'Link', 'Liên kết' hoặc tương tự
        seen_links = set()
        for r in reader:
            raw_link = ""
            for lk in ["Link Shopee", "Link", "Liên kết", "lien_ket", "link_shopee", "Shortlink", "URL"]:
                if r.get(lk):
                    raw_link = r.get(lk).strip()
                    break
            if not raw_link or raw_link in seen_links:
                continue
            seen_links.add(raw_link)

            name = ""
            for nk in ["Tên sản phẩm", "ten_san_pham", "Title", "Name", "Tên"]:
                if r.get(nk):
                    name = r.get(nk).strip()
                    break

            raw_items.append({"orig": raw_link, "zlink": raw_link, "title": name})

    # Quy tắc Zalo Video: Chỉ lấy tối đa 3 sản phẩm đầu tiên
    if len(raw_items) > 3:
        raw_items = raw_items[:3]

    products = []
    idx = 1
    for item in raw_items:
        orig = item["orig"]
        zlink = item["zlink"]
        title = item["title"]

        # Tra cache Shopee
        c_info = cache.get(orig) or cache.get(zlink) or {}
        if not title and c_info.get("title"):
            title = c_info["title"]

        # Nếu title trống hoặc là mã rút gọn / generic -> giải mã shortlink Shopee
        is_generic_title = (
            not title
            or len(title) < 4
            or title.lower().startswith("link")
            or title.lower().startswith("mua ")
            or title.lower().startswith("sản phẩm")
            or title.startswith("http")
            or (" " not in title and len(title) <= 15)
            or (orig and title.lower() in orig.lower())
        )
        if is_generic_title and (orig or zlink):
            target_url = orig or zlink
            try:
                r_head = requests.get(target_url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}, allow_redirects=True, timeout=6)
                real_url = r_head.url
                p_path = urllib.parse.urlparse(real_url).path.strip('/')
                slug = p_path.split('-i.')[0] if '-i.' in p_path else p_path.split('/')[-1]
                slug_name = urllib.parse.unquote(slug).replace('-', ' ').strip()
                if slug_name and not slug_name.startswith('product') and len(slug_name) > 4:
                    title = slug_name
                    if not orig or orig.startswith("https://s.shopee.vn"):
                        orig = real_url
            except Exception:
                pass

        # Tìm ảnh sản phẩm Shopee chính thức đã có sẵn (TUYỆT ĐỐI không lấy file frame hoặc thumb video)
        img_path = ""
        cand_imgs = [
            os.path.join(folder_path, f"product_{idx}_hd.jpg"),
            os.path.join(folder_path, f"product_{idx}.jpg"),
            os.path.join(folder_path, f"product_{idx}.png"),
            os.path.join(folder_path, f"shopee_product_{idx}.jpg"),
        ]
        for cand in cand_imgs:
            if os.path.exists(cand) and os.path.getsize(cand) > 3000 and "frame" not in os.path.basename(cand).lower():
                img_path = cand
                break

        if not img_path:
            p_cands = glob.glob(os.path.join(folder_path, f"product_{idx}_*.jpg")) + glob.glob(os.path.join(folder_path, f"product_{idx}_*.png"))
            for pc in p_cands:
                bn = os.path.basename(pc).lower()
                if os.path.exists(pc) and os.path.getsize(pc) > 3000 and "frame" not in bn and "thumb" not in bn:
                    img_path = pc
                    break

        # Nếu chưa có ảnh, tự động tải ảnh HD từ Shopee bằng shopee_image_helper đa tầng (cache / AdsPower CDP / Chrome / Playwright)
        if not img_path and (orig or zlink):
            fetch_url = orig or zlink
            try:
                from shopee_image_helper import fetch_shopee_image_with_fallbacks
                res_img = fetch_shopee_image_with_fallbacks(
                    fetch_url,
                    save_dir=folder_path,
                    file_prefix=f"product_{idx}",
                    title_hint=title,
                    cdp_port=cdp_port,
                )
                if res_img and res_img.get("saved_path") and os.path.exists(res_img["saved_path"]):
                    img_path = res_img["saved_path"]
            except Exception as _e_dl:
                pass

        if not img_path and orig:
            target_img = os.path.join(folder_path, f"product_{idx}_hd.jpg")
            try:
                import subprocess
                import sys
                py_bin = sys.executable if sys.executable else ("python.exe" if sys.platform == "win32" else "python3")
                scrape_script = os.path.join(AFFILIATE_ROOT, "scrape_single_shopee_image.py")
                if os.path.exists(scrape_script):
                    cmd = [py_bin, scrape_script, orig, target_img]
                    subprocess.run(cmd, capture_output=True, text=True, timeout=30, encoding="utf-8")
                    if os.path.exists(target_img) and os.path.getsize(target_img) > 5000:
                        img_path = target_img
            except Exception:
                pass

        if not title or len(title) < 5 or title.lower().startswith("link") or title.lower().startswith("sản phẩm"):
            folder_clean = re.sub(r"^\d+[\s_-]*", "", os.path.basename(folder_path)).strip()
            if folder_clean:
                title = folder_clean if idx == 1 else f"{folder_clean} #{idx}"
            else:
                title = f"Sản phẩm gia dụng {idx}"

        products.append({
            "index": idx,
            "title": title[:120].strip(),
            "zalo_link": zlink,
            "image_path": img_path,
            "orig_link": orig,
            "folder_path": folder_path,
        })
        idx += 1

    return products


async def _async_sync_zalo_shop(
    cdp_port: int,
    products: list,
    log_func=print
) -> Dict[str, Any]:
    """
    Kết nối vào trang https://video.zalo.me/creator/trang-thong-tin
    và tự động thêm từng sản phẩm trong danh sách nếu chưa có.
    Kiểm tra bắt buộc ảnh sản phẩm & xác nhận modal đóng thành công.
    """
    def log(m):
        log_func(m)

    if not products:
        return {"success": True, "added": [], "existing": [], "failed": []}

    log(f"🌐 Đang mở Trang sản phẩm trên Zalo Video Creator Center (CDP: {cdp_port})...")
    tab_sp = get_or_create_page(cdp_port, "trang-thong-tin", "https://video.zalo.me/creator/trang-thong-tin")
    ws_sp_url = tab_sp.get("webSocketDebuggerUrl")
    if not ws_sp_url:
        return {"success": False, "error": "Không tìm thấy webSocketDebuggerUrl cho tab trang-thong-tin", "failed": [p.get("title", "SP") for p in products]}

    added_list = []
    existing_list = []
    failed_list = []

    async with websockets.connect(ws_sp_url, max_size=20 * 1024 * 1024, ping_interval=None, ping_timeout=None) as ws:
        c_sp = CDPClient(ws)
        await asyncio.sleep(1.5)
        # Chờ trang sản phẩm Zalo tải xong bảng dữ liệu hoặc nút Thêm mới
        for _ in range(15):
            ready = await c_sp.eval("!!document.querySelector('button, table, .ant-table')")
            if ready:
                break
            await asyncio.sleep(0.4)

        cur_url = await c_sp.eval("window.location.href")
        if cur_url and ("/register" in cur_url or "id.zalo.me" in cur_url):
            raise Exception("Chưa đăng nhập Zalo Video Creator hoặc phiên đăng nhập đã hết hạn!")

        for prod in products:
            p_name = (prod.get("title") or "").strip()
            z_link = (prod.get("zalo_link") or "").strip()
            p_img = prod.get("image_path") or ""
            orig_u = prod.get("orig_link") or ""
            p_dir = prod.get("folder_path") or AFFILIATE_ROOT
            p_idx = prod.get("index", 1)

            if not z_link:
                continue
            if not p_name:
                p_name = f"Sản phẩm {p_idx}"

            # Kiểm tra sản phẩm đã có trong bảng chưa
            check_js = f"""
            (() => {{
                function cleanStr(s) {{
                    if (!s) return '';
                    return s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9\s]/g, ' ').replace(/\s+/g, ' ').trim();
                }}
                const cleanT = cleanStr({json.dumps(p_name)});
                const tWords = cleanT.split(' ').filter(w => w.length > 2);
                const rows = Array.from(document.querySelectorAll('tr, .ant-table-row, table tbody tr'));
                return rows.some(r => {{
                    const cleanR = cleanStr(r.innerText || '');
                    if (cleanR.includes(cleanT) || (cleanT.length > 20 && cleanR.includes(cleanT.slice(0, 30)))) return true;
                    if (tWords.length >= 3) {{
                        const rWords = new Set(cleanR.split(' ').filter(w => w.length > 2));
                        let m = 0;
                        tWords.forEach(w => {{ if (rWords.has(w)) m++; }});
                        if (m >= 4 && (m / tWords.length) >= 0.75) return true;
                    }}
                    return false;
                }});
            }})()
            """
            exists = await c_sp.eval(check_js)
            if exists:
                log(f"  ✅ Sản phẩm '{p_name[:35]}...' đã có sẵn trên Zalo Creator!")
                existing_list.append(p_name)
                continue

            # Nếu thiếu ảnh local, tải trực tiếp qua trình duyệt AdsPower đang đăng nhập trước khi mở form
            if not p_img or not os.path.exists(p_img) or os.path.getsize(p_img) < 3000:
                log(f"  📸 Thiếu ảnh local cho '{p_name[:35]}...', đang thử tải từ Shopee qua AdsPower...")
                try:
                    from shopee_image_helper import fetch_shopee_image_with_fallbacks
                    dl_res = fetch_shopee_image_with_fallbacks(
                        orig_u or z_link,
                        save_dir=p_dir,
                        file_prefix=f"product_{p_idx}",
                        title_hint=p_name,
                        cdp_port=cdp_port,
                    )
                    if dl_res and dl_res.get("saved_path") and os.path.exists(dl_res["saved_path"]):
                        p_img = dl_res["saved_path"]
                        prod["image_path"] = p_img
                        log(f"  ✅ Đã tải được ảnh sản phẩm Shopee: {os.path.basename(p_img)}")
                except Exception as _e_dl:
                    log(f"  ⚠️ Lỗi tải ảnh dự phòng: {_e_dl}")

            if not p_img or not os.path.exists(p_img) or os.path.getsize(p_img) < 3000:
                log(f"  ❌ Không có ảnh sản phẩm cho '{p_name[:35]}...' -> Không thể tạo mới trên Trang sản phẩm Zalo!")
                failed_list.append(p_name)
                continue

            log(f"  ➕ Đang thêm sản phẩm mới vào Zalo Shop: '{p_name[:35]}...' | Link: {z_link}")
            
            # Click Thêm mới
            btn_ok = await c_sp.eval("""
            (() => {
                const btn = Array.from(document.querySelectorAll('button')).find(b => (b.innerText||'').includes('Thêm mới'));
                if (btn) {
                    btn.click();
                    return true;
                }
                return false;
            })()
            """)
            if not btn_ok:
                log(f"  ❌ Không tìm thấy nút 'Thêm mới' trên Zalo Shop cho '{p_name[:30]}'!")
                failed_list.append(p_name)
                continue
            await asyncio.sleep(1.2)

            # Nạp ảnh sản phẩm
            img_uploaded = False
            try:
                await c_sp.set_file(".ant-modal input[type='file'], input[type='file'][accept*='image'], input[type='file']", [p_img])
                await c_sp.eval("""
                (() => {
                    const inp = document.querySelector(".ant-modal input[type='file'], input[type='file'][accept*='image'], input[type='file']");
                    if (inp) {
                        inp.dispatchEvent(new Event('input', { bubbles: true }));
                        inp.dispatchEvent(new Event('change', { bubbles: true }));
                    }
                })()
                """)
                await asyncio.sleep(1.5)
                img_uploaded = True
                log("  📸 Đã nạp ảnh đại diện sản phẩm lên modal!")
            except Exception as _img_err:
                log(f"  ❌ Nạp ảnh lên modal Zalo Shop lỗi: {_img_err}")

            if not img_uploaded:
                await c_sp.eval("document.querySelector('.ant-modal-close')?.click()")
                failed_list.append(p_name)
                continue

            # Điền tên (giới hạn <= 80 ký tự tránh vượt maxLength Zalo) và chọn radio ngoài nền tảng trước
            safe_p_name = (p_name or "").strip()[:80]
            fill_step1_js = f"""
            (() => {{
                function setInput(el, val) {{
                    if (!el) return false;
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    setter.call(el, val);
                    el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                    el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                    return true;
                }}
                const modal = Array.from(document.querySelectorAll('.ant-modal')).find(m => window.getComputedStyle(m).display !== 'none' && m.offsetParent !== null);
                if (!modal) return false;
                setInput(modal.querySelector('input[name="name"]'), {json.dumps(safe_p_name)});
                const radios = Array.from(modal.querySelectorAll('.ant-radio-wrapper'));
                const outRadio = radios.find(r => (r.innerText || '').includes('ngoài nền tảng'));
                if (outRadio && !outRadio.classList.contains('ant-radio-wrapper-checked')) {{
                    outRadio.click();
                }}
                return true;
            }})()
            """
            await c_sp.eval(fill_step1_js)
            await asyncio.sleep(0.5)

            # Điền link sản phẩm sau khi radio đã render xong input[name="link"]
            fill_step2_js = f"""
            (() => {{
                function setInput(el, val) {{
                    if (!el) return false;
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    setter.call(el, val);
                    el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                    el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                    return true;
                }}
                const modal = Array.from(document.querySelectorAll('.ant-modal')).find(m => window.getComputedStyle(m).display !== 'none' && m.offsetParent !== null);
                if (!modal) return false;
                setInput(modal.querySelector('input[name="link"]'), {json.dumps(z_link)});
                return true;
            }})()
            """
            await c_sp.eval(fill_step2_js)
            await asyncio.sleep(0.6)

            # Click Hoàn tất trên đúng modal đang hiển thị + tự bấm lại nếu lúc đầu ảnh còn đang tải lên
            click_done_js = """
            (() => {
                const modals = Array.from(document.querySelectorAll('.ant-modal')).filter(m => window.getComputedStyle(m).display !== 'none' && m.offsetParent !== null);
                const modal = modals.find(m => (m.innerText || '').includes('Thông tin cơ bản')) || modals[0];
                if (!modal) return "no_modal";
                const btn = Array.from(modal.querySelectorAll('button')).find(b => (b.innerText || '').includes('Hoàn tất'));
                if (!btn) return "no_btn";
                if (btn.disabled || btn.classList.contains('ant-btn-loading')) return "loading";
                btn.click();
                return "clicked";
            })()
            """
            await c_sp.eval(click_done_js)

            # Xác nhận modal thực sự đóng (tránh khựng tại form lỗi ảnh/link)
            saved_ok = False
            modal_err = ""
            for step_i in range(16):
                await asyncio.sleep(1.0)
                st_save = await c_sp.eval("""
                (() => {
                    const modals = Array.from(document.querySelectorAll('.ant-modal')).filter(m => window.getComputedStyle(m).display !== 'none' && m.offsetParent !== null);
                    const mainModal = modals.find(m => (m.innerText || '').includes('Thông tin cơ bản')) || modals[0];
                    const errEl = document.querySelector('.ant-form-item-explain-error, .ant-message-error');
                    const errTxt = errEl ? (errEl.innerText || '').trim() : '';
                    return { modalOpen: !!mainModal, errTxt };
                })()
                """)
                if isinstance(st_save, dict):
                    if st_save.get("errTxt"):
                        modal_err = st_save["errTxt"]
                    if not st_save.get("modalOpen"):
                        saved_ok = True
                        break
                if step_i in (2, 5, 8) and not modal_err:
                    await c_sp.eval(click_done_js)

            if not saved_ok:
                await c_sp.eval("""
                (() => {
                    const modals = Array.from(document.querySelectorAll('.ant-modal')).filter(m => window.getComputedStyle(m).display !== 'none' && m.offsetParent !== null);
                    const topModal = modals[modals.length - 1];
                    if (topModal) topModal.querySelector('.ant-modal-close')?.click();
                })()
                """)
                await asyncio.sleep(0.5)
                await c_sp.eval("""
                (() => {
                    const confirmBtn = Array.from(document.querySelectorAll('.ant-modal button')).find(b => (b.innerText || '').trim() === 'Đóng');
                    if (confirmBtn) confirmBtn.click();
                })()
                """)
                log(f"  ❌ Thêm sản phẩm '{p_name[:35]}...' bị khựng/lỗi trên Trang sản phẩm Zalo: {modal_err or 'Modal không đóng sau 16s'}")
                failed_list.append(p_name)
                continue

            log(f"  🎉 Đã lưu sản phẩm '{p_name[:35]}...' vào Trang sản phẩm Zalo thành công!")
            added_list.append(p_name)

    return {
        "success": len(failed_list) == 0,
        "added": added_list,
        "existing": existing_list,
        "failed": failed_list,
        "count_added": len(added_list),
        "count_existing": len(existing_list),
        "error": f"Thiếu ảnh hoặc lỗi lưu {len(failed_list)} sản phẩm vào Trang sản phẩm Zalo ({', '.join(failed_list)})" if failed_list else "",
    }


def sync_zalo_products_from_csv(
    brand_key: str,
    video_path: Optional[str] = None,
    csv_path: Optional[str] = None,
    log_cb=None
) -> Dict[str, Any]:
    """
    Entry point đồng bộ để thêm sản phẩm trong CSV vào Zalo Creator Trang sản phẩm.
    Áp dụng riêng cho 'noi_that_dung_that' và 'dung_roi_moi_noi'.
    """
    def log(msg):
        if log_cb:
            log_cb(msg)
        else:
            print(msg)

    if brand_key not in ["noi_that_dung_that", "dung_roi_moi_noi", "review_that_viec_that"]:
        return {"success": True, "skipped": True, "message": f"Kênh {brand_key} không thuộc diện Zalo Video"}

    folder_path = ""
    if csv_path and os.path.exists(csv_path):
        folder_path = os.path.dirname(os.path.abspath(csv_path))
    elif video_path:
        raw_vp = video_path.strip('"').strip("'")
        if os.path.isabs(raw_vp):
            folder_path = raw_vp if os.path.isdir(raw_vp) else os.path.dirname(raw_vp)
        else:
            try:
                brands_p = os.path.join(AFFILIATE_ROOT, "post1", "POST", "config", "brands.json")
                with open(brands_p, "r", encoding="utf-8") as bf:
                    brands = json.load(bf)
                fname = brands.get(brand_key, {}).get("folder", brand_key)
                cand_list = [
                    os.path.join(AFFILIATE_ROOT, fname, raw_vp),
                    os.path.join(AFFILIATE_ROOT, fname, "Video_việt_hóa", "Video chưa đăng", raw_vp),
                    os.path.join(AFFILIATE_ROOT, fname, "video_việt_hóa", "video chưa đăng", raw_vp),
                    os.path.join(AFFILIATE_ROOT, fname, "Video_việt_hóa", "video đã đăng", raw_vp),
                    os.path.join(AFFILIATE_ROOT, fname, "video_việt_hóa", "video đã đăng", raw_vp),
                ]
                for c in cand_list:
                    if os.path.exists(c):
                        folder_path = c if os.path.isdir(c) else os.path.dirname(c)
                        break
            except Exception:
                pass

    if not folder_path or not os.path.exists(folder_path):
        return {"success": False, "message": f"Không xác định được thư mục chứa video/csv: {folder_path}"}

    prods = extract_all_zalo_products(folder_path, csv_path=csv_path, video_path=video_path)
    if not prods:
        return {"success": False, "message": f"Không tìm thấy link sản phẩm Zalo Video trong thư mục {folder_path}"}

    adspower_map = {
        "noi_that_dung_that": "k1grxqdq",
        "dung_roi_moi_noi": "k1gue5tx"
    }
    adspower_id = adspower_map.get(brand_key)

    cdp_port = None
    if get_adspower_cdp_port:
        cdp_port = get_adspower_cdp_port(adspower_id=adspower_id, log_cb=log)
    if not cdp_port:
        return {"success": False, "message": f"Không kết nối được AdsPower profile ({adspower_id})"}

    log(f"🚀 Bắt đầu đồng bộ {len(prods)} sản phẩm Zalo lên Trang sản phẩm (CDP: {cdp_port})...")
    try:
        res = asyncio.run(_async_sync_zalo_shop(cdp_port, prods, log_func=log))
        res["brand_key"] = brand_key
        res["products_count"] = len(prods)
        return res
    except Exception as e:
        log(f"❌ Lỗi đồng bộ sản phẩm Zalo: {e}")
        return {"success": False, "error": str(e)}


if __name__ == "__main__":
    test_vid = os.path.join(AFFILIATE_ROOT, "Nói Thật Dùng Thật", "Video_việt_hóa", "video đã đăng", "đợt 9", "012_Một vài bộ đồ", "012_Một vài bộ đồ.mp4")
    res = upload_zalo_info_adspower(
        video_path=test_vid,
        title="Toàn Món Đồ Cực Xinh Cho Người Ở Một Mình! Bạn Thích Món Nào Nhất? 😍",
        caption="Chia sẻ loạt đồ dùng nhà bếp độc lạ, giá rẻ nhưng chất lượng đỉnh cao cho người ở một mình.",
        adspower_id="k1grxqdq",
        brand_key="noi_that_dung_that"
    )
    print("Test result:", res)
