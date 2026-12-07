"""Ersatz fuer orca-slicer im Test: gleicher Aufruf, Ausgabe vom mini_slicer."""
import json, sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import trimesh
from tests.mini_slicer import slice_mesh
a = sys.argv[1:]
out = a[a.index('--outputdir') + 1]
settings = a[a.index('--load-settings') + 1].split(';')
proc = json.load(open(settings[1]))
assert proc['enable_arc_fitting'] == '0'
mesh = trimesh.load(a[-1], force='mesh')
lines = slice_mesh(mesh, float(proc['layer_height']))
lines.insert(1, '; estimated printing time (normal mode) = 42m 10s')
lines.insert(2, '; filament used [g] = 12.34')
open(os.path.join(out, 'plate_1.gcode'), 'w').write('\n'.join(lines))
print('fake orca ok')
