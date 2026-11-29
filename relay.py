import base64, json, os, sys, urllib.parse, urllib.request
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

TOPIC = os.environ["TOPIC"]
KEY = serialization.load_pem_private_key(os.environ["PRIV_KEY"].encode(), None)
TG = os.environ["TG_TOKEN"]
CHAT = os.environ["TG_CHAT"]
STATE = "state/state.json"


def unseal(s):
    v, ek, iv, ct = s.strip().split(".")
    assert v == "v1"
    raw = KEY.decrypt(base64.b64decode(ek), padding.OAEP(padding.MGF1(hashes.SHA256()), hashes.SHA256(), None))
    return json.loads(AESGCM(raw).decrypt(base64.b64decode(iv), base64.b64decode(ct), None))


def tg(text):
    data = urllib.parse.urlencode({"chat_id": CHAT, "text": text[:4000]}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{TG}/sendMessage", data, timeout=30).read()


def human(d):
    t = f"{d['name']}: {d['come']}"
    if d["come"] != "Не смогу":
        t += f", человек: {d.get('people', 1)}\nПьёт: {d.get('drink')}"
        if d.get("alc"): t += " — " + ", ".join(d["alc"])
        if d.get("strong"): t += " (" + ", ".join(d["strong"]) + ")"
        if d.get("soft"): t += " — " + ", ".join(d["soft"])
        t += "\nЕда: " + ", ".join(d.get("food", []))
        if d.get("noeat"): t += f"\nНе ест: {d['noeat']}"
        if d.get("comment"): t += f"\nКоммент: {d['comment']}"
    return t


def summary(ans):
    from collections import Counter
    go = [d for d in ans.values() if d["come"] != "Не смогу"]
    no = [d["name"] for d in ans.values() if d["come"] == "Не смогу"]
    ppl = sum(int(d.get("people", 1)) for d in go)
    alc, strong, soft, food = Counter(), Counter(), Counter(), Counter()
    drink = Counter(d.get("drink") for d in go)
    for d in go:
        alc.update(d.get("alc", [])); strong.update(d.get("strong", []))
        soft.update(d.get("soft", [])); food.update(d.get("food", []))
    fmt = lambda c: ", ".join(f"{k} {v}" for k, v in c.most_common()) or "—"
    lines = [
        f"📊 ИТОГО: анкет {len(ans)}, придут {len(go)} (людей {ppl})",
        f"Пьют: да {drink['Да']}, немного {drink['Немного']}, нет {drink['Нет']}",
        f"🍺 {fmt(alc)}",
    ]
    if strong: lines.append(f"🥃 крепкое: {fmt(strong)}")
    if soft: lines.append(f"🧃 {fmt(soft)}")
    lines.append(f"🍽 {fmt(food)}")
    noeat = [f"{d['name']}: {d['noeat']}" for d in go if d.get("noeat")]
    if noeat: lines.append("⚠️ Не едят: " + "; ".join(noeat))
    lines.append("Придут: " + ", ".join(f"{d['name']}" + (f" +{int(d.get('people',1))-1}" if int(d.get('people',1)) > 1 else "") for d in go))
    if no: lines.append("Не смогут: " + ", ".join(no))
    return "\n".join(lines)


os.makedirs("state", exist_ok=True)
st = json.load(open(STATE, encoding="utf-8")) if os.path.exists(STATE) else {"since": "all", "answers": {}}
url = f"https://ntfy.sh/{TOPIC}/json?poll=1&since={st['since']}"
new = []
with urllib.request.urlopen(url, timeout=60) as r:
    for line in r.read().decode().splitlines():
        ev = json.loads(line)
        if ev.get("event") != "message":
            continue
        st["since"] = ev["id"]
        try:
            d = unseal(ev.get("message", ""))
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

# public thread topic -> posts.json archive + forward to TG
PTOPIC = os.environ.get("PTOPIC")
if PTOPIC:
    arch = json.load(open("posts.json", encoding="utf-8")) if os.path.exists("posts.json") else []
    seen = {p["id"] for p in arch}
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
            keep = {k: p[k] for k in ("t", "name", "text", "come", "people", "drink", "alc", "strong", "soft", "food") if k in p}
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
