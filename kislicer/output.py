"""Stufe 1: fertigen G-Code sauber benennen, ablegen, Explorer + Cloud-Webseite oeffnen."""
from __future__ import annotations

import base64
import io
import os
import platform
import re
import shutil
import subprocess
import webbrowser
from pathlib import Path

CLOUD_URL = "https://cloud-universe.anycubic.com/file"

MODE_NAMES = {"none": "", "smooth_top": "glatt", "conical": "konisch"}


def default_output_dir() -> Path:
    docs = Path.home() / "Documents"
    return (docs if docs.is_dir() else Path.home()) / "KI-Slicer"


def nice_name(original: str, filament: str, plan: dict) -> str:
    base = Path(original or "modell").stem
    base = re.sub(r"[^\w\-]+", "_", base, flags=re.UNICODE).strip("_")[:40] or "modell"
    fil = filament.replace("Anycubic ", "").replace(" ", "-").replace("+", "plus")
    parts = [base, fil]
    if plan.get("layer_height"):
        parts.append(f"{float(plan['layer_height']):.2f}mm")
    m = MODE_NAMES.get(plan.get("nonplanar_mode", "none"), "")
    if m:
        parts.append(m)
    return "_".join(parts) + ".gcode"


def export(src: Path, out_dir: Path, name: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / name
    i = 2
    while dst.exists() and dst.read_bytes() != src.read_bytes():
        dst = out_dir / f"{Path(name).stem}_{i}.gcode"
        i += 1
    shutil.copyfile(src, dst)
    return dst


def show_in_explorer(path: Path):
    try:
        if platform.system() == "Windows":
            subprocess.Popen(["explorer", "/select,", str(path)])
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", "-R", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path.parent)])
    except Exception:
        pass


def open_cloud_page():
    try:
        webbrowser.open(CLOUD_URL, new=2)
    except Exception:
        pass


# --------------------------------------------------------------------------- Vorschaubild
def render_thumbnail(mesh, w=230, h=110) -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    import numpy as np

    m = mesh
    if len(m.faces) > 40000:
        try:
            m = m.simplify_quadric_decimation(face_count=40000)
        except Exception:
            pass
    fig = plt.figure(figsize=(w / 50, h / 50), dpi=50)
    fig.patch.set_alpha(0)
    ax = fig.add_axes([0, 0, 1, 1], projection="3d")
    ax.set_axis_off()
    ax.patch.set_alpha(0)
    tri = m.vertices[m.faces]
    n = m.face_normals
    light = np.clip(n @ np.array([0.4, -0.5, 0.75]) / 1.0, 0, 1) * 0.6 + 0.4
    cols = np.column_stack([0.36 * light, 0.55 * light, 0.94 * light, np.ones_like(light)])
    ax.add_collection3d(Poly3DCollection(tri, facecolors=cols, edgecolor="none"))
    b = m.bounds
    c = b.mean(axis=0)
    r = (b[1] - b[0]).max() / 2
    ax.set_xlim(c[0] - r, c[0] + r)
    ax.set_ylim(c[1] - r, c[1] + r)
    ax.set_zlim(c[2] - r * 0.8, c[2] + r * 0.8)
    ax.view_init(28, -55)
    ax.set_box_aspect((1, 1, 0.8))
    buf = io.BytesIO()
    fig.savefig(buf, format="png", transparent=True)
    plt.close(fig)
    return buf.getvalue()


def add_thumbnail(gcode_path: Path, mesh, size=(230, 110)):
    """Fuegt ein PNG-Vorschaubild im Orca/Prusa-Format ein, falls noch keins drin ist."""
    text = gcode_path.read_text(encoding="utf-8", errors="replace")
    if "; thumbnail begin" in text[:2_000_000]:
        return False
    png = render_thumbnail(mesh, *size)
    b64 = base64.b64encode(png).decode()
    lines = ["; THUMBNAIL_BLOCK_START", f"; thumbnail begin {size[0]}x{size[1]} {len(b64)}"]
    lines += ["; " + b64[i:i + 78] for i in range(0, len(b64), 78)]
    lines += ["; thumbnail end", "; THUMBNAIL_BLOCK_END", ""]
    block = "\n".join(lines)
    idx = text.find("; HEADER_BLOCK_END")
    if idx >= 0:
        idx = text.find("\n", idx) + 1
        text = text[:idx] + block + text[idx:]
    else:
        first = text.find("\n") + 1
        text = text[:first] + block + text[first:]
    gcode_path.write_text(text, encoding="utf-8")
    return True
