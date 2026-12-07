"""Geometrie-Analyse eines Modells als Grundlage fuer die KI-Entscheidung."""
from __future__ import annotations

import numpy as np
import trimesh


def load_mesh(path) -> trimesh.Trimesh:
    m = trimesh.load(path, force="mesh")
    if not isinstance(m, trimesh.Trimesh) or len(m.faces) == 0:
        raise ValueError("Datei enthaelt kein druckbares Modell")
    m.apply_translation([0, 0, -m.bounds[0][2]])
    return m


def analyze(mesh: trimesh.Trimesh) -> dict:
    b = mesh.bounds
    size = b[1] - b[0]
    n = mesh.face_normals
    a = mesh.area_faces
    total = a.sum()
    zc = mesh.triangles_center[:, 2]
    nz = n[:, 2]
    # Winkel der Flaeche zur Senkrechten (0 = senkrechte Wand, 90 = waagerecht nach unten)
    down = nz < -1e-6
    on_bed = zc < 0.3
    overhang_angle = np.degrees(np.arcsin(np.clip(-nz, 0, 1)))
    oh = down & ~on_bed

    def area(mask):
        return float(a[mask].sum())

    center = b[:, :2].mean(axis=0)
    radial = mesh.triangles_center[:, :2] - center
    rn = np.linalg.norm(radial, axis=1) + 1e-9
    horiz = n[:, :2]
    outward = (horiz * radial).sum(axis=1) / rn  # >0: Flaeche zeigt nach aussen
    bad = oh & (overhang_angle > 45)
    out_bad = area(bad & (outward > 0.1))
    in_bad = area(bad & (outward < -0.1))

    up = nz > 1e-6
    slope = np.degrees(np.arccos(np.clip(nz, -1, 1)))  # 0 = waagerecht nach oben
    curved_top = up & (slope > 2) & (slope < 40)
    flat_top = up & (slope <= 2) & (zc > 0.3)

    bed_area = area(down & on_bed & (overhang_angle > 80))
    try:
        volume = float(mesh.volume) if mesh.is_watertight else None
    except Exception:
        volume = None
    return {
        "groesse_mm": [round(float(s), 1) for s in size],
        "volumen_cm3": round(volume / 1000, 2) if volume else None,
        "wasserdicht": bool(mesh.is_watertight),
        "dreiecke": int(len(mesh.faces)),
        "auflageflaeche_mm2": round(bed_area, 1),
        "ueberhang_flaeche_mm2": {
            "30_45_grad": round(area(oh & (overhang_angle > 30) & (overhang_angle <= 45)), 1),
            "45_60_grad": round(area(oh & (overhang_angle > 45) & (overhang_angle <= 60)), 1),
            "60_75_grad": round(area(oh & (overhang_angle > 60) & (overhang_angle <= 75)), 1),
            "ueber_75_grad_bruecken": round(area(oh & (overhang_angle > 75)), 1),
        },
        "steile_ueberhaenge_nach_aussen_mm2": round(out_bad, 1),
        "steile_ueberhaenge_nach_innen_mm2": round(in_bad, 1),
        "max_ueberhang_grad": round(float(overhang_angle[oh].max()), 1) if oh.any() else 0.0,
        "gewoelbte_oberseiten_mm2": round(area(curved_top), 1),
        "flache_oberseiten_mm2": round(area(flat_top), 1),
        "oberflaeche_gesamt_mm2": round(float(total), 1),
        "mitte_xy": [round(float(c), 2) for c in center],
    }
