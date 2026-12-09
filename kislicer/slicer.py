"""OrcaSlicer aufrufen und die nicht-planare Nachbearbeitung anwenden."""
from __future__ import annotations

import glob
import json
import math
import os
import platform
import shutil
import subprocess
from pathlib import Path

import numpy as np
import trimesh

from . import gcode as G
from .config import ROOT

PROFILES = ROOT / "profiles"


# --------------------------------------------------------------------------- Orca finden
def find_orca(cfg) -> list[str] | None:
    if cfg.get("orca_path"):
        p = cfg["orca_path"]
        return p.split("|") if "|" in p else [p]
    for name in ("orca-slicer", "OrcaSlicer", "orcaslicer", "orca-slicer.exe"):
        p = shutil.which(name)
        if p:
            return [p]
    cands = []
    if platform.system() == "Windows":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
            cands.append(os.path.join(base, "OrcaSlicer", "orca-slicer.exe"))
        cands.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "OrcaSlicer", "orca-slicer.exe"))
    else:
        home = os.path.expanduser("~")
        cands += glob.glob(os.path.join(home, "Applications", "OrcaSlicer*.AppImage"))
        cands += glob.glob(os.path.join(home, "Downloads", "OrcaSlicer*.AppImage"))
        cands += ["/opt/orca-slicer/bin/orca-slicer", "/usr/local/bin/orca-slicer"]
    for c in cands:
        if c and os.path.isfile(c):
            return [c]
    if shutil.which("flatpak"):
        for app in ("io.github.orcaslicer.OrcaSlicer", "io.github.softfever.OrcaSlicer", "com.orcaslicer.OrcaSlicer"):
            r = subprocess.run(["flatpak", "info", app], capture_output=True)
            if r.returncode == 0:
                return ["flatpak", "run", "--filesystem=" + str(ROOT), "--command=orca-slicer", app]
    return None


# --------------------------------------------------------------------------- Profile
def filaments(printer_key: str) -> dict:
    return json.loads((PROFILES / printer_key / "filaments.json").read_text(encoding="utf-8"))


def write_profiles(job: Path, printer_key: str, filament_label: str, overrides: dict,
                   filament_overrides: dict | None = None):
    base = PROFILES / printer_key
    m = json.loads((base / "machine.json").read_text(encoding="utf-8"))
    p = json.loads((base / "process.json").read_text(encoding="utf-8"))
    f = json.loads((base / "filament" / filaments(printer_key)[filament_label]).read_text(encoding="utf-8"))
    m["use_relative_e_distances"] = "1"
    # Kleine Schichten (Spitzen) selbst langsamer drucken statt wegzufahren und zu warten:
    # OrcaSlicer bremst bis auf 5 mm/s ab, damit die Mindest-Schichtzeit erreicht wird,
    # und gibt bei kurzen Schichten vollen Luefter. Keine Pausen -> keine Faeden.
    f["slow_down_for_layer_cooling"] = ["1"]
    f["slow_down_min_speed"] = ["5"]
    f["fan_max_speed"] = ["100"]
    for k, v in (filament_overrides or {}).items():      # Korrekturen aus der Pruefung
        f[k] = v if isinstance(v, list) else [str(v)]
    p.update({k: v for k, v in overrides.items()})
    p["enable_arc_fitting"] = "0"     # keine G2/G3-Boegen, sonst klappt die Nachbearbeitung nicht
    p["spiral_mode"] = "0"
    p["name"] = "KI-Slicer"
    paths = {}
    for typ, d in (("machine", m), ("process", p), ("filament", f)):
        fp = job / f"{typ}.json"
        fp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        paths[typ] = fp
    return paths, m


def run_orca(cmd: list[str], job: Path, model: Path, paths: dict, timeout=900) -> Path:
    out = job / "orca_out"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir()
    args = cmd + [
        "--arrange", "0", "--orient", "0",
        "--load-settings", f"{paths['machine']};{paths['process']}",
        "--load-filaments", str(paths["filament"]),
        "--slice", "0",
        "--outputdir", str(out),
        str(model),
    ]
    r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    (job / "orca_log.txt").write_text(" ".join(args) + "\n\n" + r.stdout + "\n" + r.stderr, encoding="utf-8")
    files = sorted(out.rglob("*.gcode"))
    if not files:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-8:]
        raise RuntimeError("OrcaSlicer hat keinen G-Code erzeugt (Exit %s):\n%s" % (r.returncode, "\n".join(tail)))
    return files[0]


# --------------------------------------------------------------------------- Ablauf
def place_on_bed(mesh: trimesh.Trimesh, machine: dict) -> trimesh.Trimesh:
    area = [tuple(map(float, s.split("x"))) for s in machine.get("printable_area", ["0x0", "250x250"])]
    xs = [a[0] for a in area]
    ys = [a[1] for a in area]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    m = mesh.copy()
    c = m.bounds[:, :2].mean(axis=0)
    m.apply_translation([cx - c[0], cy - c[1], -m.bounds[0][2]])
    return m


def slice_job(job: Path, mesh: trimesh.Trimesh, printer_key: str, filament_label: str,
              plan: dict, overrides: dict, cfg: dict, log=print) -> dict:
    cmd = find_orca(cfg)
    if not cmd:
        raise RuntimeError("OrcaSlicer nicht gefunden. Pfad in config.json bei \"orca_path\" eintragen.")
    pcfg = cfg["printers"][printer_key]
    from . import quality as Q
    _, fil_over, _ = Q.split_fix(plan.get("_fix") or {})
    paths, machine = write_profiles(job, printer_key, filament_label, overrides, fil_over)
    mesh = place_on_bed(mesh, machine)
    mode = plan.get("nonplanar_mode", "none")
    first_h = float(overrides.get("initial_layer_print_height", 0.2) or 0.2)
    warnings = []
    result = {"mode": mode}

    if mode == "conical":
        safe = G.max_cone_angle(pcfg["head_profile"])
        angle = float(plan.get("cone_angle", 15))
        if angle > safe:
            warnings.append(f"Kegelwinkel von {angle:.1f}° auf {safe:.1f}° begrenzt (Druckkopf-Profil).")
            angle = safe
        direction = plan.get("cone_direction", "outward")
        center = mesh.bounds[:, :2].mean(axis=0)
        log("Modell fein unterteilen und konisch verzerren …")
        fine = mesh.subdivide_to_size(1.0, max_iter=12)
        v, o = G.cone_forward(np.asarray(fine.vertices), angle, direction, center)
        tmesh = trimesh.Trimesh(v, fine.faces, process=False)
        model = job / "model_conical.stl"
        tmesh.export(model)
        log("OrcaSlicer slict das verzerrte Modell …")
        gpath = run_orca(cmd, job, model, paths)
        lines = gpath.read_text(encoding="utf-8", errors="replace").splitlines()
        off = G.gcode_xy_offset(lines, tmesh.bounds)
        log("Rücktransformation auf Kegelschichten …")
        out, st = G.conical_back(lines, G.ConeParams(angle, direction, tuple(center), o), off, first_h)
        result.update({"cone_angle": round(angle, 1), "cone_direction": direction})
        if st.clamped:
            warnings.append(f"{st.clamped} Punkte lagen unter dem Bett und wurden angehoben.")
        t = math.tan(math.radians(angle))
        warnings.append("Radiale Bewegungen werden durch die Z-Geschwindigkeit begrenzt "
                        f"(max. ca. {pcfg['max_z_speed'] / t:.0f} mm/s). Die Zeitschätzung von Orca stimmt nicht mehr.")
    else:
        model = job / "model.stl"
        mesh.export(model)
        log("OrcaSlicer slict …")
        gpath = run_orca(cmd, job, model, paths)
        lines = gpath.read_text(encoding="utf-8", errors="replace").splitlines()
        if mode == "smooth_top":
            off = G.gcode_xy_offset(lines, mesh.bounds)
            log("Oberseiten an die Modellform anpassen …")
            out, st = G.smooth_top(lines, mesh, off)
            if st.moves_modified == 0:
                warnings.append("Keine Oberseiten-Linien angepasst (keine gewölbten Oberseiten gefunden).")
            elif max(st.max_lift, -st.min_lift) < 0.3 * float(overrides.get("layer_height") or 0.2):
                result["info"] = (f"Glatte Oberseiten: Die Düse wird höchstens {max(st.max_lift, -st.min_lift):.2f} mm "
                                  "angepasst. Bei diesem Modell sieht man davon praktisch nichts, "
                                  "es druckt fast wie normal.")
        else:
            out, st = lines, G.Stats()

    # Frueher: Kuehlpausen neben dem Teil (G.add_cooling_pauses). Abgeschaltet, weil PETG
    # waehrend der Pause nachlaeuft und bei jeder Schicht einen Faden zieht (Druck vom 09.12.2026).
    # Stattdessen bremst OrcaSlicer kleine Schichten selbst ab (siehe write_profiles).

    collisions = None
    if mode != "none":
        log("Kollisionsprüfung mit dem Druckkopf …")
        hits, worst, ex = G.check_collisions(out, pcfg["head_profile"])
        collisions = (hits, worst, ex)
        result["collisions"] = {"treffer": hits, "max_mm": round(worst, 2), "beispiel": ex}
        out = ["; Nachbearbeitet mit KI-Slicer, Modus: " + mode] + out
    log("Sicherheitsprüfung …")
    from . import validate as V
    from .config import DEFAULTS
    default_head = DEFAULTS["printers"].get(printer_key, {}).get("head_profile")
    head_source = pcfg.get("head_source", "schaetzung")
    if pcfg.get("head_profile") != default_head:
        head_source = "gemessen"   # vom Nutzer selbst eingetragen
    check = V.validate(lines, out, machine, pcfg, mode, collisions, head_source=head_source)
    result["validation"] = check
    try:
        filj = json.loads(paths["filament"].read_text(encoding="utf-8"))
        qm = Q.metrics(out, filj, float(pcfg.get("max_z_speed", 10)))
        ftype = (filj.get("filament_type") or [""])[0] if isinstance(filj.get("filament_type"), list) else str(filj.get("filament_type", ""))
        result["quality"] = {"metrics": qm, "findings": Q.findings(qm, ftype, filj), "filament_type": ftype}
    except Exception as e:                       # Pruefung darf das Slicen nie verhindern
        result["quality"] = {"metrics": {}, "findings": [], "error": str(e)}
    (job / "validation.json").write_text(json.dumps(check, ensure_ascii=False, indent=1), encoding="utf-8")
    final = job / "result.gcode"
    blocked = job / "result_gesperrt.gcode"
    for f in (final, blocked):
        f.unlink(missing_ok=True)
    if check["safe"]:
        final.write_text("\n".join(out) + "\n", encoding="utf-8")
    else:
        # zur Fehlersuche aufheben, aber NICHT freigeben
        blocked.write_text("\n".join(out) + "\n", encoding="utf-8")
        warnings.insert(0, "Sicherheitsprüfung fehlgeschlagen: Dieser G-Code wird nicht freigegeben.")
    est = next((l for l in lines if "estimated printing time" in l.lower()), "")
    fil = next((l for l in lines if l.startswith("; filament used [g]") or l.startswith("; total filament used [g]")), "")
    result.update({
        "gcode": str(final), "stats": st.as_dict(), "warnings": warnings, "safe": check["safe"],
        "orca_estimate": est.split("=", 1)[-1].strip() if est else "",
        "filament_g": fil.split("=", 1)[-1].strip() if fil else "",
        "preview": G.preview_segments(out),
    })
    return result
