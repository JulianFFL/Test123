"""KI-Slicer: Weboberflaeche starten mit  python app.py  und dann http://localhost:8765 oeffnen."""
from __future__ import annotations

import json
import re
import os
import shutil
import time
import traceback
import uuid
from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from kislicer import quality as Q
from kislicer import analysis as A
from kislicer import config as C
from kislicer import gcode as G
from kislicer import planner as P
from kislicer import slicer as S
from kislicer import cloud as CL
from kislicer import output as O

ROOT = C.ROOT
JOBS = C.DATA / "jobs"
JOBS.mkdir(exist_ok=True)
cfg = C.load()
app = FastAPI(title="KI-Slicer")


def _cleanup_jobs(days=14):
    """Alte Auftraege loeschen (G-Codes werden schnell gross)."""
    limit = time.time() - days * 86400
    for d in JOBS.iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < limit:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


_cleanup_jobs()


def job_dir(job_id: str) -> Path:
    if not job_id.isalnum():
        raise HTTPException(400, "ungueltige Job-ID")
    d = JOBS / job_id
    if not d.is_dir():
        raise HTTPException(404, "Job nicht gefunden")
    return d


def base_process(printer: str) -> dict:
    return json.loads((S.PROFILES / printer / "process.json").read_text(encoding="utf-8"))


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/info")
def info():
    printers = {}
    for k, v in cfg["printers"].items():
        printers[k] = {"name": v["name"], "filaments": list(S.filaments(k).keys()),
                       "max_cone_angle": round(G.max_cone_angle(v["head_profile"]), 1)}
    return {"printers": printers, "orca": " ".join(S.find_orca(cfg) or []) or None,
            "api_key": bool(os.environ.get("ANTHROPIC_API_KEY")), "model": cfg["model"],
            "claude_code": P.find_claude_code(), "ai_backend": _backend()}


def _backend() -> str:
    """Welche KI wird benutzt: claude_code, api oder rules."""
    want = C.load_settings().get("ai_backend", "auto")
    if want == "claude_code" or (want == "auto" and P.find_claude_code()):
        return "claude_code" if P.find_claude_code() else ("api" if os.environ.get("ANTHROPIC_API_KEY") else "rules")
    if want in ("api", "auto") and os.environ.get("ANTHROPIC_API_KEY"):
        return "api"
    return "rules"


# --------------------------------------------------------------------------- Einstellungen
class SettingsReq(BaseModel):
    anthropic_api_key: str | None = None
    orca_path: str | None = None
    ai_backend: str | None = None


@app.get("/api/settings")
def get_settings():
    s = C.load_settings()
    k = s.get("anthropic_api_key") or os.environ.get("ANTHROPIC_API_KEY") or ""
    orca = S.find_orca(cfg)
    return {"api_key_set": bool(k), "api_key_hint": (k[:10] + "…" + k[-4:]) if len(k) > 16 else "",
            "orca_path": s.get("orca_path", ""), "orca_found": " ".join(orca) if orca else None,
            "data_dir": str(C.DATA), "output_dir": str(_output_dir()),
            "ai_backend_setting": s.get("ai_backend", "auto"), "ai_backend": _backend(),
            "claude_code": P.find_claude_code()}


@app.post("/api/settings")
def set_settings(req: SettingsReq):
    global cfg
    if req.anthropic_api_key:
        k = req.anthropic_api_key.strip()
        if not k.startswith("sk-ant-"):
            raise HTTPException(400, "Das sieht nicht wie ein Anthropic-API-Key aus (beginnt mit sk-ant-).")
        try:
            import anthropic
            anthropic.Anthropic(api_key=k).models.list(limit=1)
        except Exception as e:
            msg = str(e)
            if "401" in msg or "authentication" in msg.lower():
                raise HTTPException(400, "Der Key wurde von Anthropic abgelehnt. Bitte nochmal kopieren.")
        C.save_settings(anthropic_api_key=k)
    if req.ai_backend is not None:
        if req.ai_backend not in ("auto", "claude_code", "api", "rules"):
            raise HTTPException(400, "Unbekannte KI-Auswahl")
        C.save_settings(ai_backend=req.ai_backend)
    if req.orca_path is not None:
        p = req.orca_path.strip().strip('"')
        if p and not Path(p).is_file():
            raise HTTPException(400, f"Datei nicht gefunden: {p}")
        C.save_settings(orca_path=p)
    cfg = C.load()
    return get_settings()


# --------------------------------------------------------------------------- Claude Code
def _open_terminal(ps_command: str, title: str):
    """Oeffnet ein sichtbares PowerShell-Fenster (nur Windows)."""
    import platform
    import subprocess
    if platform.system() != "Windows":
        raise HTTPException(400, "Nur unter Windows automatisch. Unter Linux im Terminal: " + ps_command)
    subprocess.Popen(["cmd", "/c", "start", title, "powershell", "-NoExit", "-ExecutionPolicy", "Bypass",
                      "-Command", ps_command])


@app.post("/api/claude-code/install")
def claude_code_install():
    # offizieller Installer von Anthropic, danach direkt anmelden
    _open_terminal("Write-Host 'Claude Code wird installiert ...'; irm https://claude.ai/install.ps1 | iex; "
                   "$env:Path += ';' + $env:USERPROFILE + '\\.local\\bin'; "
                   "Write-Host ''; Write-Host 'Jetzt anmelden: im Browser einloggen, danach dieses Fenster schliessen.'; claude",
                   "Claude Code Installation")
    return {"ok": True}


@app.post("/api/claude-code/login")
def claude_code_login():
    exe = P.find_claude_code()
    if not exe:
        raise HTTPException(400, "Claude Code ist nicht installiert.")
    _open_terminal(f"Write-Host 'Mit deinem Claude-Konto anmelden (Browser oeffnet sich). Danach Fenster schliessen.'; & '{exe}'",
                   "Claude Code Anmeldung")
    return {"ok": True}


@app.post("/api/claude-code/test")
def claude_code_test():
    import subprocess
    import tempfile
    exe = P.find_claude_code()
    if not exe:
        raise HTTPException(400, "Claude Code ist nicht installiert.")
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "_KISLICER_KEY_FROM_SETTINGS")}
    with tempfile.TemporaryDirectory() as cwd:
        r = subprocess.run([exe, "-p", "Antworte nur mit: ok", "--output-format", "json", "--permission-mode", "dontAsk",
                            "--model", "haiku"], input="", capture_output=True, text=True, encoding="utf-8", errors="replace",
                           cwd=cwd, env=env, timeout=120, creationflags=0x08000000 if os.name == "nt" else 0)
    try:
        out = json.loads(r.stdout)
    except ValueError:
        raise HTTPException(400, "Claude Code antwortet nicht: " + (r.stderr or r.stdout)[-300:])
    if out.get("is_error"):
        raise HTTPException(400, "Claude Code: " + str(out.get("result"))[:300] + " – bitte „Anmelden“ klicken.")
    return {"ok": True, "answer": str(out.get("result"))[:50]}


# --------------------------------------------------------------------------- Version / Update / Beenden
from kislicer import updater as U  # noqa: E402


@app.get("/api/version")
def version_info():
    return {"version": U.version(), "sha": "", "repo": U.repo_info().get("repo")}


@app.get("/api/update/check")
def update_check():
    return U.check()


def _restart(extra):
    import subprocess
    import sys
    py = sys.executable
    launcher = ROOT / "launcher.pyw"
    subprocess.Popen([py, str(launcher), *extra], cwd=str(ROOT))
    import threading
    threading.Timer(0.8, lambda: os._exit(0)).start()


@app.post("/api/update/apply")
def update_apply():
    try:
        changed = U.apply()
    except Exception as e:
        raise HTTPException(500, f"Update fehlgeschlagen: {e}")
    if changed:
        _restart(["--after-update", "--no-update"])
    return {"updated": changed}


@app.post("/api/shutdown")
def shutdown():
    import threading
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return {"ok": True}


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    name = (file.filename or "modell.stl").lower()
    if not name.endswith((".stl", ".3mf", ".obj")):
        raise HTTPException(400, "Bitte eine STL-, 3MF- oder OBJ-Datei hochladen")
    job_id = uuid.uuid4().hex[:12]
    d = JOBS / job_id
    d.mkdir()
    src = d / ("input" + Path(name).suffix)
    src.write_bytes(await file.read())
    try:
        mesh = A.load_mesh(src)
    except Exception as e:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, f"Modell konnte nicht gelesen werden: {e}")
    mesh.export(d / "model_in.stl")
    (d / "meta.json").write_text(json.dumps({"filename": file.filename}, ensure_ascii=False), encoding="utf-8")
    ana = A.analyze(mesh)
    (d / "analysis.json").write_text(json.dumps(ana, indent=1), encoding="utf-8")
    return {"job_id": job_id, "analysis": ana, "filename": file.filename}


@app.get("/api/jobs/{job_id}/model.stl")
def model(job_id: str):
    return FileResponse(job_dir(job_id) / "model_in.stl", media_type="model/stl")


class PlanReq(BaseModel):
    job_id: str
    printer: str
    filament: str
    goal: str


def _nonplanar_info(p: dict, ana: dict, printer: dict) -> None:
    """Erklaert, warum (nicht) nicht-planar gedruckt wird."""
    steep = ana.get("steile_ueberhaenge_nach_aussen_mm2", 0) + ana.get("steile_ueberhaenge_nach_innen_mm2", 0)
    cone = G.max_cone_angle(printer["head_profile"])
    if p.get("nonplanar_mode", "none") != "conical" and steep > 50 and cone < 10:
        p["_nichtplanar_info"] = (f"Konisch (für Überhänge) geht auf dem {printer['name']} nicht: Die Lüfterdüsen "
                                  f"hängen so tief, dass nur {cone:.0f}° Kegel sicher sind. Die Überhänge werden "
                                  "deshalb normal gedruckt.")


@app.post("/api/plan")
def plan(req: PlanReq):
    d = job_dir(req.job_id)
    ana = json.loads((d / "analysis.json").read_text(encoding="utf-8"))
    printer = cfg["printers"][req.printer]
    backend = _backend()
    try:
        if backend == "claude_code":
            p = P.plan_with_claude_code(req.goal, printer, req.filament, base_process(req.printer), ana,
                                        cfg.get("claude_code_model", "sonnet"))
        elif backend == "api":
            p = P.plan_with_claude(req.goal, printer, req.filament, base_process(req.printer), ana, cfg["model"])
        else:
            p = P.plan_fallback(req.goal, ana, printer)
            p["warnings"] = "Keine KI eingerichtet. In den Einstellungen (⚙) Claude Code verbinden."
    except Exception as e:
        traceback.print_exc()
        p = P.plan_fallback(req.goal, ana, printer)
        msg = str(e)
        if "limit" in msg.lower():
            m = re.search(r"resets\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", msg, re.I)
            when = ""
            if m:
                hh, mm = int(m.group(1)), m.group(2) or "00"
                if (m.group(3) or "").lower() == "pm" and hh < 12:
                    hh += 12
                if (m.group(3) or "").lower() == "am" and hh == 12:
                    hh = 0
                when = f" (wieder frei um {hh}:{mm} Uhr)"
            p["warnings"] = f"Dein Claude-Limit ist gerade aufgebraucht{when}."
        else:
            p["warnings"] = msg
    _nonplanar_info(p, ana, printer)
    (d / "plan.json").write_text(json.dumps(p, indent=1, ensure_ascii=False), encoding="utf-8")
    return p


class SliceReq(BaseModel):
    job_id: str
    printer: str
    filament: str
    plan: dict
    goal: str = ""
    review: bool = True


def _current_value(d: Path, key: str):
    for name in ("process.json", "filament.json"):
        j = _read(d, name)
        if key in j:
            v = j[key]
            return v[0] if isinstance(v, list) and v else v
    return None


def _same(a, b) -> bool:
    if a is None:
        return False
    if isinstance(b, bool):
        return str(a).strip() in ("1", "true", "True") if b else str(a).strip() in ("0", "false", "False", "")
    try:
        return abs(float(str(a).rstrip("%")) - float(b)) < 1e-6
    except (TypeError, ValueError):
        return str(a) == str(b)


def _review(d: Path, req: SliceReq, res: dict, plan: dict) -> dict:
    """Prueft den fertigen G-Code (KI, sonst Regeln) und liefert Befunde + Korrektur."""
    q = res.get("quality") or {}
    rule_f = q.get("findings", [])
    backend = _backend()
    printer = C.load()["printers"][req.printer]
    rv = {"quelle": "regeln", "probleme": [], "fix": {}, "zusammenfassung": ""}
    if backend != "rules":
        ctx = {
            "wunsch_des_nutzers": req.goal or "(nicht angegeben)",
            "drucker": printer["name"],
            "max_kegelwinkel_grad": round(G.max_cone_angle(printer["head_profile"]), 1),
            "filament": req.filament,
            "plan": {k: v for k, v in plan.items() if not k.startswith("_") and k not in ("explanation",)},
            "bisherige_korrekturen": plan.get("_fix", {}),
            "geometrie": _read(d, "analysis.json"),
            "sicherheitspruefung": {"sicher": res.get("safe"),
                                    "auffaellig": [c for c in (res.get("validation") or {}).get("checks", [])
                                                   if c.get("level") != "ok"]},
            "kennzahlen_gcode": q.get("metrics", {}),
            "regel_befunde": [{k: f[k] for k in ("titel", "schwere", "text", "fix")} for f in rule_f],
            "aktuelle_filament_werte": {k: _current_value(d, k) for k in
                                        ("filament_retraction_length", "filament_z_hop", "filament_wipe",
                                         "nozzle_temperature", "slow_down_min_speed", "slow_down_layer_time",
                                         "fan_max_speed")},
        }
        try:
            ai = P.review_with_ai(backend, ctx, cfg.get("model") or C.DEFAULTS["model"])
            rv = {"quelle": ai.get("_quelle", backend), "probleme": ai.get("probleme", []),
                  "fix": ai.get("fix", {}) if ai.get("neu_slicen", True) else {},
                  "zusammenfassung": ai.get("zusammenfassung", "")}
        except Exception as e:
            rv["hinweis"] = f"KI-Prüfung nicht möglich ({str(e)[:120]}), einfache Regeln benutzt."
            backend = "rules"
    if backend == "rules":
        rv["probleme"] = [{"titel": f["titel"], "schwere": f["schwere"], "erklaerung": f["text"]} for f in rule_f]
        rv["fix"] = Q.merge_rule_fixes(rule_f)
        if not rule_f:
            rv["zusammenfassung"] = "Keine Auffälligkeiten gefunden."
    fil = _read(d, "filament.json")
    fix = Q.clean_fix(rv["fix"], fil)
    # was schon so eingestellt ist, braucht kein neues Slicen
    fix = {k: v for k, v in fix.items()
           if not (k == "nonplanar_mode" and plan.get("nonplanar_mode", "none") == v)
           and not (k != "nonplanar_mode" and _same(_current_value(d, k), v))}
    rv["fix"] = fix
    return rv


@app.post("/api/slice")
def do_slice(req: SliceReq):
    d = job_dir(req.job_id)
    mesh = A.load_mesh(d / "model_in.stl")
    plan = dict(req.plan)
    t0 = time.time()

    def run(pl):
        (d / "plan.json").write_text(json.dumps(pl, indent=1, ensure_ascii=False), encoding="utf-8")
        return S.slice_job(d, mesh, req.printer, req.filament, pl, P.plan_to_overrides(pl), cfg)

    try:
        res = run(plan)
        review = None
        if req.review:
            review = _review(d, req, res, plan)
            if review["fix"]:
                plan2 = dict(plan)
                plan2["_fix"] = {**plan.get("_fix", {}), **{k: v for k, v in review["fix"].items()
                                                            if k != "nonplanar_mode"}}
                if "nonplanar_mode" in review["fix"]:
                    plan2["nonplanar_mode"] = review["fix"]["nonplanar_mode"]
                res2 = run(plan2)
                if res2.get("safe") or not res.get("safe"):
                    review["behoben"] = Q.describe_fix(review["fix"])
                    before = {f["id"] for f in (res.get("quality") or {}).get("findings", [])}
                    after = (res2.get("quality") or {}).get("findings", [])
                    review["nachher"] = [{"titel": f["titel"], "schwere": f["schwere"], "erklaerung": f["text"]}
                                         for f in after if f["schwere"] != "info"]
                    review["vorher_ids"] = sorted(before)
                    res, plan = res2, plan2
                else:
                    review["verworfen"] = "Die Korrektur hätte die Sicherheitsprüfung nicht bestanden, " \
                                          "deshalb bleibt es bei den ursprünglichen Einstellungen."
                    review["fix"] = {}
                    res = run(plan)
            res["review"] = review
            res["plan"] = plan
            (d / "review.json").write_text(json.dumps(review, indent=1, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        traceback.print_exc()
        return JSONResponse({"error": str(e)}, status_code=500)
    try:
        if res.get("safe"):
            O.add_thumbnail(d / "result.gcode", mesh)
    except Exception as e:
        res.setdefault("warnings", []).append(f"Vorschaubild konnte nicht erzeugt werden: {e}")
    (d / "slice.json").write_text(json.dumps({"printer": req.printer, "filament": req.filament}), encoding="utf-8")
    res["seconds"] = round(time.time() - t0, 1)
    res["download"] = f"/api/jobs/{req.job_id}/download"
    res["filename"] = _nice_name(d)
    res.pop("gcode", None)
    return res


@app.get("/api/jobs/{job_id}/download")
def download(job_id: str):
    d = job_dir(job_id)
    _require_safe(d)
    return FileResponse(d / "result.gcode", filename=_nice_name(d))


def _require_safe(d: Path):
    v = _read(d, "validation.json")
    if not v.get("safe") or not (d / "result.gcode").exists():
        raise HTTPException(409, "Dieser G-Code hat die Sicherheitsprüfung nicht bestanden und ist gesperrt.")


def _read(d: Path, name: str) -> dict:
    p = d / name
    return json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else {}


def _nice_name(d: Path) -> str:
    return O.nice_name(_read(d, "meta.json").get("filename", ""), _read(d, "slice.json").get("filament", ""),
                       _read(d, "plan.json"))


def _output_dir() -> Path:
    return Path(cfg["output_dir"]).expanduser() if cfg.get("output_dir") else O.default_output_dir()


# --------------------------------------------------------------------------- Stufe 1: Cloud-Uebergabe
def _handoff(d: Path, open_windows=True) -> dict:
    _require_safe(d)
    f = d / "result.gcode"
    dst = O.export(f, _output_dir(), _nice_name(d))
    if open_windows:
        O.show_in_explorer(dst)
        O.open_cloud_page()
    return {"path": str(dst), "name": dst.name, "cloud_url": O.CLOUD_URL}


@app.post("/api/jobs/{job_id}/handoff")
def handoff(job_id: str):
    return _handoff(job_dir(job_id))


# --------------------------------------------------------------------------- Stufe 2: direkt senden
TOKEN_FILE = C.DATA / "cloud_token.json"


def _token() -> str | None:
    if TOKEN_FILE.exists():
        return json.loads(TOKEN_FILE.read_text(encoding="utf-8-sig")).get("token")
    return None


def _cloud() -> CL.AnycubicCloud:
    t = _token()
    if not t:
        raise CL.CloudError("Kein Cloud-Token hinterlegt")
    return CL.AnycubicCloud(t, debug_file=JOBS / "cloud_debug.log")


@app.get("/api/cloud/status")
def cloud_status():
    if not _token():
        return {"configured": False}
    try:
        c = _cloud()
        user = c.user()
        printers = c.printers()
        for p in printers:
            try:
                p["ace"] = c.printer_ace(p["id"])
            except Exception:
                p["ace"] = []
        return {"configured": True, "mode": c.mode, "user": user, "printers": printers}
    except Exception as e:
        return {"configured": True, "error": str(e)}


class TokenReq(BaseModel):
    token: str | None = None
    auto: bool = False


@app.post("/api/cloud/token")
def cloud_token(req: TokenReq):
    tok = CL.find_slicer_token() if req.auto else (req.token or "").strip()
    if not tok:
        raise HTTPException(400, "Kein Token in den Logs von Anycubic Slicer Next gefunden. "
                                 "Bitte den Web-Token aus dem Browser einfügen (Anleitung im Dialog).")
    try:
        c = CL.AnycubicCloud(tok, debug_file=JOBS / "cloud_debug.log")
        user = c.user()
    except Exception as e:
        raise HTTPException(400, f"Token funktioniert nicht: {e}")
    TOKEN_FILE.write_text(json.dumps({"token": tok, "mode": c.mode}), encoding="utf-8")
    return {"ok": True, "mode": c.mode, "user": user}


@app.delete("/api/cloud/token")
def cloud_token_delete():
    TOKEN_FILE.unlink(missing_ok=True)
    return {"ok": True}


class SendReq(BaseModel):
    printer_id: int
    ace_slot: int | None = None
    bed_clear: bool = False
    timelapse: bool = False


@app.post("/api/jobs/{job_id}/send")
def send(job_id: str, req: SendReq):
    d = job_dir(job_id)
    _require_safe(d)
    if not req.bed_clear:
        raise HTTPException(400, "Bitte bestätigen, dass das Druckbett frei ist.")
    steps = []
    # Vorab-Pruefungen: bei Eingabefehlern keine automatische Uebergabe
    try:
        c = _cloud()
        printer = next((p for p in c.printers() if int(p["id"]) == req.printer_id), None)
        ace = c.printer_ace(req.printer_id) if printer else []
    except Exception as e:
        traceback.print_exc()
        return {"ok": False, "error": str(e), "fallback": _handoff(d), "steps": steps}
    if not printer:
        raise HTTPException(400, "Drucker nicht im Konto gefunden")
    if not printer["online"]:
        raise HTTPException(400, f"{printer['name']} ist offline")
    if printer["printing"]:
        raise HTTPException(400, f"{printer['name']} druckt gerade")
    if ace and req.ace_slot is None:
        raise HTTPException(400, "Der Drucker hat eine ACE: bitte einen Slot auswählen")
    try:
        name = _nice_name(d)
        fid = c.upload(d / "result.gcode", name, log=steps.append)
        steps.append("Hochgeladen")
        gid = c.wait_for_gcode(fid, log=lambda m: None)
        info = c.gcode_info(gid)
        slot = next((s for s in ace if s["index"] == req.ace_slot), None) if ace else None
        msg = c.start_print(req.printer_id, info["file_id"] or fid,
                            ace_slot=req.ace_slot if ace else None, materials=info["materials"],
                            slot_color=slot["color"] if slot else None, timelapse=req.timelapse)
        steps.append("Druckauftrag gesendet")
        return {"ok": True, "printer": printer["name"], "file": name, "msgid": msg, "steps": steps}
    except Exception as e:
        traceback.print_exc()
        ho = _handoff(d)
        return {"ok": False, "error": str(e), "fallback": ho, "steps": steps}


@app.get("/api/cloud/printer/{printer_id}/job")
def printer_job(printer_id: int):
    try:
        c = _cloud()
        p = next((p for p in c.printers() if int(p["id"]) == printer_id), None)
        return {"printer": p, "job": c.current_job(printer_id)}
    except Exception as e:
        return {"error": str(e)}


if __name__ == "__main__":
    import webbrowser
    url = f"http://localhost:{cfg['port']}"
    print(f"KI-Slicer läuft auf {url}")
    try:
        webbrowser.open(url)
    except Exception:
        pass
    uvicorn.run(app, host="127.0.0.1", port=cfg["port"])
