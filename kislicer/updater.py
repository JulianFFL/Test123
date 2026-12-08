"""Automatische Updates von GitHub.

Der Programmcode liegt in <installation>/app und wird bei einem Update komplett
durch den neuesten Stand aus dem GitHub-Repo ersetzt. Nutzerdaten liegen in
<installation>/data und bleiben unangetastet.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import requests

from .config import DATA, ROOT

STATE = DATA / "installed.json"
# raw/codeload statt api.github.com: die API erlaubt ohne Anmeldung nur ~60 Abfragen pro Stunde
GH_RAW = os.environ.get("KISLICER_GH_RAW", "https://raw.githubusercontent.com")
GH_ZIP = os.environ.get("KISLICER_GH_ZIP", "https://codeload.github.com")
KEEP = {".venv", "data", "jobs", ".env", "config.json", "cloud_token.json", "__pycache__"}


def repo_info() -> dict:
    try:
        return json.loads((ROOT / "update.json").read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def version() -> str:
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except Exception:
        return "?"


def _vtuple(v: str):
    try:
        return tuple(int(x) for x in v.strip().split("."))
    except Exception:
        return (0,)


def installed_sha() -> str | None:
    """Kompatibilitaet: frueher wurde der Commit gespeichert; jetzt die Version."""
    try:
        d = json.loads(STATE.read_text(encoding="utf-8-sig"))
        return d.get("version") or d.get("sha")
    except Exception:
        return None


def latest_version(timeout=8) -> str | None:
    r = repo_info()
    if not r.get("repo"):
        return None
    url = f"{GH_RAW}/{r['repo']}/{r.get('branch', 'main')}/VERSION"
    resp = requests.get(url, timeout=timeout, headers={"Cache-Control": "no-cache"})
    resp.raise_for_status()
    return resp.text.strip()


def check(timeout=8) -> dict:
    cur = version()
    try:
        new = latest_version(timeout)
    except Exception as e:
        return {"available": False, "error": str(e), "version": cur}
    return {"available": bool(new and _vtuple(new) > _vtuple(cur)), "latest": new, "version": cur}


def _req_hash(root: Path) -> str:
    p = root / "requirements.txt"
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else ""


def apply(sha: str | None = None, log=print) -> bool:
    """Neueste Version herunterladen und den Programmordner ersetzen. True = aktualisiert."""
    r = repo_info()
    new = latest_version()
    if not new or _vtuple(new) <= _vtuple(version()):
        return False
    log(f"Lade Update {new} …")
    url = f"{GH_ZIP}/{r['repo']}/zip/refs/heads/{r.get('branch', 'main')}"
    resp = requests.get(url, timeout=120)
    resp.raise_for_status()
    old_req = _req_hash(ROOT)
    with tempfile.TemporaryDirectory() as tmp:
        zipfile.ZipFile(io.BytesIO(resp.content)).extractall(tmp)
        src = next(Path(tmp).iterdir())          # <repo>-<branch>/
        if not (src / "app.py").exists():
            raise RuntimeError("Update-Paket unvollständig (app.py fehlt)")
        got = (src / "VERSION").read_text(encoding="utf-8").strip() if (src / "VERSION").exists() else "?"
        for item in ROOT.iterdir():
            if item.name in KEEP:
                continue
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                try:
                    item.unlink()
                except OSError:
                    pass
        for item in src.iterdir():
            dst = ROOT / item.name
            if item.is_dir():
                shutil.copytree(item, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(item, dst)
    if _req_hash(ROOT) != old_req:
        log("Neue Pakete werden installiert …")
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        py = sys.executable.replace("pythonw.exe", "python.exe")
        subprocess.run([py, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r",
                        str(ROOT / "requirements.txt")], creationflags=flags, check=False)
    STATE.write_text(json.dumps({"version": got}), encoding="utf-8")
    log(f"Update {got} installiert.")
    return True
