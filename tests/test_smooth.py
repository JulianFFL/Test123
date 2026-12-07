import sys, math, numpy as np, trimesh
sys.path.insert(0, '.')
from tests.mini_slicer import slice_mesh
from kislicer import gcode as G

sphere = trimesh.creation.icosphere(subdivisions=4, radius=25).apply_translation([0, 0, -10])
box = trimesh.creation.box(extents=[60, 60, 20]).apply_translation([0, 0, 10])
dome = sphere.intersection(box)
print('dome bounds', dome.bounds.round(2), dome.is_watertight)
lines = slice_mesh(dome, 0.2, offset=(125, 125))
off = G.gcode_xy_offset(lines, dome.bounds)
print('offset', np.round(off, 3))
out, st = G.smooth_top(lines, dome, off)
print(st.as_dict())

inter = trimesh.ray.ray_triangle.RayMeshIntersector(dome)
def top_err(gl):
    pts = []; t=''; x=y=z=0
    for ln in gl:
        if ln.startswith(';TYPE:'): t = ln[6:]; continue
        c = ln.split(';')[0]
        if not c.startswith('G1'): continue
        p = dict((k, float(v)) for k, v in G._PARAM.findall(c))
        x, y, z = p.get('X', x), p.get('Y', y), p.get('Z', z)
        if t == 'Top surface' and p.get('E', 0) > 0: pts.append((x, y, z))
    pts = np.array(pts); pts = pts[np.random.default_rng(0).choice(len(pts), min(3000, len(pts)), replace=False)]
    org = pts.copy(); org[:, 0] -= off[0]; org[:, 1] -= off[1]; org[:, 2] = 40
    loc, ir, _ = inter.intersects_location(org, np.tile([0, 0, -1.], (len(org), 1)), multiple_hits=False)
    s = np.full(len(org), np.nan); s[ir] = loc[:, 2]
    e = pts[:, 2] - s
    e = e[~np.isnan(e)]
    return np.abs(e).mean(), np.abs(e).max()
print('planar   top error mean/max', np.round(top_err(lines), 3))
print('smoothed top error mean/max', np.round(top_err(out), 3))
open('/tmp/dome_out.gcode', 'w').write('\n'.join(out))

def errs(gl):
    pts=[];t='';x=y=z=0
    for ln in gl:
        if ln.startswith(';TYPE:'): t=ln[6:]; continue
        c=ln.split(';')[0]
        if not c.startswith('G1'): continue
        p=dict((k,float(v)) for k,v in G._PARAM.findall(c))
        x,y,z=p.get('X',x),p.get('Y',y),p.get('Z',z)
        if t=='Top surface' and p.get('E',0)>0: pts.append((x,y,z))
    pts=np.array(pts)
    org=pts.copy();org[:,0]-=off[0];org[:,1]-=off[1];org[:,2]=40
    loc,ir,_=inter.intersects_location(org,np.tile([0,0,-1.],(len(org),1)),multiple_hits=False)
    s=np.full(len(org),np.nan);s[ir]=loc[:,2]
    return pts[:,2]-s
a=errs(lines); b=errs(out)
m=np.abs(a)<0.12
print('points in normal band', m.mean().round(3))
print('planar   |err| mean %.3f  p95 %.3f' % (np.nanmean(np.abs(a)), np.nanpercentile(np.abs(a),95)))
print('smoothed |err| mean %.3f  p95 %.3f' % (np.nanmean(np.abs(b)), np.nanpercentile(np.abs(b),95)))
