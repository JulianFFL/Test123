"""Sicherheitspruefung mit echtem OrcaSlicer-G-Code (Kobra S1, Kelch, konisch).

Ein korrekter nicht-planarer G-Code muss bestehen, jede absichtlich kaputte Variante
muss gesperrt werden. Laeuft ohne OrcaSlicer.
"""
import gzip, json, re, sys
from pathlib import Path
import numpy as np, trimesh
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kislicer import gcode as G, slicer as S, analysis as A, validate as V, config as C

FX = Path(__file__).resolve().parent / "fixtures"
machine = json.loads((FX / "machine_kobra_s1.json").read_text())
pcfg_real = C.load()["printers"]["kobra_s1"]
# Die Pruefungslogik wird mit dem alten, grosszuegigen Schaetzprofil getestet (17 Grad passt da rein).
pcfg = dict(pcfg_real, head_profile=[[1.5, 1.0], [8.0, 4.0], [22.0, 7.0]])
orig = gzip.open(FX / "kelch_s1_orca.gcode.gz", "rt", encoding="utf-8").read().splitlines()
mesh = S.place_on_bed(A.load_mesh(FX / "kelch.stl"), machine)
center = mesh.bounds[:, :2].mean(axis=0)
fine = mesh.subdivide_to_size(1.0, max_iter=12)
v, o = G.cone_forward(np.asarray(fine.vertices), 17, "outward", center)
tmesh = trimesh.Trimesh(v, fine.faces, process=False)
good, _ = G.conical_back(orig, G.ConeParams(17, "outward", tuple(center), o), G.gcode_xy_offset(orig, tmesh.bounds), 0.2)

def run(out, mode="conical"):
    return V.validate(orig, out, machine, pcfg, mode, G.check_collisions(out, pcfg["head_profile"]))

def fails(r):
    return [c["name"] for c in r["checks"] if c["level"] == "fail"]

def mutate(lines, fn):
    return [fn(l) for l in lines]

r = run(good); print("korrekt:", r["safe"], fails(r)); assert r["safe"], fails(r)
# Mit dem echten (fotografierten) S1-Kopf waeren 17 Grad zu steil: muss gesperrt werden.
r_real = V.validate(orig, good, machine, pcfg_real, "conical", G.check_collisions(good, pcfg_real["head_profile"]),
                    head_source="foto")
print("17 Grad mit echtem S1-Kopf:", r_real["safe"], fails(r_real))
assert not r_real["safe"] and "Kollision Druckkopf" in fails(r_real)
started = [False]
def after_start(fn):
    def w(l):
        if l.startswith(";LAYER_CHANGE"): started[0] = True
        return fn(l) if started[0] and l.startswith("G1") else l
    return w

cases = {
    # der echte Fehler aus 1.3.3: Nullen an F-Werten abgeschnitten
    "F-Bug 1.3.3": lambda l: re.sub(r" F(\d+?)0+\b", r" F\1", l) if l.startswith("G1") else l,
    "verdoppelte Extrusion": after_start(lambda l: re.sub(r"E(\d*\.?\d+)", lambda m: f"E{float(m.group(1))*2:.5f}", l)),
    "Bett verlassen (X+200)": after_start(lambda l: re.sub(r"X(\d*\.?\d+)", lambda m: f"X{float(m.group(1))+200:.3f}", l)),
    "Düse ins Bett (Z-1)": after_start(lambda l: re.sub(r"Z(\d*\.?\d+)", lambda m: f"Z{float(m.group(1))-1:.3f}", l)),
}
for name, fn in cases.items():
    started[0] = False
    r = run(mutate(good, fn)); print(f"{name}: gesperrt={not r['safe']}", fails(r)); assert not r["safe"], name
# fehlender Temperaturbefehl
bad = [l for l in good if not l.startswith("M104")] if any(l.startswith("M104") for l in good) else [l for l in good if not l.startswith("M106")]
r = run(bad); print("Steuerbefehl entfernt: gesperrt=", not r["safe"], fails(r)); assert not r["safe"]
# Z-Spruenge
bad = list(good); i = next(k for k, l in enumerate(bad) if l.startswith("G1") and " E" in l and k > 2000)
bad[i] = bad[i] + "" ; bad.insert(i, "G1 Z15"); 
r = run(bad); print("Z-Sprung: gesperrt=", not r["safe"], fails(r)); assert not r["safe"]
print("ALLE PRUEFUNGEN OK")
