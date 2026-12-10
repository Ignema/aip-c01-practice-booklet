"""Builds docs/demo.gif: a cursor that reads, hesitates, clicks, and answers two questions (one right, one wrong).

Each UI state is rendered once by the browser (via docs/demo/driver.js ?scene=state), with and without hover
highlights, and the element positions are read back with --dump-dom. The cursor motion is composited here.
Called by tools/make_screenshots.py (which writes docs/demo/demo.html first).
"""
import html, json, math, pathlib, re, subprocess
from PIL import Image, ImageDraw

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEMO = ROOT / "docs" / "demo"
W, H, SCALE = 1300, 1420, 0.64                 # browser viewport -> GIF size 832 x 909
FPS = 25
ACCENT = (200, 64, 30)


def build(browser):
    cache = {}

    def state(query):
        """Screenshot + element rects for one UI state (cached)."""
        if query in cache:
            return cache[query]
        url = (DEMO / "demo.html").as_uri() + "?scene=state&" + query
        common = [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                  f"--window-size={W},{H}", "--virtual-time-budget=4000", "--allow-file-access-from-files"]
        png = DEMO / "_state.png"
        subprocess.run(common + [f"--screenshot={png}", url], check=True, capture_output=True, timeout=120)
        img = Image.open(png).convert("RGB").resize((round(W * SCALE), round(H * SCALE)), Image.LANCZOS)
        png.unlink()
        dom = subprocess.run(common + ["--dump-dom", url], check=True, capture_output=True, timeout=120).stdout.decode("utf-8", "replace")
        raw = json.loads(html.unescape(re.search(r'<pre id="rects"[^>]*>(.*?)</pre>', dom, re.S).group(1)))
        rects = {k: ([v * SCALE for v in r] if isinstance(r, list) else r) for k, r in raw.items()}
        cache[query] = (img, rects)
        return cache[query]

    # ---- phases: a base state plus hover variants keyed by target ----
    def phase(base, hovers):
        img, rects = state(base)
        return {"img": img, "rects": rects, "hov": {h: state(f"{base}&hov={h}")[0] for h in hovers}}

    A = phase("q=0", ["opt-wrong", "opt-key"])
    B = phase("q=0&sel=key", ["opt-key", "check"])
    C = phase("q=0&sel=key&reveal=1", ["next"])
    D = phase("q=1", ["opt-wrong", "opt-key"])
    E = phase("q=1&sel=wrong", ["opt-wrong", "check"])
    F = phase("q=1&sel=wrong&reveal=1", [])

    def rect_of(ph, target):
        r = ph["rects"]
        if target in ("opt-key", "opt-wrong"):
            return r["opt-" + r[target.split("-")[1]]]
        return r[target]

    def point(ph, target, fx=0.5, fy=0.5):
        x, y, w, h = rect_of(ph, target)
        return (x + w * fx, y + h * fy)

    # ---- cursor sprite (drawn at 4x, downsampled for anti-aliasing) ----
    def cursor_sprite(pressed=False):
        k = 4
        pts = [(0, 0), (0, 17), (4.2, 13.2), (7.2, 20), (10.2, 18.8), (7.4, 12.2), (12.6, 12.2)]
        s = 1.12 * (0.9 if pressed else 1.0)
        im = Image.new("RGBA", (18 * k, 24 * k), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
        poly = [(2 * k + x * s * k, 1 * k + y * s * k) for x, y in pts]
        d.polygon(poly, fill=(20, 18, 16, 255), outline=(255, 255, 255, 255), width=int(1.6 * k))
        return im.resize((18, 24), Image.LANCZOS)
    SPRITE, PRESSED = cursor_sprite(), cursor_sprite(True)

    # ---- timeline ----
    frames, durations, bases = [], [], []
    cur = [W * SCALE * 0.93, H * SCALE * 0.97]           # enter from the bottom right
    ripple = []                                          # (x, y, frame index started)

    def base_for(ph):
        for target, img in ph["hov"].items():
            x, y, w, h = rect_of(ph, target)
            if x <= cur[0] <= x + w and y <= cur[1] <= y + h:
                return img
        return ph["img"]

    def emit(ph, pressed=False, n=1):
        for _ in range(n):
            b = base_for(ph); f = b.copy(); bases.append(b)
            d = ImageDraw.Draw(f, "RGBA")
            for rx, ry, start in ripple:
                age = len(frames) - start
                if 0 <= age < 9:
                    rad, alpha = 5 + age * 2.4, int(200 * (1 - age / 9))
                    d.ellipse([rx - rad, ry - rad, rx + rad, ry + rad], outline=ACCENT + (alpha,), width=2)
            sp = PRESSED if pressed else SPRITE
            f.paste(sp, (round(cur[0]) - 2, round(cur[1]) - 1), sp)
            frames.append(f); durations.append(1000 // FPS)

    def ease(t):  # ease-in-out cubic
        return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2

    def move(ph, to, ms=None, curve=0.18, linear=False):
        x0, y0 = cur; x1, y1 = to
        dist = math.hypot(x1 - x0, y1 - y0)
        ms = ms or min(1150, 380 + dist * 1.1)
        n = max(2, round(ms * FPS / 1000))
        # quadratic bezier with the control point pushed sideways: hands never move in straight lines
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        nx, ny = (-(y1 - y0) / (dist or 1), (x1 - x0) / (dist or 1))
        cx, cy = mx + nx * dist * curve, my + ny * dist * curve
        for i in range(1, n + 1):
            t = i / n if linear else ease(i / n)
            cur[0] = (1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t ** 2 * x1
            cur[1] = (1 - t) ** 2 * y0 + 2 * (1 - t) * t * cy + t ** 2 * y1
            emit(ph)

    def pause(ph, ms):
        emit(ph, n=max(1, round(ms * FPS / 1000)))

    def click(ph):
        ripple.append((cur[0], cur[1], len(frames)))
        emit(ph, pressed=True, n=3)

    def read(ph, box, ms):
        """Slow drift along the text like eyes following lines."""
        x, y, w, h = box
        for fx, fy, part in [(0.15, 0.2, 0.3), (0.75, 0.35, 0.35), (0.3, 0.7, 0.35)]:
            move(ph, (x + w * fx, y + h * fy), ms * part, curve=0.05, linear=True)

    # question 1: read, hesitate on a wrong option, pick the key, check, read the explanation, next
    pause(A, 500)
    move(A, (A["rects"]["stem"][0] + 30, A["rects"]["stem"][1] + 18))
    read(A, A["rects"]["stem"], 2600)
    move(A, point(A, "opt-wrong", 0.35)); pause(A, 700)
    move(A, point(A, "opt-key", 0.3)); pause(A, 250); click(A)
    pause(B, 350)
    move(B, point(B, "check", 0.45, 0.55)); pause(B, 180); click(B)
    pause(C, 400)
    read(C, C["rects"]["expl"], 2600); pause(C, 500)
    move(C, point(C, "next", 0.4, 0.55)); pause(C, 200); click(C)
    # question 2: read quickly, consider the key, then pick a wrong option (human!) and see the correction
    pause(D, 400)
    read(D, D["rects"]["stem"], 1800)
    move(D, point(D, "opt-key", 0.4)); pause(D, 450)
    move(D, point(D, "opt-wrong", 0.32)); pause(D, 220); click(D)
    pause(E, 300)
    move(E, point(E, "check", 0.5, 0.5)); pause(E, 150); click(E)
    pause(F, 500)
    read(F, F["rects"]["expl"], 3000); pause(F, 1800)

    # quantize with one palette per base image so colours never flicker inside a phase
    palettes, out = {}, []
    for f, b in zip(frames, bases):
        if id(b) not in palettes:   # base screen + cursor/ripple colours
            probe = b.copy(); ImageDraw.Draw(probe).rectangle([0, 0, 6, 6], fill=(255, 255, 255)); ImageDraw.Draw(probe).rectangle([7, 0, 13, 6], fill=ACCENT)
            palettes[id(b)] = probe.quantize(colors=255, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
        out.append(f.quantize(palette=palettes[id(b)], dither=Image.Dither.NONE))
    path = ROOT / "docs" / "demo.gif"
    out[0].save(path, save_all=True, append_images=out[1:], duration=durations, loop=0, optimize=True, disposal=1)
    print(f"demo.gif {len(frames)} frames, {sum(durations) / 1000:.1f}s, {path.stat().st_size // 1024} KB")
