"""Local orthographic drafts. GLB coordinates are X right, Y up, Z toward front."""
from .base import EngineAdapter
from ..core.artifact import safe
from ..core.references import VIEWS

SIZE = 96


def dependencies():
    try:
        import numpy as np
        import trimesh
        from PIL import Image
        from skimage.measure import marching_cubes
    except ImportError as exc:
        raise ValueError('请安装参考图组件 pip install "fdm-workbench[reference]"') from exc
    return np, trimesh, Image, marching_cubes


def check_views(views):
    if (not isinstance(views, list) or not views or any(v not in VIEWS for v in views)
            or len(set(views)) != len(views)):
        raise ValueError('请选择不重复的参考方向')
    return views


def masks(folder, views):
    np, _, Image, _ = dependencies()
    result = {}
    size = None
    for view in check_views(views):
        with Image.open(safe(folder, f'original/{view}.png')) as im:
            if (im.format != 'PNG' or 'A' not in im.getbands() or im.size[0] != im.size[1]
                    or not 64 <= im.width <= 2048 or size not in (None, im.size)):
                raise ValueError('需要同尺寸的正方形透明 PNG，边长 64–2048 像素')
            size = im.size
            mask = np.asarray(im.getchannel('A').resize((SIZE, SIZE), Image.Resampling.BOX)) >= 128
            if mask.sum() < 16 or mask.all():
                raise ValueError('透明通道需要同时包含主体和背景：' + view)
            result[view] = mask
    return result


def save_mesh(path, vertices, faces):
    _, trimesh, _, _ = dependencies()
    mesh = trimesh.Trimesh(vertices, faces, process=False)
    path.write_bytes(trimesh.exchange.gltf.export_glb(mesh, include_normals=False))


class SilhouetteAdapter(EngineAdapter):
    @staticmethod
    def validate_stage(options):
        if 'kind' in options and (options.get('depends_on') != [] or options.get('inputs')
                or options.get('outputs') != [{'path': 'source.glb', 'role': 'source-mesh',
                                                'format': 'glb', 'units': 'unitless'}]):
            raise ValueError('Silhouette generation requires a standalone source.glb output')
        views = check_views(options.get('views'))
        if options.get('operation') == 'extrude':
            depth = options.get('depth')
            if 'front' not in views or type(depth) not in (int, float) or not .05 <= depth <= 1:
                raise ValueError('单图拉伸需要正面图，厚度为画幅的 5%–100%')
        elif options.get('operation') == 'hull':
            if not ({'front', 'back'} & set(views) and {'left', 'right'} & set(views)):
                raise ValueError('轮廓求交至少需要一个正背方向和一个侧面方向')
        else:
            raise ValueError('Unknown silhouette operation')

    def execute(self, context):
        c = context.options
        self.validate_stage(c)
        refs = masks(context.run / 'inputs', c['views'])
        np, _, _, marching_cubes = dependencies()
        volume = np.ones((SIZE, SIZE, SIZE), dtype=bool)
        # Each mask is in image row/column order. Flip rows to get increasing Y.
        if c['operation'] == 'extrude':
            volume &= refs['front'][::-1].T[:, :, None]
            depth = round(SIZE*c['depth'])
            start = (SIZE-depth)//2
            volume[:, :, :start] = False
            volume[:, :, start+depth:] = False
        else:
            for name, mask in refs.items():
                pixels = mask[::-1]
                if name in ('back', 'right'):
                    pixels = pixels[:, ::-1]
                volume &= pixels.T[:, :, None] if name in ('front', 'back') else pixels[None, :, :]
        if not volume.any():
            raise ValueError('轮廓无交集，请检查视图方向、缩放和对齐')
        vertices, faces, _, _ = marching_cubes(np.pad(volume, 1), .5, gradient_direction='ascent',
                                               allow_degenerate=False)
        save_mesh(context.run / context.stage / 'source.glb', (vertices-.5)/SIZE-.5, faces)
