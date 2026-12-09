"""Qualitaets-Pruefung des fertigen G-Codes.

Die Sicherheitspruefung (validate.py) stellt sicher, dass nichts kaputtgeht.
Diese Pruefung sucht nach Dingen, die den Druck *haesslich* machen: Faeden durch
Pausen oder lange Leerfahrten, ueberhitzte kleine Spitzen, zu schnelle Oberflaechen.
Daraus entstehen Kennzahlen (fuer die KI) und einfache Regel-Befunde mit Korrektur.
"""
from __future__ import annotations

import math
import re

_P = re.compile(r"([XYZEFSP])([-+]?(?:\d+\.?\d*|\.\d+))")

# Einstellungen, die die Pruefung (KI oder Regeln) automatisch aendern darf, mit Grenzen.
# "p" = Prozess-Profil, "f" = Filament-Profil, "k" = KI-Slicer selbst
FIX_KEYS = {
    "layer_height": ("p", "number", 0.08, 0.28),
    "outer_wall_speed": ("p", "number", 20, 300),
    "inner_wall_speed": ("p", "number", 20, 300),
    "top_surface_speed": ("p", "number", 20, 300),
    "travel_speed": ("p", "number", 100, 500),
    "reduce_crossing_wall": ("p", "boolean", None, None),
    "max_travel_detour_distance": ("p", "number", 0, 100),
    "enable_support": ("p", "boolean", None, None),
    "ironing_type": ("p", "enum", ["no ironing", "top", "topmost"], None),
    "filament_retraction_length": ("f", "number", 0.3, 3.0),
    "filament_retraction_speed": ("f", "number", 20, 100),
    "filament_z_hop": ("f", "number", 0.0, 0.8),
    "filament_wipe": ("f", "boolean", None, None),
    "filament_wipe_distance": ("f", "number", 0.5, 4.0),
    "nozzle_temperature": ("f", "number", 180, 300),
    "slow_down_min_speed": ("f", "number", 3, 30),
    "slow_down_layer_time": ("f", "number", 3, 25),
    "fan_max_speed": ("f", "number", 20, 100),
    "nonplanar_mode": ("k", "enum", ["none", "smooth_top"], None),
}


def fix_schema() -> dict:
    props = {}
    for k, (_, typ, lo, hi) in FIX_KEYS.items():
        if typ == "enum":
            props[k] = {"type": "string", "enum": lo}
        elif typ == "boolean":
            props[k] = {"type": "boolean"}
        else:
            props[k] = {"type": "number", "minimum": lo, "maximum": hi}
    return {"type": "object", "properties": props, "additionalProperties": False}


def clean_fix(fix: dict, filament: dict | None = None) -> dict:
    """Nur erlaubte Schluessel, Werte in den Grenzen. Temperatur hoechstens 15 Grad vom Profil weg."""
    out = {}
    for k, v in (fix or {}).items():
        if k not in FIX_KEYS:
            continue
        _, typ, lo, hi = FIX_KEYS[k]
        if typ == "enum":
            if v in lo:
                out[k] = v
        elif typ == "boolean":
            out[k] = bool(v)
        else:
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(v):
                continue
            v = min(max(v, lo), hi)
            if k == "nozzle_temperature" and filament:
                base = _num(filament.get("nozzle_temperature"), v)
                v = min(max(v, base - 15), base + 15)
            out[k] = round(v, 3)
    return out


def split_fix(fix: dict) -> tuple[dict, dict, dict]:
    """-> (Prozess-Overrides, Filament-Overrides, KI-Slicer-Optionen), als Orca-Strings."""
    p, f, k = {}, {}, {}
    for key, v in (fix or {}).items():
        if key not in FIX_KEYS:
            continue
        where, typ, *_ = FIX_KEYS[key]
        if where == "k":
            k[key] = v
            continue
        s = ("1" if v else "0") if typ == "boolean" else (v if typ == "enum" else f"{float(v):g}")
        if where == "p":
            p[key] = s
        else:
            f[key] = [s]
    return p, f, k


def _num(v, default=0.0):
    if isinstance(v, list):
        v = v[0] if v else default
    try:
        return float(str(v).rstrip("%"))
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- Kennzahlen
def metrics(lines, filament: dict | None = None, max_z_speed: float = 10.0) -> dict:
    filament = filament or {}
    min_t = _num(filament.get("slow_down_layer_time"), 8)
    layers = []
    cur = None
    x = y = z = 0.0
    f = 1500.0
    e_rel = True
    temps, fans = [], []
    typ = ""
    for raw in lines:
        if raw.startswith(";LAYER_CHANGE"):
            cur = {"t": 0.0, "ext": 0.0, "trav": [], "dwell": [], "retr": 0, "xs": [], "ys": [],
                   "z": z, "top_v": 0.0, "wall_v": 0.0}
            layers.append(cur)
            continue
        if raw.startswith(";TYPE:"):
            typ = raw[6:].strip()
        if raw.startswith(";Z:") and cur is not None:
            try:
                cur["z"] = float(raw[3:])
            except ValueError:
                pass
        c = raw.split(";", 1)[0].strip()
        if not c:
            continue
        cmd = c.split()[0].upper()
        p = {k: float(v) for k, v in _P.findall(c[len(cmd):])}
        if cmd in ("M104", "M109") and "S" in p:
            temps.append(p["S"])
        elif cmd == "M106" and "S" in p:
            fans.append(p["S"])
        elif cmd == "M82":
            e_rel = False
        elif cmd == "M83":
            e_rel = True
        elif cmd == "G4" and cur is not None:
            s = p.get("P", 0) / 1000.0 + p.get("S", 0)
            cur["dwell"].append(s)
            cur["t"] += s
        if cmd not in ("G0", "G1"):
            continue
        if "F" in p:
            f = p["F"]
        nx, ny, nz = p.get("X", x), p.get("Y", y), p.get("Z", z)
        d = math.dist((x, y, z), (nx, ny, nz))
        e = p.get("E", 0.0) if e_rel else 0.0
        if cur is not None:
            v = f / 60.0
            if abs(nz - z) > 1e-9 and d > 0:
                v = min(v, max_z_speed * d / abs(nz - z))
            if d > 0:
                cur["t"] += d / max(v, 1e-3)
            if e > 0 and d > 0:
                cur["ext"] += d
                cur["xs"].append(nx)
                cur["ys"].append(ny)
                if typ.startswith("Top"):
                    cur["top_v"] = max(cur["top_v"], f / 60.0)
                if typ.startswith("Outer"):
                    cur["wall_v"] = max(cur["wall_v"], f / 60.0)
            elif e < 0 and d < 1e-6:
                cur["retr"] += 1
            elif e <= 0 and math.hypot(nx - x, ny - y) > 0.5:
                cur["trav"].append(math.hypot(nx - x, ny - y))
        x, y, z = nx, ny, nz

    layers = [L for L in layers if L["ext"] > 0 or L["dwell"]]
    n = len(layers)
    if not n:
        return {"schichten": 0}
    times = [L["t"] for L in layers]

    def area(L):
        if not L["xs"]:
            return 0.0
        return (max(L["xs"]) - min(L["xs"])) * (max(L["ys"]) - min(L["ys"]))

    def summary(sub):
        tr = [t for L in sub for t in L["trav"]]
        dw = [s for L in sub for s in L["dwell"]]
        ts = sorted(L["t"] for L in sub)
        return {
            "schichten": len(sub),
            "schichtzeit_min_s": round(ts[0], 1),
            "schichtzeit_median_s": round(ts[len(ts) // 2], 1),
            "schichten_unter_mindestzeit": sum(1 for t in ts if t < min_t - 0.5),
            "schichten_unter_halber_mindestzeit": sum(1 for t in ts if t < min_t / 2),
            "pausen_anzahl": len(dw),
            "pausen_gesamt_s": round(sum(dw), 1),
            "leerfahrten_anzahl": len(tr),
            "leerfahrten_ueber_30mm": sum(1 for t in tr if t > 30),
            "leerfahrten_ueber_80mm": sum(1 for t in tr if t > 80),
            "leerfahrt_max_mm": round(max(tr), 1) if tr else 0,
            "leerweg_gesamt_mm": round(sum(tr)),
            "extrusionsweg_gesamt_mm": round(sum(L["ext"] for L in sub)),
            "rueckzuege": sum(L["retr"] for L in sub),
            "kleine_schichten_unter_2cm2": sum(1 for L in sub if 0 < area(L) < 200),
        }

    top = layers[int(n * 0.8):]
    m = {
        "mindest_schichtzeit_filament_s": min_t,
        "gesamt": summary(layers),
        "oberste_20_prozent": summary(top),
        "oberflaeche_max_mm_s": round(max(L["top_v"] for L in layers), 1),
        "aussenwand_max_mm_s": round(max(L["wall_v"] for L in layers), 1),
        "duesentemperaturen": sorted(set(t for t in temps if t > 0))[:6],
        "luefter_max_prozent": round(max(fans) / 255 * 100) if fans else None,
        "geschaetzte_zeit_min": round(sum(times) / 60),
    }
    return m


# --------------------------------------------------------------------------- Regel-Befunde
def findings(m: dict, filament_type: str = "", filament: dict | None = None) -> list[dict]:
    """Einfache Regeln. Jeder Befund: titel, schwere (info|warn|problem), text, fix."""
    out = []
    if not m.get("gesamt"):
        return out
    g, top = m["gesamt"], m["oberste_20_prozent"]
    stringy = filament_type.upper() in ("PETG", "TPU", "PCTG", "ASA", "ABS")
    retr = _num((filament or {}).get("filament_retraction_length"), 0.8)

    if g["pausen_anzahl"] > 3:
        out.append({"id": "pausen", "schwere": "problem", "titel": "Pausen mitten im Druck",
                    "text": f"{g['pausen_anzahl']} Pausen ({g['pausen_gesamt_s']:.0f} s). In jeder Pause läuft "
                            "Material aus der heißen Düse nach, das gibt Fäden und Pickel.",
                    "fix": {"slow_down_min_speed": 5, "fan_max_speed": 100}})
    far = g["leerfahrten_ueber_30mm"]
    if far > max(40, g["schichten"] * 0.3) and stringy:
        fx = {"reduce_crossing_wall": True, "filament_wipe": True,
              "filament_retraction_length": min(round(retr + 0.4, 1), 2.0)}
        out.append({"id": "leerfahrten", "schwere": "warn", "titel": "Viele lange Leerfahrten",
                    "text": f"{far} Leerfahrten über 30 mm (längste {g['leerfahrt_max_mm']:.0f} mm). "
                            f"Mit {filament_type} gibt das leicht Fäden zwischen den Teilen.",
                    "fix": fx})
    if top["schichten_unter_halber_mindestzeit"] > 8:
        out.append({"id": "ueberhitzung", "schwere": "warn", "titel": "Kleine Spitzen werden zu heiß",
                    "text": f"{top['schichten_unter_halber_mindestzeit']} Schichten oben sind in weniger als der "
                            f"halben Mindestzeit ({m['mindest_schichtzeit_filament_s'] / 2:.0f} s) fertig. "
                            "Der Kunststoff kann nicht abkühlen, die Spitzen werden rau.",
                    "fix": {"slow_down_min_speed": 3, "fan_max_speed": 100}})
    if filament_type.upper() == "PETG" and m["oberflaeche_max_mm_s"] > 150:
        out.append({"id": "oberflaeche_schnell", "schwere": "info", "titel": "Oberseite sehr schnell",
                    "text": f"Oberseite mit bis zu {m['oberflaeche_max_mm_s']:.0f} mm/s. Für glatte "
                            "PETG-Oberseiten sind 60–100 mm/s besser.",
                    "fix": {"top_surface_speed": 90}})
    return out


def merge_rule_fixes(fs: list[dict]) -> dict:
    fix = {}
    for f in fs:
        if f["schwere"] in ("warn", "problem"):
            for k, v in f.get("fix", {}).items():
                fix.setdefault(k, v)
    return fix


def describe_fix(fix: dict, before: dict | None = None) -> list[str]:
    """Lesbare Liste der Aenderungen auf Deutsch."""
    names = {
        "layer_height": ("Schichthöhe", "mm"), "outer_wall_speed": ("Außenwand-Tempo", "mm/s"),
        "inner_wall_speed": ("Innenwand-Tempo", "mm/s"), "top_surface_speed": ("Oberseiten-Tempo", "mm/s"),
        "travel_speed": ("Leerfahrt-Tempo", "mm/s"), "reduce_crossing_wall": ("Wände bei Leerfahrten umfahren", ""),
        "max_travel_detour_distance": ("Max. Umweg bei Leerfahrten", "mm"), "enable_support": ("Support", ""),
        "ironing_type": ("Bügeln", ""), "filament_retraction_length": ("Rückzug", "mm"),
        "filament_retraction_speed": ("Rückzug-Tempo", "mm/s"), "filament_z_hop": ("Z-Hop", "mm"),
        "filament_wipe": ("Düse abwischen", ""), "filament_wipe_distance": ("Wischweg", "mm"),
        "nozzle_temperature": ("Düsentemperatur", "°C"), "slow_down_min_speed": ("Mindest-Tempo kleiner Schichten", "mm/s"),
        "slow_down_layer_time": ("Mindest-Schichtzeit", "s"), "fan_max_speed": ("Lüfter max.", "%"),
        "nonplanar_mode": ("Nicht-planar", ""),
    }
    out = []
    for k, v in fix.items():
        name, unit = names.get(k, (k, ""))
        if isinstance(v, bool):
            val = "an" if v else "aus"
        elif isinstance(v, float) and v.is_integer():
            val = f"{int(v)}{(' ' + unit) if unit else ''}"
        else:
            val = f"{v}{(' ' + unit) if unit and not isinstance(v, str) else ''}"
        out.append(f"{name}: {val}")
    return out
