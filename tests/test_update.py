"""Simuliert eine Installation (inst/app + inst/data) und ein Update von einem Fake-GitHub (raw + codeload)."""
import io, json, os, shutil, subprocess, sys, tempfile, threading, zipfile, pathlib
from http.server import HTTPServer, BaseHTTPRequestHandler
SRC = pathlib.Path(__file__).resolve().parent.parent
tmp = pathlib.Path(tempfile.mkdtemp()); inst = tmp / "KI-Slicer"
shutil.copytree(SRC, inst / "app", ignore=shutil.ignore_patterns("data", "jobs", "__pycache__", ".git"))
(inst / "venv").mkdir(); (inst / "data").mkdir()
(inst / "data" / "settings.json").write_bytes("﻿{\"ai_backend\": \"auto\"}".encode("utf-8"))
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    for p in SRC.rglob("*"):
        if p.is_dir() or any(x in p.parts for x in ("data", "jobs", "__pycache__", ".git")): continue
        rel = p.relative_to(SRC); data = p.read_bytes()
        if rel.as_posix() == "VERSION": data = b"9.9.9\n"
        z.writestr(f"Test123-ki-slicer/{rel.as_posix()}", data)
ZIP = buf.getvalue(); hits = []
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        hits.append(self.path)
        if self.path.endswith("/ki-slicer/VERSION"): b = b"9.9.9\n"
        elif self.path.endswith("/zip/refs/heads/ki-slicer"): b = ZIP
        else: self.send_response(404); self.end_headers(); return
        self.send_response(200); self.end_headers(); self.wfile.write(b)
srv = HTTPServer(("127.0.0.1", 8797), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
env = dict(os.environ, KISLICER_GH_RAW="http://127.0.0.1:8797", KISLICER_GH_ZIP="http://127.0.0.1:8797", KISLICER_DATA=str(inst / "data"))
code = r'''
import sys; sys.path.insert(0, ".")
from kislicer import updater as U
print("check:", U.check())
print("apply:", U.apply(log=lambda m: None))
print("check after:", U.check()["available"], U.version())
'''
r = subprocess.run([sys.executable, "-c", code], cwd=inst / "app", env=env, capture_output=True, text=True)
print(r.stdout, r.stderr[-600:])
print("installed.json:", (inst / "data" / "installed.json").read_text(), "| requests:", sorted(set(hits)))
srv.shutdown()
