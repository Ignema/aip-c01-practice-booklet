"""Renders docs/logo.png (for light backgrounds) and docs/logo-dark.png (for dark mode), transparent, via Edge/Chrome."""
import pathlib, shutil, subprocess, sys
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parents[1]
BROWSERS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "chromium", "microsoft-edge"]
BROWSER = next((b for b in BROWSERS if pathlib.Path(b).exists() or shutil.which(b)), None) or sys.exit("no Edge/Chrome found")

def page(ink, ink2, accent, paper):
    bubbles = "".join(
        f'<circle cx="{34 + i * 62}" cy="44" r="25" fill="{accent if l == "C" else "none"}" stroke="{accent if l == "C" else ink}" stroke-width="3.2"/>'
        f'<text x="{34 + i * 62}" y="53" text-anchor="middle" font-family="Consolas, monospace" font-weight="700" font-size="24" '
        f'fill="{paper if l == "C" else ink}">{l}</text>' for i, l in enumerate("ABCD"))
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
      html,body{{margin:0;background:transparent}}
      .wrap{{display:flex;align-items:center;gap:34px;padding:18px 24px;width:max-content}}
      .word{{font-family:'Palatino Linotype',Palatino,'Book Antiqua',Georgia,serif;line-height:1}}
      .kick{{font-family:Consolas,monospace;font-size:15px;letter-spacing:.24em;color:{ink2};margin:0 0 8px 3px}}
      .name{{font-size:64px;font-weight:700;color:{ink};letter-spacing:-.01em}}
      .name em{{font-weight:400;color:{accent}}}
      .rule{{height:3px;background:{ink};margin-top:12px;box-shadow:0 6px 0 -2px {ink}}}
    </style></head><body><div class="wrap">
      <svg width="248" height="88" viewBox="0 0 248 88">{bubbles}</svg>
      <div class="word"><div class="kick">AIP-C01 · AI-GENERATED · JUDGED BLIND</div>
        <div class="name">Practice <em>Booklet</em></div><div class="rule"></div></div>
    </div></body></html>"""

for name, colors in {"logo": ("#1d1b17", "#5b554a", "#c8401e", "#f4efe4"),
                     "logo-dark": ("#f4efe4", "#b9b1a1", "#e8673f", "#1d1b17")}.items():
    html = ROOT / "docs" / f"_{name}.html"; png = ROOT / "docs" / f"{name}.png"
    html.write_text(page(*colors), encoding="utf-8")
    subprocess.run([BROWSER, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2",
                    "--default-background-color=00000000", "--window-size=900,170", f"--screenshot={png}", html.as_uri()],
                   check=True, capture_output=True, timeout=120)
    html.unlink()
    im = Image.open(png).convert("RGBA"); im.crop(im.getbbox()).save(png, optimize=True)   # trim to the drawn pixels
    print(name, Image.open(png).size, "alpha:", Image.open(png).getextrema()[3])
