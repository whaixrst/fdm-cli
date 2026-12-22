"""Freeze an approved or independently generated GLB into an assembly design Run."""
import json
from pathlib import Path
import shutil

from . import common as C
from .delivery_policy import check_completion
from .artifact import safe, sha, checked_artifacts, entries, resolve_input
from .runtime import load_run
from .templates import template_json
from .v3 import validate_pipeline, verify_saved_outputs
from ..parts.assembly import components, summary, validate
from ..parts.orientation import validate_profiles


def source_of(project, run_id, stage):
    run, manifest, pipe = load_run(project, run_id)
    if stage not in ('generate', 'manufacture') or stage not in pipe['stages']:
        raise ValueError('需要已确认的 generate 或已完成的 manufacture 阶段')
    role = 'source-mesh' if stage == 'generate' else 'manufactured-mesh'
    record = manifest['stages'][stage]
    path, proof = resolve_input(run, manifest, [{'from_stage': stage, 'role': role}], role)
    check_completion(pipe, stage, record)
    checked_artifacts(run, stage, record['artifacts'])
    verify_saved_outputs(run, stage, pipe['stages'][stage], record)
    if path.suffix.lower() != '.glb' or pipe['route'] != 'reconstruction':
        raise ValueError('仅支持参考图或艺术建模流程的 GLB')
    if stage == 'manufacture':
        verify = manifest['stages'].get('verify', {})
        if verify.get('status') != 'done' or verify.get('manual_override'):
            raise ValueError('独立制造复核尚未完成')
        check, _ = resolve_input(run, manifest, [{'from_stage': 'verify', 'role': 'verification-report'}],
                                 'verification-report')
        check_completion(pipe, 'verify', verify)
        checked_artifacts(run, 'verify', verify['artifacts'])
        verify_saved_outputs(run, 'verify', pipe['stages']['verify'], verify)
        data = C.load(check)
        if data.get('manufactured_sha256') != proof['sha256'] or not (
                data.get('ready_for_parts') is True or data.get('operation_effective') is True):
            raise ValueError('制造复核与模型不匹配或未通过')
    return path, proof, C.load(run/'design.snapshot.json')


def inspect(project, run_id, stage, size):
    source, proof, _ = source_of(project, run_id, stage)
    shells = components(source, size)
    # Use labels only when the model supplies a unique node per shell.
    labels = [m.metadata['nodes'] for m in shells]
    names = [f'部件 {i+1}' for i in range(len(shells))]
    if all(len(x) == 1 and isinstance(x[0], str) and 0 < len(x[0].strip()) <= 60 for x in labels):
        supplied = [x[0].strip() for x in labels]
        if len(set(supplied)) == len(shells):
            names = supplied
    plan = dict(source_sha256=proof['sha256'], size_mm=size, printer='assembly-example',
                filament='assembly-example', mode='shells', names=names)
    if len(shells) == 1:
        plan.update(mode='plane', height_mm=round(float(shells[0].extents[2])/2, 4),
                    names=['下件', '上件'], joint=None)
    return dict(plan=plan, shells=summary(shells), stage=stage, run=run_id)


def profile(workspace, category, name):
    if not isinstance(name, str):
        raise ValueError('请使用配置名')
    relative = f'profiles/{category}/{C.slug(name)}.json'
    path = safe(workspace, relative)
    if not path.exists() and name == 'assembly-example':
        return template_json('workspace', relative)
    return C.load(path)


def prepare(workspace, project, base):
    path, proof, design = source_of(project, base['run'], base['stage'])
    plan = base['plan']
    if not isinstance(plan, dict) or plan.get('source_sha256') != proof['sha256']:
        raise ValueError('拆件方案与源模型摘要不符，请重新读取')
    shells = components(path, plan['size_mm'])
    validate(plan, len(shells))
    printer = profile(workspace, 'printers', plan['printer'])
    filament = profile(workspace, 'filaments', plan['filament'])
    validate_profiles(printer, filament)
    detail = dict(schema='fdm.assembly.plan.v1', parent_run=base['run'], source=proof,
                  plan=plan, printer=printer, filament=filament)
    return path, dict(design, assembly=detail)


def freeze(workspace, project, base, staging):
    path, design = prepare(workspace, project, base)
    dest = staging/'inputs/source.glb'
    dest.parent.mkdir()
    shutil.copyfile(path, dest)
    if sha(dest) != base['plan']['source_sha256']:
        raise ValueError('Assembly source changed during copy')
    C.dump(staging/'design.snapshot.json', design)
    pipe = validate_pipeline(template_json('workspace', 'workflows/pipelines/assembly.v3.json'), 'reconstruction')
    C.dump(staging/'pipeline.snapshot.json', pipe)
    return pipe


def publish(staging, manifest, base):
    manifest.update(assembly_base=base, pipeline_sha256=sha(staging/'pipeline.snapshot.json'),
                    inputs=entries(staging, 'inputs'),
                    change_set=dict(schema='fdm.change.v1', operation='assembly', parent_run=base['run'],
                                    affected=['split', 'orient', 'review'], requires_review=['review']))
    C.dump(staging/'manifest.json', manifest)


def command(args):
    from .project import create_run
    workspace = C.workspace()
    project = safe(workspace, C.project(workspace, args.project).relative_to(workspace))
    if args.create and not args.plan or args.request_id and not args.create:
        raise ValueError('--create requires --plan, --request-id requires --create')
    if args.estimate != bool(args.presets) or args.estimate and args.plan:
        raise ValueError('Use --estimate with --presets DIR and without --plan')
    if args.measurements and not args.trial:
        raise ValueError('--measurements requires --trial ESTIMATES')
    if args.trial:
        if args.estimate or args.plan:
            raise ValueError('--trial cannot be combined with --estimate or --plan')
        from ..slicing.trial import trial
        result = trial(project, args.run, Path(args.trial), Path(args.measurements) if args.measurements else None)
    elif args.estimate:
        from ..slicing.estimate import estimate
        result = estimate(workspace, project, args.run, Path(args.presets))
    elif args.plan:
        base = dict(run=args.run, stage=args.stage, plan=C.load(Path(args.plan)))
        if args.create:
            run = create_run(workspace, args.project, assembly_base=base, request_id=args.request_id)
            result = {'run_id': run.name, 'parent': args.run}
        else:
            result = prepare(workspace, project, base)[1]['assembly']
    else:
        result = inspect(project, args.run, args.stage, args.size_mm)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def register(sp):
    parser = sp.add_parser('assembly', help='Inspect shells, fork an assembly design or compare slicer estimates')
    parser.add_argument('project')
    parser.add_argument('--run', required=True)
    parser.add_argument('--stage', choices=['generate', 'manufacture'], default='generate')
    parser.add_argument('--size-mm', type=float, default=100)
    parser.add_argument('--plan', help='Edited JSON plan from inspection')
    parser.add_argument('--create', action='store_true')
    parser.add_argument('--request-id')
    parser.add_argument('--estimate', action='store_true', help='Slice individual STLs offline for estimates only')
    parser.add_argument('--presets', help='Trusted directory with flattened machine/process/filament JSON')
    parser.add_argument('--trial', metavar='ESTIMATES', help='Prepare a trial sheet from a saved estimate')
    parser.add_argument('--measurements', metavar='SHEET', help='Compare measured parts with the selected estimates')
    parser.set_defaults(fn=command)
