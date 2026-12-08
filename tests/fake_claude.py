#!/usr/bin/env python3
"""Ersatz fuer die claude-CLI im Test: prueft die Argumente und liefert structured_output."""
import json, os, sys
a = sys.argv[1:]
assert "-p" in a and a[a.index("--output-format") + 1] == "json"
assert "ANTHROPIC_API_KEY" not in os.environ, "API-Key darf nicht an Claude Code gehen"
prompt = sys.stdin.read()
if "--json-schema" not in a:
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok"})); sys.exit()
schema = json.loads(a[a.index("--json-schema") + 1]); assert "nonplanar_mode" in schema["properties"]
assert '"geometrie"' in prompt and "Nutze keine Werkzeuge" in prompt
if os.environ.get("FAKE_CLAUDE_LOGGED_OUT"):
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Invalid API key · Please run /login"})); sys.exit(1)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "",
                  "structured_output": {"layer_height": 0.16, "wall_loops": 4, "top_shell_layers": 5, "bottom_shell_layers": 4,
                                        "sparse_infill_density": 25, "sparse_infill_pattern": "gyroid", "outer_wall_speed": 90,
                                        "enable_support": False, "nonplanar_mode": "none", "explanation": "Vom Fake-Claude-Code."}}))
