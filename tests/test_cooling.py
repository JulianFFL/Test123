"""Kuehlpausen: werden eingefuegt, bestehen die Sicherheitspruefung, Manipulation wird erkannt."""
import gzip, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from kislicer import gcode as G, validate as V
from kislicer.config import load

orig = gzip.open(ROOT / "tests/fixtures/kelch_s1_orca.gcode.gz", "rt").read().splitlines()
machine = json.load(open(ROOT / "tests/fixtures/machine_kobra_s1.json"))
pcfg = load()["printers"]["kobra_s1"]
out, p = G.add_cooling_pauses(orig, 30, (0, 250), (0, 250), 15)
print(len(p), "Pausen, zusammen", round(sum(x[1] for x in p)), "s")
assert p, "keine Pausen eingefuegt"
r = V.validate(orig, out, machine, pcfg, "none", None)
fails = [c["name"] for c in r["checks"] if c["level"] == "fail"]
print("sauber:", r["safe"], fails, r["time"], "statt", r["orig_time"])
assert r["safe"], fails


def tampered(fn):
    b = list(out)
    fn(b)
    return V.validate(orig, b, machine, pcfg, "none", None)


def first(b, pre):
    return next(i for i, l in enumerate(b) if l.startswith(pre))


cases = {
    "Rueckweg falsch": lambda b: b.__setitem__(first(b, "G4 P") + 1, "G1 X1 Y1 F12000"),
    "Extrusion in Pause": lambda b: b.insert(first(b, "G4 P"), "G1 E2"),
    "Pause zu lang": lambda b: b.__setitem__(first(b, "G4 P"), "G4 P99000"),
    "Temperatur in Pause": lambda b: b.insert(first(b, "G4 P"), "M104 S300"),
    "zu hoch": lambda b: b.__setitem__(first(b, G.COOL_START) + 1, "G1 Z200 F720"),
    "Ende fehlt": lambda b: b.pop(first(b, G.COOL_END)),
}
for name, fn in cases.items():
    rr = tampered(fn)
    print(f"{name}: gesperrt={not rr['safe']}")
    assert not rr["safe"], name
print("KUEHLPAUSEN OK")
