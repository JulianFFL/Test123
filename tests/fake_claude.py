#!/usr/bin/env python3
"""Ersatz fuer die claude-CLI im Test: prueft die Argumente und liefert structured_output."""
import json, os, sys
a = sys.argv[1:]
assert "-p" in a and a[a.index("--output-format") + 1] == "json"
assert "ANTHROPIC_API_KEY" not in os.environ, "API-Key darf nicht an Claude Code gehen"
prompt = sys.stdin.read()
if "--json-schema" not in a:
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok"})); sys.exit()
schema = json.loads(a[a.index("--json-schema") + 1])
if "probleme" in schema["properties"]:                 # KI-Pruefung nach dem Slicen
    assert "kennzahlen_gcode" in prompt and "Haarknaeuel" in prompt
    fix = json.loads(os.environ.get("FAKE_REVIEW_FIX", "{}"))
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "",
                      "structured_output": {"zusammenfassung": "Fake-Pruefung.", "neu_slicen": bool(fix), "fix": fix,
                                            "probleme": [{"titel": "Testproblem", "schwere": "warn", "erklaerung": "nur Test"}] if fix else []}}))
    sys.exit()
assert "nonplanar_mode" in schema["properties"]
assert '"geometrie"' in prompt and "Nutze keine Werkzeuge" in prompt
if os.environ.get("FAKE_CLAUDE_LOGGED_OUT"):
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Invalid API key · Please run /login"})); sys.exit(1)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "",
                  "structured_output": {"layer_height": 0.16, "wall_loops": 4, "top_shell_layers": 5, "bottom_shell_layers": 4,
                                        "sparse_infill_density": 25, "sparse_infill_pattern": "gyroid", "outer_wall_speed": 90,
                                        "enable_support": False, "nonplanar_mode": "none", "explanation": "Vom Fake-Claude-Code."}}))
