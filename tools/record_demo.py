"""Record the demo walkthrough as a captioned video (no voice) and refresh the README screenshots.

Needs: the app running on http://127.0.0.1:8813 (e.g. `C360_DB=<copy of data/c360.db> python run_demo.py`; use a copy,
because the CRM-deletion step removes one fictional customer), Ollama with gemma3:1b (briefs) and qwen2.5-coder:1.5b
(Ask), Google Chrome, ffmpeg on PATH, and `pip install playwright` (drives the installed Chrome; no downloads).
Frames are screenshots taken several times a second and joined by ffmpeg with their real timings.
Usage: python tools/record_demo.py [--staging-url URL] [--shots]
Writes dist/demo/ai-customer-360-demo.mp4; with --shots also docs/screenshots/*.jpg. Everything shown is fictional.
"""
import argparse
import re
import shutil
import subprocess
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
LOCAL = "http://127.0.0.1:8813"
OUT = ROOT / "dist" / "demo"
SHOTS = ROOT / "docs" / "screenshots"
SIZE = {"width": 1280, "height": 720}
TAKE_SHOTS = False

CAPTION_JS = """(t) => {
  let b = document.getElementById('demo-caption');
  if (!b) {
    b = document.createElement('div'); b.id = 'demo-caption';
    b.style.cssText = 'position:fixed;left:50%;bottom:24px;transform:translateX(-50%);max-width:1100px;z-index:99999;' +
      'background:rgba(10,14,22,.88);color:#fff;font:500 20px/1.4 Segoe UI,Arial,sans-serif;padding:12px 20px;' +
      'border-radius:10px;box-shadow:0 4px 18px rgba(0,0,0,.35);text-align:center;pointer-events:none';
    document.body.appendChild(b);
  }
  b.textContent = t; b.style.display = t ? 'block' : 'none';
}"""

FRAMES = []          # (path, time.monotonic())


def snap(page):
    f = OUT / "frames" / f"{len(FRAMES):05d}.jpg"
    try:
        page.screenshot(path=str(f), type="jpeg", quality=85)
        FRAMES.append((f, time.monotonic()))
    except Exception:
        pass             # page mid-navigation: keep the previous frame on screen


def hold(page, secs, until=None):
    """Keep filming for `secs` seconds (or, with `until`, until it returns True, up to `secs`)."""
    end = time.monotonic() + secs
    while time.monotonic() < end:
        snap(page)
        if until and until():
            return True
        time.sleep(0.12)
    return False


def cap(page, text, secs=4.0):
    page.evaluate(CAPTION_JS, text)
    hold(page, secs)


def shot(page, name, full=False):
    """README screenshot without the caption box."""
    if not TAKE_SHOTS:
        return
    page.evaluate(CAPTION_JS, "")
    page.screenshot(path=str(SHOTS / name), type="jpeg", quality=82, full_page=full)


def scroll(page, dy, steps=6):
    for _ in range(steps):
        page.mouse.wheel(0, dy / steps)
        hold(page, 0.25)


def go(page, path):
    page.goto(LOCAL + path)
    page.wait_for_load_state("networkidle")
    hold(page, 0.6)


def encode(dst):
    lst = OUT / "frames.txt"
    lines = []
    for (f, t), (_, t2) in zip(FRAMES, FRAMES[1:] + [(None, FRAMES[-1][1] + 1.0)]):
        lines += [f"file '{f.as_posix()}'", f"duration {max(t2 - t, 0.04):.3f}"]
    lines.append(f"file '{FRAMES[-1][0].as_posix()}'")
    lst.write_text("\n".join(lines) + "\n")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-vf", "fps=15,format=yuv420p", "-c:v", "libx264", "-crf", "26", "-preset", "medium",
                    "-movflags", "+faststart", str(dst)], check=True)


def sign_in(page, who):
    """Switch demo user: drop the browser's stored session, then pick the user on the sign-in page."""
    page.goto(LOCAL + "/")
    page.evaluate("() => { sessionStorage.clear(); localStorage.clear(); }")
    page.goto(LOCAL + "/")
    page.get_by_role("button", name=re.compile("^" + who)).click()
    page.get_by_role("button", name="Sign out").wait_for()
    page.wait_for_load_state("networkidle")
    hold(page, 1)


def main():
    global TAKE_SHOTS
    ap = argparse.ArgumentParser()
    ap.add_argument("--staging-url", default="")
    ap.add_argument("--shots", action="store_true", help="also refresh docs/screenshots")
    a = ap.parse_args()
    TAKE_SHOTS = a.shots
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "frames").mkdir(parents=True)
    if TAKE_SHOTS:
        for old in SHOTS.glob("*.jpg"):
            old.unlink()

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        if TAKE_SHOTS:          # dark mode and phone views first (before the demo sync changes the data)
            for scheme, size, path, name in (("dark", SIZE, "/overview/", "13_dark_overview.jpg"),
                                             ("light", {"width": 390, "height": 844}, "/sales/", "14_mobile_sales.jpg")):
                c2 = browser.new_context(viewport=size, bypass_csp=True, color_scheme=scheme)
                pg = c2.new_page()
                pg.set_default_timeout(60_000)
                sign_in(pg, "Ben")
                pg.goto(LOCAL + path)
                pg.wait_for_load_state("networkidle")
                pg.wait_for_timeout(800)
                pg.screenshot(path=str(SHOTS / name), type="jpeg", quality=82)
                c2.close()
            FRAMES.clear()      # sign_in() filmed these screens; they are not part of the video
        ctx = browser.new_context(viewport=SIZE, bypass_csp=True, accept_downloads=True, color_scheme="light")
        page = ctx.new_page()
        page.set_default_timeout(120_000)

        # 1. Problem + the real hosted copy
        if a.staging_url:
            page.goto(a.staging_url)
            page.wait_for_load_state("networkidle")
            cap(page, "Nexus 360: one workspace for a B2B company's customers: CRM, orders and support messages. "
                      "All data here is fictional.", 5)
            cap(page, "This copy runs on AWS Lambda (Singapore). Sign-in is Firebase Authentication "
                      "(email or Google).", 5)

        # 2. Roles
        go(page, "/")
        shot(page, "01_sign_in.jpg")
        cap(page, "For the walkthrough, the local copy uses fictional demo users with different roles "
                  "(no passwords in this mode).", 5)

        # 3. Overview
        sign_in(page, "Ben")
        go(page, "/overview/")
        shot(page, "02_overview.jpg")
        cap(page, "Ben is a sales manager. The overview shows revenue, customers, churn risk and support "
                  "sentiment from the real demo database.", 6)
        page.get_by_role("button", name="24M").click()
        page.wait_for_load_state("networkidle")
        cap(page, "Date range 3, 6, 12 or 24 months. Every number has a definition and a source.", 4)
        scroll(page, 700)
        cap(page, "Segments and churn risk bands. Colours were checked for colour-blind readers.", 4)
        scroll(page, -700)

        # 4. Sales analytics
        go(page, "/sales/")
        shot(page, "03_sales.jpg")
        cap(page, "Sales analytics: by month, segment and region, compared with the same days of the year before.", 6)
        scroll(page, 600)
        cap(page, "Under each chart, 'Show the numbers' opens the same data as a table.", 4)

        # 5. Customer list + profile
        go(page, "/customers/")
        page.get_by_role("button", name="High risk").click()
        page.wait_for_load_state("networkidle")
        hold(page, 1)
        shot(page, "04_customers_high_risk.jpg")
        cap(page, "Customer list with one-click risk filters, search, segment and owner.", 5)
        go(page, "/customer/?n=A0099")
        shot(page, "05_customer_profile.jpg")
        cap(page, "Customer 360 profile: sales, orders, open cases, churn estimate and a suggested next step.", 6)
        page.get_by_role("button", name="Generate customer brief").click()
        cap(page, "Generating a customer brief with a local AI model (gemma3:1b via Ollama)...", 3)
        again = page.get_by_role("button", name="Generate again")
        if not hold(page, 180, until=lambda: again.count() > 0):
            raise SystemExit("the AI brief did not finish in 3 minutes (is Ollama running?)")
        cap(page, "Numbers in the brief are written by code. The AI only summarises messages, and every "
                  "sentence must cite this customer's records or it is dropped.", 7)

        # 6. Ask in plain English
        go(page, "/insights/")
        page.get_by_label("Your question").fill("Which restaurant customers are likely to stop ordering?")
        page.get_by_role("button", name="Ask", exact=True).click()
        page.get_by_text("I read this as").first.wait_for()
        hold(page, 1)
        shot(page, "06_ask.jpg")
        cap(page, "Ask in plain English. A local AI only picks the question type; code runs the database query "
                  "and writes the answer.", 7)
        cap(page, "Tested on 20 new questions: the AI read 18 correctly. If it is wrong, one click corrects it.", 5)

        # 7. Feedback & sentiment
        go(page, "/feedback/")
        shot(page, "07_feedback.jpg")
        cap(page, "Feedback & sentiment: every support message labelled by AI, with themes and the latest "
                  "negative messages.", 6)

        # 8. Notifications + reports
        page.get_by_role("button", name=re.compile("Notifications")).click()
        hold(page, 1)
        shot(page, "08_notifications.jpg")
        cap(page, "Alerts are built from the data: stale sync, high-risk customers, cancel threats, old cases.", 5)
        page.keyboard.press("Escape")
        go(page, "/reports/")
        shot(page, "09_reports.jpg")
        cap(page, "Reports download as CSV for Excel or Google Sheets. Each download is written to the audit log.", 5)

        # 9. Access control
        sign_in(page, "Chen")
        go(page, "/customers/")
        cap(page, "Chen is a support agent: the server shows him only the customers assigned to him.", 5)
        go(page, "/customer/?n=A0002")
        cap(page, "Opening a customer that is not assigned to him gives 'not found', and the attempt is logged.", 5)

        # 10. Integrations, failure handling, audit
        sign_in(page, "Farid")
        go(page, "/integrations/")
        cap(page, "Integrations: the Dynamics 365 connector (simulated Dataverse API), read-only, "
                  "with checkpoints for incremental sync.", 5)
        page.get_by_label("Simulate").select_option("table_down")
        page.get_by_role("button", name="Sync now").click()
        done = page.get_by_role("button", name="Sync now")
        hold(page, 60, until=lambda: done.count() > 0 and done.is_enabled())
        hold(page, 1)
        shot(page, "10_integrations.jpg")
        cap(page, "If one CRM table fails, the others still sync and the run is marked partial.", 5)
        sign_in(page, "Aisha")
        go(page, "/audit/")
        shot(page, "11_security.jpg")
        cap(page, "Aisha (org admin) sees access failures, alerts and the append-only audit log.", 5)
        go(page, "/settings/")
        shot(page, "12_settings.jpg")
        cap(page, "Settings: members and a clear grid of what each role may do.", 4)

        # 11. Close
        cap(page, "Stack: Next.js, FastAPI, Firebase Auth, AWS Lambda, Snowflake, local AI via Ollama. "
                  "Only Dynamics 365 is simulated. 115 automated tests run in GitHub CI.", 7)
        cap(page, "Source code and README: github.com/FatimaShiraz05/ai-customer-360", 4)
        ctx.close()

        browser.close()

    dst = OUT / "ai-customer-360-demo.mp4"
    encode(dst)
    print(dst, f"{dst.stat().st_size / 1e6:.1f} MB, {len(FRAMES)} frames, "
               f"{FRAMES[-1][1] - FRAMES[0][1]:.0f} s")


if __name__ == "__main__":
    main()
