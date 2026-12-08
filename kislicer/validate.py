"""Sicherheitspruefung: vergleicht den nachbearbeiteten G-Code mit dem Original von OrcaSlicer.

Jede Pruefung liefert ok / warn / fail. Bei einem einzigen "fail" gibt der KI-Slicer den
G-Code NICHT frei (kein Download, keine Cloud, kein Druck).

Grundidee: Die Nachbearbeitung darf nur X/Y/Z-Koordinaten und (bei glatten Oberseiten)
Extrusionsmengen leicht veraendern. Alles andere - Befehle, Temperaturen, Vorschuebe,
Rueckzuege, Gesamtextrusion - muss praktisch identisch zum Original bleiben.
"""
from __future__ import annotations

import math
import re

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_PARAM = re.compile(r"([XYZEF])(" + _NUM + ")")


def _code(line: str) -> str:
    return line.split(";", 1)[0].strip()


class Trace:
    """Wertet einen G-Code einmal komplett aus (Positionen, Extrusion, Zeit)."""

    def __init__(self, lines, max_z_speed=10.0, max_xy_speed=600.0):
        self.commands = []          # alle Nicht-Bewegungs-Befehle in Reihenfolge
        self.feeds = set()          # alle F-Werte (mm/min)
        self.e_pos = 0.0            # Summe positive Extrusion
        self.e_neg = 0.0            # Summe Rueckzuege
        self.time_s = 0.0
        self.layers = 0
        self.xy_min = [1e9, 1e9]
        self.xy_max = [-1e9, -1e9]
        self.z_extr_min = 1e9
        self.z_extr_max = -1e9
        self.z_max = -1e9
        self.max_dz_extr = 0.0      # groesster Z-Sprung innerhalb einer Extrusionsbewegung
        self.max_e_per_mm = 0.0
        self.e_per_mm = []          # fuer Statistik
        self.slow_extr_len = 0.0    # Extrusionsstrecke unter 3 mm/s
        self.extr_len = 0.0
        x = y = z = 0.0
        f = 1500.0
        rel_e = True
        rel_xyz = False
        e_abs = 0.0
        started = False
        for raw in lines:
            if raw.startswith(";LAYER_CHANGE"):
                started = True
                self.layers += 1
            c = _code(raw)
            if not c:
                continue
            cmd = c.split()[0].upper()
            if cmd not in ("G0", "G1"):
                self.commands.append(c)
                if cmd == "G4":
                    m = re.search(r"P(\d+)", c)
                    if m:
                        self.time_s += int(m.group(1)) / 1000.0
                if cmd == "M82":
                    rel_e = False
                elif cmd == "M83":
                    rel_e = True
                elif cmd == "G90":
                    rel_xyz = False
                elif cmd == "G91":
                    rel_xyz = True
                elif cmd == "G92":
                    m = re.search(r"E(" + _NUM + ")", c)
                    if m:
                        e_abs = float(m.group(1))
                continue
            p = dict((k, float(v)) for k, v in _PARAM.findall(c))
            if "F" in p:
                f = p["F"]
                self.feeds.add(round(f, 3))
            if rel_xyz:
                nx, ny, nz = x + p.get("X", 0), y + p.get("Y", 0), z + p.get("Z", 0)
            else:
                nx, ny, nz = p.get("X", x), p.get("Y", y), p.get("Z", z)
            de = 0.0
            if "E" in p:
                de = p["E"] if rel_e else p["E"] - e_abs
                if not rel_e:
                    e_abs = p["E"]
            if de > 0:
                self.e_pos += de
            elif de < 0:
                self.e_neg += -de
            dxy = math.hypot(nx - x, ny - y)
            dz = nz - z
            d3 = math.sqrt(dxy * dxy + dz * dz)
            v = max(f / 60.0, 1e-3)
            if abs(dz) > 1e-9 and d3 > 0:
                v = min(v, max_z_speed * d3 / abs(dz))      # Z-Achse begrenzt
            v = min(v, max_xy_speed)
            if d3 > 0:
                self.time_s += d3 / v
            elif de:
                self.time_s += abs(de) / max(f / 60.0, 1e-3)
            if started:
                for i, val in enumerate((nx, ny)):
                    self.xy_min[i] = min(self.xy_min[i], val)
                    self.xy_max[i] = max(self.xy_max[i], val)
                self.z_max = max(self.z_max, nz)
                if de > 0 and dxy > 0:
                    self.z_extr_min = min(self.z_extr_min, nz)
                    self.z_extr_max = max(self.z_extr_max, nz)
                    self.max_dz_extr = max(self.max_dz_extr, abs(dz))
                    self.extr_len += dxy
                    if v < 3.0:
                        self.slow_extr_len += dxy
                    if dxy > 0.3:
                        epm = de / dxy
                        self.max_e_per_mm = max(self.max_e_per_mm, epm)
                        if len(self.e_per_mm) < 400000:
                            self.e_per_mm.append(epm)
            x, y, z = nx, ny, nz


def _pct(a, b):
    return abs(a - b) / max(abs(b), 1e-9) * 100.0


def _fmt_time(s):
    h, m = divmod(int(s // 60), 60)
    return f"{h} h {m} min" if h else f"{m} min"


def _p95(vals):
    if not vals:
        return 0.0
    v = sorted(vals)
    return v[int(0.95 * (len(v) - 1))]


COOL_START = ";KISLICER_COOL_START"
COOL_END = ";KISLICER_COOL_END"


def split_cooling(lines):
    """Trennt die Kuehlpausen-Bloecke ab und prueft sie.

    Ein Block darf nur: hochfahren (max. 5 mm), ohne Extrusion fahren, warten (max. 30 s)
    und muss genau dort enden, wo er angefangen hat. Liefert (Zeilen ohne Bloecke, Anzahl, Fehler).
    """
    rest, errors, n = [], [], 0
    x = y = z = 0.0
    inside = False
    start = None
    for raw in lines:
        if raw.startswith(COOL_START):
            if inside:
                errors.append("verschachtelte Kühlpause")
            inside, start, n = True, (x, y, z), n + 1
            continue
        if raw.startswith(COOL_END):
            if not inside:
                errors.append("Kühlpause ohne Anfang")
            elif max(abs(x - start[0]), abs(y - start[1]), abs(z - start[2])) > 0.002:
                errors.append(f"Kühlpause {n} endet nicht am Ausgangspunkt")
            inside = False
            continue
        c = _code(raw)
        if inside and c:
            cmd = c.split()[0].upper()
            if cmd == "G4":
                m = re.search(r"P(\d+)", c)
                if not m or int(m.group(1)) > 30000:
                    errors.append(f"Kühlpause {n}: Wartezeit ungültig")
                continue
            if cmd != "G1":
                errors.append(f"Kühlpause {n}: unerlaubter Befehl „{c[:30]}“")
                continue
            pp = dict((k, float(v)) for k, v in _PARAM.findall(c))
            if "E" in pp:
                errors.append(f"Kühlpause {n}: Extrusion in der Pause")
            x, y, z = pp.get("X", x), pp.get("Y", y), pp.get("Z", z)
            if z < start[2] - 0.002 or z > start[2] + 5.0:
                errors.append(f"Kühlpause {n}: Höhe außerhalb von +0…5 mm")
            continue
        if not inside:
            rest.append(raw)
            if c and c.split()[0].upper() in ("G0", "G1"):
                pp = dict((k, float(v)) for k, v in _PARAM.findall(c))
                x, y, z = pp.get("X", x), pp.get("Y", y), pp.get("Z", z)
    if inside:
        errors.append("Kühlpause nicht abgeschlossen")
    return rest, n, errors


def validate(orig_lines, out_lines, machine: dict, printer_cfg: dict, mode: str,
             collisions: tuple | None = None, head_measured: bool = True,
             head_source: str | None = None) -> dict:
    zmax_speed = float(printer_cfg.get("max_z_speed", 10))
    a = Trace(orig_lines, zmax_speed)
    full = Trace(out_lines, zmax_speed)            # mit Kuehlpausen: Zeit, Bett, Hoehe
    core, n_cool, cool_err = split_cooling(out_lines)
    b = Trace(core, zmax_speed)                    # ohne Kuehlpausen: Vergleich mit dem Original
    checks = []

    def add(name, level, msg):
        checks.append({"name": name, "level": level, "msg": msg})

    if n_cool or cool_err:
        add("Kühlpausen", "fail" if cool_err else "ok",
            "; ".join(sorted(set(cool_err)))[:200] if cool_err else
            f"{n_cool} Kühlpausen, alle sauber (nur hochfahren, warten, zurück an dieselbe Stelle)")

    # 1) Befehle (Temperaturen, Luefter, Start-/End-G-Code ...) unveraendert
    if a.commands == b.commands:
        add("Befehle", "ok", f"{len(b.commands)} Steuerbefehle unverändert (Temperaturen, Lüfter, Start/Ende)")
    else:
        diff = next((i for i, (p, q) in enumerate(zip(a.commands, b.commands)) if p != q), min(len(a.commands), len(b.commands)))
        exp = a.commands[diff] if diff < len(a.commands) else "–"
        got = b.commands[diff] if diff < len(b.commands) else "–"
        add("Befehle", "fail", f"Steuerbefehle verändert (Nr. {diff + 1}: erwartet „{exp[:60]}“, gefunden „{got[:60]}“)")

    # 2) Vorschuebe: keine neuen Geschwindigkeiten erfinden
    new_f = sorted(f for f in b.feeds if f not in a.feeds)
    if not new_f:
        add("Geschwindigkeiten", "ok", "nur Geschwindigkeiten aus dem Original")
    else:
        add("Geschwindigkeiten", "fail", "neue Geschwindigkeiten im G-Code: " +
            ", ".join(f"F{f:g}" for f in new_f[:6]) + (" …" if len(new_f) > 6 else ""))

    # 3) Gesamtextrusion
    tol_e = 6.0 if mode == "smooth_top" else 1.0
    pe = _pct(b.e_pos, a.e_pos)
    add("Filamentmenge", "ok" if pe <= tol_e else "fail",
        f"{b.e_pos:.0f} mm statt {a.e_pos:.0f} mm Filament ({pe:.1f} % Abweichung, erlaubt {tol_e:g} %)")

    # 4) Rueckzuege
    pr = _pct(b.e_neg, a.e_neg) if a.e_neg > 0 else 0.0
    add("Rückzüge", "ok" if pr <= 1.0 else "fail", f"Rückzüge {pr:.1f} % Abweichung")

    # 5) Druckbereich
    area = [tuple(map(float, s.split("x"))) for s in machine.get("printable_area", ["0x0", "250x250"])]
    bx = (min(p[0] for p in area), max(p[0] for p in area))
    by = (min(p[1] for p in area), max(p[1] for p in area))
    hmax = float(machine.get("printable_height", 250))
    out_x = full.xy_min[0] < min(a.xy_min[0], bx[0]) - 1 or full.xy_max[0] > max(a.xy_max[0], bx[1]) + 1
    out_y = full.xy_min[1] < min(a.xy_min[1], by[0]) - 1 or full.xy_max[1] > max(a.xy_max[1], by[1]) + 1
    if out_x or out_y:
        add("Druckbereich", "fail", f"Bewegung außerhalb des Betts (X {full.xy_min[0]:.1f}…{full.xy_max[0]:.1f}, Y {full.xy_min[1]:.1f}…{full.xy_max[1]:.1f})")
    else:
        add("Druckbereich", "ok", "alle Bewegungen innerhalb des Druckbetts")

    # 6) Hoehe: nie ins Bett, nie ueber die Maschine
    if b.z_extr_min < 0.05:
        add("Düse über dem Bett", "fail", f"Düse würde auf {b.z_extr_min:.2f} mm ins Bett drücken")
    else:
        add("Düse über dem Bett", "ok", f"niedrigste Druckhöhe {b.z_extr_min:.2f} mm")
    if full.z_max > hmax:
        add("Maximale Höhe", "fail", f"Z {full.z_max:.1f} mm über der Maschinenhöhe ({hmax:g} mm)")

    # 7) Z-Spruenge waehrend des Druckens
    lim_dz = 0.6 if mode == "smooth_top" else 1.0
    if mode == "none":
        lim_dz = max(lim_dz, a.max_dz_extr + 0.01)
    add("Z-Sprünge", "ok" if b.max_dz_extr <= lim_dz else "fail",
        f"größter Höhensprung beim Extrudieren {b.max_dz_extr:.2f} mm (erlaubt {lim_dz:g} mm)")

    # 8) Extrusion pro mm (Klumpen / Ueberextrusion)
    p95a, p95b = _p95(a.e_per_mm), _p95(b.e_per_mm)
    lim = max(a.max_e_per_mm * (1.9 if mode == "smooth_top" else 1.25), p95a * 2.0)
    if b.max_e_per_mm > lim and lim > 0:
        add("Extrusion pro mm", "fail", f"Stellen mit {b.max_e_per_mm / max(p95a, 1e-9):.1f}× normaler Extrusion")
    else:
        add("Extrusion pro mm", "ok", "keine Überextrusion")

    # 9) Druckzeit / Kriechen
    ratio = full.time_s / max(a.time_s, 1.0)
    slow = b.slow_extr_len / max(b.extr_len, 1e-9) * 100
    lvl = "ok"
    # Kriechen (wie der Fehler in 1.3.3) erkennt man an sehr langsamen Extrusionsstrecken;
    # konisch ist durch die Z-Achse normal langsamer, aber nicht kriechend.
    if slow > 5.0 or ratio > 6.0:
        lvl = "fail"
    elif ratio > 2.0:
        lvl = "warn"
    add("Druckzeit", lvl, f"ca. {_fmt_time(full.time_s)} (Original {_fmt_time(a.time_s)}, ×{ratio:.1f})"
        + (f", {slow:.0f} % der Strecke unter 3 mm/s" if slow > 0.5 else ""))

    # 10) Schichten
    add("Schichten", "ok" if a.layers == b.layers else "fail", f"{b.layers} Schichten")

    # 11) Druckkopf-Kollision
    if collisions is not None:
        hits, worst, ex = collisions
        add("Kollision Druckkopf", "ok" if not hits else "fail",
            "keine Kollision mit dem Druckkopf-Profil" if not hits else f"{hits} mögliche Kollisionen (bis {worst:.2f} mm)")

        if head_source is None:
            head_source = "gemessen" if head_measured else "schaetzung"
        if mode == "conical" and head_source == "schaetzung":
            add("Druckkopf-Maße", "warn", "Druckkopf noch nicht vermessen, Kollisionsprüfung nutzt Schätzwerte "
                "(README: „Druckkopf vermessen“). Beim ersten Druck danebenstehen.")
        elif mode == "conical" and head_source == "foto":
            add("Druckkopf-Maße", "warn", "Druckkopf-Maße nur aus Fotos abgelesen (±1 mm), vorsichtig angesetzt. "
                "Beim ersten Druck danebenstehen.")

    safe = all(c["level"] != "fail" for c in checks)
    return {"safe": safe, "checks": checks, "time_s": round(full.time_s), "time": _fmt_time(full.time_s),
            "orig_time": _fmt_time(a.time_s)}
