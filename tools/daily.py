#!/usr/bin/env python3
"""Build the two daily VitaProfi Reels: one vitamin-education video and one
in-stock product video, plus Uzbek captions.

Usage: python3 tools/daily.py [--slot am|am2|md|pm|pm2|exN] [--kids] [YYYY-MM-DD]
  --slot am:           morning post (08:00), files named <date>-am-...
  --slot md:           midday post (14:00), files named <date>-md-...
  --slot pm (default): evening post (20:00), files named <date>-...
  --slot am2 / pm2:    second pair of the morning / evening run (<date>-am2-..., <date>-pm2-...)
  --slot ex1, ex2...:  extra on-demand posts, files named <date>-exN-...
  --kids:              pick a children's product and a children's topic
Each video gets a visual theme (tools/make_video.py THEMES), rotated so that
recent videos never share a look; children's products/topics use the
kids (3-12) or baby (0-3) theme families.
Outputs:
  videos/<date>[-am|-md]-vitamin.mp4, videos/<date>[-am|-md]-product.mp4
  posts/<date>[-am|-md].json   (captions, video URLs, chosen topic/product)
  state/history.json  (what was posted when, to avoid repeats)
"""
import datetime as dt
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES_BASE = "https://nberdikulov1989-cmd.github.io/vitaprofi-reels"
RAW_BASE = "https://raw.githubusercontent.com/nberdikulov1989-cmd/vitaprofi-reels/main"
PRODUCT_REPEAT_DAYS = 30

MONTHS = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul",
          "avgust", "sentyabr", "oktyabr", "noyabr", "dekabr"]
NUT_LABEL = {
    "vitd": "D vitamini", "vitc": "C vitamini", "b": "B vitaminlari", "multi": "Multivitamin",
    "magnesium": "Magniy", "zinc": "Rux", "iron": "Temir", "calcium": "Kalsiy",
    "omega3": "Omega-3", "probiotic": "Probiotik", "biotin": "Biotin", "collagen": "Kollagen",
    "folic": "Foliy kislota", "herbal": "O'simlik qo'shimchasi", "weight": "Sport va vazn",
    "beauty": "Go'zallik",
}
FOOTER = "Biologik faol qo'shimcha. Dori vositasi emas."


def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except FileNotFoundError:
        return default


def fmt_sum(n):
    return f"{n:,}".replace(",", " ")


def exp_text(exp):  # "2027-02" -> "2027-yil fevral"
    y, m = exp.split("-")
    return f"{y}-yil {MONTHS[int(m) - 1]}"


SLOTS = ("am", "am2", "md", "pm", "pm2")  # posting order within a day
THEME_FAMILIES = {
    "adult": ["fresh", "ocean", "sunset", "lavender", "citrus", "mint"],
    "kids": ["kids_candy", "kids_sky", "kids_jungle"],
    "baby": ["baby_cloud", "baby_blush"],
}


def is_kids(p):
    return "kids" in p.get("ages", [])


def age_family(age_text):
    """'0+ (tug'ilgandan)', '1 oy+', '3 oy – 5 yosh' -> baby; '3–12 yosh' -> kids."""
    a = (age_text or "").lower()
    first = re.search(r"\d+", a)
    if " oy" in a.split("–")[0].split("-")[0] or (first and int(first.group()) < 3):
        return "baby"
    return "kids"


def pick_theme(family, history, seed):
    recent = []
    for h in reversed(history):
        recent += [h.get("theme_v"), h.get("theme_p")]
    pool = THEME_FAMILIES[family]
    rnd = random.Random(seed)
    # prefer themes not used recently; otherwise the least recently used one
    fresh = [t for t in pool if t not in recent]
    if fresh:
        return rnd.choice(fresh)
    return max(pool, key=lambda t: recent.index(t))


def pick_topic(topics, history, day_index, kids=False):
    used = [h["topic"] for h in history]
    if kids:
        kt = [t for t in topics if t["id"].startswith("kids_")]
        last = {h["topic"]: i for i, h in enumerate(history)}
        return min(kt, key=lambda t: last.get(t["id"], -1))
    # first topic never used yet, in list order; once all used, cycle by day
    for t in topics:
        if t["id"] not in used:
            return t
    return topics[day_index % len(topics)]


def pick_product(products, history, today, kids=False):
    cutoff = (today - dt.timedelta(days=PRODUCT_REPEAT_DAYS)).isoformat()
    recent = {h["sku"] for h in history if h["date"] >= cutoff}
    last_used = {}
    for h in history:
        last_used[h["sku"]] = h["date"]
    ym = today.strftime("%Y-%m")
    cands = []
    for p in products:
        live = [b for b in p.get("batches", []) if b["qty"] > 0 and b["exp"] > ym]
        if p.get("stock", 0) <= 0 or not live:
            continue
        if kids and not is_kids(p):
            continue
        cands.append((p["sku"] in recent, last_used.get(p["sku"], ""), -p.get("maxDisc", 0), p["id"], p, live))
    if not cands:
        raise SystemExit("No in-stock product available")
    cands.sort(key=lambda c: c[:4])
    _, _, _, _, p, live = cands[0]
    return p, live


def topic_spec(t, theme):
    return {"theme": theme, "scenes": [
        {"type": "title", "dur": 3.0, "kicker": t["kicker"], "title": t["title"], "sub": t["sub"]},
        {"type": "bullets", "dur": 5.0, "title": "Bilib qo'ying", "items": t["facts"]},
        {"type": "bullets", "dur": 4.0, "title": "Esda tuting", "items": [
            t["caution"], "Dozani qadoqdagi ko'rsatmaga qarab tanlang"]},
        {"type": "cta", "dur": 3.5, "title": "Savolingiz bormi?",
         "lines": ["Telegram: @vitaprofiuz", "vitaprofi.uz"], "disclaimer": FOOTER},
    ]}


def product_view(p, live):
    best_batch = min(live, key=lambda b: (b["price"], b["exp"]))
    label = next((NUT_LABEL[n] for n in p.get("nut", []) if n in NUT_LABEL), "Vitamin")
    who = "Bolalar uchun" if "kids" in p.get("ages", []) else (
        "Homiladorlar uchun" if p.get("age") == "Homiladorlar" else "Kattalar uchun")
    kids = "kids" in p.get("ages", [])
    disclaimer = ("Biologik faol qo'shimcha, dori vositasi emas. Dozani qadoq va shifokor tavsiyasiga ko'ra bering."
                  if kids or who == "Homiladorlar uchun" else
                  "Biologik faol qo'shimcha, dori vositasi emas. Qadoqdagi ko'rsatmaga amal qiling.")
    return {
        "label": label, "who": who, "disclaimer": disclaimer,
        "price": p["price"], "sale": best_batch["price"], "disc": best_batch["disc"],
        "exp": best_batch["exp"], "qty": p["stock"], "reasons": best_batch.get("reasons", []),
    }


def product_spec(p, v, image_path, theme):
    discounted = v["sale"] < v["price"]
    notes = [f"so'm · omborda {v['qty']} quti", f"Yaroqlilik muddati: {exp_text(v['exp'])}"]
    if discounted and "expiry" in v["reasons"]:
        notes.append("Chegirma muddat yaqinligi uchun berilgan")
    elif discounted:
        notes.append("Ko'p qoldiq uchun chegirma")
    return {"theme": theme, "scenes": [
        {"type": "title", "dur": 3.5 if is_kids(p) else 3.0, "kicker": "Omborda bor",
         "title": f"{v['who']}: {v['label']}", "sub": f"{p['origin']}dan, asl mahsulot",
         "age": p.get("age") if is_kids(p) else None},
        {"type": "product", "dur": 4.0, "image": image_path,
         "badge": f"-{v['disc']}%" if discounted else None,
         "title": p["name"], "sub": f"{p['pack']} · {p['brand']}"},
        {"type": "price", "dur": 4.5, "old": f"{fmt_sum(v['price'])} so'm" if discounted else None,
         "new": fmt_sum(v["sale"]), "notes": notes},
        {"type": "cta", "dur": 3.5, "title": "Buyurtma bering",
         "lines": ["Telegram: @vitaprofiuz", "vitaprofi.uz"], "disclaimer": v["disclaimer"]},
    ]}


def topic_caption(t):
    facts = "\n".join(f"✅ {f}" for f in t["facts"])
    tags = " ".join(f"#{x}" for x in ["vitaprofi", *t["tags"], "vitaminlar", "sogliq", "toshkent", "ozbekiston"])
    return (f"💡 {t['title']}\n\n{facts}\n\n⚠️ {t['caution']}. Dozani qadoqdagi ko'rsatmaga qarab tanlang. "
            f"Homilador, emizikli yoki dori qabul qilayotgan bo'lsangiz, avval shifokor bilan maslahatlashing.\n\n"
            f"Savollar bo'lsa — Telegram: @vitaprofiuz\n🌐 vitaprofi.uz\n\n{FOOTER}\n\n{tags}")


def product_caption(p, v):
    discounted = v["sale"] < v["price"]
    price = (f"💰 Narxi: {fmt_sum(v['price'])} so'm → {fmt_sum(v['sale'])} so'm (−{v['disc']}%)"
             if discounted else f"💰 Narxi: {fmt_sum(v['sale'])} so'm")
    why = ("\nChegirma muddat yaqinligi uchun berilgan — biz muddatni ochiq ko'rsatamiz."
           if discounted and "expiry" in v["reasons"] else "")
    brand_tag = "".join(ch for ch in p["brand"].lower() if ch.isalnum())
    label_tag = "".join(ch for ch in v["label"].lower() if ch.isalnum())
    tags = " ".join(f"#{x}" for x in ["vitaprofi", brand_tag, label_tag, "chegirma" if discounted else "yangi",
                                      "vitaminlar", "toshkent", "ozbekiston"])
    age = f"👶 Yoshi: {p['age']}\n" if is_kids(p) and p.get("age") else ""
    return (f"🛍 Omborda bor: {p['name']}\n{p['pack']} · {p['origin']}\n{age}\n{p['desc']['uz']}\n\n{price}\n"
            f"📦 Omborda: {v['qty']} quti\n📅 Yaroqlilik muddati: {exp_text(v['exp'])}{why}\n\n"
            f"🛒 Buyurtma: Telegram @vitaprofiuz yoki vitaprofi.uz\n🚚 O'zbekiston bo'ylab yetkazib beramiz\n\n"
            f"{v['disclaimer']}\n\n{tags}")


def render(spec, out):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False)
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "make_video.py"), f.name, out], check=True)
    os.unlink(f.name)


def main():
    tz = ZoneInfo("Asia/Tashkent")
    args = sys.argv[1:]
    slot = "pm"
    if "--slot" in args:
        i = args.index("--slot")
        slot = args[i + 1]
        del args[i:i + 2]
    kids = "--kids" in args
    if kids:
        args.remove("--kids")
    if slot not in SLOTS and not re.fullmatch(r"ex\d+", slot):
        raise SystemExit("--slot must be am, am2, md, pm, pm2 or exN")
    today = dt.date.fromisoformat(args[0]) if args else dt.datetime.now(tz).date()
    d = today.isoformat()
    key = d if slot == "pm" else f"{d}-{slot}"  # file-name stem
    catalog = load(os.path.join(ROOT, "data", "products.json"), None)
    topics = load(os.path.join(ROOT, "data", "topics.json"), [])
    hist_path = os.path.join(ROOT, "state", "history.json")
    history = [h for h in load(hist_path, [])
               if not (h["date"] == d and h.get("slot", "pm") == slot)]  # re-runs replace the slot

    slot_idx = SLOTS.index(slot) if slot in SLOTS else len(SLOTS) + int(slot[2:])
    topic = pick_topic(topics, history, today.toordinal() * len(SLOTS) + slot_idx, kids)
    prod, live = pick_product(catalog["products"], history, today, kids)
    fam_v = "kids" if topic["id"].startswith("kids_") else "adult"
    fam_p = age_family(prod.get("age")) if is_kids(prod) else "adult"
    theme_v = pick_theme(fam_v, history, f"{key}-v")
    theme_p = pick_theme(fam_p, history + [{"theme_v": theme_v}], f"{key}-p")
    view = product_view(prod, live)
    image = os.path.join(ROOT, "images", f"{prod['img'].split('/')[-1].split('.')[0]}.jpg")

    os.makedirs(os.path.join(ROOT, "videos"), exist_ok=True)
    os.makedirs(os.path.join(ROOT, "posts"), exist_ok=True)
    vid_v = f"videos/{key}-vitamin.mp4"
    vid_p = f"videos/{key}-product.mp4"
    render(topic_spec(topic, theme_v), os.path.join(ROOT, vid_v))
    render(product_spec(prod, view, image, theme_p), os.path.join(ROOT, vid_p))

    post = {
        "date": d, "slot": slot, "catalog_fetched": catalog.get("fetched"),
        "vitamin": {"topic": topic["id"], "theme": theme_v, "video": vid_v, "pages_url": f"{PAGES_BASE}/{vid_v}",
                    "raw_url": f"{RAW_BASE}/{vid_v}", "thumb_offset": 2500, "caption": topic_caption(topic)},
        "product": {"sku": prod["sku"], "name": prod["name"], "theme": theme_p, "video": vid_p,
                    "pages_url": f"{PAGES_BASE}/{vid_p}", "raw_url": f"{RAW_BASE}/{vid_p}",
                    "thumb_offset": 5500, "caption": product_caption(prod, view)},
        "status": "awaiting_approval",
    }
    json.dump(post, open(os.path.join(ROOT, "posts", f"{key}.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    history.append({"date": d, "slot": slot, "topic": topic["id"], "sku": prod["sku"],
                    "theme_v": theme_v, "theme_p": theme_p})
    json.dump(history, open(hist_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({"date": d, "slot": slot, "topic": topic["id"], "sku": prod["sku"], "name": prod["name"],
                      "theme_v": theme_v, "theme_p": theme_p},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
