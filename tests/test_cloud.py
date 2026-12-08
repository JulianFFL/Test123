import os, sys, json, base64, time, math, tempfile, pathlib
sys.path.insert(0, '.')
os.environ["KISLICER_CLOUD_BASE"] = "http://127.0.0.1:8799/api"
from tests import fake_cloud as F
F.run()
import trimesh
from fastapi.testclient import TestClient
import app as A
from kislicer import cloud as CL, output as O
A.cfg["orca_path"] = sys.executable + "|tests/fake_orca.py"
tmp = pathlib.Path(tempfile.mkdtemp()); A.cfg["output_dir"] = str(tmp / "out")
O.show_in_explorer = lambda p: print("  [explorer]", p.name)
O.open_cloud_page = lambda: print("  [browser] cloud page")
A.TOKEN_FILE = tmp / "cloud_token.json"
c = TestClient(A.app)

# Slicer-Token automatisch aus Log finden
def jwt(claims): 
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return enc({"alg": "RS256"}) + "." + enc(claims) + ".c2lnbmF0dXJl"
os.environ["APPDATA"] = str(tmp)
logd = tmp / "AnycubicSlicerNext" / "log"; logd.mkdir(parents=True)
(logd / "debug_1.log").write_text("bla access_token=" + jwt({"tokenType": "access-token", "iss": "https://uc.makeronline.com", "exp": time.time() + 3600, "iat": time.time()}) + " end")
print("auto token found:", bool(CL.find_slicer_token()))
print("status before:", c.get("/api/cloud/status").json())
r = c.post("/api/cloud/token", json={"auto": True}).json(); print("connect auto:", r)
st = c.get("/api/cloud/status").json(); print("printers:", [(p["name"], p["available"], len(p["ace"])) for p in st["printers"]])

# Modell slicen
box = trimesh.creation.box(extents=[30, 20, 10]); box.apply_translation([0, 0, 5])
up = c.post("/api/upload", files={"file": ("Frontkappe v2.stl", box.export(file_type="stl"))}).json(); job = up["job_id"]
plan = c.post("/api/plan", json=dict(job_id=job, printer="kobra_s1", filament="Anycubic PETG", goal="stabil")).json()
res = c.post("/api/slice", json=dict(job_id=job, printer="kobra_s1", filament="Anycubic PETG", plan=plan)).json()
print("filename:", res["filename"], "| warnings:", res["warnings"])
g = (A.JOBS / job / "result.gcode").read_text(); print("thumbnail in gcode:", "; thumbnail begin 230x110" in g)

print("handoff:", c.post(f"/api/jobs/{job}/handoff").json()["name"])
print("send without bed confirm:", c.post(f"/api/jobs/{job}/send", json={"printer_id": 111}).status_code)
r = c.post(f"/api/jobs/{job}/send", json={"printer_id": 111, "bed_clear": True}); print("send S1 without slot:", r.status_code, r.json()["detail"])
r = c.post(f"/api/jobs/{job}/send", json={"printer_id": 111, "bed_clear": True, "ace_slot": 1}).json(); print("send S1 slot 2:", r["ok"], r.get("error"), r["steps"])
o = F.S["orders"][-1]; print("order ams:", json.dumps(o["ams_info"]))
print("uploaded bytes == gcode:", F.S["uploads"][900] == (A.JOBS / job / "result.gcode").read_bytes())
r = c.post(f"/api/jobs/{job}/send", json={"printer_id": 222, "bed_clear": True}); print("send busy K3V2:", r.status_code, r.json()["detail"])
F.S["user_token"] = "NEU"  # Server lehnt alten Token ab -> echte Uebertragung scheitert -> Rueckfall
A.TOKEN_FILE.write_text(json.dumps({"token": "WEBTOKEN_ALT"}))
r = c.post(f"/api/jobs/{job}/send", json={"printer_id": 111, "bed_clear": True, "ace_slot": 0}).json(); print("send with broken cloud:", r["ok"], "| fallback:", r["fallback"]["name"])
F.S["user_token"] = "USER123"
_lv = c.get("/api/cloud/printer/111/job").json(); print("live:", _lv.get("job", _lv))
# Web-Token-Modus
r = c.post("/api/cloud/token", json={"token": "WEBTOKEN42"}).json(); print("connect web:", r)
print("bad token:", c.post("/api/cloud/token", json={"token": "falsch"}).json())
print("debug log has no raw token:", "eyJ" not in (A.JOBS / "cloud_debug.log").read_text())
