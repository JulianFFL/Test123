"""Browser-Test: Modell laden, planen, slicen -> Ergebnis mit Knoepfen, keine JS-Fehler."""
import sys, threading, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import os; os.chdir(ROOT)
import uvicorn, app as A
A.cfg["orca_path"] = sys.executable + "|tests/fake_orca.py"
A._backend = lambda: "rules"
threading.Thread(target=lambda: uvicorn.run(A.app, port=8798, log_level="error"), daemon=True).start()
time.sleep(2)
from playwright.sync_api import sync_playwright
model = sys.argv[1] if len(sys.argv) > 1 else "tests/fixtures/kelch.stl"
with sync_playwright() as pw:
    b = pw.chromium.launch(); pg = b.new_page(viewport={"width": 1300, "height": 1000})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto("http://localhost:8798"); pg.wait_for_timeout(1200)
    pg.evaluate("document.querySelectorAll('.modal').forEach(m => m.classList.remove('on'))")
    pg.set_input_files("input[type=file]", model); pg.wait_for_timeout(1500)
    pg.fill("#goal", "schick, glatte Oberfläche")
    pg.click("#planBtn"); pg.wait_for_timeout(2000)
    pg.click("#sliceBtn")
    pg.wait_for_selector("#res .kv", timeout=240000); pg.wait_for_timeout(1500)
    res = pg.inner_text("#res")
    pg.locator("#res").screenshot(path="/tmp/res.png")
    print(res[:900])
    assert not errs, errs
    assert pg.locator("#handoffBtn").count() == 1, "Cloud-Knopf fehlt"
    assert pg.locator("#res a.btn2").count() == 1, "Download fehlt"
    print("UI OK")
    b.close()
