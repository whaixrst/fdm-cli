"""Explicit millimetre requirements for a coaxial, two-socket reducer."""
import json
import math
import re
from importlib.util import find_spec

from . import common as C
from .runtime import load_run

SCHEMA = 'fdm.cad.reducer.v1'
FIELDS = {'A端内径': 'bore_a', 'B端内径': 'bore_b', 'A端插深': 'depth_a',
          'B端插深': 'depth_b', '过渡高度': 'transition', '壁厚': 'wall'}
FIELD = re.compile(r'(A端内径|B端内径|A端插深|B端插深|过渡高度|壁厚)\s*(?:调整为|改为|设为|为|[:：=])?\s*'
                   r'(\d+(?:\.\d{1,3})?)\s*(?:mm|毫米)', re.I)


def available():
    return find_spec('cadquery') is not None


def validate(values):
    if not isinstance(values, dict) or set(values) != set(FIELDS.values()):
        raise ValueError('请补齐毫米尺寸，包括' + '、'.join(FIELDS))
    for label, key in FIELDS.items():
        x = values[key]
        if type(x) not in (float, int) or not 0.1 <= x <= 1000 or not math.isfinite(x):
            raise ValueError(label + '需在 0.1–1000 mm 内')
    if round(abs(values['bore_a'] - values['bore_b']), 3) < .1:
        raise ValueError('变径转接头两端内径需相差至少 0.1 mm')
    return values


def parse(text, base=None):
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        raise ValueError('请输入转接头尺寸')
    text = re.sub(r'([AaBb])\s*端\s*', r'\1端', text)
    text = text.replace('插入深度', '插深').replace('过渡段高度', '过渡高度')
    text = re.sub(r'^(?:请)?(?:帮我)?(?:做一个|生成一个|设计一个|制作一个)?(?:空气净化器)?(?:变径)?转接头', '', text.strip())
    text = text.strip(' ：:,，。')
    changes = {}
    for piece in re.split(r'[,，、;；。\n]+', text):
        match = FIELD.fullmatch(re.sub(r'^(?:请)?[把将]\s*', '', piece.strip()))
        if not match:
            raise ValueError('无法确认参数，请按示例逐项填写并明确 mm 单位：' + piece[:60])
        key = FIELDS[match[1].upper()]
        if key in changes:
            raise ValueError('重复尺寸：' + match[1])
        changes[key] = float(match[2])
    values = validate({**(base or {}), **changes})
    if values == base:
        raise ValueError('参数未变化')
    return values


def prepare(project, request, parent=None):
    base = None
    if parent is not None:
        run, manifest, _ = load_run(project, parent)
        prior = C.load(run / 'design.snapshot.json').get('cad', {})
        if prior.get('schema') != SCHEMA:
            raise ValueError('请选择同项目的变径转接头版本')
        base = validate(prior['parameters'])
    values = parse(request, base)
    result = dict(schema=SCHEMA, units='mm', parameters=values, request=request,
                  changed=[k for k in values if base is None or base[k] != values[k]])
    if parent is not None:
        result.update(parent_run=parent, parent_design_sha256=manifest['design_sha256'])
    return result


def command(args):
    from .project import create_run
    from .artifact import safe
    w = C.workspace()
    p = safe(w, C.project(w, args.project).relative_to(w))
    design = C.load(p / 'design.json')
    if design.get('text_kind') != 'engineering':
        raise ValueError('需要工程类文字建模项目')
    request = args.request if args.request is not None else design['brief']
    if args.from_run and not args.request:
        raise ValueError('修改旧版需指定 --request')
    if args.create:
        run = create_run(w, args.project, cad_request=request, cad_parent=args.from_run,
                         request_id=args.request_id)
        print(json.dumps({'run_id': run.name, 'cad': C.load(run / 'design.snapshot.json')['cad']}))
    else:
        print(json.dumps(prepare(p, request, args.from_run), ensure_ascii=False, indent=2))


def register(sp):
    p = sp.add_parser('cad', help='Preview reducer dimensions or freeze a new CAD design')
    p.add_argument('project')
    p.add_argument('--request', help='Dimensions in mm, defaults to the original brief')
    p.add_argument('--from-run', help='Keep unmentioned dimensions from this Run')
    p.add_argument('--create', action='store_true', help='Freeze the parameters for execution')
    p.add_argument('--request-id')
    p.set_defaults(fn=command)
