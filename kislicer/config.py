"""Einstellungen. Werte koennen in config.json im Projektordner ueberschrieben werden."""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Nutzerdaten (API-Key, Cloud-Token, Auftraege) liegen getrennt vom Programmcode,
# damit Updates den Code einfach ersetzen koennen.
DATA = Path(os.environ.get("KISLICER_DATA") or (ROOT / "data")).resolve()
DATA.mkdir(parents=True, exist_ok=True)
SETTINGS = DATA / "settings.json"

DEFAULTS = {
    # Pfad zu OrcaSlicer. Leer = automatisch suchen.
    "orca_path": "",
    # Claude-Modell fuer die Einstellungen
    "model": "claude-sonnet-5-5",
    "port": 8765,
    # Ordner fuer fertige G-Codes (leer = Dokumente/KI-Slicer)
    "output_dir": "",
    # Druckkopf-Unterkante: [Radius ab Duesenmitte in mm, Hoehe ueber Duesenspitze in mm].
    # BITTE AM EIGENEN DRUCKER NACHMESSEN (siehe README). Daraus ergibt sich der
    # groesste erlaubte Kegelwinkel fuer konisches Slicing.
    "printers": {
        "kobra_s1": {
            "name": "Anycubic Kobra S1",
            # Aus 5 Fotos vom 08.12.2026 abgelesen (Messschieber daneben, Genauigkeit ca. +-0,8 mm):
            # Kopf 46 mm breit. Graue Heizblock-Socke 12 mm breit, Unterkante ca. 1,5 mm ueber der
            # Duesenspitze. Zwei orange Luefter-Fuesse 8-16 mm neben der Duese, Unterkante nur
            # 0,3-1,9 mm ueber der Duesenspitze (je nach Fotowinkel) -> vorsichtig 0,8 mm.
            # Gehaeuse-Unterkante ca. 3 mm ueber der Duese bis 23 mm Radius.
            "head_profile": [[1.5, 1.0], [4.0, 1.5], [6.0, 1.5], [8.0, 0.8], [10.0, 0.8], [12.0, 0.8],
                             [14.0, 0.8], [16.0, 0.8], [18.0, 2.5], [20.0, 3.0], [23.0, 3.0]],
            "head_source": "foto",
            "max_z_speed": 15,
            "bed": [250, 250, 250],
            "kinematik": "CoreXY, geschlossen, Klipper-Firmware",
        },
        "kobra3_v2": {
            "name": "Anycubic Kobra 3 V2",
            "head_profile": [[1.5, 1.0], [8.0, 4.0], [22.0, 7.0]],
            "head_source": "schaetzung",
            "max_z_speed": 10,
            "bed": [255, 255, 260],
            "kinematik": "Bettschubser (Y-Bett), offen, Klipper-Firmware",
        },
    },
}


def load_settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def save_settings(**kw) -> dict:
    s = load_settings()
    for k, v in kw.items():
        if v is None:
            continue
        if v == "":
            s.pop(k, None)
        else:
            s[k] = v
    SETTINGS.write_text(json.dumps(s, indent=1), encoding="utf-8")
    apply_settings(s)
    return s


def apply_settings(s: dict | None = None):
    s = load_settings() if s is None else s
    if s.get("anthropic_api_key"):
        os.environ["ANTHROPIC_API_KEY"] = s["anthropic_api_key"]
    elif os.environ.get("_KISLICER_KEY_FROM_SETTINGS"):
        os.environ.pop("ANTHROPIC_API_KEY", None)
    if s.get("anthropic_api_key"):
        os.environ["_KISLICER_KEY_FROM_SETTINGS"] = "1"


def _load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load() -> dict:
    _load_env()
    cfg = json.loads(json.dumps(DEFAULTS))
    for p in (ROOT / "config.json", DATA / "config.json"):
        if not p.exists():
            continue
        user = json.loads(p.read_text(encoding="utf-8-sig"))
        for k, v in user.items():
            if k == "printers":
                for pk, pv in v.items():
                    cfg["printers"].setdefault(pk, {}).update(pv)
            else:
                cfg[k] = v
    s = load_settings()
    if s.get("orca_path"):
        cfg["orca_path"] = s["orca_path"]
    if s.get("model"):
        cfg["model"] = s["model"]
    apply_settings(s)
    return cfg
