import os
import sys
import json
import requests
import shutil
import time

APP_ID = "2678374879231329"
APP_SECRET = "975ca71ab78e1676c5dd4fc356ce337f"
SHORT_LIVED_TOKEN = "EAAmD979AfWEBTMxERWraXMsLBwuO0zZC8YdXo1ZCTsBZCj7WBZCZB6CxWVIqk2ZCO6ZClwy9FfbTkF68iR3KpRFKnGg99zEfOCZCtlN0QdK5dPb7RR5y7jhB36YvWn80GZAvcZAYT8Xn3Oj9ZBygREd3qADhyrOZApQZCGtK4ymZBJavgw7xHdwh35R7Rz9iI0ZBYZB9fzHRlUyQsC4pA0FEg9dPZAYsS20cdQ7ULqrlj7NZCaTiXV3dqGEGVtYJY3vGqqP4xptLoDyGeATpVFOd952wZBzq6jOkdps0ZCBwv1WZA2gZDZD"

POST1_DIR = "/Users/nguyendinhthe/Affiliate/post1"
POST_CONFIG_DIR = os.path.join(POST1_DIR, "POST", "config")
BRANDS_PATH = os.path.join(POST_CONFIG_DIR, "brands.json")
PERM_TOKENS_PATH = os.path.join(POST_CONFIG_DIR, "permanent_meta_tokens.json")
ENV_PATH = os.path.join(POST1_DIR, "POST", ".env")

print("=" * 70)
print("1. ĐỔI TOKEN USER SANG LONG-LIVED USER TOKEN (60 NGÀY)")
print("=" * 70)

resp = requests.get(
    "https://graph.facebook.com/v21.0/oauth/access_token",
    params={
        "grant_type": "fb_exchange_token",
        "client_id": APP_ID,
        "client_secret": APP_SECRET,
        "fb_exchange_token": SHORT_LIVED_TOKEN,
    },
    timeout=30,
)
data_exchange = resp.json()
if "access_token" not in data_exchange:
    print("❌ Lỗi đổi token:", data_exchange)
    sys.exit(1)

long_user_token = data_exchange["access_token"]
print(f"✅ Đổi Long-Lived User Token thành công: {long_user_token[:30]}...")

print("\n" + "=" * 70)
print("2. LẤY DANH SÁCH 18 FANPAGE & INSTAGRAM VỚI PAGE ACCESS TOKEN VĨNH VIỄN")
print("=" * 70)

r_pages = requests.get(
    "https://graph.facebook.com/v21.0/me/accounts",
    params={
        "access_token": long_user_token,
        "fields": "id,name,access_token,instagram_business_account{id,username}",
        "limit": 100
    },
    timeout=30
).json()

pages = r_pages.get("data", [])
print(f"✅ Lấy thành công {len(pages)} Fanpage từ Meta Graph API.")

page_by_id = {str(p["id"]): p for p in pages}
page_by_name = {p["name"].strip().lower(): p for p in pages}

# 3. Cập nhật brands.json
print("\n" + "=" * 70)
print("3. CẬP NHẬT BRANDS.JSON")
print("=" * 70)

shutil.copy2(BRANDS_PATH, BRANDS_PATH + f".bak_{int(time.time())}")

with open(BRANDS_PATH, "r", encoding="utf-8") as f:
    brands = json.load(f)

updated_brands = 0
for b_key, b_cfg in brands.items():
    b_name = b_cfg.get("name", "").strip().lower()
    fb_pid = str(b_cfg.get("facebook", {}).get("page_id", "")).strip()

    p = None
    if fb_pid and fb_pid in page_by_id:
        p = page_by_id[fb_pid]
    elif b_name in page_by_name:
        p = page_by_name[b_name]

    if p:
        pid = str(p["id"])
        ptok = p["access_token"]
        ig_obj = p.get("instagram_business_account") or {}
        ig_id = str(ig_obj.get("id")) if ig_obj.get("id") else None
        ig_user = ig_obj.get("username")

        if "facebook" not in b_cfg:
            b_cfg["facebook"] = {}
        b_cfg["facebook"]["page_id"] = pid
        b_cfg["facebook"]["access_token"] = ptok

        if "instagram" not in b_cfg:
            b_cfg["instagram"] = {}
        b_cfg["instagram"]["access_token"] = ptok
        if ig_id:
            b_cfg["instagram"]["ig_user_id"] = ig_id
        if ig_user:
            b_cfg["instagram"]["username"] = ig_user

        updated_brands += 1
        print(f"  ✅ {b_cfg.get('name')} ({b_key}):")
        print(f"     FB Page: {pid} ({p['name']}) -> Token vĩnh viễn OK")
        if ig_id:
            print(f"     IG ID:   {ig_id} ({ig_user}) -> Token vĩnh viễn OK")
        else:
            print(f"     IG:      Chưa liên kết tài khoản Instagram chuyên nghiệp")

with open(BRANDS_PATH, "w", encoding="utf-8") as f:
    json.dump(brands, f, indent=2, ensure_ascii=False)

print(f"🎉 Đã lưu brands.json thành công ({updated_brands}/{len(brands)} kênh)!")

# 4. Cập nhật permanent_meta_tokens.json
print("\n" + "=" * 70)
print("4. CẬP NHẬT PERMANENT_META_TOKENS.JSON")
print("=" * 70)

shutil.copy2(PERM_TOKENS_PATH, PERM_TOKENS_PATH + f".bak_{int(time.time())}")

with open(PERM_TOKENS_PATH, "r", encoding="utf-8") as f:
    perm_tokens = json.load(f)

perm_tokens["user_access_token"] = long_user_token

for p in pages:
    pid = str(p["id"])
    pname = p["name"]
    ptok = p["access_token"]
    ig_obj = p.get("instagram_business_account") or {}
    ig_id = str(ig_obj.get("id")) if ig_obj.get("id") else None

    # Lưu theo Page ID
    perm_tokens[pid] = ptok

    # Lưu theo Tên kênh
    perm_tokens[pname] = {
        "page_id": pid,
        "page_access_token": ptok,
        "instagram_business_id": ig_id,
        "expires_at": 0
    }

with open(PERM_TOKENS_PATH, "w", encoding="utf-8") as f:
    json.dump(perm_tokens, f, indent=4, ensure_ascii=False)

print(f"🎉 Đã lưu permanent_meta_tokens.json thành công cho tất cả 18 Fanpage!")

# 5. Cập nhật post1/POST/.env
print("\n" + "=" * 70)
print("5. CẬP NHẬT POST/.ENV")
print("=" * 70)

if os.path.exists(ENV_PATH):
    shutil.copy2(ENV_PATH, ENV_PATH + f".bak_{int(time.time())}")
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        env_content = f.read()

    # Cập nhật cho 3 kênh chính trong .env nếu có
    for b_key, b_cfg in brands.items():
        fb_tok = b_cfg.get("facebook", {}).get("access_token")
        ig_tok = b_cfg.get("instagram", {}).get("access_token")
        prefix = b_key.upper()
        if fb_tok:
            import re
            env_content = re.sub(rf"^{prefix}_FB_PAGE_TOKEN=.*$", f"{prefix}_FB_PAGE_TOKEN={fb_tok}", env_content, flags=re.MULTILINE)
        if ig_tok:
            import re
            env_content = re.sub(rf"^{prefix}_IG_ACCESS_TOKEN=.*$", f"{prefix}_IG_ACCESS_TOKEN={ig_tok}", env_content, flags=re.MULTILINE)

    with open(ENV_PATH, "w", encoding="utf-8") as f:
        f.write(env_content)
    print("✅ Đã cập nhật POST/.env thành công!")

print("\n" + "=" * 70)
print("6. XÁC THỰC HOÀN TẤT: KIỂM TRA MỘT SỐ FANPAGE & INSTAGRAM")
print("=" * 70)

test_pids = ["1255088404354418", "1233587473175210", "1176344058906269", "1380052901851002"]
for pid in test_pids:
    if pid in page_by_id:
        p = page_by_id[pid]
        tok = p["access_token"]
        r_test = requests.get(f"https://graph.facebook.com/v21.0/{pid}?fields=id,name&access_token={tok}").json()
        print(f"  Facebook Test [{pid}] {r_test.get('name')}: {'OK' if 'name' in r_test else r_test}")

        ig_obj = p.get("instagram_business_account")
        if ig_obj and ig_obj.get("id"):
            igid = ig_obj["id"]
            r_ig = requests.get(f"https://graph.facebook.com/v21.0/{igid}?fields=id,username&access_token={tok}").json()
            print(f"  Instagram Test [{igid}] @{r_ig.get('username')}: {'OK' if 'username' in r_ig else r_ig}")

print("\n🚀 HOÀN THÀNH 100%!")
