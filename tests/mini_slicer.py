"""Winziger Test-Slicer, der G-Code im OrcaSlicer-Format erzeugt (nur fuer Tests).

Erzeugt pro Schicht Aussenwand, Oberseiten-Linien (wo die Schicht darueber nichts
abdeckt) und eine einfache Fuellung. Keine Druckqualitaet, nur realistische Struktur.
"""
import math

import numpy as np
import shapely
from shapely.geometry import LineString, MultiLineString, Polygon
from shapely.ops import unary_union


def _section(mesh, z):
    sec = mesh.section(plane_origin=[0, 0, z], plane_normal=[0, 0, 1])
    if sec is None:
        return Polygon()
    planar, T = sec.to_2D()
    polys = []
    for p in planar.polygons_full:
        pts = np.column_stack([np.asarray(p.exterior.coords), np.zeros(len(p.exterior.coords)), np.ones(len(p.exterior.coords))])
        ext = (T @ pts.T).T[:, :2]
        holes = []
        for h in p.interiors:
            hp = np.column_stack([np.asarray(h.coords), np.zeros(len(h.coords)), np.ones(len(h.coords))])
            holes.append((T @ hp.T).T[:, :2])
        polys.append(Polygon(ext, holes))
    return unary_union(polys) if polys else Polygon()


def _lines(region, spacing, angle_deg):
    if region.is_empty:
        return []
    a = math.radians(angle_deg)
    minx, miny, maxx, maxy = region.bounds
    c = ((minx + maxx) / 2, (miny + maxy) / 2)
    R = math.hypot(maxx - minx, maxy - miny)
    d = np.array([math.cos(a), math.sin(a)])
    nrm = np.array([-d[1], d[0]])
    out = []
    k = 0
    for off in np.arange(-R, R, spacing):
        p0 = np.array(c) + nrm * off - d * R
        p1 = np.array(c) + nrm * off + d * R
        if k % 2:
            p0, p1 = p1, p0
        k += 1
        g = region.intersection(LineString([p0, p1]))
        if g.is_empty:
            continue
        geoms = g.geoms if hasattr(g, "geoms") else [g]
        for ln in geoms:
            if isinstance(ln, LineString) and ln.length > 0.2:
                out.append(list(ln.coords))
    return out


def slice_mesh(mesh, layer_h=0.2, w=0.42, offset=(0, 0)):
    mesh = mesh.copy()
    mesh.apply_translation([offset[0], offset[1], -mesh.bounds[0][2]])
    zmax = mesh.bounds[1][2]
    area_e = w * layer_h / (math.pi * 0.875 ** 2)
    g = ["; mini_slicer test", "G90", "M83", "G28", "G1 Z5 F600", ";TYPE:Custom", "G1 X5 Y5 Z0.3 F6000", "G1 X100 E10 F1500"]
    x = y = 0.0
    zs = np.arange(layer_h, zmax + 1e-6, layer_h)
    regions = [_section(mesh, z - layer_h / 2) for z in zs] + [Polygon()]

    def path(coords, typ):
        nonlocal x, y
        g.append(f";TYPE:{typ}")
        g.append(f"G1 X{coords[0][0]:.3f} Y{coords[0][1]:.3f} F12000")
        for (ax, ay), (bx, by) in zip(coords[:-1], coords[1:]):
            L = math.hypot(bx - ax, by - ay)
            g.append(f"G1 X{bx:.3f} Y{by:.3f} E{L * area_e:.5f} F3000")
        x, y = coords[-1]

    for i, z in enumerate(zs):
        reg = regions[i]
        g += [";LAYER_CHANGE", f";Z:{z:.3f}", f";HEIGHT:{layer_h}", "G1 E-.8 F2100", f"G1 Z{z + 0.4:.3f} F900",
              f"G1 Z{z:.3f}", "G1 E.8 F2100"]
        if reg.is_empty:
            continue
        inner = reg.buffer(-w / 2)
        for poly in getattr(inner, "geoms", [inner]):
            if poly.is_empty:
                continue
            path(list(poly.exterior.coords), "Outer wall")
        core = reg.buffer(-w * 1.2)
        top = core.difference(regions[i + 1]) if not core.is_empty else core
        rest = core.difference(top)
        for ln in _lines(top, w, 45 if i % 2 else -45):
            path(ln, "Top surface")
        for ln in _lines(rest, 3.0, 45 if i % 2 else -45):
            path(ln, "Sparse infill")
    g += [";TYPE:Custom", "G1 E-2 F2100", "G91", "G1 Z10 F600", "G90", "G1 X0 Y200 F6000", "M84"]
    return g
