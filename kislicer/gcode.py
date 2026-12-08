"""G-Code-Nachbearbeitung fuer nicht-planares Drucken.

Zwei Modi:
  * smooth_top  - Linien vom Typ "Top surface"/"Ironing" werden in Z an die echte
                  Modelloberflaeche angepasst (max. etwa eine halbe Schichthoehe).
                  Dadurch verschwinden die Treppenstufen auf gewoelbten Oberseiten.
  * conical     - Rueck-Transformation fuer konisches Slicing: Das Modell wurde vorher
                  verzerrt (z' = z + s*r*tan(a)) und planar gesliced; hier werden alle
                  Bewegungen zurueck auf Kegelflaechen gebracht.

Erwartet G-Code im OrcaSlicer-Format (;LAYER_CHANGE, ;Z:, ;HEIGHT:, ;TYPE:) ohne
G2/G3-Boegen (enable_arc_fitting = 0).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_PARAM = re.compile(r"([XYZEF])(" + _NUM + ")")


def _fmt(v: float, nd: int = 3) -> str:
    s = f"{v:.{nd}f}"
    if "." in s:                      # nur Nachkommastellen kuerzen (sonst wird aus F18000 -> F18!)
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _split(line: str):
    code, _, comment = line.partition(";")
    return code.strip(), comment


@dataclass
class Stats:
    moves_modified: int = 0
    segments_out: int = 0
    max_lift: float = 0.0
    min_lift: float = 0.0
    min_z: float = 1e9
    max_z: float = -1e9
    clamped: int = 0
    notes: list = field(default_factory=list)

    def as_dict(self):
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


class _State:
    def __init__(self):
        self.x = self.y = 0.0
        self.z = 0.0
        self.e_abs = 0.0
        self.rel_e = True
        self.rel_xyz = False
        self.layer_z = 0.0
        self.layer_h = 0.2
        self.type = ""
        self.in_layers = False
        self.has_x = self.has_y = False   # Position nach Start-G-Code (z.B. G9111) unbekannt
        self.prev_known = False


def _find_tail(lines) -> int:
    """Index der ersten Zeile nach der letzten echten Extrusion (Beginn End-G-Code)."""
    last = len(lines)
    started = False
    typ = ""
    for i, ln in enumerate(lines):
        if ln.startswith(";LAYER_CHANGE"):
            started = True
        elif ln.startswith(";TYPE:"):
            typ = ln[6:].strip()
        if not started:
            continue
        code, _ = _split(ln)
        if code.startswith(("G1 ", "G0 ")) and "E" in code and typ != "Custom":
            m = re.search(r"E(" + _NUM + ")", code)
            if m and float(m.group(1)) > 0 and ("X" in code or "Y" in code):
                last = i
    return last + 1


def gcode_xy_offset(lines, mesh_bounds) -> tuple[float, float]:
    """Verschiebung Mesh->G-Code ueber die Mitte der Aussenwaende bestimmen."""
    xs, ys = [], []
    st = _State()
    for ln in lines:
        if ln.startswith(";TYPE:"):
            st.type = ln[6:].strip()
            continue
        code, _ = _split(ln)
        if not code.startswith(("G1", "G0")):
            continue
        p = dict((k, float(v)) for k, v in _PARAM.findall(code))
        if "X" in p:
            st.x = p["X"]
        if "Y" in p:
            st.y = p["Y"]
        if p.get("E", 0) > 0 and st.type in ("Outer wall", "Overhang wall"):
            xs.append(st.x)
            ys.append(st.y)
    if not xs:
        raise RuntimeError("Keine Aussenwaende im G-Code gefunden (TYPE-Kommentare fehlen?)")
    (mx0, my0, _), (mx1, my1, _) = mesh_bounds
    gx = (min(xs) + max(xs)) / 2
    gy = (min(ys) + max(ys)) / 2
    return gx - (mx0 + mx1) / 2, gy - (my0 + my1) / 2


class _Writer:
    """Gibt Bewegungen aus und merkt sich die tatsaechliche Duesenposition."""

    def __init__(self, st: _State, stats: Stats):
        self.out: list[str] = []
        self.st = st
        self.stats = stats
        self.oz = None  # aktuell ausgegebenes Z
        self.oe = 0.0   # fuer absolute E: ausgegebene Summe

    def raw(self, line):
        self.out.append(line)

    def move(self, x=None, y=None, z=None, e=None, f=None, comment=""):
        parts = ["G1"]
        if x is not None:
            parts.append("X" + _fmt(x))
        if y is not None:
            parts.append("Y" + _fmt(y))
        if z is not None and (self.oz is None or abs(z - self.oz) > 1e-4):
            parts.append("Z" + _fmt(z))
            self.oz = z
            self.stats.min_z = min(self.stats.min_z, z)
            self.stats.max_z = max(self.stats.max_z, z)
        if e is not None and abs(e) > 1e-7:
            if self.st.rel_e:
                parts.append("E" + _fmt(e, 5))
            else:
                self.oe += e
                parts.append("E" + _fmt(self.oe, 5))
        if f is not None:
            parts.append("F" + _fmt(f, 3))
        if len(parts) == 1:
            return
        self.out.append(" ".join(parts) + (" ;" + comment if comment else ""))
        self.stats.segments_out += 1


def _walk(lines, handler, stats: Stats, tail_safe_z=None):
    """Gemeinsame Schleife. handler(w, st, p, x0, y0, z0, line) -> True wenn selbst ausgegeben."""
    st = _State()
    w = _Writer(st, stats)
    tail = _find_tail(lines)
    for i, ln in enumerate(lines):
        if i == tail and tail_safe_z is not None:
            w.raw("; --- KI-Slicer: sicher anheben vor End-G-Code ---")
            w.move(z=max(tail_safe_z, w.oz or 0))
        s = ln.rstrip("\n")
        if s.startswith(";LAYER_CHANGE"):
            st.in_layers = True
        elif s.startswith(";Z:"):
            st.layer_z = float(s[3:])
        elif s.startswith(";HEIGHT:"):
            st.layer_h = float(s[8:])
        elif s.startswith(";TYPE:"):
            st.type = s[6:].strip()
        code, comment = _split(s)
        cmd = code.split(" ")[0] if code else ""
        if cmd == "M83":
            st.rel_e = True
        elif cmd == "M82":
            st.rel_e = False
        elif cmd == "G91":
            st.rel_xyz = True
        elif cmd == "G90":
            st.rel_xyz = False
        elif cmd in ("G2", "G3") and st.in_layers and i < tail:
            raise RuntimeError("G2/G3-Boegen gefunden: bitte Arc-Fitting im Slicer ausschalten")
        elif cmd == "G92":
            p = dict((k, float(v)) for k, v in _PARAM.findall(code))
            if "E" in p:
                st.e_abs = p["E"]
                w.oe = p["E"]
            w.raw(s)
            continue
        elif cmd == "G28":
            w.oz = None
            st.has_x = st.has_y = False

        if cmd not in ("G0", "G1"):
            w.raw(s)
            continue
        p = dict((k, float(v)) for k, v in _PARAM.findall(code))
        x0, y0, z0 = st.x, st.y, st.z
        if st.rel_xyz:
            st.x += p.get("X", 0.0)
            st.y += p.get("Y", 0.0)
            st.z += p.get("Z", 0.0)
            if "Z" in p and w.oz is not None:
                w.oz += p["Z"]
            w.raw(s)
            if "E" in p and not st.rel_e:
                st.e_abs = p["E"]
                w.oe = p["E"]
            continue
        st.prev_known = st.has_x and st.has_y
        st.x = p.get("X", st.x)
        st.y = p.get("Y", st.y)
        st.z = p.get("Z", st.z)
        st.has_x = st.has_x or "X" in p
        st.has_y = st.has_y or "Y" in p
        # E als Delta
        if "E" in p:
            if st.rel_e:
                de = p["E"]
            else:
                de = p["E"] - st.e_abs
                st.e_abs = p["E"]
            p["dE"] = de
        else:
            p["dE"] = 0.0

        if not st.in_layers or i >= tail:
            # Start-/End-G-Code unveraendert; im Ende Z nie unter die sichere Hoehe
            if i >= tail and tail_safe_z is not None and "Z" in p and p["Z"] < tail_safe_z:
                p["Z"] = tail_safe_z
                st.z = tail_safe_z
                w.move(p.get("X"), p.get("Y"), tail_safe_z, p["dE"] if "E" in p else None, p.get("F"), comment)
                continue
            if "Z" in p:
                w.oz = p["Z"]
            if "E" in p and not st.rel_e:
                w.oe = p["E"]
            w.raw(s)
            continue
        if not handler(w, st, p, x0, y0, z0, s):
            # unveraendert, aber Z ggf. wiederherstellen
            if w.oz is not None and abs(w.oz - st.z) > 1e-4 and "Z" not in p and ("X" in p or "Y" in p):
                if p["dE"] <= 0 and ("X" in p or "Y" in p) and w.oz > st.z:
                    # Fahrt: erst in der Hoehe fahren, dann absenken
                    w.move(p.get("X"), p.get("Y"), None, p["dE"] if "E" in p else None, p.get("F"), comment)
                    w.move(z=st.z)
                    continue
                w.move(z=st.z)
            w.move(p.get("X"), p.get("Y"), st.z if "Z" in p else None,
                   p["dE"] if "E" in p else None, p.get("F"), comment)
    return w.out


# --------------------------------------------------------------------------- smooth top
def smooth_top(lines, mesh, offset_xy, max_lift_frac=0.6, min_lift_frac=-0.5, step=0.4,
               types=("Top surface", "Ironing")):
    """Passt Oberseiten-Linien an die Modelloberflaeche an.

    mesh: trimesh.Trimesh in Modellkoordinaten (Boden auf z=0)
    offset_xy: Verschiebung Modell -> G-Code
    """
    import trimesh

    stats = Stats()
    dx, dy = offset_xy
    try:
        inter = trimesh.ray.ray_pyembree.RayMeshIntersector(mesh)  # schneller, falls installiert
    except Exception:
        inter = trimesh.ray.ray_triangle.RayMeshIntersector(mesh)

    def surface(xs, ys, z, h):
        top = z + max_lift_frac * h + 0.01
        org = np.column_stack([xs - dx, ys - dy, np.full(len(xs), top)])
        dirs = np.tile([0.0, 0.0, -1.0], (len(xs), 1))
        res = np.full(len(xs), np.nan)
        locs, idx_ray, _ = inter.intersects_location(org, dirs, multiple_hits=True)
        if len(idx_ray):
            # hoechster Treffer unterhalb des Startpunkts je Strahl
            order = np.lexsort((-locs[:, 2], idx_ray))
            seen = set()
            for k in order:
                r = idx_ray[k]
                if r in seen:
                    continue
                seen.add(r)
                res[r] = locs[k, 2]
        lift = res - z
        ok = (lift >= min_lift_frac * h) & (lift <= max_lift_frac * h)
        return np.where(ok, res, z)

    def handler(w, st, p, x0, y0, z0, s):
        if st.type not in types or p["dE"] <= 0 or not ("X" in p or "Y" in p) or "Z" in p or not st.prev_known:
            return False
        x1, y1 = st.x, st.y
        L = math.hypot(x1 - x0, y1 - y0)
        if L < 1e-6:
            return False
        n = max(1, int(math.ceil(L / step)))
        t = np.linspace(0, 1, n + 1)
        xs = x0 + (x1 - x0) * t
        ys = y0 + (y1 - y0) * t
        zs = surface(xs, ys, st.z, st.layer_h)
        h = st.layer_h
        # Start auf die richtige Hoehe bringen (Punkt ist noch unbedruckt)
        if w.oz is None or abs(w.oz - zs[0]) > 1e-4:
            w.move(z=zs[0])
        for k in range(1, n + 1):
            zl = 0.5 * (zs[k - 1] + zs[k]) - st.z
            factor = min(1.8, max(0.4, (h + zl) / h))
            w.move(xs[k], ys[k], zs[k], p["dE"] / n * factor, p.get("F") if k == 1 else None)
            stats.max_lift = max(stats.max_lift, zs[k] - st.z)
            stats.min_lift = min(stats.min_lift, zs[k] - st.z)
        stats.moves_modified += 1
        return True

    out = _walk(lines, handler, stats)
    return out, stats


# --------------------------------------------------------------------------- conical
@dataclass
class ConeParams:
    angle_deg: float
    direction: str          # "outward" oder "inward"
    center_xy: tuple        # Kegelmitte in Modellkoordinaten
    z_offset: float         # o aus der Vorwaertstransformation
    step: float = 1.0

    @property
    def s(self):
        return 1.0 if self.direction == "outward" else -1.0


def cone_forward(vertices: np.ndarray, angle_deg: float, direction: str, center_xy):
    """Modell verzerren: z' = z + s*r*tan(a). Gibt (neue Vertices, z_offset) zurueck."""
    s = 1.0 if direction == "outward" else -1.0
    t = math.tan(math.radians(angle_deg))
    r = np.hypot(vertices[:, 0] - center_xy[0], vertices[:, 1] - center_xy[1])
    v = vertices.copy()
    v[:, 2] = vertices[:, 2] + s * r * t
    o = -v[:, 2].min()
    v[:, 2] += o
    return v, o


def conical_back(lines, cone: ConeParams, offset_xy, first_layer_h=0.2):
    stats = Stats()
    dx, dy = offset_xy
    cx, cy = cone.center_xy[0] + dx, cone.center_xy[1] + dy   # Kegelmitte in G-Code-Koordinaten
    t = math.tan(math.radians(cone.angle_deg))
    zmin = first_layer_h * 0.6

    def back(x, y, zp):
        r = math.hypot(x - cx, y - cy)
        return zp - cone.z_offset - cone.s * r * t

    phys_max = [0.0]

    def handler(w, st, p, x0, y0, z0, s):
        moves_xy = "X" in p or "Y" in p
        if not moves_xy:
            if "Z" in p:  # z-hop / Schichtwechsel an Ort und Stelle
                z = back(st.x, st.y, st.z)
                if z < zmin:
                    z = zmin
                    stats.clamped += 1
                w.move(z=z, e=p["dE"] if "E" in p else None, f=p.get("F"))
                return True
            return False
        x1, y1, z1 = st.x, st.y, st.z
        travel = p["dE"] <= 0
        if not st.prev_known:
            # Startposition unbekannt: in der aktuellen Hoehe hinfahren, dann auf die Kegelhoehe absenken
            w.move(x1, y1, None, p["dE"] if "E" in p else None, p.get("F"))
            z = max(back(x1, y1, z1), zmin)
            w.move(z=z)
            stats.moves_modified += 1
            return True
        L = math.hypot(x1 - x0, y1 - y0)
        n = max(1, int(math.ceil(L / cone.step)))
        for k in range(1, n + 1):
            f = k / n
            xx = x0 + (x1 - x0) * f
            yy = y0 + (y1 - y0) * f
            zp = z0 + (z1 - z0) * f
            z = back(xx, yy, zp)
            if z < zmin:
                if not travel:
                    stats.clamped += 1
                z = zmin
            phys_max[0] = max(phys_max[0], z)
            w.move(xx, yy, z, p["dE"] / n if "E" in p else None, p.get("F") if k == 1 else None)
        stats.moves_modified += 1
        return True

    # erster Durchlauf nur fuer die maximale physische Hoehe (fuer sichere End-Hoehe)
    out = _walk(lines, handler, stats)
    safe = phys_max[0] + 2.0
    stats2 = Stats()
    phys_max[0] = 0.0
    stats = stats2
    out = _walk(lines, handler, stats2, tail_safe_z=safe)
    return out, stats2


def max_cone_angle(head_profile) -> float:
    """Groesster sicherer Kegelwinkel aus dem Druckkopf-Profil [(radius_mm, hoehe_ueber_duese_mm), ...]."""
    return min(math.degrees(math.atan2(h, r)) for r, h in head_profile if r > 0)


# --------------------------------------------------------------------------- Vorschau
_COLORS = {"Outer wall": 0, "Inner wall": 1, "Overhang wall": 2, "Top surface": 3,
           "Bottom surface": 4, "Internal solid infill": 5, "Sparse infill": 6,
           "Bridge": 7, "Support": 8, "Ironing": 3}


def preview_segments(lines, max_segments=150_000):
    """Extrusionssegmente als flache Liste [x0,y0,z0,x1,y1,z1,...] plus Typ-Index."""
    pos, typ = [], []
    x = y = z = 0.0
    t = ""
    rel = True
    rel_xyz = False
    e_abs = 0.0
    started = False
    for ln in lines:
        if ln.startswith(";LAYER_CHANGE"):
            started = True
        if ln.startswith(";TYPE:"):
            t = ln[6:].strip()
            continue
        code, _ = _split(ln)
        if code.startswith("M83"):
            rel = True
        elif code.startswith("M82"):
            rel = False
        elif code.startswith("G91"):
            rel_xyz = True
        elif code.startswith("G90"):
            rel_xyz = False
        elif code.startswith("G92"):
            m = re.search(r"E(" + _NUM + ")", code)
            if m:
                e_abs = float(m.group(1))
        if not code.startswith(("G1", "G0")):
            continue
        p = dict((k, float(v)) for k, v in _PARAM.findall(code))
        if rel_xyz:
            nx, ny, nz = x + p.get("X", 0), y + p.get("Y", 0), z + p.get("Z", 0)
        else:
            nx, ny, nz = p.get("X", x), p.get("Y", y), p.get("Z", z)
        de = 0.0
        if "E" in p:
            de = p["E"] if rel else p["E"] - e_abs
            if not rel:
                e_abs = p["E"]
        if started and de > 0 and (nx != x or ny != y):
            pos.extend((x, y, z, nx, ny, nz))
            typ.append(_COLORS.get(t, 9))
        x, y, z = nx, ny, nz
    nseg = len(typ)
    if nseg > max_segments:
        # zusammenhaengende Segmente gleichen Typs zusammenfassen statt wegzuwerfen
        k = int(math.ceil(nseg / max_segments))
        arr = np.asarray(pos, dtype=np.float64).reshape(-1, 6)
        ty = np.asarray(typ)
        npos, ntyp = [], []
        i = 0
        while i < nseg:
            j = i
            while (j + 1 < nseg and j - i + 1 < k and ty[j + 1] == ty[i]
                   and np.allclose(arr[j, 3:], arr[j + 1, :3], atol=1e-3)):
                j += 1
            npos.extend((*arr[i, :3], *arr[j, 3:]))
            ntyp.append(int(ty[i]))
            i = j + 1
        if len(ntyp) > max_segments:  # notfalls doch ausduennen
            keep = np.linspace(0, len(ntyp) - 1, max_segments).astype(int)
            npos = np.asarray(npos).reshape(-1, 6)[keep].ravel().tolist()
            ntyp = [ntyp[q] for q in keep]
        pos, typ = npos, ntyp
    return {"positions": [round(v, 2) for v in pos], "types": [int(v) for v in typ], "total": nseg}


# --------------------------------------------------------------------------- Kollisionspruefung
def check_collisions(lines, head_profile, cell=0.5, chunk=150, directions=16, tol=0.05):
    """Prueft, ob der Druckkopf bereits gedrucktes Material trifft.

    head_profile: [(radius_mm, hoehe_ueber_duesenspitze_mm), ...] - Unterkante des Kopfes.
    Ein Treffer liegt vor, wenn gedrucktes Material im Abstand r hoeher ist als
    duese_z + h(r). Gibt (anzahl_treffer, schlimmste_ueberschneidung_mm, beispiel_xyz) zurueck.
    """
    segs = []
    x = y = z = 0.0
    rel = True
    rel_xyz = False
    started = False
    for ln in lines:
        if ln.startswith(";LAYER_CHANGE"):
            started = True
        code, _ = _split(ln)
        if code.startswith("M83"):
            rel = True
        elif code.startswith("M82"):
            rel = False
        elif code.startswith("G91"):
            rel_xyz = True
        elif code.startswith("G90"):
            rel_xyz = False
        if not code.startswith(("G1", "G0")):
            continue
        p = dict((k, float(v)) for k, v in _PARAM.findall(code))
        if rel_xyz:
            nx, ny, nz = x + p.get("X", 0), y + p.get("Y", 0), z + p.get("Z", 0)
        else:
            nx, ny, nz = p.get("X", x), p.get("Y", y), p.get("Z", z)
        if started and rel and p.get("E", 0) > 0 and (nx != x or ny != y):
            segs.append((x, y, z, nx, ny, nz))
        x, y, z = nx, ny, nz
    if not segs:
        return 0, 0.0, None
    S = np.asarray(segs)
    pts = np.vstack([S[:, :3], S[:, 3:]])
    x0, y0 = pts[:, 0].min() - 40, pts[:, 1].min() - 40
    nx_ = int((pts[:, 0].max() + 40 - x0) / cell) + 1
    ny_ = int((pts[:, 1].max() + 40 - y0) / cell) + 1
    hm = np.zeros((nx_, ny_), dtype=np.float32)
    ang = np.linspace(0, 2 * np.pi, directions, endpoint=False)
    offs = []
    for r, h in head_profile:
        for a in ang:
            offs.append((r * math.cos(a), r * math.sin(a), h))
    offs = np.asarray(offs)
    hits, worst, example = 0, 0.0, None
    for c0 in range(0, len(S), chunk):
        C = S[c0:c0 + chunk]
        P = C[:, 3:]
        qx = ((P[:, None, 0] + offs[None, :, 0] - x0) / cell).astype(int)
        qy = ((P[:, None, 1] + offs[None, :, 1] - y0) / cell).astype(int)
        mat = hm[qx, qy]
        over = mat - (P[:, None, 2] + offs[None, :, 2])
        bad = over > tol
        if bad.any():
            hits += int(bad.any(axis=1).sum())
            k = np.unravel_index(np.argmax(over), over.shape)
            if over[k] > worst:
                worst = float(over[k])
                example = tuple(np.round(P[k[0]], 2))
        # Hoehenkarte aktualisieren (Punkte entlang der Segmente)
        for sx, sy, sz, ex, ey, ez in C:
            L = math.hypot(ex - sx, ey - sy)
            n = max(1, int(L / cell))
            t = np.linspace(0, 1, n + 1)
            ix = ((sx + (ex - sx) * t - x0) / cell).astype(int)
            iy = ((sy + (ey - sy) * t - y0) / cell).astype(int)
            zz = sz + (ez - sz) * t
            np.maximum.at(hm, (ix, iy), zz.astype(np.float32))
    return hits, worst, example


# ---------------------------------------------------------------- Kuehlpausen
COOL_START = ";KISLICER_COOL_START"
COOL_END = ";KISLICER_COOL_END"
_P = re.compile(r"([XYZEF])([-+]?(?:\d+\.?\d*|\.\d+))")


def layer_times(lines, max_z_speed=10.0):
    """Geschaetzte Zeit (s) jeder Schicht, Index = Nummer der ;LAYER_CHANGE-Zeile (0-basiert)."""
    times, t = [], None
    x = y = z = 0.0
    f = 1500.0
    for raw in lines:
        if raw.startswith(";LAYER_CHANGE"):
            if t is not None:
                times.append(t)
            t = 0.0
            continue
        c = raw.split(";", 1)[0].strip()
        if not c.startswith(("G0", "G1")):
            if c.startswith("G4") and t is not None:
                m = re.search(r"P(\d+)", c)
                if m:
                    t += int(m.group(1)) / 1000.0
            continue
        p = {k: float(v) for k, v in _P.findall(c)}
        if "F" in p:
            f = p["F"]
        nx, ny, nz = p.get("X", x), p.get("Y", y), p.get("Z", z)
        d = math.dist((x, y, z), (nx, ny, nz))
        if t is not None and d > 0:
            v = f / 60.0
            if abs(nz - z) > 1e-9:
                v = min(v, max_z_speed * d / abs(nz - z))
            t += d / max(v, 1e-3)
        x, y, z = nx, ny, nz
    if t is not None:
        times.append(t)
    return times


def add_cooling_pauses(lines, min_time, bed_x, bed_y, max_z_speed=10.0, lift=3.0,
                       skip_layers=3, max_pause=20.0, park_gap=12.0):
    """Fuegt nach zu schnellen Schichten (kleine Spitzen) eine Kuehlpause ein.

    Die Duese ist dann schon zurueckgezogen (nach BEFORE_LAYER_CHANGE). Ablauf:
    hochfahren, neben das Teil fahren, warten, zurueck an dieselbe Stelle, runter.
    Danach geht es exakt so weiter wie im Original.
    Gibt (neue Zeilen, Liste der Pausen [(Schicht, Sekunden)]) zurueck.
    """
    if not min_time or min_time <= 0:
        return lines, []
    times = layer_times(lines, max_z_speed)
    # Teil-Umriss aus allen Extrusionen
    xs, ys = [], []
    x = y = 0.0
    started = False
    for raw in lines:
        if raw.startswith(";LAYER_CHANGE"):
            started = True
        c = raw.split(";", 1)[0].strip()
        if not c.startswith("G1"):
            continue
        p = {k: float(v) for k, v in _P.findall(c)}
        x, y = p.get("X", x), p.get("Y", y)
        if started and p.get("E", 0) > 0:
            xs.append(x); ys.append(y)
    if not xs:
        return lines, []
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    xc, yc = (x0 + x1) / 2, (y0 + y1) / 2
    park = None
    for px, py in ((x1 + park_gap, yc), (x0 - park_gap, yc), (xc, y1 + park_gap), (xc, y0 - park_gap)):
        if bed_x[0] + 5 <= px <= bed_x[1] - 5 and bed_y[0] + 5 <= py <= bed_y[1] - 5:
            park = (round(px, 3), round(py, 3))
            break
    if park is None:
        return lines, []

    out, pauses = [], []
    layer = -1
    x = y = z = 0.0
    zf = _fmt(max_z_speed * 60 * 0.8, 3)
    for raw in lines:
        if raw.startswith(";LAYER_CHANGE"):
            layer += 1
        if raw.startswith("; AFTER_LAYER_CHANGE") and layer >= 1:
            prev = layer - 1                     # die gerade fertige Schicht
            t = times[prev] if prev < len(times) else min_time
            wait = min(min_time - t, max_pause)
            if prev >= skip_layers and wait >= 1.5:
                ztop = z + lift
                out += [f"{COOL_START} Schicht {prev + 1}: {t:.1f} s gedruckt, {wait:.1f} s Pause",
                        f"G1 Z{_fmt(ztop)} F{zf}",
                        f"G1 X{_fmt(park[0])} Y{_fmt(park[1])} F12000",
                        f"G4 P{int(wait * 1000)}",
                        f"G1 X{_fmt(x)} Y{_fmt(y)} F12000",
                        f"G1 Z{_fmt(z)} F{zf}",
                        COOL_END]
                pauses.append((prev + 1, round(wait, 1)))
        out.append(raw)
        c = raw.split(";", 1)[0].strip()
        if c.startswith(("G0", "G1")):
            p = {k: float(v) for k, v in _P.findall(c)}
            x, y, z = p.get("X", x), p.get("Y", y), p.get("Z", z)
    return out, pauses
