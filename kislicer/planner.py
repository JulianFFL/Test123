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


def plan_with_claude(goal: str, printer: dict, filament_label: str, base_process: dict,
                     analysis: dict, model: str) -> dict:
    import anthropic

    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("Kein ANTHROPIC_API_KEY gesetzt (Datei .env im Projektordner).")
    keys = ["layer_height", "wall_loops", "top_shell_layers", "bottom_shell_layers", "sparse_infill_density",
            "sparse_infill_pattern", "outer_wall_speed", "inner_wall_speed", "sparse_infill_speed",
            "wall_generator", "seam_position", "ironing_type", "brim_type", "enable_support", "support_type",
            "extra_perimeters_on_overhangs", "overhang_reverse", "support_threshold_angle"]
    ctx = {
        "ziel_des_nutzers": goal,
        "drucker": {k: printer[k] for k in ("name", "kinematik", "bed", "max_z_speed")},
        "max_kegelwinkel_grad": round(G.max_cone_angle(printer["head_profile"]), 1),
        "filament": filament_label,
        "profil_standardwerte": {k: base_process.get(k) for k in keys},
        "geometrie": analysis,
    }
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
            plan["_quelle"] = "claude"
            return plan
    raise RuntimeError("Claude hat keinen Plan geliefert")


def plan_fallback(goal: str, analysis: dict, printer: dict) -> dict:
    """Einfache Regeln, falls kein API-Key da ist."""
    g = goal.lower()
    plan = {"layer_height": 0.2, "wall_loops": 2, "top_shell_layers": 5, "bottom_shell_layers": 3,
            "sparse_infill_density": 15, "sparse_infill_pattern": "crosshatch", "outer_wall_speed": 200,
            "enable_support": False, "nonplanar_mode": "none", "_quelle": "regeln"}
    why = []
    if any(w in g for w in ("stabil", "fest", "stark", "belast", "robust")):
        plan.update(wall_loops=5, sparse_infill_density=35, sparse_infill_pattern="gyroid",
                    outer_wall_speed=120, top_shell_layers=6, bottom_shell_layers=5)
        why.append("Für Stabilität: 5 Wände, 35 % Gyroid, langsamere Außenwand.")
    if any(w in g for w in ("schön", "schoen", "schick", "optik", "glatt", "sauber")):
        plan.update(layer_height=0.12, outer_wall_speed=80, seam_position="back")
        why.append("Für die Optik: 0,12 mm Schichten, langsame Außenwand, Naht hinten.")
        if analysis["gewoelbte_oberseiten_mm2"] > 0.15 * analysis["oberflaeche_gesamt_mm2"]:
            plan["nonplanar_mode"] = "smooth_top"
            why.append("Gewölbte Oberseiten werden nicht-planar geglättet.")
    if any(w in g for w in ("schnell", "fix", "eilig")):
        plan.update(layer_height=0.28, sparse_infill_density=10, outer_wall_speed=250)
        why.append("Für Tempo: 0,28 mm Schichten und wenig Füllung.")
    if any(w in g for w in ("ohne support", "kein support", "ohne stütz", "überhang", "ueberhang")):
        plan.update(enable_support=False, extra_perimeters_on_overhangs=True, overhang_reverse=True)
        steep_out = analysis["steile_ueberhaenge_nach_aussen_mm2"]
        steep_in = analysis["steile_ueberhaenge_nach_innen_mm2"]
        if steep_out + steep_in > 50:
            plan.update(nonplanar_mode="conical", cone_angle=math.floor(G.max_cone_angle(printer["head_profile"]) * 2) / 2,
                        cone_direction="outward" if steep_out >= steep_in else "inward")
            why.append("Steile Überhänge: konisches Slicing statt Support.")
    plan["explanation"] = " ".join(why) or "Standardeinstellungen."
    plan["warnings"] = "Ohne API-Key nur einfache Regeln. Für echte KI-Einstellungen ANTHROPIC_API_KEY setzen."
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
    return o
