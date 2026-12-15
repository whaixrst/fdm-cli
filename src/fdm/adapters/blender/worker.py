"""Run inside Blender. Non-destructive inspection + GLB round-trip, not an automatic repair."""
import bpy
import bmesh
import json
import sys
from pathlib import Path
source, output, report = map(Path, sys.argv[sys.argv.index('--')+1:])
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
if source.suffix.lower()=='.glb':
    bpy.ops.import_scene.gltf(filepath=str(source))
elif source.suffix.lower()=='.stl':
    bpy.ops.wm.stl_import(filepath=str(source))
elif source.suffix.lower()=='.obj':
    bpy.ops.wm.obj_import(filepath=str(source))
else:
    raise ValueError('Supported Blender inputs: GLB/STL/OBJ')
rows=[]
for obj in bpy.context.scene.objects:
    if obj.type!='MESH':
        continue
    bm=bmesh.new()
    bm.from_mesh(obj.data)
    rows.append({'object':obj.name,'vertices':len(bm.verts),'faces':len(bm.faces),'non_manifold_edges':sum(not e.is_manifold for e in bm.edges),'boundary_edges':sum(e.is_boundary for e in bm.edges),'dimensions_blender_units':list(obj.dimensions),'materials':[m.name if m else None for m in obj.data.materials]})
    bm.free()
if not rows or not any(x['faces'] for x in rows):
    raise ValueError('No mesh faces')
report.write_text(json.dumps({'objects':rows,'blender_version':bpy.app.version_string,'note':'No repair or scale conversion performed; self intersections and texture fidelity not certified'},indent=2),encoding='utf-8')
if any(x['non_manifold_edges'] for x in rows):
    raise ValueError('Non-manifold edges detected; inspect report and repair in a new run')
if output.suffix.lower()!='.glb':
    raise ValueError('Worker output must be GLB')
bpy.ops.export_scene.gltf(filepath=str(output),export_format='GLB')
