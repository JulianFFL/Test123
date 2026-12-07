"""Simuliert eine Installation (inst/app + inst/data) und ein Update von einem Fake-GitHub."""
import io, json, os, shutil, subprocess, sys, tempfile, threading, time, zipfile, pathlib
from http.server import HTTPServer, BaseHTTPRequestHandler
SRC = pathlib.Path(__file__).resolve().parent.parent
tmp = pathlib.Path(tempfile.mkdtemp()); inst = tmp / "KI-Slicer"
shutil.copytree(SRC, inst / "app", ignore=shutil.ignore_patterns("data", "jobs", "__pycache__", ".venv"))
(inst / "venv").mkdir(); (inst / "data").mkdir()
(inst / "data" / "settings.json").write_bytes("﻿{\"anthropic_api_key\": \"sk-ant-test-1234567890abcdef\"}".encode("utf-8"))
(inst / "data" / "installed.json").write_text(json.dumps({"sha": "aaaaaaa1"}))
# neue Version als Zip im GitHub-Format (<repo>-<sha>/...)
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    for p in SRC.rglob("*"):
        if any(x in p.parts for x in ("data", "jobs", "__pycache__")) or p.is_dir():
            continue
        rel = p.relative_to(SRC)
        data = p.read_bytes()
        if rel.as_posix() == "VERSION": data = b"9.9.9\n"
        z.writestr(f"ki-slicer-bbbbbbb2/{rel.as_posix()}", data)
ZIP = buf.getvalue()
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if "/commits/" in self.path:
            b = json.dumps({"sha": "bbbbbbb2"}).encode(); self.send_response(200); self.send_header("Content-Type", "application/json")
        elif "/zip/bbbbbbb2" in self.path:
            b = ZIP; self.send_response(200)
        else:
            b = b"{}"; self.send_response(404)
        self.end_headers(); self.wfile.write(b)
srv = HTTPServer(("127.0.0.1", 8798), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
env = dict(os.environ, KISLICER_GH_API="http://127.0.0.1:8798", KISLICER_GH_ZIP="http://127.0.0.1:8798", KISLICER_DATA=str(inst / "data"))
code = r'''
import sys; sys.path.insert(0, ".")
from kislicer import updater as U, config as C
print("data dir:", C.DATA.name, "| key loaded:", bool(C.load_settings().get("anthropic_api_key")))
print("check:", {k: v for k, v in U.check().items() if k != "error"})
(U.ROOT / "stale_file.txt").write_text("alt")
print("apply:", U.apply(log=lambda m: None))
print("check after:", U.check()["available"])
'''
r = subprocess.run([sys.executable, "-c", code], cwd=inst / "app", env=env, capture_output=True, text=True)
print(r.stdout, r.stderr[-800:])
print("VERSION now:", (inst / "app" / "VERSION").read_text().strip())
print("stale file removed:", not (inst / "app" / "stale_file.txt").exists())
print("settings kept:", (inst / "data" / "settings.json").exists(), "| installed.json:", (inst / "data" / "installed.json").read_text())
print("app.py present:", (inst / "app" / "app.py").exists(), "| launcher present:", (inst / "app" / "launcher.pyw").exists())
srv.shutdown()
