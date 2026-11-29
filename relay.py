import base64, hashlib, json, os, sys, urllib.parse, urllib.request
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

TOPIC = os.environ["TOPIC"]
KEY = serialization.load_pem_private_key(os.environ["PRIV_KEY"].encode(), None)
TG = os.environ["TG_TOKEN"]
CHAT = os.environ["TG_CHAT"]
STATE = "state/state.json"
ADMIN_HASH = "8e9b669109df89620b94f2387dc53206a82ddc71d658f8f7a2b3a9b417370d3e"


def unseal(s):
    v, ek, iv, ct = s.strip().split(".")
    assert v == "v1"
    raw = KEY.decrypt(base64.b64decode(ek), padding.OAEP(padding.MGF1(hashes.SHA256()), hashes.SHA256(), None))
    return json.loads(AESGCM(raw).decrypt(base64.b64decode(iv), base64.b64decode(ct), None))


def tg(text):
    data = urllib.parse.urlencode({"chat_id": CHAT, "text": text[:4000]}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{TG}/sendMessage", data, timeout=30).read()


DRINK = {"Тусить": "буду жостко тусить", "Бокальчик": "бокальчик для блеска глаз", "ЗОЖ": "я ЗОЖ"}


def human(d):
    t = f"{d['name']}: {d['come']}"
    if d["come"] != "Нет":
        t += f"\nАлкоголь: {DRINK.get(d.get('drink'), d.get('drink'))}"
        food = d.get("food")
        t += "\nГорячее: " + (food if isinstance(food, str) else ", ".join(food or []))
    return t


def summary(ans):
    from collections import Counter
    ans = {k: d for k, d in ans.items() if d["come"] == "Нет" or d.get("drink") in DRINK}
    go = [d for d in ans.values() if d["come"] != "Нет"]
    no = [d["name"] for d in ans.values() if d["come"] == "Нет"]
    drink = Counter(DRINK.get(d.get("drink"), d.get("drink")) for d in go)
    food = Counter(d["food"] for d in go if isinstance(d.get("food"), str))
    fmt = lambda c: ", ".join(f"{k} {v}" for k, v in c.most_common()) or "—"
    lines = [
        f"📊 ИТОГО: анкет {len(ans)}, придут {len(go)}",
        f"🥂 {fmt(drink)}",
        f"🍖 мясо {food['Мясо']}, рыба {food['Рыба']}, оба ок {food['Оба ок']}",
        "Придут: " + ", ".join(d["name"] + (" (позже)" if d["come"] == "Позже" else "") for d in go),
    ]
    if no: lines.append("Не смогут: " + ", ".join(no))
    return "\n".join(lines)


os.makedirs("state", exist_ok=True)
st = json.load(open(STATE, encoding="utf-8")) if os.path.exists(STATE) else {"since": "all", "answers": {}}
url = f"https://ntfy.sh/{TOPIC}/json?poll=1&since={st['since']}"
new = []
dels = []
with urllib.request.urlopen(url, timeout=60) as r:
    for line in r.read().decode().splitlines():
        ev = json.loads(line)
        if ev.get("event") != "message":
            continue
        st["since"] = ev["id"]
        try:
            d = unseal(ev.get("message", ""))
            if d.get("t") == "del":
                if hashlib.sha256(str(d.get("pw", "")).encode()).hexdigest() == ADMIN_HASH:
                    dels += [str(i) for i in d.get("ids", [])][:50]
                else:
                    print("bad admin pw", ev["id"])
                continue
            d["name"] = str(d["name"])[:40]
        except Exception as e:
            print("skip junk", ev["id"], e)
            continue
        key = d["name"].strip().lower()
        if key.startswith("test-"):
            tg("🧪 Тестовая анкета (в итоги не идёт)\n" + human(d))
            continue
        upd = key in st["answers"]
        st["answers"][key] = d
        new.append((d, upd))

deleted = json.load(open("deleted.json", encoding="utf-8")) if os.path.exists("deleted.json") else []
fresh = [i for i in dict.fromkeys(dels) if i not in deleted]
deleted += fresh
json.dump(deleted, open("deleted.json", "w", encoding="utf-8"))

# public thread topic -> posts.json archive + forward to TG
PTOPIC = os.environ.get("PTOPIC")
if PTOPIC:
    arch = json.load(open("posts.json", encoding="utf-8")) if os.path.exists("posts.json") else []
    gone = [p for p in arch if p["id"] in deleted]
    for p in gone:
        tg(f"🗑 Удалён пост {p.get('name')}: " + (p.get("text") or "анкета")[:200])
    arch = [p for p in arch if p["id"] not in deleted]
    seen = {p["id"] for p in arch} | set(deleted)
    url = f"https://ntfy.sh/{PTOPIC}/json?poll=1&since={st.get('since_pub', 'all')}"
    with urllib.request.urlopen(url, timeout=60) as r:
        for line in r.read().decode().splitlines():
            ev = json.loads(line)
            if ev.get("event") != "message":
                continue
            st["since_pub"] = ev["id"]
            if ev["id"] in seen:
                continue
            try:
                p = json.loads(ev["message"])
                assert p.get("t") in ("post", "form")
            except Exception:
                continue
            name = str(p.get("name") or "Аноним")[:40]
            if name.lower().startswith("test-"):
                continue
            keep = {k: p[k] for k in ("t", "name", "text", "come", "drink", "food") if k in p}
            if p["t"] == "post":
                keep["text"] = str(keep.get("text", ""))[:1000]
                if not keep["text"].strip():
                    continue
                tg(f"💬 {name} в треде:\n{keep['text']}")
            keep.update(id=ev["id"], time=ev["time"])
            arch.append(keep); seen.add(ev["id"])
    json.dump(arch, open("posts.json", "w", encoding="utf-8"), ensure_ascii=False, indent=0)

for d, upd in new:
    tg(("✏️ Обновил анкету\n" if upd else "🎄 Новая анкета\n") + human(d))
if new:
    tg(summary(st["answers"]))
json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False)
print("new:", len(new), "total:", len(st["answers"]))
