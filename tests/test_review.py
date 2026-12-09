"""KI-Pruefung nach dem Slicen: findet Probleme, korrigiert automatisch und slict neu."""
import json, os, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KISLICER_DATA"] = tempfile.mkdtemp()
from kislicer import quality as Q

# 1) Regeln erkennen das Haarknaeuel-Muster (viele Pausen + lange Fahrten)
lines = [";LAYER_CHANGE", "G1 X0 Y0 Z0.2 F12000", "G1 X10 Y0 E1 F1200"]
for i in range(60):
    lines += [";LAYER_CHANGE", f";Z:{0.2 + i * 0.12:.2f}", "G1 X10 Y10 E0.5 F1200", "G1 E-1.5 F4800",
              "G1 X100 Y10 F12000", "G4 P5000", "G1 X10 Y10 F12000", "G1 X12 Y10 E0.1 F1200"]
m = Q.metrics(lines, {"slow_down_layer_time": ["12"], "filament_retraction_length": ["1.5"]})
f = Q.findings(m, "PETG", {"filament_retraction_length": ["1.5"]})
ids = [x["id"] for x in f]
print("Befunde:", ids)
assert "pausen" in ids and "leerfahrten" in ids
fx = Q.clean_fix({"nozzle_temperature": 300, "filament_retraction_length": 9, "boese": 1}, {"nozzle_temperature": ["250"]})
print("bereinigt:", fx)
assert fx == {"nozzle_temperature": 265.0, "filament_retraction_length": 3.0}
p, fl, k = Q.split_fix({"top_surface_speed": 90, "filament_wipe": True, "nonplanar_mode": "none"})
assert p == {"top_surface_speed": "90"} and fl == {"filament_wipe": ["1"]} and k == {"nonplanar_mode": "none"}

# 2) Ganzer Ablauf mit Fake-Orca und Fake-Claude: Korrektur wird angewendet
import app as A
from fastapi.testclient import TestClient
A.cfg["orca_path"] = sys.executable + "|" + str(ROOT / "tests/fake_orca.py")
fake = ROOT / "tests" / "fake_claude.py"
os.chmod(fake, 0o755)
A.P.find_claude_code = lambda: str(fake)
A._backend = lambda: "claude_code"
c = TestClient(A.app)
job = c.post("/api/upload", files={"file": ("kelch.stl", open(ROOT / "tests/fixtures/kelch.stl", "rb"))}).json()["job_id"]
plan = {"layer_height": 0.2, "wall_loops": 2, "top_shell_layers": 4, "bottom_shell_layers": 3,
        "sparse_infill_density": 15, "sparse_infill_pattern": "gyroid", "outer_wall_speed": 60,
        "enable_support": False, "nonplanar_mode": "none", "explanation": "t"}
os.environ["FAKE_REVIEW_FIX"] = json.dumps({"top_surface_speed": 77, "filament_retraction_length": 1.8})
r = c.post("/api/slice", json={"job_id": job, "printer": "kobra_s1", "filament": "Anycubic PETG",
                               "plan": plan, "goal": "schick"}).json()
rv = r["review"]
print("Pruefung:", rv["quelle"], rv["behoben"], "| nachher:", rv.get("nachher"))
assert rv["quelle"] == "claude-code" and rv["behoben"]
d = Path(os.environ["KISLICER_DATA"]) / "jobs" / job
proc = json.loads((d / "process.json").read_text()); fil = json.loads((d / "filament.json").read_text())
assert proc["top_surface_speed"] == "77" and fil["filament_retraction_length"] == ["1.8"], (proc.get("top_surface_speed"), fil["filament_retraction_length"])
assert r["safe"] and r["plan"]["_fix"]["top_surface_speed"] == 77

# 3) Nichts zu beheben -> kein zweites Slicen
os.environ["FAKE_REVIEW_FIX"] = "{}"
r = c.post("/api/slice", json={"job_id": job, "printer": "kobra_s1", "filament": "Anycubic PETG",
                               "plan": plan, "goal": "schick"}).json()
assert not r["review"].get("behoben") and r["review"]["fix"] == {}
print("REVIEW OK")
