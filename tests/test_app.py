import sys, math, json, types, trimesh, numpy as np
sys.path.insert(0, '.')
from fastapi.testclient import TestClient
import app as A
A.cfg["orca_path"] = sys.executable + "|tests/fake_orca.py"

c = TestClient(A.app)
info = c.get('/api/info').json(); print('info', info['orca'], list(info['printers']), info['printers']['kobra_s1']['max_cone_angle'])

# Pilz/Trichter-Modell + Kuppel
cone = trimesh.creation.cone(radius=22, height=14, sections=96)
cone.apply_transform(trimesh.transformations.rotation_matrix(math.pi, [1, 0, 0])); cone.apply_translation([0, 0, 14])
part = cone.intersection(trimesh.creation.box(extents=[80, 80, 12]).apply_translation([0, 0, 8.5]))
part.apply_translation([0, 0, -part.bounds[0][2]])
stl = part.export(file_type='stl')
up = c.post('/api/upload', files={'file': ('trichter.stl', stl)}).json()
print('analysis', {k: up['analysis'][k] for k in ('groesse_mm', 'max_ueberhang_grad', 'steile_ueberhaenge_nach_aussen_mm2')})
job = up['job_id']

plan = c.post('/api/plan', json=dict(job_id=job, printer='kobra_s1', filament='Anycubic PLA', goal='ohne Support, saubere Überhänge')).json()
print('fallback plan', plan['nonplanar_mode'], plan.get('cone_angle'), plan.get('cone_direction'), '|', plan['explanation'])

r = c.post('/api/slice', json=dict(job_id=job, printer='kobra_s1', filament='Anycubic PLA', plan=plan))
r = r.json(); print('slice', {k: r.get(k) for k in ('mode', 'cone_angle', 'collisions', 'warnings', 'orca_estimate', 'filament_g', 'seconds')}, 'segs', r['preview']['total'])
g = c.get(r['download']); print('download', g.status_code, len(g.content), g.headers.get('content-disposition'))

# Kuppel mit smooth_top
sph = trimesh.creation.icosphere(subdivisions=4, radius=25).apply_translation([0, 0, -10])
dome = sph.intersection(trimesh.creation.box(extents=[60, 60, 20]).apply_translation([0, 0, 10]))
up2 = c.post('/api/upload', files={'file': ('kuppel.stl', dome.export(file_type='stl'))}).json()
p2 = c.post('/api/plan', json=dict(job_id=up2['job_id'], printer='kobra3_v2', filament='Anycubic PLA', goal='soll schick aussehen')).json()
print('plan2', p2['nonplanar_mode'], p2['layer_height'])
r2 = c.post('/api/slice', json=dict(job_id=up2['job_id'], printer='kobra3_v2', filament='Anycubic PLA', plan=p2)).json()
print('slice2', r2.get('error') or {k: r2.get(k) for k in ('mode', 'collisions', 'warnings', 'seconds')}, r2.get('stats', {}).get('moves_modified'))

# Claude-Aufruf mit Attrappe pruefen
import anthropic, os
os.environ['ANTHROPIC_API_KEY'] = 'test'
class FakeMsgs:
    def create(self, **kw):
        assert kw['tool_choice']['name'] == 'set_print_plan'
        ctx = json.loads(kw['messages'][0]['content']); assert 'geometrie' in ctx and ctx['max_kegelwinkel_grad'] > 0
        blk = types.SimpleNamespace(type='tool_use', input={'layer_height': 0.16, 'wall_loops': 4, 'top_shell_layers': 5, 'bottom_shell_layers': 4,
              'sparse_infill_density': 25, 'sparse_infill_pattern': 'gyroid', 'outer_wall_speed': 90, 'enable_support': False,
              'nonplanar_mode': 'conical', 'cone_angle': 30, 'cone_direction': 'outward', 'explanation': 'Test'})
        return types.SimpleNamespace(content=[blk])
anthropic.Anthropic = lambda api_key: types.SimpleNamespace(messages=FakeMsgs())
p3 = c.post('/api/plan', json=dict(job_id=job, printer='kobra_s1', filament='Anycubic PETG', goal='stabil und ohne support')).json()
print('claude plan', p3['_quelle'], p3['nonplanar_mode'], p3['cone_angle'])
r3 = c.post('/api/slice', json=dict(job_id=job, printer='kobra_s1', filament='Anycubic PETG', plan=p3)).json()
print('slice3', r3.get('error') or {k: r3.get(k) for k in ('cone_angle', 'collisions', 'warnings')})
