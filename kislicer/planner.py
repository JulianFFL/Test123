"""Claude waehlt die Druckeinstellungen passend zum Ziel des Nutzers."""
from __future__ import annotations

import json
import math
import os

from . import gcode as G

PATTERNS = ["grid", "gyroid", "cubic", "adaptivecubic", "crosshatch", "3dhoneycomb",
            "lightning", "line", "honeycomb", "supportcubic"]

PLAN_TOOL = {
    "name": "set_print_plan",
    "description": "Legt die Slicer-Einstellungen und den nicht-planaren Modus fuer diesen Druck fest.",
    "input_schema": {
        "type": "object",
        "properties": {
            "layer_height": {"type": "number", "minimum": 0.08, "maximum": 0.28},
            "wall_loops": {"type": "integer", "minimum": 1, "maximum": 8},
            "top_shell_layers": {"type": "integer", "minimum": 2, "maximum": 12},
            "bottom_shell_layers": {"type": "integer", "minimum": 2, "maximum": 10},
            "sparse_infill_density": {"type": "integer", "minimum": 0, "maximum": 100, "description": "Prozent"},
            "sparse_infill_pattern": {"type": "string", "enum": PATTERNS},
            "outer_wall_speed": {"type": "number", "minimum": 20, "maximum": 300, "description": "mm/s"},
            "wall_generator": {"type": "string", "enum": ["classic", "arachne"]},
            "seam_position": {"type": "string", "enum": ["aligned", "nearest", "back", "random"]},
            "ironing_type": {"type": "string", "enum": ["no ironing", "top", "topmost"]},
            "brim_type": {"type": "string", "enum": ["auto_brim", "no_brim", "outer_only"]},
            "enable_support": {"type": "boolean"},
            "support_type": {"type": "string", "enum": ["tree(auto)", "normal(auto)"]},
            "extra_perimeters_on_overhangs": {"type": "boolean"},
            "overhang_reverse": {"type": "boolean"},
            "nonplanar_mode": {"type": "string", "enum": ["none", "smooth_top", "conical"]},
            "cone_angle": {"type": "number", "minimum": 0, "maximum": 35},
            "cone_direction": {"type": "string", "enum": ["outward", "inward"]},
            "explanation": {"type": "string", "description": "Kurze Begruendung auf Deutsch, locker formuliert, max. 6 Saetze"},
            "warnings": {"type": "string", "description": "Hinweise/Risiken auf Deutsch, leer wenn keine"},
        },
        "required": ["layer_height", "wall_loops", "top_shell_layers", "bottom_shell_layers",
                     "sparse_infill_density", "sparse_infill_pattern", "outer_wall_speed",
                     "enable_support", "nonplanar_mode", "explanation"],
    },
}

SYSTEM = """Du bist ein erfahrener FDM-3D-Druck-Experte und stellst OrcaSlicer fuer einen
bestimmten Druck ein. Der Nutzer beschreibt in eigenen Worten, worauf es ankommt (z.B.
"muss sehr stabil sein", "soll schick aussehen", "schnell", "ohne Support").
Du bekommst Drucker, Filament, die Standardwerte des Profils und eine Geometrie-Analyse.

Nicht-planare Modi (nur einer pro Druck):
- smooth_top: Oberseiten-Linien folgen der echten Modellform -> keine Treppenstufen auf
  gewoelbten/schraegen Oberseiten (wirkt bei flachen Neigungen bis ca. 30-40 Grad). Gut fuer
  Optik bei Kuppeln, Griffen, abgerundeten Deckeln. Kein Einfluss auf Festigkeit.
  Bei rein flachen Oberseiten sinnlos.
- conical: Das Teil wird in Kegelschichten gedruckt. Dadurch werden Ueberhaenge um den
  Kegelwinkel entschaerft (Beispiel: 60-Grad-Ueberhang wird mit 18 Grad Kegel zu 42 Grad
  -> ohne Support druckbar). "outward" fuer Ueberhaenge, die nach aussen ragen (Pilz, Trichter,
  Kragen), "inward" fuer Ueberhaenge nach innen. Der Winkel ist durch den Druckkopf begrenzt
  (max_kegelwinkel). Nachteile: langsamer (Z-Achse begrenzt), Haftung am Bett etwas
  schlechter, Oberseiten werden leicht kegelfoermig, funktioniert am besten bei etwa
  rotationssymmetrischen Teilen. Nur waehlen, wenn steile Ueberhaenge vorhanden sind und kein
  Support gewuenscht ist.
- none: normales planares Drucken.

Regeln:
- Stabilitaet: mehr Waende (3-6) bringen mehr als viel Infill; gyroid/cubic 20-40 %.
  Langsamere Aussenwand und etwas hoehere Schichthoehe verbessern die Schichthaftung.
- Optik: kleinere Schichthoehe (0.12-0.16), langsamere Aussenwand, seam aligned/back,
  ggf. ironing "top" fuer flache Oberseiten.
- Wenn der Nutzer keinen Support will: enable_support false und Ueberhaenge ueber
  extra_perimeters_on_overhangs, overhang_reverse und ggf. conical loesen.
- Bleib bei den Grenzen des Druckers und Filaments (z.B. TPU langsam).
- Antworte ausschliesslich ueber das Werkzeug set_print_plan."""


def _context(goal, printer, filament_label, base_process, analysis) -> dict:
    keys = ["layer_height", "wall_loops", "top_shell_layers", "bottom_shell_layers", "sparse_infill_density",
            "sparse_infill_pattern", "outer_wall_speed", "inner_wall_speed", "sparse_infill_speed",
            "wall_generator", "seam_position", "ironing_type", "brim_type", "enable_support", "support_type",
            "extra_perimeters_on_overhangs", "overhang_reverse", "support_threshold_angle"]
    ctx = {
        "ziel_des_nutzers": goal,
        "drucker": {k: printer[k] for k in ("name", "kinematik", "bed", "max_z_speed")},
        "max_kegelwinkel_grad": round(G.max_cone_angle(printer["head_profile"]), 1),
        "hinweis_kegel": ("Konisches Slicing lohnt sich erst ab etwa 10 Grad Kegelwinkel. Liegt "
                          "max_kegelwinkel_grad darunter, kein conical waehlen, sondern Ueberhaenge "
                          "mit Support oder Ueberhang-Einstellungen loesen und das in explanation erklaeren."),
        "filament": filament_label,
        "profil_standardwerte": {k: base_process.get(k) for k in keys},
        "geometrie": analysis,
    }
    return ctx


def plan_with_claude(goal: str, printer: dict, filament_label: str, base_process: dict,
                     analysis: dict, model: str) -> dict:
    import anthropic

    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("Kein API-Key hinterlegt.")
    ctx = _context(goal, printer, filament_label, base_process, analysis)
    client = anthropic.Anthropic(api_key=key)
    msg = client.messages.create(
        model=model,
        max_tokens=1500,
        system=SYSTEM,
        tools=[PLAN_TOOL],
        tool_choice={"type": "tool", "name": "set_print_plan"},
        messages=[{"role": "user", "content": json.dumps(ctx, ensure_ascii=False, indent=1)}],
    )
    for block in msg.content:
        if block.type == "tool_use":
            plan = dict(block.input)
            plan["_quelle"] = "claude-api"
            return plan
    raise RuntimeError("Claude hat keinen Plan geliefert")


# --------------------------------------------------------------------------- Claude Code (Abo)
def find_claude_code() -> str | None:
    """Sucht die Claude-Code-CLI (laeuft mit dem Pro/Max-Abo, wenn dort angemeldet)."""
    import shutil
    from pathlib import Path
    p = shutil.which("claude")
    if p:
        return p
    home = Path.home()
    cands = [home / ".local" / "bin" / "claude.exe", home / ".local" / "bin" / "claude"]
    if os.environ.get("APPDATA"):
        cands.append(Path(os.environ["APPDATA"]) / "npm" / "claude.cmd")
    if os.environ.get("LOCALAPPDATA"):   # winget-Installation
        cands.append(Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "WinGet" / "Links" / "claude.exe")
        cands += sorted(Path(os.environ["LOCALAPPDATA"]).glob("Microsoft/WinGet/Packages/Anthropic.ClaudeCode*/claude.exe"))
    for c in cands:
        if c.is_file():
            return str(c)
    return None


def ask_claude_code(prompt: str, schema: dict, model: str = "sonnet", timeout: int = 240) -> dict:
    """Fragt Claude Code (Abo) und erzwingt ein JSON-Objekt nach Schema."""
    import subprocess
    import tempfile

    exe = find_claude_code()
    if not exe:
        raise RuntimeError("Claude Code ist auf diesem PC nicht installiert.")
    args = [exe, "-p", "--output-format", "json", "--json-schema", json.dumps(schema, separators=(",", ":")),
            "--permission-mode", "dontAsk", "--model", model]
    env = dict(os.environ)
    # Sonst wuerde Claude Code den API-Key statt des Abos benutzen
    for k in ("ANTHROPIC_API_KEY", "_KISLICER_KEY_FROM_SETTINGS"):
        env.pop(k, None)
    flags = 0x08000000 if os.name == "nt" else 0          # kein Konsolenfenster
    with tempfile.TemporaryDirectory() as cwd:             # leerer Ordner: keine fremden Projekt-Hooks
        r = subprocess.run(args, input=prompt, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", cwd=cwd, env=env, timeout=timeout, creationflags=flags)
    out = None
    try:
        out = json.loads(r.stdout)
    except ValueError:
        pass
    if not isinstance(out, dict):
        msg = (r.stderr or r.stdout or "").strip().splitlines()[-3:]
        raise RuntimeError("Claude Code antwortet nicht: " + " ".join(msg)[:300])
    if out.get("is_error") or out.get("subtype", "success") != "success":
        res = str(out.get("result") or out.get("subtype"))
        if any(w in res.lower() for w in ("login", "log in", "auth", "/login", "credential")):
            raise RuntimeError("Claude Code ist nicht angemeldet. In den Einstellungen auf „Anmelden“ klicken.")
        raise RuntimeError("Claude Code: " + res[:300])
    data = out.get("structured_output")
    if not isinstance(data, dict):
        txt = str(out.get("result", ""))
        a, b = txt.find("{"), txt.rfind("}")
        if a < 0 or b <= a:
            raise RuntimeError("Claude Code hat kein Ergebnis geliefert")
        data = json.loads(txt[a:b + 1])
    return data


def ask_claude_api(system: str, user: str, schema: dict, model: str, name: str = "antwort") -> dict:
    import anthropic

    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("Kein API-Key hinterlegt.")
    client = anthropic.Anthropic(api_key=key)
    tool = {"name": name, "description": "Ergebnis zurueckgeben", "input_schema": schema}
    msg = client.messages.create(model=model, max_tokens=2000, system=system, tools=[tool],
                                 tool_choice={"type": "tool", "name": name},
                                 messages=[{"role": "user", "content": user}])
    for block in msg.content:
        if block.type == "tool_use":
            return dict(block.input)
    raise RuntimeError("Claude hat kein Ergebnis geliefert")


def plan_with_claude_code(goal: str, printer: dict, filament_label: str, base_process: dict,
                          analysis: dict, model: str = "sonnet", timeout: int = 240) -> dict:
    ctx = _context(goal, printer, filament_label, base_process, analysis)
    prompt = (SYSTEM.replace("Antworte ausschliesslich ueber das Werkzeug set_print_plan.",
                             "Antworte ausschliesslich mit dem geforderten JSON-Objekt.")
              + "\n\nNutze keine Werkzeuge. Hier sind die Daten zum Druck:\n"
              + json.dumps(ctx, ensure_ascii=False, indent=1))
    plan = ask_claude_code(prompt, PLAN_TOOL["input_schema"], model, timeout)
    plan["_quelle"] = "claude-code"
    return plan


# --------------------------------------------------------------------------- KI-Pruefung nach dem Slicen
REVIEW_SYSTEM = """Du bist ein erfahrener FDM-3D-Druck-Experte und pruefst einen fertig
geslicten G-Code, BEVOR er gedruckt wird. Du bekommst den Wunsch des Nutzers, den Plan,
das Filament, die Ergebnisse der Sicherheitspruefung, Kennzahlen aus dem G-Code und
Befunde einfacher Regeln.

Deine Aufgabe: Probleme finden, die den Druck sichtbar verschlechtern oder scheitern
lassen, und sie mit Einstellungen beheben. Typische Fehler, auf die du achten musst:
- Pausen (G4) mitten im Druck oder viele Leerfahrten weg vom Teil und zurueck: Die heisse
  Duese laeuft nach -> Faeden, Haarknaeuel, Pickel. Besonders PETG, TPU, ABS/ASA.
  Echter Fall: 145 Pausen mit je 90 mm Fahrt weg vom Teil haben ein Haarknaeuel erzeugt.
- Sehr viele Leerfahrten ueber 30 mm zwischen getrennten Inseln (z.B. mehrere Spitzen)
  mit PETG: Rueckzug etwas erhoehen, Duese abwischen, Waende umfahren.
- Kleine Schichten (Spitzen) deutlich unter der Mindest-Schichtzeit: Kunststoff wird nicht
  kalt, Spitzen werden rau/verlaufen. Mindest-Tempo senken, Luefter hoch.
- Oberseiten/Aussenwand fuer das Filament zu schnell.
- Ueberhaenge ohne Support, die laut Plan problematisch sind.
- Widersprueche zwischen Wunsch des Nutzers und Plan.

Regeln:
- Nur echte Probleme melden. Wenn alles passt: probleme leer, fix leer, neu_slicen false.
- fix enthaelt NUR Einstellungen, die geaendert werden sollen, mit dem neuen Wert.
- Keine riskanten Aenderungen: Temperatur hoechstens um 10-15 Grad, Rueckzug bei
  Direktantrieb hoechstens ca. 2 mm.
- Wenn ein Problem nicht ueber Einstellungen loesbar ist, melde es trotzdem und erklaere,
  was der Nutzer tun kann (z.B. Filament trocknen, Teil drehen).
- Alles auf Deutsch, locker und kurz, ohne Fachchinesisch."""


def review_schema() -> dict:
    from . import quality as Q
    return {
        "type": "object",
        "properties": {
            "zusammenfassung": {"type": "string", "description": "1-2 Saetze Fazit"},
            "probleme": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "titel": {"type": "string"},
                    "schwere": {"type": "string", "enum": ["info", "warn", "problem"]},
                    "erklaerung": {"type": "string"},
                },
                "required": ["titel", "schwere", "erklaerung"],
            }},
            "fix": Q.fix_schema(),
            "neu_slicen": {"type": "boolean"},
        },
        "required": ["zusammenfassung", "probleme", "fix", "neu_slicen"],
    }


def review_with_ai(backend: str, ctx: dict, model: str) -> dict:
    data = json.dumps(ctx, ensure_ascii=False, indent=1)
    if backend == "claude_code":
        prompt = (REVIEW_SYSTEM + "\n\nAntworte ausschliesslich mit dem geforderten JSON-Objekt. "
                  "Nutze keine Werkzeuge.\n\nDaten:\n" + data)
        r = ask_claude_code(prompt, review_schema(), timeout=240)
        r["_quelle"] = "claude-code"
    else:
        r = ask_claude_api(REVIEW_SYSTEM, data, review_schema(), model, "pruefung")
        r["_quelle"] = "claude-api"
    return r


# Woerter, auf die die Regeln (ohne KI) reagieren
STICHWOERTER = {
    "stabil": ("stabil", "fest", "stark", "belast", "robust"),
    "schick": ("schön", "schoen", "schick", "optik", "glatt", "sauber"),
    "schnell": ("schnell", "fix", "eilig"),
    "ohne support": ("ohne support", "kein support", "ohne stütz", "überhang", "ueberhang"),
}


def plan_fallback(goal: str, analysis: dict, printer: dict) -> dict:
    """Einfache Regeln, falls kein API-Key da ist."""
    g = goal.lower()
    plan = {"layer_height": 0.2, "wall_loops": 2, "top_shell_layers": 5, "bottom_shell_layers": 3,
            "sparse_infill_density": 15, "sparse_infill_pattern": "crosshatch", "outer_wall_speed": 200,
            "enable_support": False, "nonplanar_mode": "none", "_quelle": "regeln"}
    why = []
    found = []

    def hit(words):
        m = [w for w in words if w in g]
        found.extend(m)
        return bool(m)

    if hit(STICHWOERTER["stabil"]):
        plan.update(wall_loops=5, sparse_infill_density=35, sparse_infill_pattern="gyroid",
                    outer_wall_speed=120, top_shell_layers=6, bottom_shell_layers=5)
        why.append("Für Stabilität: 5 Wände, 35 % Gyroid, langsamere Außenwand.")
    if hit(STICHWOERTER["schick"]):
        plan.update(layer_height=0.12, outer_wall_speed=80, seam_position="back")
        why.append("Für die Optik: 0,12 mm Schichten, langsame Außenwand, Naht hinten.")
        if analysis["gewoelbte_oberseiten_mm2"] > 0.15 * analysis["oberflaeche_gesamt_mm2"]:
            plan["nonplanar_mode"] = "smooth_top"
            why.append("Gewölbte Oberseiten werden nicht-planar geglättet.")
    if hit(STICHWOERTER["schnell"]):
        plan.update(layer_height=0.28, sparse_infill_density=10, outer_wall_speed=250)
        why.append("Für Tempo: 0,28 mm Schichten und wenig Füllung.")
    if hit(STICHWOERTER["ohne support"]):
        plan.update(enable_support=False, extra_perimeters_on_overhangs=True, overhang_reverse=True)
        steep_out = analysis["steile_ueberhaenge_nach_aussen_mm2"]
        steep_in = analysis["steile_ueberhaenge_nach_innen_mm2"]
        max_cone = G.max_cone_angle(printer["head_profile"])
        if steep_out + steep_in > 50 and max_cone < 10:
            why.append("Steile Überhänge: Support bleibt wie gewünscht aus, steile Stellen können aber "
                       "durchhängen. Wenn sie sauber werden sollen, Support einschalten.")
        elif steep_out + steep_in > 50:
            plan.update(nonplanar_mode="conical", cone_angle=math.floor(G.max_cone_angle(printer["head_profile"]) * 2) / 2,
                        cone_direction="outward" if steep_out >= steep_in else "inward")
            why.append("Steile Überhänge: konisches Slicing statt Support.")
    plan["explanation"] = " ".join(why) or "Kein Stichwort erkannt, deshalb Standardeinstellungen."
    plan["_stichwoerter"] = found
    plan["_bekannte_stichwoerter"] = {k: list(v) for k, v in STICHWOERTER.items()}
    plan["warnings"] = ""
    return plan


def plan_to_overrides(plan: dict) -> dict:
    o = {}

    def b(v):
        return "1" if v else "0"

    for k in ("wall_loops", "top_shell_layers", "bottom_shell_layers"):
        if k in plan:
            o[k] = str(int(plan[k]))
    if "layer_height" in plan:
        o["layer_height"] = f"{float(plan['layer_height']):.2f}"
    if "sparse_infill_density" in plan:
        o["sparse_infill_density"] = f"{int(plan['sparse_infill_density'])}%"
    if "outer_wall_speed" in plan:
        o["outer_wall_speed"] = str(int(plan["outer_wall_speed"]))
    for k in ("sparse_infill_pattern", "wall_generator", "seam_position", "ironing_type", "brim_type", "support_type"):
        if plan.get(k):
            o[k] = plan[k]
    for k in ("enable_support", "extra_perimeters_on_overhangs", "overhang_reverse"):
        if k in plan:
            o[k] = b(plan[k])
    if plan.get("nonplanar_mode") == "conical":
        o["enable_support"] = "0"
    if plan.get("_fix"):
        from . import quality as Q
        pf, _, _ = Q.split_fix(plan["_fix"])
        o.update(pf)
    return o
