"""Inoffizieller Client fuer die Anycubic Cloud (Upload + Druckstart).

Das Protokoll stammt aus dem Open-Source-Projekt hass-anycubic_cloud_v3
(https://github.com/ljschmitt/hass-anycubic_cloud_v3, GPL-3.0). Anycubic kann es
jederzeit aendern; dann faellt der KI-Slicer auf die manuelle Cloud-Uebergabe zurueck.

Zwei Token-Arten werden unterstuetzt:
  * Web-Token  - aus dem Browser (cloud-universe.anycubic.com, localStorage "XX-Token")
  * Slicer-Token - JWT-Access-Token von Anycubic Slicer Next (wird gegen ein
                   Nutzer-Token getauscht)
"""
from __future__ import annotations

import base64
import glob
import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path

import requests

BASE = os.environ.get("KISLICER_CLOUD_BASE", "https://cloud-universe.anycubic.com/p/p/workbench/api")
APP_ID = "f9b3528877c94d5c9c5af32245db46ef"
APP_SECRET = "0cf75926606049a3937f56b0373b99fb"
VERSION_WEB = "1.0.0"
VERSION_SLICER = "V3.0.0"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")
JWT = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")


class CloudError(RuntimeError):
    pass


def _jwt_claims(token: str) -> dict:
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except Exception:
        return {}


def token_kind(token: str) -> str:
    c = _jwt_claims(token)
    if c.get("tokenType") == "access-token" or "makeronline" in str(c.get("iss", "")):
        return "slicer"
    return "web"


def find_slicer_token() -> str | None:
    """Sucht in den Logdateien von Anycubic Slicer Next (Windows) nach einem gueltigen Access-Token.

    Liest nur Dateien, keinen Prozessspeicher. Neuere Slicer-Versionen schreiben den
    Token evtl. nicht mehr ins Log - dann None.
    """
    dirs = []
    if os.environ.get("APPDATA"):
        dirs.append(Path(os.environ["APPDATA"]) / "AnycubicSlicerNext" / "log")
    home = Path.home()
    dirs += [home / ".config" / "AnycubicSlicerNext" / "log",
             home / "Library" / "Application Support" / "AnycubicSlicerNext" / "log"]
    now = time.time()
    best = None
    for d in dirs:
        files = sorted(glob.glob(str(d / "debug_*.log")), key=os.path.getmtime, reverse=True)[:8]
        for f in files:
            try:
                text = Path(f).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for tok in JWT.findall(text):
                c = _jwt_claims(tok)
                if c.get("tokenType") != "access-token" or c.get("exp", 0) <= now:
                    continue
                if best is None or c.get("iat", 0) > best[0]:
                    best = (c.get("iat", 0), tok)
        if best:
            break
    return best[1] if best else None


class AnycubicCloud:
    def __init__(self, token: str, debug_file: Path | None = None, timeout: int = 30):
        token = token.strip().strip('"').strip("'")
        if not token:
            raise CloudError("Kein Cloud-Token hinterlegt")
        self.mode = token_kind(token)
        self.access_token = token if self.mode == "slicer" else None
        self.user_token = None if self.mode == "slicer" else token
        self.debug_file = debug_file
        self.timeout = timeout
        self.s = requests.Session()

    # ------------------------------------------------------------------ Grundlagen
    def _headers(self, with_token=True) -> dict:
        nonce = str(uuid.uuid1())
        ts = str(int(time.time() * 1000))
        ver = VERSION_SLICER if self.mode == "slicer" else VERSION_WEB
        sig = hashlib.md5(f"{APP_ID}{ts}{ver}{APP_SECRET}{nonce}{APP_ID}".encode()).hexdigest()
        h = {"Xx-Device-Type": "pcf" if self.mode == "slicer" else "web", "Xx-Is-Cn": "1",
             "Xx-Nonce": nonce, "Xx-Signature": sig, "Xx-Timestamp": ts, "Xx-Version": ver,
             "Content-Type": "application/json", "XX-LANGUAGE": "US"}
        if self.mode == "web":
            h["User-Agent"] = USER_AGENT
            h["Origin"] = "https://uc.makeronline.com"
        if with_token:
            h["XX-Token"] = self.user_token
        return h

    def _log(self, what, data):
        if not self.debug_file:
            return
        try:
            txt = json.dumps(data, ensure_ascii=False, default=str)[:4000]
            txt = JWT.sub("<token>", txt)
            with open(self.debug_file, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {what}: {txt}\n")
        except Exception:
            pass

    def _call(self, method, path, query=None, body=None, with_token=True, login_retry=True):
        if with_token and not self.user_token:
            self.login()
        r = self.s.request(method, BASE + path, params=query,
                           data=json.dumps(body) if body is not None else None,
                           headers=self._headers(with_token), timeout=self.timeout)
        try:
            j = r.json()
        except ValueError:
            raise CloudError(f"Anycubic Cloud antwortet nicht verständlich (HTTP {r.status_code})")
        self._log(path, j)
        code = j.get("code")
        if code != 1:
            msg = j.get("msg") or f"Fehlercode {code}"
            if with_token and login_retry and self.mode == "slicer" and code in (401, 403, 10001, 10002, 10003):
                self.user_token = None
                return self._call(method, path, query, body, with_token, login_retry=False)
            raise CloudError(f"Anycubic Cloud: {msg}")
        return j.get("data")

    def login(self):
        if self.mode != "slicer":
            return
        data = self._call("POST", "/v3/public/loginWithAccessToken",
                          body={"device_type": "pcf", "access_token": self.access_token}, with_token=False)
        if not data or not data.get("token"):
            raise CloudError("Anmeldung mit dem Slicer-Token fehlgeschlagen (abgelaufen? In Slicer Next neu anmelden)")
        self.user_token = data["token"]

    # ------------------------------------------------------------------ Abfragen
    def user(self) -> dict:
        d = self._call("GET", "/user/profile/userInfo") or {}
        return {"name": d.get("nickname") or d.get("user_name") or d.get("email") or "?", "email": d.get("email")}

    def printers(self) -> list[dict]:
        out = []
        for p in self._call("GET", "/work/printer/getPrinters") or []:
            out.append({
                "id": p.get("id"), "name": p.get("name"), "model": p.get("model"),
                "online": p.get("device_status") == 1,
                # is_printing: 1 = frei, 2 = beschaeftigt (so wertet es auch hass-anycubic_cloud aus)
                "printing": p.get("is_printing") == 2,
                "available": p.get("device_status") == 1 and p.get("is_printing") == 1,
                "ready": p.get("ready_status"),
                "reason": p.get("reason") or "",
            })
        return out

    def printer_ace(self, printer_id) -> list[dict]:
        """ACE-Slots des Druckers: [{index, type, color:[r,g,b], loaded}] (leer = keine ACE)."""
        d = self._call("GET", "/v2/printer/info", query={"id": str(printer_id)}) or {}
        slots = []
        for box in d.get("multi_color_box") or []:
            bid = int(box.get("id", 0) or 0)
            for s in box.get("slots") or []:
                idx = int(s.get("index", 0))
                slots.append({"index": bid * 4 + idx, "type": s.get("type") or "?",
                              "color": s.get("color") or [128, 128, 128],
                              "loaded": s.get("status") not in (0, None)})
        return slots

    def current_job(self, printer_id) -> dict | None:
        d = self._call("GET", "/work/project/getProjects",
                       query={"page": "1", "limit": "20", "print_status": "1"}) or []
        for p in d:
            if str(p.get("printer_id")) == str(printer_id):
                return {"name": p.get("gcode_name") or p.get("name"), "progress": p.get("progress"),
                        "remain_min": p.get("remain_time"), "status": p.get("print_status")}
        return None

    # ------------------------------------------------------------------ Upload + Druck
    def upload(self, path: Path, name: str, log=print) -> int:
        data = Path(path).read_bytes()
        lock = self._call("POST", "/v2/cloud_storage/lockStorageSpace",
                          body={"size": len(data), "name": name, "is_temp_file": 0})
        lock_id = int(lock["id"])
        err = None
        try:
            log("Lade G-Code in die Anycubic Cloud …")
            h = {"User-Agent": USER_AGENT} if self.mode == "web" else {}
            r = self.s.put(lock["preSignUrl"], data=data, headers=h, timeout=300)
            if r.status_code >= 300 or r.text.strip():
                raise CloudError(f"Upload zum Speicher fehlgeschlagen (HTTP {r.status_code})")
            claim = self._call("POST", "/v2/profile/newUploadFile", body={"user_lock_space_id": lock_id})
            file_id = int(claim["id"])
        except Exception as e:
            err = e
            raise
        finally:
            try:
                self._call("POST", "/v2/cloud_storage/unlockStorageSpace",
                           body={"id": lock_id, "is_delete_cos": 1 if err else 0})
            except Exception:
                pass
        return file_id

    def wait_for_gcode(self, cloud_file_id: int, log=print, timeout=90) -> int:
        """Die Cloud analysiert den G-Code nach dem Upload; danach gibt es eine gcode_id."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            files = self._call("POST", "/work/index/files",
                               body={"page": 1, "limit": 20, "printable": 1, "machine_type": 0}) or []
            for f in files:
                if int(f.get("id", -1)) == int(cloud_file_id) and f.get("gcode_id"):
                    return int(f["gcode_id"])
            log("Cloud prüft den G-Code …")
            time.sleep(3)
        raise CloudError("Die Cloud hat den G-Code nicht als druckbar erkannt (Zeitüberschreitung). "
                         "Evtl. passt das G-Code-Format nicht – über die Cloud-Webseite prüfen.")

    def gcode_info(self, gcode_id: int) -> dict:
        d = self._call("GET", "/work/gcode/infoFdm", query={"id": str(gcode_id)}) or {}
        sp = d.get("slice_param") or {}
        if isinstance(sp, str):
            try:
                sp = json.loads(sp)
            except ValueError:
                sp = {}
        return {"file_id": d.get("file_id"), "materials": sp.get("paint_infos") or [],
                "estimate": d.get("estimate"), "name": d.get("name")}

    def start_print(self, printer_id, file_id, ace_slot: int | None = None, materials=None,
                    slot_color=None, timelapse=False) -> str | None:
        ams = None
        if ace_slot is not None:
            mats = materials or [{"paint_index": 0, "material_type": "PLA", "filament_used": 0}]
            col = list(slot_color or [255, 255, 255])
            ams = {"use_ams": True, "ams_box_mapping": [{
                "ams_color": col, "ams_index": int(ace_slot),
                "filament_used": m.get("filament_used", 0), "material_type": m.get("material_type", "PLA"),
                "paint_color": col, "paint_index": m.get("paint_index", i)} for i, m in enumerate(mats)]}
        order = {
            "order_id": 1, "printer_id": int(printer_id), "project_id": 0,
            "data": {"filetype": 0, "file_key": "", "file_name": "",
                     "task_settings": {"ai_detect": 0, "camera_timelapse": int(timelapse)},
                     "file_id": int(file_id), "hollow_param": None, "is_delete_file": 0, "matrix": "",
                     "project_type": 1, "punching_param": None, "slice_param": None, "slice_size": None,
                     "template_id": 0},
            "ams_info": ams, "settings": None,
        }
        for attempt in range(3):
            try:
                d = self._call("POST", "/work/operation/sendOrder", body=order)
                return (d or {}).get("msgid")
            except CloudError as e:
                if "No file found" in str(e) and attempt < 2:
                    time.sleep(3)
                    continue
                raise
