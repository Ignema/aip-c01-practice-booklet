"""Renders README screenshots and a demo GIF from the real UI with mocked data (docs/demo). Needs Pillow + Edge or Chrome.

    python tools/make_screenshots.py            # writes docs/screenshots/*.png and docs/demo.gif
"""
import json, pathlib, re, shutil, subprocess, sys
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEMO, SHOTS = ROOT / "docs" / "demo", ROOT / "docs" / "screenshots"
SHOTS.mkdir(parents=True, exist_ok=True)
BROWSERS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "chromium", "microsoft-edge"]
BROWSER = next((b for b in BROWSERS if pathlib.Path(b).exists() or shutil.which(b)), None) or sys.exit("no Edge/Chrome found")

# sample data + a demo page that loads the real ui/ files
qs = json.loads((DEMO / "sample-questions.json").read_text(encoding="utf-8"))
(DEMO / "sample-data.js").write_text("window.DEMO_QUESTIONS = " + json.dumps(qs, ensure_ascii=False) + ";\n", encoding="utf-8")
html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
html = re.sub(r'<meta http-equiv="Content-Security-Policy"[^>]*>\n?', "", html)          # file:// pages: CSP 'self' doesn't apply
html = html.replace('<script src="theme.js"></script>', '<script src="../../ui/theme.js"></script>')
html = html.replace('href="styles.css"', 'href="../../ui/styles.css"').replace('href="favicon.svg"', 'href="../../ui/favicon.svg"')
html = html.replace('<script src="config.js"></script>', '<script src="sample-data.js"></script>\n<script src="mock.js"></script>')
html = html.replace('<script src="app.js"></script>', '<script src="../../ui/app.js"></script>\n<script src="driver.js"></script>\n'
                    '<style>*{animation:none!important;transition:none!important}.sheet{min-height:1170px}'
                    '.opt.hov:not(:disabled){background:var(--paper-2);border-color:var(--rule)}'
                    '.primary.hov:not(:disabled){background:var(--accent)}.ghost.hov{border-color:var(--accent);color:var(--accent)}</style>')
(DEMO / "demo.html").write_text(html, encoding="utf-8")

def shot(name, query, w=1300, h=1250, scale=1.5):
    out = SHOTS / f"{name}.png"
    subprocess.run([BROWSER, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--force-device-scale-factor={scale}",
                    f"--window-size={w},{h}", "--virtual-time-budget=4000", "--allow-file-access-from-files",
                    f"--screenshot={out}", (DEMO / "demo.html").as_uri() + "?" + query], check=True, capture_output=True, timeout=120)
    return out

def trim(path, keep_height):  # cut the empty desk background below the sheet
    im = Image.open(path); im.crop((0, 0, im.width, min(im.height, int(keep_height)))).save(path, optimize=True)

shot("question", "scene=selected")
shot("reveal", "scene=reveal&right=0")
shot("end-of-round", "scene=end")
shot("generate", "scene=generate")
print("screenshots:", sorted(p.name for p in SHOTS.glob("*.png")))

# GIF with a human-looking cursor
sys.path.insert(0, str(ROOT / "tools"))
import make_demo_gif
make_demo_gif.build(BROWSER)
