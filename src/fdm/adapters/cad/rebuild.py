"""Standalone CadQuery source. Run in a fresh folder with parameters.json."""
import json
from pathlib import Path


def build(p, output):
    import cadquery as cq
    a, b = p['bore_a']/2, p['bore_b']/2
    w, z1 = p['wall'], p['depth_a']
    z2 = z1 + p['transition']
    h = z2 + p['depth_b']
    section = [(a, 0), (a, z1), (b, z2), (b, h),
               (b+w, h), (b+w, z2), (a+w, z1), (a+w, 0)]
    body = cq.Workplane('XZ').polyline(section).close().revolve()
    if not body.val().isValid() or len(body.solids().vals()) != 1:
        raise ValueError('Expected one valid CAD solid')
    body.val().exportStep(str(output / 'model.step'))
    body.val().exportStl(str(output / 'model.stl'), tolerance=.01, angularTolerance=.025, relative=False)
    cq.Assembly(body).export(str(output / 'preview.glb'))


if __name__ == '__main__':
    folder = Path(__file__).resolve().parent
    if any((folder / name).exists() for name in ('model.step', 'model.stl', 'preview.glb')):
        raise SystemExit('Rebuild in a fresh folder to preserve prior evidence')
    build(json.loads((folder / 'parameters.json').read_text(encoding='utf-8'))['parameters'], folder)
