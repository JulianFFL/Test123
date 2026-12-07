"""Erzeugt die flachen Orca-Profile in ./profiles aus einem OrcaSlicer-Profilordner.

Aufruf:  python tools/update_profiles.py <pfad/zu/resources/profiles/Anycubic>
(Im OrcaSlicer-Installationsordner: resources/profiles/Anycubic)
"""
import glob, json, os, sys

PRINTERS = {
    "kobra_s1":  {"machine": "Anycubic Kobra S1 0.4 nozzle",
                   "process": "0.20mm Standard @Anycubic Kobra S1 0.4 nozzle",
                   "suffix": "@Anycubic Kobra S1 0.4 nozzle"},
    "kobra3_v2": {"machine": "Anycubic Kobra 3 V2 0.4 nozzle",
                   "process": "0.20mm Standard @Anycubic Kobra 3 V2 0.4 nozzle",
                   "suffix": "@Anycubic Kobra 3 V2 0.4 nozzle"},
}
DROP = {"inherits", "compatible_printers", "compatible_printers_condition",
        "compatible_prints", "compatible_prints_condition", "setting_id", "instantiation"}


def index(root):
    idx = {}
    for f in glob.glob(os.path.join(root, "**", "*.json"), recursive=True):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        if isinstance(d, dict) and "name" in d:
            idx.setdefault(d["name"], d)
    return idx


def flatten(idx, name):
    d = idx.get(name)
    if d is None:
        raise KeyError(f"Profil nicht gefunden: {name}")
    base = flatten(idx, d["inherits"]) if d.get("inherits") else {}
    base.update(d)
    return base


def main(src):
    idx = index(src)
    parent = os.path.dirname(src.rstrip("/\\"))
    lib = os.path.join(parent, "OrcaFilamentLibrary")
    if os.path.isdir(lib):
        for k, v in index(lib).items():
            idx.setdefault(k, v)
    out = os.path.join(os.path.dirname(__file__), "..", "profiles")
    for key, p in PRINTERS.items():
        os.makedirs(os.path.join(out, key), exist_ok=True)
        for typ in ("machine", "process"):
            d = flatten(idx, p[typ])
            for k in DROP:
                d.pop(k, None)
            d.update({"type": typ, "from": "User", "name": p[typ]})
            json.dump(d, open(os.path.join(out, key, f"{typ}.json"), "w", encoding="utf-8"), indent=1)
        fil = {}
        for name in sorted(idx):
            if name.endswith(" " + p["suffix"]):
                try:
                    d = flatten(idx, name)
                except KeyError:
                    continue
                if d.get("type") != "filament":
                    continue
                for k in DROP:
                    d.pop(k, None)
                d.update({"type": "filament", "from": "User", "name": name})
                label = name.replace(" " + p["suffix"], "")
                fn = label.replace(" ", "_").replace("+", "plus") + ".json"
                os.makedirs(os.path.join(out, key, "filament"), exist_ok=True)
                json.dump(d, open(os.path.join(out, key, "filament", fn), "w", encoding="utf-8"), indent=1)
                fil[label] = fn
        json.dump(fil, open(os.path.join(out, key, "filaments.json"), "w", encoding="utf-8"), indent=1)
        print(key, "->", len(fil), "Filamente")


if __name__ == "__main__":
    main(sys.argv[1])
