"""Create controlled geometry GLB fixtures with the real Blender runtime."""
import sys
from pathlib import Path

import bpy


def build(kind, output):
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    material = bpy.data.materials.new(name='Test_Color')
    material.diffuse_color = (0.75, 0.3, 0.25, 1.0)
    if kind == 'sheet':
        bpy.ops.mesh.primitive_plane_add(size=1.0)
        obj = bpy.context.object
        obj.name = 'Sheet'
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.subdivide(number_cuts=1)
        bpy.ops.object.mode_set(mode='OBJECT')
        obj.data.materials.append(material)
    elif kind == 'multi':
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
        first = bpy.context.object
        first.name = 'Parts'
        first.data.materials.append(material)
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(3.0, 0, 0))
        second = bpy.context.object
        second.data.materials.append(material)
        bpy.ops.object.select_all(action='DESELECT')
        first.select_set(True)
        second.select_set(True)
        bpy.context.view_layer.objects.active = first
        bpy.ops.object.join()
        bpy.context.object.name = 'Parts'
    else:
        raise ValueError('Unknown geometry fixture')
    bpy.ops.export_scene.gltf(filepath=str(output), export_format='GLB')


if __name__ == '__main__':
    args = sys.argv[sys.argv.index('--') + 1:]
    build(args[0], Path(args[1]))
