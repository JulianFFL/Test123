import sys, math, numpy as np, trimesh
sys.path.insert(0, '.')
from tests.mini_slicer import slice_mesh
from kislicer import gcode as G

# Trichter: unten r=8, oben r=25 auf 10 mm Hoehe (ca. 60 Grad Ueberhang nach aussen) + Fuss
frustum = trimesh.creation.cone(radius=25, height=40, sections=96)
frustum.apply_transform(trimesh.transformations.rotation_matrix(math.pi, [1, 0, 0]))  # Spitze nach unten
frustum.apply_translation([0, 0, 40])
cut = trimesh.creation.box(extents=[80, 80, 10]).apply_translation([0, 0, 25.5])
part = frustum.intersection(cut)
part.apply_translation([0, 0, -part.bounds[0][2]])
print('part', part.bounds.round(2), part.is_watertight)

angle, direction = float(sys.argv[1]) if len(sys.argv)>1 else 20.0, 'outward'
center = part.bounds[:, :2].mean(axis=0)
fine = part.subdivide_to_size(1.0)
v, o = G.cone_forward(np.asarray(fine.vertices), angle, direction, center)
tmesh = trimesh.Trimesh(v, fine.faces)
lines = slice_mesh(tmesh, 0.2, offset=(125, 125))
off = G.gcode_xy_offset(lines, tmesh.bounds)
out, st = G.conical_back(lines, G.ConeParams(angle, direction, tuple(center), o), off, 0.2)
print('offset', np.round(off, 2), st.as_dict())

# Pruefen: liegen die Extrusionspunkte im Originalteil?
pts = []
x = y = z = 0; started = False
for ln in out:
    if ln.startswith(';LAYER_CHANGE'): started = True
    c = ln.split(';')[0]
    if not c.startswith('G1'): continue
    p = dict((k, float(v)) for k, v in G._PARAM.findall(c))
    x, y, z = p.get('X', x), p.get('Y', y), p.get('Z', z)
    if started and p.get('E', 0) > 0: pts.append((x - off[0], y - off[1], z - 0.1))
pts = np.array(pts)
sd = trimesh.proximity.signed_distance(part, pts[np.random.default_rng(1).choice(len(pts), 2000, replace=False)])
print('points inside part (signed dist >= -0.35): %.3f' % (sd >= -0.35).mean(), ' min sd %.2f' % sd.min())
head = [(1.5, 1.0), (8, 4.0), (20, 8.0)]
print('max safe angle for head', round(G.max_cone_angle(head), 1))
print('collisions conical (hits, worst, ex):', G.check_collisions(out, head))
print('collisions planar transformed-space:', G.check_collisions(slice_mesh(part, 0.2, offset=(125,125)), head))
open('/tmp/cone_out.gcode', 'w').write('\n'.join(out))

# Regression: Vorschuebe muessen unveraendert bleiben (Bug in 1.3.3: F18000 -> F18)
import re as _re
fin = sorted(set(_re.findall(r" F(\d+)", "\n".join(lines))))
fout = sorted(set(_re.findall(r" F(\d+)", "\n".join(out))))
assert set(fout) <= set(fin), (fin, fout)
print("feedrates preserved:", fin == fout or set(fout) <= set(fin))
