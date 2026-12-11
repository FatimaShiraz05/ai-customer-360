"""Record the demo walkthrough as a captioned video (no voice), following docs/DEMO_SCRIPT.md.

Needs: `python run_demo.py` running (http://127.0.0.1:8813), Ollama with gemma3:1b, Google Chrome, ffmpeg on PATH,
and `pip install playwright` (drives the installed Chrome; no browser or ffmpeg download). Frames are screenshots
taken several times a second and joined by ffmpeg with their real timings.
Usage: python tools/record_demo.py [--staging-url URL]
Writes dist/demo/ai-customer-360-demo.mp4. Everything shown is fictional demo data.
Note: the CRM-deletion step removes one fictional customer from the local demo database; `python build_demo.py` resets it.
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
SIZE = {"width": 1280, "height": 720}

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
    """Show a caption at the bottom of the page and hold it for `secs` seconds."""
    page.evaluate(CAPTION_JS, text)
    hold(page, secs)


def scroll(page, dy, steps=6):
    for _ in range(steps):
        page.mouse.wheel(0, dy / steps)
        hold(page, 0.25)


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
    ap = argparse.ArgumentParser()
    ap.add_argument("--staging-url", default="")
    a = ap.parse_args()
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "frames").mkdir(parents=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(viewport=SIZE, bypass_csp=True, accept_downloads=True, color_scheme="light")
        page = ctx.new_page()
        page.set_default_timeout(120_000)

        # 1. Problem + the real hosted copy
        if a.staging_url:
            page.goto(a.staging_url)
            page.wait_for_load_state("networkidle")
            cap(page, "AI Customer 360: one workspace for a B2B customer's CRM, orders and support history. "
                      "All data here is fictional.", 5)
            cap(page, "This copy runs on AWS Lambda (Singapore). Sign-in is Firebase Authentication "
                      "(email or Google).", 5)
            page.goto(a.staging_url.rstrip("/") + "/api/health")
            cap(page, "Live health check from the AWS deployment: staging environment, churn model version.", 4)

        # 2. Identity and roles
        page.goto(LOCAL + "/")
        page.wait_for_load_state("networkidle")
        cap(page, "For the walkthrough, the local copy uses fictional demo users with different roles "
                  "(no passwords in this mode).", 5)
        sign_in(page, "Chen")
        page.goto(LOCAL + "/customers/")
        page.wait_for_load_state("networkidle")
        cap(page, "Chen is a support agent: the server shows him only the 28 customers assigned to him.", 5)
        page.goto(LOCAL + "/customer/?n=A0002")
        page.wait_for_load_state("networkidle")
        cap(page, "Opening a customer that is not assigned to him gives 'not found', and the attempt is logged.", 5)

        # 3. Customer 360 profile
        sign_in(page, "Ben")
        page.goto(LOCAL + "/customers/")
        page.wait_for_load_state("networkidle")
        page.get_by_label("Search customers").fill("A0099")
        page.keyboard.press("Enter")
        page.wait_for_load_state("networkidle")
        cap(page, "Ben is a sales manager. He searches for customer A0099.", 3)
        page.goto(LOCAL + "/customer/?n=A0099")
        page.wait_for_load_state("networkidle")
        cap(page, "One page joins the CRM account, opportunities, cases and activities with ERP orders.", 5)
        scroll(page, 700)
        cap(page, "Every record links back to its source record in the CRM.", 4)
        scroll(page, -700)

        # 4. Grounded AI brief
        page.get_by_role("button", name="Generate customer brief").click()
        cap(page, "Generating a customer brief with a local AI model (gemma3:1b via Ollama)...", 3)
        again = page.get_by_role("button", name="Generate again")
        if not hold(page, 180, until=lambda: again.count() > 0):
            raise SystemExit("the AI brief did not finish in 3 minutes (is Ollama running?)")
        cap(page, "Numbers in the brief are written by code. The AI only summarises messages, and every "
                  "sentence must cite this customer's records or it is dropped.", 7)
        cap(page, "Checked by hand: 20 of 23 AI sentences were accurate. Each line is tagged AI or code "
                  "and can be flagged as wrong.", 6)

        # 5. NLP and churn
        page.goto(LOCAL + "/insights/")
        page.wait_for_load_state("networkidle")
        cap(page, "AI insights: sentiment and intent models with held-out accuracy and model versions.", 5)
        scroll(page, 900)
        cap(page, "Churn = no order in the next 90 days. Trained on older months, tested once on later months: "
                  "PR-AUC 0.93 vs 0.90 for a simple rule score.", 7)
        cap(page, "It is decision support with listed limitations, not a verdict.", 4)

        # 6. KPIs, Snowflake, analyst export
        page.goto(LOCAL + "/overview/")
        page.wait_for_load_state("networkidle")
        cap(page, "Executive overview: every KPI has a definition, source, time window and update time.", 5)
        page.get_by_text("Definition & source").first.click()
        hold(page, 1.5)
        page.get_by_label("Segment").select_option("Cafe")
        page.wait_for_load_state("networkidle")
        cap(page, "Filtered to the Cafe segment. These charts come from Snowflake views through a read-only role.", 5)
        scroll(page, 900)
        hold(page, 1)
        sign_in(page, "Devi")
        page.goto(LOCAL + "/overview/")
        page.wait_for_load_state("networkidle")
        scroll(page, 1400)
        with page.expect_download():
            page.get_by_role("button", name="Export segment table (CSV)").click()
        cap(page, "Devi is an analyst: she sees aggregates only. The CSV export has no customer rows, "
                  "and the export is logged.", 5)

        # 7. Integrations, failure handling, CRM deletions, audit
        sign_in(page, "Farid")
        page.goto(LOCAL + "/integrations/")
        page.wait_for_load_state("networkidle")
        cap(page, "Integrations: the Dynamics 365 connector (simulated Dataverse API), read-only, "
                  "with checkpoints for incremental sync.", 5)
        page.get_by_label("Simulate").select_option("table_down")
        page.get_by_role("button", name="Sync now").click()
        hold(page, 4)
        cap(page, "If one CRM table fails, the others still sync and the run is marked partial.", 5)
        page.get_by_label("Simulate").select_option("crm_delete")
        page.get_by_role("button", name="Sync now").click()
        hold(page, 4)
        cap(page, "A customer deleted in the CRM is removed here at the next sync, with its scores and briefs.", 5)
        scroll(page, 900)
        cap(page, "Analytics warehouse: Snowflake role, query time and credits used against a hard 5-credit cap.", 5)
        sign_in(page, "Aisha")
        page.goto(LOCAL + "/audit/")
        page.wait_for_load_state("networkidle")
        cap(page, "Aisha (org admin) sees access failures, alerts and the append-only audit log.", 6)

        # 8. Close
        cap(page, "Stack: Next.js, FastAPI, Firebase Auth, AWS Lambda + Secrets Manager, Snowflake. "
                  "Only Dynamics 365 is simulated. 98 automated tests run in GitHub CI.", 7)
        cap(page, "Source code and README: github.com/FatimaShiraz05/ai-customer-360", 4)

        ctx.close()
        browser.close()
    dst = OUT / "ai-customer-360-demo.mp4"
    encode(dst)
    print(dst, f"{dst.stat().st_size / 1e6:.1f} MB, {len(FRAMES)} frames, "
               f"{FRAMES[-1][1] - FRAMES[0][1]:.0f} s")


if __name__ == "__main__":
    main()
