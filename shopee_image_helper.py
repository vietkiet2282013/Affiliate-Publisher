# -*- coding: utf-8 -*-
"""
shopee_image_helper.py
Module da nen tang (macOS & Windows) tai anh san pham Shopee HD de gan nhan Zalo Video:
1. Kiem tra anh san pham da co trong thu muc video (product_*.jpg / .png / .webp).
2. Tra cuu cache chung AFFILIATE_ROOT/shopee_product_cache.json (khop theo URL hoac item_id).
3. Fast-path URL co image_ids=.
4. Cao truc tiep bang trinh duyet da dang nhap:
   - AdsPower CDP (Windows/Mac khi co cdp_port).
   - Google Chrome macOS offscreen AppleScript (khi chay tren Mac).
5. Cuoi cung moi thu Playwright headless / shopee_image_downloader neu co.
"""

import os
import re
import sys
import json
import time
import glob
import shutil
import subprocess
import urllib.parse
import urllib.request
from typing import Optional, Dict, Any

POST1_DIR = os.path.dirname(os.path.abspath(__file__))
AFFILIATE_ROOT = os.path.dirname(POST1_DIR) if os.path.basename(POST1_DIR).lower() == "post1" else POST1_DIR
if sys.platform == "win32" and os.path.exists(r"C:\Affiliate"):
    AFFILIATE_ROOT = r"C:\Affiliate"

CACHE_PATH = os.path.join(AFFILIATE_ROOT, "shopee_product_cache.json")

_BAD_IMG_TOKENS = ("overlay", "frame", "mukloys8urrbd2", "icon", "avatar", "badge", "logo", "sprite", "placeholder")


def normalize_shopee_image_url(url: str) -> str:
    """Chuan hoa URL anh Shopee CDN de lay anh HD goc."""
    u = str(url or "").strip()
    if not u:
        return ""
    if u.startswith("//"):
        u = "https:" + u
    if "susercontent.com" not in u:
        return u
    u = re.sub(r"@resize_[^/?#]+", "", u)
    u = re.sub(r"@[^/?#]+$", "", u)
    u = re.sub(r"_tn(?:\?.*)?$", "", u)
    return u


def _extract_shop_item_key(url: str) -> str:
    u = str(url or "").strip()
    m = re.search(r"-i\.(\d+)\.(\d+)", u)
    if m:
        return f"item:{m.group(1)}.{m.group(2)}"
    m2 = re.search(r"/product/(\d+)/(\d+)", u)
    if m2:
        return f"item:{m2.group(1)}.{m2.group(2)}"
    return ""


def _load_cache() -> Dict[str, Any]:
    if os.path.exists(CACHE_PATH):
        try:
            with open(CACHE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            pass
    return {}


def _save_cache(cache: Dict[str, Any]):
    try:
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def cache_shopee_product_image(raw_url: str, title: str = "", image_url: str = "", saved_path: str = ""):
    """Luu anh/tieu de san pham vao shopee_product_cache.json (chi luu khi co image_url hop le)."""
    clean_img = normalize_shopee_image_url(image_url)
    if not raw_url or not clean_img:
        return
    cache = _load_cache()
    entry = {
        "success": True,
        "raw_url": raw_url,
        "resolved_url": raw_url,
        "title": title or "",
        "image_url": clean_img,
        "saved_path": saved_path or "",
        "updated_at": int(time.time()),
    }
    cache[raw_url] = entry
    item_key = _extract_shop_item_key(raw_url)
    if item_key:
        cache[item_key] = entry
    _save_cache(cache)


def _is_valid_image_file(path: str, min_bytes: int = 3000) -> bool:
    if not path or not os.path.exists(path):
        return False
    try:
        if os.path.getsize(path) < min_bytes:
            return False
        with open(path, "rb") as f:
            head = f.read(16)
        if head.startswith(b"\xff\xd8\xff"):  # JPEG
            return True
        if head.startswith(b"\x89PNG\r\n\x1a\n"):  # PNG
            return True
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":  # WEBP
            return True
        if head.startswith(b"GIF8"):
            return True
        return False
    except Exception:
        return False


def download_image_bytes(img_url: str, out_path: str) -> bool:
    """Tai anh tu URL va kiem tra dinh dang JPEG/PNG/WEBP hop le."""
    clean_u = normalize_shopee_image_url(img_url)
    if not clean_u:
        return False
    try:
        req = urllib.request.Request(
            clean_u,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Referer": "https://shopee.vn/",
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            },
        )
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = resp.read()
        with open(out_path, "wb") as f:
            f.write(data)
        if _is_valid_image_file(out_path):
            return True
        try:
            os.remove(out_path)
        except Exception:
            pass
    except Exception:
        pass
    return False


def _extract_slug_title(url: str) -> str:
    try:
        parsed = urllib.parse.urlparse(url or "")
        path = parsed.path.strip("/")
        if "-i." in path:
            slug = path.split("-i.")[0]
            name = urllib.parse.unquote(slug).replace("-", " ").strip()
            if name and not name.startswith("product") and not name.startswith("opaanlp"):
                return name
    except Exception:
        pass
    return ""


def _resolve_short_url(url: str) -> str:
    u = str(url or "").strip()
    if not u:
        return ""
    if any(d in u for d in ("s.shopee.vn", "shope.ee", "vn.shp.ee")):
        try:
            import requests
            r = requests.get(
                u,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                allow_redirects=True,
                timeout=10,
            )
            if r.url:
                return r.url
        except Exception:
            pass
    return u


def _find_existing_local_image(save_dir: str, file_prefix: str = "product_1") -> str:
    if not save_dir or not os.path.isdir(save_dir):
        return ""
    cands = [
        os.path.join(save_dir, f"{file_prefix}_hd.jpg"),
        os.path.join(save_dir, f"{file_prefix}.jpg"),
        os.path.join(save_dir, f"{file_prefix}.png"),
        os.path.join(save_dir, f"{file_prefix}.webp"),
        os.path.join(save_dir, f"shopee_{file_prefix}.jpg"),
    ]
    for c in cands:
        if _is_valid_image_file(c):
            return c
    for ext in ("jpg", "jpeg", "png", "webp"):
        for pc in glob.glob(os.path.join(save_dir, f"{file_prefix}_*.{ext}")):
            bn = os.path.basename(pc).lower()
            if "frame" not in bn and "thumb" not in bn and _is_valid_image_file(pc):
                return pc
    return ""


def _scrape_via_cdp_port(cdp_port: int, product_url: str, title_hint: str = "") -> str:
    """Dung trinh duyet AdsPower dang mo (da dang nhap san) mo tab tam de lay anh HD Shopee."""
    if not cdp_port:
        return ""
    try:
        import requests
        import asyncio
        import websockets
    except Exception:
        return ""

    async def _run() -> str:
        page_id = None
        try:
            new_tab = requests.put(
                f"http://127.0.0.1:{cdp_port}/json/new?about:blank",
                timeout=8,
            ).json()
            page_id = new_tab.get("id")
            ws_url = new_tab.get("webSocketDebuggerUrl")
            if not ws_url:
                return ""

            async with websockets.connect(ws_url, max_size=20 * 1024 * 1024) as ws:
                req_id = 0

                async def _eval_js(expr: str):
                    nonlocal req_id
                    req_id += 1
                    rid = req_id
                    await ws.send(json.dumps({
                        "id": rid,
                        "method": "Runtime.evaluate",
                        "params": {"expression": expr, "returnByValue": True},
                    }))
                    while True:
                        raw = await asyncio.wait_for(ws.recv(), timeout=12.0)
                        msg = json.loads(raw)
                        if msg.get("id") == rid:
                            return msg.get("result", {}).get("result", {}).get("value")

                async def _nav(u: str):
                    nonlocal req_id
                    req_id += 1
                    rid = req_id
                    await ws.send(json.dumps({"id": rid, "method": "Page.navigate", "params": {"url": u}}))
                    await asyncio.sleep(0.3)

                await _nav(product_url)

                js_grab_imgs = '''(() => {
                    const urlNow = window.location.href || '';
                    if (urlNow.includes('/buyer/login') || urlNow.includes('verify')) {
                        return { loginWall: true, imgs: [] };
                    }
                    const bad = ['overlay', 'frame', 'mukloys8urrbd2', 'icon', 'avatar', 'badge', 'logo', 'sprite'];
                    const imgs = [];
                    const og = document.querySelector('meta[property="og:image"]');
                    if (og && og.content && og.content.includes('susercontent.com')) {
                        imgs.push(og.content);
                    }
                    for (const img of Array.from(document.querySelectorAll('img'))) {
                        const src = img.src || img.getAttribute('data-src') || '';
                        if (!src || !src.includes('susercontent.com')) continue;
                        const low = src.toLowerCase();
                        if (bad.some(b => low.includes(b))) continue;
                        const r = img.getBoundingClientRect();
                        if (r.width > 0 && r.width < 90) continue;
                        imgs.push(src);
                    }
                    return { loginWall: false, imgs: imgs.slice(0, 8) };
                })()'''

                for _ in range(7):
                    await asyncio.sleep(1.2)
                    res = await _eval_js(js_grab_imgs)
                    if isinstance(res, dict) and res.get("imgs"):
                        return normalize_shopee_image_url(res["imgs"][0])
                    if isinstance(res, dict) and res.get("loginWall"):
                        break

                # Fallback tim bang Shopee search trong AdsPower neu trang chi tiet doi dang nhap
                kw = (title_hint or _extract_slug_title(product_url) or "").strip()
                if kw:
                    q = urllib.parse.quote(" ".join(kw.split()[:8]))
                    await _nav(f"https://shopee.vn/search?keyword={q}&sortBy=sales")
                    for _ in range(6):
                        await asyncio.sleep(1.2)
                        res2 = await _eval_js(js_grab_imgs)
                        if isinstance(res2, dict) and res2.get("imgs"):
                            return normalize_shopee_image_url(res2["imgs"][0])
        except Exception:
            pass
        finally:
            if page_id:
                try:
                    requests.get(f"http://127.0.0.1:{cdp_port}/json/close/{page_id}", timeout=3)
                except Exception:
                    pass
        return ""

    try:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                return pool.submit(asyncio.run, _run()).result(timeout=35)
        return asyncio.run(_run())
    except Exception:
        return ""


def _scrape_via_mac_chrome(product_url: str, title_hint: str = "") -> str:
    """Dung Google Chrome dang mo tren macOS (cua so an ngoai man hinh) de lay anh Shopee."""
    if sys.platform != "darwin":
        return ""
    tok = f"imgtok_{int(time.time() * 1000)}"
    sep = "&" if "?" in product_url else "?"
    target_u = f"{product_url}{sep}_imgtok={tok}"

    nav_script = f'''
    tell application "Google Chrome"
        set bgWin to make new window with properties {{bounds:{{4000, 4000, 4800, 4800}}}}
        set URL of active tab of bgWin to "{target_u}"
    end tell
    '''
    close_script = f'''
    tell application "Google Chrome"
        repeat with w in windows
            try
                repeat with t in tabs of w
                    if (URL of t) contains "{tok}" then
                        close t
                    end if
                end repeat
            end try
        end repeat
    end tell
    '''
    js_extract = '''(function() {
        var u = window.location.href || '';
        if (u.indexOf('/buyer/login') !== -1) return 'LOGIN_WALL';
        var bad = ['overlay', 'frame', 'mukloys8urrbd2', 'icon', 'avatar', 'badge', 'logo', 'sprite'];
        var og = document.querySelector('meta[property="og:image"]');
        if (og && og.content && og.content.indexOf('susercontent.com') !== -1) return og.content;
        var imgs = document.querySelectorAll('img');
        for (var i = 0; i < imgs.length; i++) {
            var s = imgs[i].src || imgs[i].getAttribute('data-src') || '';
            if (!s || s.indexOf('susercontent.com') === -1) continue;
            var low = s.toLowerCase();
            var isBad = false;
            for (var j = 0; j < bad.length; j++) { if (low.indexOf(bad[j]) !== -1) { isBad = true; break; } }
            if (isBad) continue;
            var r = imgs[i].getBoundingClientRect();
            if (r.width > 0 && r.width < 90) continue;
            return s;
        }
        return '';
    })()'''

    try:
        subprocess.run(["osascript", "-e", nav_script], capture_output=True, text=True, timeout=8)
        escaped_js = js_extract.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
        read_script = f'''
        tell application "Google Chrome"
            repeat with w in windows
                repeat with t in tabs of w
                    if (URL of t) contains "{tok}" then
                        return execute t javascript "{escaped_js}"
                    end if
                end repeat
            end repeat
            return ""
        end tell
        '''
        for _ in range(7):
            time.sleep(1.2)
            r = subprocess.run(["osascript", "-e", read_script], capture_output=True, text=True, timeout=8)
            val = (r.stdout or "").strip()
            if val == "LOGIN_WALL":
                break
            if val and "susercontent.com" in val:
                return normalize_shopee_image_url(val)

        # Fallback sang search page neu trang chi tiet doi login
        kw = (title_hint or _extract_slug_title(product_url) or "").strip()
        if kw:
            q = urllib.parse.quote(" ".join(kw.split()[:8]))
            search_u = f"https://shopee.vn/search?keyword={q}&sortBy=sales&_imgtok={tok}"
            upd_script = f'''
            tell application "Google Chrome"
                repeat with w in windows
                    repeat with t in tabs of w
                        if (URL of t) contains "{tok}" then
                            set URL of t to "{search_u}"
                            return "ok"
                        end if
                    end repeat
                end repeat
            end tell
            '''
            subprocess.run(["osascript", "-e", upd_script], capture_output=True, text=True, timeout=8)
            for _ in range(6):
                time.sleep(1.2)
                r2 = subprocess.run(["osascript", "-e", read_script], capture_output=True, text=True, timeout=8)
                val2 = (r2.stdout or "").strip()
                if val2 and "susercontent.com" in val2:
                    return normalize_shopee_image_url(val2)
    except Exception:
        pass
    finally:
        try:
            subprocess.run(["osascript", "-e", close_script], capture_output=True, text=True, timeout=6)
        except Exception:
            pass
    return ""


def fetch_shopee_image_with_fallbacks(
    raw_url: str,
    save_dir: str,
    file_prefix: str = "product_1",
    title_hint: str = "",
    cdp_port: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Co gang tai anh san pham Shopee HD bang tat ca nguon kha dung.
    Tra ve dict: {success, title, image_url, saved_path}.
    """
    existing = _find_existing_local_image(save_dir, file_prefix=file_prefix)
    if existing:
        return {
            "success": True,
            "raw_url": raw_url,
            "title": title_hint or _extract_slug_title(raw_url),
            "image_url": "",
            "saved_path": existing,
        }

    resolved_url = _resolve_short_url(raw_url)
    title = (title_hint or _extract_slug_title(resolved_url) or _extract_slug_title(raw_url) or "").strip()

    std_path = os.path.join(save_dir, f"{file_prefix}.jpg") if save_dir else ""
    img_url = ""

    # 1. Tra cache chung
    cache = _load_cache()
    item_key = _extract_shop_item_key(resolved_url) or _extract_shop_item_key(raw_url)
    for ck in (raw_url, resolved_url, item_key):
        if ck and ck in cache and isinstance(cache[ck], dict):
            c_entry = cache[ck]
            c_saved = c_entry.get("saved_path") or ""
            if c_saved and _is_valid_image_file(c_saved) and std_path:
                try:
                    os.makedirs(save_dir, exist_ok=True)
                    if os.path.abspath(c_saved) != os.path.abspath(std_path):
                        shutil.copyfile(c_saved, std_path)
                    return {
                        "success": True,
                        "raw_url": raw_url,
                        "title": title or c_entry.get("title") or "",
                        "image_url": c_entry.get("image_url") or "",
                        "saved_path": std_path,
                    }
                except Exception:
                    pass
            if c_entry.get("image_url"):
                img_url = normalize_shopee_image_url(c_entry["image_url"])
                if not title and c_entry.get("title"):
                    title = c_entry["title"]
                break

    # 2. Fast-path image_ids=
    if not img_url and "image_ids=" in resolved_url:
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(resolved_url).query)
            if qs.get("image_ids"):
                img_url = f"https://down-vn.img.susercontent.com/file/{qs['image_ids'][0]}"
        except Exception:
            pass

    # Neu da co img_url (tu cache / image_ids), thu tai ve luon
    if img_url and std_path and download_image_bytes(img_url, std_path):
        cache_shopee_product_image(resolved_url or raw_url, title=title, image_url=img_url, saved_path=std_path)
        return {
            "success": True,
            "raw_url": raw_url,
            "title": title,
            "image_url": img_url,
            "saved_path": std_path,
        }

    # 3. Cao qua trinh duyet AdsPower CDP (dang mo san & da dang nhap)
    if cdp_port and (resolved_url or raw_url):
        scraped = _scrape_via_cdp_port(cdp_port, resolved_url or raw_url, title_hint=title)
        if scraped and std_path and download_image_bytes(scraped, std_path):
            cache_shopee_product_image(resolved_url or raw_url, title=title, image_url=scraped, saved_path=std_path)
            return {
                "success": True,
                "raw_url": raw_url,
                "title": title,
                "image_url": scraped,
                "saved_path": std_path,
            }

    # 4. Cao qua Google Chrome macOS (offscreen AppleScript)
    if sys.platform == "darwin" and (resolved_url or raw_url):
        scraped_mac = _scrape_via_mac_chrome(resolved_url or raw_url, title_hint=title)
        if scraped_mac and std_path and download_image_bytes(scraped_mac, std_path):
            cache_shopee_product_image(resolved_url or raw_url, title=title, image_url=scraped_mac, saved_path=std_path)
            return {
                "success": True,
                "raw_url": raw_url,
                "title": title,
                "image_url": scraped_mac,
                "saved_path": std_path,
            }

    # 5. Cuoi cung thu shopee_image_downloader cu (neu co trong AFFILIATE_ROOT)
    try:
        if AFFILIATE_ROOT not in sys.path:
            sys.path.append(AFFILIATE_ROOT)
        import shopee_image_downloader
        res_old = shopee_image_downloader.fetch_shopee_product(resolved_url or raw_url, save_dir=save_dir, file_prefix=file_prefix)
        saved_old = (res_old or {}).get("saved_path") or ""
        if saved_old and _is_valid_image_file(saved_old):
            cache_shopee_product_image(resolved_url or raw_url, title=title or (res_old or {}).get("title", ""), image_url=(res_old or {}).get("image_url", ""), saved_path=saved_old)
            return {
                "success": True,
                "raw_url": raw_url,
                "title": title or (res_old or {}).get("title", ""),
                "image_url": (res_old or {}).get("image_url", ""),
                "saved_path": saved_old,
            }
    except Exception:
        pass

    return {
        "success": False,
        "raw_url": raw_url,
        "title": title,
        "image_url": "",
        "saved_path": "",
    }
