#!/usr/bin/env python3
"""VitaProfi Reels generator.

Renders a vertical 1080x1920 MP4 from a JSON scene spec using Pillow + ffmpeg.
Usage: python3 make_video.py spec.json out.mp4

Spec format:
{
  "scenes": [
    {"type": "title",   "dur": 3.0, "kicker": "...", "title": "...", "sub": "..."},
    {"type": "bullets", "dur": 4.0, "title": "...", "items": ["...", "..."]},
    {"type": "product", "dur": 4.0, "image": "assets/p.jpg", "badge": "-45%", "title": "...", "sub": "..."},
    {"type": "price",   "dur": 3.5, "old": "190 000 so'm", "new": "104 000 so'm", "notes": ["..."]},
    {"type": "cta",     "dur": 3.0, "title": "...", "lines": ["...", "..."], "disclaimer": "..."}
  ],
  "theme": "fresh"   # optional, one of THEMES; title scenes may also carry "age"
}
"""
import json
import os
import math
import random
import subprocess
import sys
import tempfile
import zlib

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1080, 1920, 30
GREEN = (35, 128, 31)
GREEN_DARK = (18, 74, 22)
LEAF = (226, 242, 220)
CREAM = (248, 251, 245)
INK = (16, 34, 22)
MUTED = (88, 108, 92)
ORANGE = (238, 108, 36)
WHITE = (255, 255, 255)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Visual themes. Each video picks one (spec["theme"]); daily.py rotates them so
# consecutive videos look different, and uses the kids/baby families for
# children's products and topics.
THEMES = {
    # adult / general
    "fresh":    dict(family="adult", bg=(248, 251, 245), blob=(226, 242, 220), blob2=(236, 246, 231),
                     accent=(35, 128, 31), accent_dark=(18, 74, 22), ink=(16, 34, 22), muted=(88, 108, 92),
                     pop=(238, 108, 36), pattern="blobs", radius=36, marker="circle", anim="up", align="center"),
    "ocean":    dict(family="adult", bg=(242, 248, 252), blob=(212, 233, 246), blob2=(226, 240, 250),
                     accent=(16, 102, 168), accent_dark=(10, 60, 104), ink=(12, 30, 48), muted=(84, 104, 124),
                     pop=(240, 124, 60), pattern="waves", radius=24, marker="square", anim="left", align="left"),
    "sunset":   dict(family="adult", bg=(253, 246, 241), blob=(250, 222, 205), blob2=(252, 234, 222),
                     accent=(206, 84, 50), accent_dark=(128, 46, 26), ink=(46, 24, 16), muted=(120, 92, 80),
                     pop=(30, 120, 110), pattern="rings", radius=44, marker="circle", anim="pop", align="center"),
    "lavender": dict(family="adult", bg=(247, 245, 252), blob=(229, 222, 246), blob2=(238, 233, 250),
                     accent=(104, 72, 176), accent_dark=(62, 40, 112), ink=(30, 22, 48), muted=(100, 92, 124),
                     pop=(236, 96, 128), pattern="dots", radius=30, marker="pill", anim="up", align="left"),
    "citrus":   dict(family="adult", bg=(252, 250, 238), blob=(246, 236, 186), blob2=(250, 243, 210),
                     accent=(196, 128, 0), accent_dark=(110, 70, 0), ink=(40, 32, 8), muted=(112, 100, 70),
                     pop=(40, 140, 60), pattern="stripes", radius=20, marker="square", anim="left", align="center"),
    "mint":     dict(family="adult", bg=(240, 250, 248), blob=(204, 238, 230), blob2=(222, 245, 239),
                     accent=(0, 128, 112), accent_dark=(0, 76, 66), ink=(10, 36, 32), muted=(76, 108, 102),
                     pop=(232, 90, 80), pattern="dots", radius=40, marker="circle", anim="pop", align="left"),
    # children 3-12: bright, playful, bouncy, confetti and stars
    "kids_candy":  dict(family="kids", bg=(255, 247, 236), blob=(255, 214, 102), blob2=(255, 179, 186),
                        accent=(240, 84, 120), accent_dark=(150, 30, 80), ink=(48, 24, 60), muted=(112, 84, 112),
                        pop=(36, 160, 220), pattern="confetti", radius=56, marker="star", anim="bounce",
                        align="center", sparkle=True),
    "kids_sky":    dict(family="kids", bg=(238, 248, 255), blob=(168, 220, 255), blob2=(255, 230, 140),
                        accent=(30, 130, 230), accent_dark=(14, 70, 150), ink=(20, 36, 70), muted=(84, 104, 140),
                        pop=(255, 140, 40), pattern="confetti", radius=56, marker="star", anim="bounce",
                        align="center", sparkle=True),
    "kids_jungle": dict(family="kids", bg=(244, 252, 236), blob=(190, 236, 140), blob2=(255, 214, 120),
                        accent=(56, 160, 60), accent_dark=(28, 96, 32), ink=(26, 50, 20), muted=(90, 116, 80),
                        pop=(255, 112, 70), pattern="confetti", radius=56, marker="star", anim="bounce",
                        align="center", sparkle=True),
    # babies 0-3: soft pastels, clouds, gentle motion
    "baby_cloud":  dict(family="baby", bg=(244, 249, 255), blob=(214, 232, 252), blob2=(252, 226, 236),
                        accent=(90, 150, 220), accent_dark=(50, 96, 160), ink=(36, 52, 80), muted=(110, 126, 150),
                        pop=(240, 140, 170), pattern="clouds", radius=60, marker="circle", anim="soft",
                        align="center", sparkle=True),
    "baby_blush":  dict(family="baby", bg=(255, 246, 248), blob=(252, 220, 230), blob2=(220, 240, 232),
                        accent=(222, 104, 140), accent_dark=(150, 56, 90), ink=(70, 36, 50), muted=(140, 110, 120),
                        pop=(110, 180, 160), pattern="clouds", radius=60, marker="circle", anim="soft",
                        align="center", sparkle=True),
}
CONFETTI = [(255, 99, 132), (255, 205, 86), (54, 162, 235), (75, 192, 120), (153, 102, 255), (255, 159, 64)]


def ease_back(t):  # overshoot, for playful "bounce" entrances
    t = max(0.0, min(1.0, t))
    c = 1.9
    return 1 + (c + 1) * (t - 1) ** 3 + c * (t - 1) ** 2


def star(cx, cy, r, points=5, inner=0.45, rot=0.0):
    pts = []
    for i in range(points * 2):
        a = rot + math.pi * i / points - math.pi / 2
        rr = r if i % 2 == 0 else r * inner
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    return pts
FONT_DIR = os.path.join(ROOT, "assets", "fonts")
_font_cache = {}


def font(weight, size):
    key = (weight, size)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(os.path.join(FONT_DIR, f"Inter-{weight}.otf"), size)
    return _font_cache[key]


def ease_out(t):
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def wrap(draw, text, fnt, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if draw.textlength(test, font=fnt) <= max_w:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


class Renderer:
    def __init__(self, theme="fresh", seed=0, logo_path=os.path.join(ROOT, "assets", "logo.png")):
        self.th = THEMES.get(theme, THEMES["fresh"])
        self.seed = seed
        self.logo = Image.open(logo_path).convert("RGBA")
        lw = 420
        self.logo = self.logo.resize((lw, int(self.logo.height * lw / self.logo.width)), Image.LANCZOS)
        self.bg = self._make_bg()
        self.base_im = self._make_base()
        self.img_cache = {}
        rnd = random.Random(seed)
        # floating decorations for kids/baby themes (position, size, colour, phase)
        self.floaters = [(rnd.uniform(60, W - 60), rnd.uniform(300, H - 260), rnd.uniform(14, 30),
                          rnd.choice(CONFETTI), rnd.uniform(0, 6.28), rnd.choice(["star", "dot"]))
                         for _ in range(9)]

    # --- background patterns -------------------------------------------------
    def _make_bg(self):
        th = self.th
        rnd = random.Random(self.seed)
        bg = Image.new("RGB", (W, H), th["bg"])
        d = ImageDraw.Draw(bg)
        pat = th["pattern"]
        if pat in ("blobs", "rings", "dots", "stripes", "waves", "confetti", "clouds"):
            # soft colour fields underneath every pattern
            flip = rnd.random() < 0.5
            a, b = ((-380, -300, 620, 700), (560, 1350, 1500, 2300)) if not flip else \
                   ((460, -320, 1460, 680), (-420, 1320, 520, 2260))
            d.ellipse(a, fill=th["blob"])
            d.ellipse(b, fill=th["blob"])
            d.ellipse((780, 220, 1180, 620) if not flip else (-100, 260, 300, 660), fill=th["blob2"])
            bg = bg.filter(ImageFilter.GaussianBlur(60))
            d = ImageDraw.Draw(bg)
        if pat == "rings":
            for cx, cy, r0 in ((W - 80, 260, 120), (90, H - 300, 100)):
                for k in range(5):
                    r = r0 + k * 46
                    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=th["blob"], width=6)
        elif pat == "dots":
            for y in range(260, H - 200, 64):
                for x in range(40 + (y // 64 % 2) * 32, W, 64):
                    if (x < 300 or x > W - 300) or y > H - 420:
                        d.ellipse((x - 5, y - 5, x + 5, y + 5), fill=th["blob"])
        elif pat == "stripes":
            for k in range(-H, W, 90):
                d.line((k, H, k + H, 0), fill=th["blob2"], width=26)
            bg = Image.blend(Image.new("RGB", (W, H), th["bg"]), bg, 0.55)
        elif pat == "waves":
            for k in range(6):
                y0 = H - 360 + k * 50
                pts = [(x, y0 + 26 * math.sin(x / 140 + k)) for x in range(0, W + 20, 20)]
                d.line(pts, fill=th["blob"], width=10)
        elif pat == "confetti":
            for _ in range(46):
                x, y = rnd.uniform(0, W), rnd.uniform(220, H - 180)
                if 160 < x < W - 160 and 380 < y < H - 380:
                    continue  # keep the text area calm
                c = rnd.choice(CONFETTI)
                r = rnd.uniform(10, 26)
                kind = rnd.random()
                if kind < 0.4:
                    d.polygon(star(x, y, r, rot=rnd.uniform(0, 1)), fill=c)
                elif kind < 0.75:
                    d.ellipse((x - r * 0.6, y - r * 0.6, x + r * 0.6, y + r * 0.6), fill=c)
                else:
                    d.rounded_rectangle((x - r, y - 6, x + r, y + 6), 6, fill=c)
        elif pat == "clouds":
            for cx, cy, s in ((180, 300, 1.0), (W - 170, 520, 0.8), (150, H - 420, 0.9), (W - 200, H - 300, 1.1)):
                for dx, dy, r in ((-70, 10, 56), (0, -20, 74), (72, 8, 58), (0, 30, 60)):
                    rr = r * s
                    d.ellipse((cx + dx * s - rr, cy + dy * s - rr, cx + dx * s + rr, cy + dy * s + rr), fill=WHITE)
        return bg

    def _make_base(self):
        im = self.bg.copy()
        im.paste(self.logo, ((W - self.logo.width) // 2, 110), self.logo)
        d = ImageDraw.Draw(im)
        f = font("SemiBold", 34)
        txt = "vitaprofi.uz  ·  Telegram: @vitaprofiuz"
        d.text(((W - d.textlength(txt, font=f)) / 2, H - 120), txt, font=f, fill=self.th["muted"])
        return im

    def base(self):
        return self.base_im.copy()

    # --- animation helpers ---------------------------------------------------
    def progress(self, t, delay=0.0, dur=0.55):
        x = (t - delay) / dur
        if self.th["anim"] == "bounce":
            return ease_back(x) if x > 0 else 0.0
        if self.th["anim"] == "soft":
            return ease_out(x * 0.75)
        return ease_out(x)

    def offset(self, p):
        """(dx, dy) entrance offset for progress p."""
        a = self.th["anim"]
        if a == "left":
            return ((1 - p) * -90, 0)
        if a == "pop":
            return (0, (1 - p) * 24)
        if a == "soft":
            return (0, (1 - p) * 30)
        return (0, (1 - p) * 60)

    def anim_text(self, im, xy, text, fnt, fill, t, delay=0.0, anchor="la"):
        p = self.progress(t, delay)
        if p <= 0:
            return
        layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        dx, dy = self.offset(p)
        d.text((xy[0] + dx, xy[1] + dy), text, font=fnt, fill=(*fill, int(255 * min(1.0, p))), anchor=anchor)
        im.paste(layer, (0, 0), layer)

    def marker(self, cd, cx, cy, n, alpha):
        th = self.th
        col = (*th["accent"], alpha)
        m = th["marker"]
        if m == "star":
            cd.polygon(star(cx, cy, 40, inner=0.55), fill=(*th["pop"], alpha))
            cd.text((cx, cy + 3), str(n), font=font("Black", 30), fill=(*WHITE, alpha), anchor="mm")
            return
        if m == "square":
            cd.rounded_rectangle((cx - 26, cy - 26, cx + 26, cy + 26), 10, fill=col)
        elif m == "pill":
            cd.rounded_rectangle((cx - 36, cy - 24, cx + 36, cy + 24), 24, fill=col)
        else:
            cd.ellipse((cx - 25, cy - 25, cx + 25, cy + 25), fill=col)
        cd.text((cx, cy), str(n), font=font("Bold", 30), fill=(*WHITE, alpha), anchor="mm")

    def sparkles(self, im, t):
        if not self.th.get("sparkle"):
            return im
        layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        soft = self.th["anim"] == "soft"
        for x, y, r, c, ph, kind in self.floaters:
            if 200 < x < W - 200 and 360 < y < H - 360:
                continue
            yy = y + math.sin(t * (1.4 if soft else 2.6) + ph) * (10 if soft else 22)
            a = 150 if soft else 220
            if kind == "star" and not soft:
                d.polygon(star(x, yy, r, rot=t * 0.8 + ph), fill=(*c, a))
            else:
                col = WHITE if soft else c
                d.ellipse((x - r * 0.5, yy - r * 0.5, x + r * 0.5, yy + r * 0.5), fill=(*col, a))
        im.paste(layer, (0, 0), layer)
        return im

    # --- scenes --------------------------------------------------------------
    def scene_title(self, s, t):
        th = self.th
        im = self.base()
        d = ImageDraw.Draw(im)
        left = th["align"] == "left"
        x0, anchor = (90, "la") if left else (W / 2, "ma")
        y = 620 if not s.get("age") else 560
        kids = th["family"] in ("kids", "baby")
        if s.get("kicker"):
            f = font("Black" if kids else "Bold", 48 if kids else 44)
            tw = d.textlength(s["kicker"], font=f)
            p = self.progress(t, 0, 0.5)
            pill = Image.new("RGBA", im.size, (0, 0, 0, 0))
            pd = ImageDraw.Draw(pill)
            a = int(255 * max(0.0, min(1.0, p)))
            bx0 = 90 if left else (W - tw) / 2 - 36
            pd.rounded_rectangle((bx0, y - 18, bx0 + tw + 72, y + 66), 42, fill=(*th["accent"], a))
            pd.text((bx0 + 36 + tw / 2, y + 24), s["kicker"], font=f, fill=(*WHITE, a), anchor="mm")
            im.paste(pill, (0, 0), pill)
            y += 150
        f = font("Black" if kids else "ExtraBold", 96 if kids else 92)
        for i, line in enumerate(wrap(d, s["title"], f, W - 180)):
            self.anim_text(im, (x0, y), line, f, th["ink"] if not kids else th["accent_dark"], t, 0.15 + i * 0.12,
                           anchor=anchor)
            y += 112
        if s.get("sub"):
            y += 30
            f = font("Medium", 48)
            for i, line in enumerate(wrap(d, s["sub"], f, W - 180)):
                self.anim_text(im, (x0, y), line, f, th["muted"], t, 0.55 + i * 0.1, anchor=anchor)
                y += 64
        if s.get("age"):
            # big friendly age badge for children's products
            p = self.progress(t, 0.8, 0.5)
            if p > 0:
                y += 50
                f = font("Black", 56)
                txt = f"Yoshi: {s['age']}"
                tw = d.textlength(txt, font=f)
                layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
                ld = ImageDraw.Draw(layer)
                sc = max(0.2, p)
                w2, h2 = (tw + 90) * sc / 2, 60 * sc
                ld.rounded_rectangle((W / 2 - w2, y, W / 2 + w2, y + 2 * h2), int(h2), fill=(*th["pop"], 255))
                if sc > 0.6:
                    ld.text((W / 2, y + h2), txt, font=font("Black", int(56 * min(1.0, sc))), fill=WHITE, anchor="mm")
                im.paste(layer, (0, 0), layer)
        return im

    def scene_bullets(self, s, t):
        th = self.th
        im = self.base()
        d = ImageDraw.Draw(im)
        y = 420
        kids = th["family"] in ("kids", "baby")
        f = font("Black" if kids else "ExtraBold", 72)
        for i, line in enumerate(wrap(d, s["title"], f, W - 160)):
            self.anim_text(im, (90, y), line, f, th["accent_dark"], t, i * 0.1)
            y += 88
        y += 60
        fb = font("SemiBold", 50)
        rad = th["radius"]
        for i, item in enumerate(s["items"]):
            delay = 0.45 + i * 0.45
            p = self.progress(t, delay, 0.5)
            lines = wrap(d, item, fb, W - 300)
            card_h = 60 + len(lines) * 66
            if p > 0:
                a = int(255 * max(0.0, min(1.0, p)))
                card = Image.new("RGBA", im.size, (0, 0, 0, 0))
                cd = ImageDraw.Draw(card)
                off = (1 - p) * 80 if th["anim"] != "pop" else 0
                if th["anim"] == "left":
                    off = -off
                fill = (255, 255, 255, int(235 * min(1.0, p)))
                if th["family"] == "kids":
                    cd.rounded_rectangle((70 + off, y, W - 70 + off, y + card_h), rad, fill=fill,
                                         outline=(*CONFETTI[i % len(CONFETTI)], a), width=6)
                elif th["pattern"] == "stripes":
                    cd.rounded_rectangle((70 + off, y, W - 70 + off, y + card_h), rad, fill=fill)
                    cd.rounded_rectangle((70 + off, y, 84 + off, y + card_h), 6, fill=(*th["accent"], a))
                else:
                    cd.rounded_rectangle((70 + off, y, W - 70 + off, y + card_h), rad, fill=fill)
                self.marker(cd, 135 + off, y + 63, i + 1, a)
                ty = y + 30
                for line in lines:
                    cd.text((200 + off, ty), line, font=fb, fill=(*th["ink"], a))
                    ty += 66
                im.paste(card, (0, 0), card)
            y += card_h + 34
        return im

    def _img(self, path):
        if path not in self.img_cache:
            self.img_cache[path] = Image.open(path).convert("RGB")
        return self.img_cache[path]

    def scene_product(self, s, t, dur):
        th = self.th
        im = self.base()
        d = ImageDraw.Draw(im)
        src = self._img(s["image"])
        size = 860
        zoom = 1.0 + 0.08 * (t / dur)  # slow Ken Burns
        z = src.resize((int(size * zoom), int(size * zoom)), Image.LANCZOS)
        cx = (z.width - size) // 2
        z = z.crop((cx, cx, cx + size, cx + size))
        rad = th["radius"] + 20
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size, size), rad, fill=255)
        p = self.progress(t, 0, 0.6)
        pa = max(0.0, min(1.0, p))
        mask = mask.point(lambda v: int(v * pa))
        top = 330 + int((1 - p) * 60)
        shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        if th["family"] == "kids":
            # thick colourful frame behind the photo
            sd.rounded_rectangle(((W - size) // 2 - 18, top - 18, (W + size) // 2 + 18, top + size + 18),
                                 rad + 14, fill=(*th["pop"], int(255 * pa)))
        else:
            sd.rounded_rectangle(((W - size) // 2, top + 24, (W + size) // 2, top + size + 24),
                                 rad, fill=(*th["accent_dark"], int(60 * pa)))
            shadow = shadow.filter(ImageFilter.GaussianBlur(30))
        im.paste(shadow, (0, 0), shadow)
        im.paste(z, ((W - size) // 2, top), mask)
        if s.get("badge"):
            bp = self.progress(t, 0.5, 0.4)
            if bp > 0:
                r = int(120 * (0.6 + 0.4 * bp))
                badge = Image.new("RGBA", im.size, (0, 0, 0, 0))
                bd = ImageDraw.Draw(badge)
                bx, by = W - 200, top + 60
                a = int(255 * min(1.0, bp))
                if th["marker"] == "star":
                    bd.polygon(star(bx, by, r * 1.25, points=12, inner=0.8), fill=(*th["accent"], a))
                else:
                    bd.ellipse((bx - r, by - r, bx + r, by + r), fill=(*th["pop"], a))
                bd.text((bx, by), s["badge"], font=font("Black", 66), fill=(*WHITE, a), anchor="mm")
                im.paste(badge, (0, 0), badge)
        y = top + size + 70
        f = font("ExtraBold", 64)
        for i, line in enumerate(wrap(d, s["title"], f, W - 140)):
            self.anim_text(im, (W / 2, y), line, f, th["ink"], t, 0.4 + i * 0.1, anchor="ma")
            y += 78
        if s.get("sub"):
            y += 14
            self.anim_text(im, (W / 2, y), s["sub"], font("Medium", 44), th["muted"], t, 0.7, anchor="ma")
        return im

    def scene_price(self, s, t):
        th = self.th
        im = self.base()
        d = ImageDraw.Draw(im)
        y = 560
        if s.get("old"):
            f = font("SemiBold", 70)
            p = ease_out(t / 0.5)
            if p > 0:
                layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
                ld = ImageDraw.Draw(layer)
                tw = ld.textlength(s["old"], font=f)
                ld.text((W / 2, y), s["old"], font=f, fill=(*th["muted"], int(255 * p)), anchor="ma")
                sp = ease_out((t - 0.4) / 0.4)
                if sp > 0:
                    x0 = (W - tw) / 2 - 10
                    ld.line((x0, y + 44, x0 + (tw + 20) * sp, y + 44), fill=(*th["pop"], 255), width=9)
                im.paste(layer, (0, 0), layer)
            y += 130
        np_ = self.progress(t, 0.8, 0.5)
        if np_ > 0:
            scale = 0.8 + 0.2 * np_
            f = font("Black", max(10, int(150 * scale)))
            layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
            ld = ImageDraw.Draw(layer)
            if th["family"] == "kids":
                tw = ld.textlength(s["new"], font=f)
                ld.rounded_rectangle((W / 2 - tw / 2 - 50, y + 10, W / 2 + tw / 2 + 50, y + 170), 80,
                                     fill=(*th["blob"], int(255 * min(1.0, np_))))
            ld.text((W / 2, y + 90), s["new"], font=f, fill=(*th["accent"], int(255 * min(1.0, np_))), anchor="mm")
            im.paste(layer, (0, 0), layer)
        y += 250
        fn = font("SemiBold", 46)
        for i, note in enumerate(s.get("notes", [])):
            for line in wrap(d, note, fn, W - 200):
                self.anim_text(im, (W / 2, y), line, fn, th["ink"], t, 1.2 + i * 0.25, anchor="ma")
                y += 62
            y += 18
        return im

    def scene_cta(self, s, t):
        th = self.th
        im = self.base()
        d = ImageDraw.Draw(im)
        y = 620
        f = font("ExtraBold", 84)
        for i, line in enumerate(wrap(d, s["title"], f, W - 140)):
            self.anim_text(im, (W / 2, y), line, f, th["accent_dark"], t, i * 0.1, anchor="ma")
            y += 100
        y += 60
        p = self.progress(t, 0.4, 0.5)
        if p > 0:
            a = int(255 * min(1.0, p))
            layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
            ld = ImageDraw.Draw(layer)
            n = len(s["lines"])
            ld.rounded_rectangle((110, y, W - 110, y + 70 + n * 76), th["radius"] + 4, fill=(*th["accent"], a))
            ty = y + 40
            for line in s["lines"]:
                ld.text((W / 2, ty), line, font=font("Bold", 52), fill=(*WHITE, a), anchor="ma")
                ty += 76
            im.paste(layer, (0, 0), layer)
        y += 70 + len(s["lines"]) * 76
        if s.get("disclaimer"):
            y += 80
            fd = font("Medium", 36)
            for line in wrap(d, s["disclaimer"], fd, W - 220):
                self.anim_text(im, (W / 2, y), line, fd, th["muted"], t, 0.9, anchor="ma")
                y += 50
        return im

    def frame(self, s, t):
        kind = s["type"]
        if kind == "title":
            im = self.scene_title(s, t)
        elif kind == "bullets":
            im = self.scene_bullets(s, t)
        elif kind == "product":
            im = self.scene_product(s, t, s["dur"])
        elif kind == "price":
            im = self.scene_price(s, t)
        elif kind == "cta":
            im = self.scene_cta(s, t)
        else:
            raise ValueError(f"unknown scene type: {kind}")
        return self.sparkles(im, t)


def render(spec_path, out_path):
    spec = json.load(open(spec_path, encoding="utf-8"))
    seed = zlib.crc32(os.path.basename(out_path).encode())
    r = Renderer(spec.get("theme", "fresh"), seed)
    total = sum(s["dur"] for s in spec["scenes"])
    # Original generated background music (royalty-free); seed varies per video file.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import make_music
    seed = spec.get("music_seed", zlib.crc32(os.path.basename(out_path).encode()))
    music_path = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
    make_music.write_wav(music_path, make_music.generate(total, seed)[0])
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", music_path,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
           "-profile:v", "high", "-c:a", "aac", "-b:a", "128k", "-shortest",
           "-movflags", "+faststart", out_path]
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    fade = int(0.25 * FPS)
    for s in spec["scenes"]:
        n = int(round(s["dur"] * FPS))
        for i in range(n):
            im = r.frame(s, i / FPS)
            # short fade-out at scene end for smoother cuts
            if i >= n - fade:
                a = (n - i) / fade
                im = Image.blend(r.bg, im, max(0.0, min(1.0, a)))
            ff.stdin.write(im.tobytes())
    ff.stdin.close()
    rc = ff.wait()
    os.unlink(music_path)
    if rc != 0:
        raise SystemExit("ffmpeg failed")


if __name__ == "__main__":
    render(sys.argv[1], sys.argv[2])
