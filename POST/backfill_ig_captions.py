#!/usr/bin/env python3
"""Tự động bổ sung Caption cho các Reel Instagram bị thiếu caption qua AdsPower CDP."""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
from playwright.sync_api import sync_playwright

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(BASE_DIR, "empty_ig_captions_to_fix.json")
BRANDS_PATH = os.path.join(BASE_DIR, "config", "brands.json")


def find_cdp_url(profile_id: str):
    """Tìm cổng AdsPower Local API (50325..50334) và khởi chạy/kết nối profile."""
    for port in range(50325, 50335):
        base = f"http://127.0.0.1:{port}"
        try:
            with urllib.request.urlopen(f"{base}/status", timeout=1.5) as r:
                if r.status != 200:
                    continue
        except Exception:
            continue

        try:
            with urllib.request.urlopen(f"{base}/api/v1/browser/active?user_id={profile_id}", timeout=3) as r:
                d = json.loads(r.read().decode("utf-8"))
                if d.get("code") == 0 and (d.get("data") or {}).get("status") == "Active":
                    ws = (d.get("data") or {}).get("ws", {}).get("puppeteer")
                    if ws:
                        return ws, True, port
            with urllib.request.urlopen(f"{base}/api/v1/browser/start?user_id={profile_id}", timeout=25) as r:
                d = json.loads(r.read().decode("utf-8"))
                if d.get("code") == 0:
                    ws = (d.get("data") or {}).get("ws", {}).get("puppeteer")
                    if ws:
                        return ws, False, port
        except Exception:
            pass
    return None, False, None


def stop_profile(profile_id: str, port: int):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/browser/stop?user_id={profile_id}", timeout=5)
    except Exception:
        pass


def verify_caption_via_api(media_id: str, access_token: str) -> str:
    if not media_id or not access_token:
        return ""
    try:
        url = f"https://graph.facebook.com/v22.0/{media_id}?fields=caption&access_token={access_token}"
        with urllib.request.urlopen(url, timeout=10) as r:
            d = json.loads(r.read().decode("utf-8"))
            return (d.get("caption") or "").strip()
    except Exception:
        return ""


def edit_reel_caption_via_profile(page, username: str, permalink: str, caption_text: str) -> bool:
    m = re.search(r"/reel/([^/?]+)", permalink)
    if not m:
        print(f"  ⚠️ Không tách được shortcode từ {permalink}")
        return False
    shortcode = m.group(1)

    prof_url = f"https://www.instagram.com/{username}/" if username else permalink
    page.goto(prof_url, wait_until="domcontentloaded", timeout=35000)
    time.sleep(3.0)

    # Tìm và click đúng thumbnail bài viết / Reel trên trang cá nhân (cuộn tối đa 6 lần nếu bài cũ hơn)
    clicked_thumb = False
    for _scroll in range(6):
        thumb = page.locator(f'a[href*="/{shortcode}/"]').first
        try:
            if thumb.is_visible(timeout=1500):
                thumb.scroll_into_view_if_needed()
                thumb.click()
                clicked_thumb = True
                break
        except Exception:
            pass
        page.mouse.wheel(0, 1400)
        time.sleep(1.2)

    if not clicked_thumb:
        print(f"  ⚠️ Không tìm thấy Reel {shortcode} trên trang cá nhân @{username}")
        return False

    time.sleep(2.5)

    # 1. Bấm nút "..." ("Lựa chọn khác" / "More options") trong dialog bài viết
    more_loc = page.locator(
        'div[role="dialog"] svg[aria-label="Lựa chọn khác"], '
        'div[role="dialog"] svg[aria-label="More options"], '
        'div[role="dialog"] svg[aria-label="Tùy chọn khác"], '
        'div[role="dialog"] [aria-label="Lựa chọn khác"], '
        'div[role="dialog"] [aria-label="More options"]'
    ).first
    try:
        more_loc.wait_for(state="visible", timeout=5000)
        more_loc.evaluate("el => (el.closest('[role=\"button\"], button') || el).click()")
    except Exception:
        print(f"  ⚠️ Không tìm thấy nút 'Lựa chọn khác' trong modal {shortcode}")
        return False
    time.sleep(1.5)

    # 2. Bấm "Chỉnh sửa" / "Edit"
    clicked_edit = page.evaluate("""() => {
      const els = Array.from(document.querySelectorAll('div[role="dialog"] button, div[role="dialog"] [role="button"], span'));
      const target = els.find(el => {
        const t = (el.innerText || '').trim();
        return t === 'Chỉnh sửa' || t === 'Edit';
      });
      if (target) {
        (target.closest('button, [role="button"]') || target).click();
        return true;
      }
      return false;
    }""")
    if not clicked_edit:
        print(f"  ⚠️ Không thấy nút 'Chỉnh sửa' cho {shortcode}")
        return False
    time.sleep(2.0)

    # 3. Tìm ô nhập caption Lexical & điền caption (ưu tiên data-lexical-editor tránh nhầm ô bình luận)
    cap_selectors = [
        'div[role="dialog"] div[data-lexical-editor="true"][contenteditable="true"]',
        'div[role="dialog"] div[aria-label*="chú thích" i][contenteditable="true"]',
        'div[role="dialog"] div[aria-label*="caption" i][contenteditable="true"]',
        'div[role="dialog"] div[role="textbox"][contenteditable="true"]',
    ]
    cap_box = None
    for _wait in range(6):
        for sel in cap_selectors:
            loc = page.locator(sel).last
            try:
                if loc.is_visible(timeout=800):
                    cap_box = loc
                    break
            except Exception:
                pass
        if cap_box:
            break
        time.sleep(0.8)

    if not cap_box:
        print(f"  ⚠️ Không tìm thấy ô nhập chú thích khi chỉnh sửa {shortcode}")
        return False

    cap_box.click()
    time.sleep(0.3)
    try:
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.press("Backspace")
    except Exception:
        pass
    time.sleep(0.2)
    page.keyboard.insert_text(caption_text)
    time.sleep(1.0)

    typed_txt = ""
    try:
        typed_txt = (cap_box.inner_text() or "").strip()
    except Exception:
        pass
    if not typed_txt:
        cap_box.click()
        page.keyboard.type(caption_text, delay=8)
        time.sleep(1.0)

    # 4. Bấm "Xong" / "Done" bằng Playwright mouse click (kích hoạt React handler)
    done_loc = page.locator(
        'div[role="dialog"] div[role="button"]:text-is("Xong"), '
        'div[role="dialog"] button:text-is("Xong"), '
        'div[role="dialog"] div[role="button"]:text-is("Done"), '
        'div[role="dialog"] button:text-is("Done")'
    ).last
    try:
        done_loc.wait_for(state="visible", timeout=5000)
        done_loc.click()
    except Exception as e:
        print(f"  ⚠️ Không bấm được nút 'Xong' cho {shortcode}: {e}")
        return False

    time.sleep(3.5)
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--brand", default="", help="Chỉ chạy cho brand_key cụ thể")
    args = parser.parse_args()

    if not os.path.exists(DATA_PATH):
        print(f"❌ Không tìm thấy {DATA_PATH}")
        sys.exit(1)

    with open(DATA_PATH, "r", encoding="utf-8") as f:
        items = json.load(f)

    brands = {}
    if os.path.exists(BRANDS_PATH):
        with open(BRANDS_PATH, "r", encoding="utf-8") as f:
            brands = json.load(f)

    pending = [
        it for it in items
        if not it.get("fixed") and (not args.brand or it.get("brand_key") == args.brand)
    ]
    print(f"📋 Tổng số Reel cần thêm caption: {len(pending)}")
    if not pending:
        print("✅ Không còn Reel nào cần bổ sung caption!")
        return

    by_profile = {}
    for it in pending:
        aid = it.get("adspower_id")
        if aid:
            by_profile.setdefault(aid, []).append(it)

    with sync_playwright() as p:
        for aid, group in by_profile.items():
            bkey = group[0].get("brand_key")
            bname = group[0].get("brand_name") or bkey
            b_cfg = brands.get(bkey, {})
            ig_cfg = b_cfg.get("instagram") or {}
            username = (ig_cfg.get("username") or "").lstrip("@")
            tok = ig_cfg.get("access_token") or ""

            print(f"\n🚀 Kết nối AdsPower profile {aid} ({bname} @{username}) — {len(group)} Reel...")
            ws, was_active, port = find_cdp_url(aid)
            if not ws:
                print(f"  ❌ Không kết nối được AdsPower profile {aid}.")
                continue
            try:
                browser = p.chromium.connect_over_cdp(ws)
                context = browser.contexts[0]
                page = context.new_page()
                for it in group:
                    perm = it["permalink"]
                    mid = it.get("media_id", "")
                    cur_cap = verify_caption_via_api(mid, tok)
                    if cur_cap:
                        it["fixed"] = True
                        with open(DATA_PATH, "w", encoding="utf-8") as wf:
                            json.dump(items, wf, ensure_ascii=False, indent=2)
                        print(f"  ℹ️ Đã có caption sẵn ({len(cur_cap)} ký tự): {perm}")
                        continue

                    print(f"  ✏️ [{bname}] {perm} ...")
                    ok = edit_reel_caption_via_profile(page, username, perm, it["caption"])
                    if ok:
                        new_cap = verify_caption_via_api(mid, tok)
                        if new_cap:
                            it["fixed"] = True
                            with open(DATA_PATH, "w", encoding="utf-8") as wf:
                                json.dump(items, wf, ensure_ascii=False, indent=2)
                            print(f"  ✅ Đã cập nhật & xác nhận caption qua API ({len(new_cap)} ký tự)!")
                        else:
                            print(f"  ⚠️ Đã bấm Xong nhưng API chưa thấy caption cho {perm} — thử lại lần sau.")
                try:
                    page.close()
                except Exception:
                    pass
            except Exception as e:
                print(f"  ❌ Lỗi profile {aid}: {e}")
            finally:
                if not was_active and port:
                    stop_profile(aid, port)


if __name__ == "__main__":
    main()
