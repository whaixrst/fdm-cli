"""Offline Bambu comparisons. No print dispatch or manufacturing receipts."""
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..core import common as C
from ..core.artifact import checked_artifacts, safe, sha
from ..core.runtime import config, load_run, location
from ..core.v3 import verify_saved_outputs
from ..parts.assembly import number


def metrics(data, price):
    plates = data.get('sliced_plates')
    if data.get('return_code') != 0 or not isinstance(plates, list) or len(plates) != 1:
        raise ValueError('Expected one successful Bambu plate')
    plate = plates[0]
    if len(plate.get('objects', [])) != 1 or len(plate.get('filaments', [])) != 1:
        raise ValueError('Expected one part and one filament')
    grams = number(plate['filaments'][0]['total_used_g'], 0, 1e7) or None
    seconds = number(plate['total_predication'], 0, 1e9) or None
    features = plate.get('feature_type_times', {})
    support = [number(v, 0, 1e9) for k, v in features.items() if k.lower().startswith('support')]
    return dict(total_g=grams, time_s=seconds, support_time_s=sum(support) if support else None,
                material_cost=grams*price/1000 if grams else None, warning=plate.get('warning_message'),
                support_g=None, purge_g=None)


def slice_one(exe, presets, path, price):
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for name, contents in presets.items():
            (folder/name).write_bytes(contents)
        (folder/'part.stl').write_bytes(path.read_bytes())
        args = [str(exe), '--debug', '3', '--load-settings', 'machine.json;process.json',
                '--load-filaments', 'filament.json', '--orient', '0', '--arrange', '1',
                '--slice', '0', 'part.stl']
        try:
            with (folder/'log').open('wb') as log:
                result = subprocess.run(args, cwd=folder, stdout=log, stderr=subprocess.STDOUT, timeout=180)
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f'Bambu timeout for {path.name}') from exc
        if result.returncode or not (folder/'result.json').is_file():
            raise ValueError(f'Bambu slice failed for {path.name} (exit {result.returncode}), check presets')
        return metrics(C.load(folder/'result.json'), price)


def totals(parts):
    result = {}
    for label in ('baseline', 'candidate'):
        result[label] = {}
        for key in ('total_g', 'material_cost', 'time_s', 'support_time_s'):
            values = [part[label][key] for part in parts]
            result[label][key] = sum(values) if None not in values else None
    return result


def profile_differences(plan, settings):
    """Expose common differences without inferring that two profiles are equivalent."""
    machine, filament = settings['machine.json'], settings['filament.json']

    def scalar(values):
        return values[0] if isinstance(values, list) and len(values) == 1 else values

    def numeric(value):
        try:
            return number(float(scalar(value)), 0, 1e6)
        except (TypeError, ValueError):
            return None

    try:
        coords = [tuple(map(float, point.split('x'))) for point in machine['printable_area']]
        xs, ys = zip(*coords, strict=True)
        bed = [max(xs)-min(xs), max(ys)-min(ys), numeric(machine.get('printable_height'))]
    except (AttributeError, KeyError, TypeError, ValueError):
        bed = None
    fields = {
        'bed_mm': (plan['printer']['bed_mm'], bed),
        'nozzle_mm': (plan['printer']['nozzle_mm'], numeric(machine.get('nozzle_diameter'))),
        'density_g_cm3': (plan['filament']['density_g_cm3'], numeric(filament.get('filament_density'))),
        'material': (plan['filament']['material'], scalar(filament.get('filament_type'))),
    }
    return {key: dict(plan=a, preset=b) for key, (a, b) in fields.items() if a != b}


def compare_part(run, row, exe, presets, price):
    comparison = dict(name=row['name'], selected=row['selected'], faster_up=None, lower_mass_up=None)
    orientations = {option['up']: option for option in row['orientations']}
    for label, stage, field in [('baseline', 'split', 'source_sha256'), ('candidate', 'orient', 'sha256')]:
        path = safe(run/stage, row['file'])
        if sha(path) != row[field]:
            raise ValueError('STL digest mismatch')
        up = '+Z' if label == 'baseline' else row['selected']
        option = orientations[up]
        record = dict(sha256=row[field], up=up, total_g=None, time_s=None, support_time_s=None,
                      material_cost=None, support_g=None, purge_g=None)
        comparison[label] = record
        if not option['eligible']:
            record.update(status='ineligible', warning='insufficient_contact' if option['fits'] else 'outside_bed')
            continue
        try:
            record.update(status='sliced', **slice_one(exe, presets, path, price))
        except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
            record.update(status='failed', warning=str(exc))
    a, b = comparison['baseline'], comparison['candidate']
    if all(item['status'] == 'sliced' and not item['warning'] for item in (a, b)):
        for key, choice in [('time_s', 'faster_up'), ('total_g', 'lower_mass_up')]:
            if a[key] and b[key]:
                comparison[choice] = b['up'] if b[key] < a[key] else '+Z'
    return comparison


def verified_plan(project, run_id):
    run, manifest, pipe = load_run(project, run_id)
    for stage in ('split', 'orient'):
        rec = manifest['stages'].get(stage, {})
        if rec.get('status') != 'done' or pipe['stages'][stage]['kind'] != 'assembly':
            raise ValueError('需要完成拆件和方向比较的版本')
        checked_artifacts(run, stage, rec['artifacts'])
        verify_saved_outputs(run, stage, pipe['stages'][stage], rec)
    from ..adapters.assembly import verify_assembly
    verify_assembly(run)
    return run, C.load(run/'orient/print-plan.json')


def estimate(workspace, project, run_id, directory):
    run, plan = verified_plan(project, run_id)
    exe = location(workspace, config(workspace).get('bambu_studio_exe', '')).resolve()
    if not exe.is_file():
        raise ValueError('请配置本地 bambu_studio_exe')
    presets = {name+'.json': (directory/(name+'.json')).read_bytes()
               for name in ('machine', 'process', 'filament')}
    settings = {name: json.loads(data) for name, data in presets.items()}
    if any(not isinstance(item, dict) or 'inherits' in item for item in settings.values()):
        raise ValueError('请提供已展开继承的完整预设')
    price = plan['filament']['price_per_kg']
    differences = profile_differences(plan, settings)
    parts = [compare_part(run, row, exe, presets, price) for row in plan['parts']]
    if not any(part[label]['status'] == 'sliced' for part in parts for label in ('baseline', 'candidate')):
        raise ValueError('No successful slices: ' + str([p['candidate']['warning'] for p in parts]))
    return dict(schema='fdm.assembly.estimate.v1', run=run_id,
                print_plan_sha256=sha(run/'orient/print-plan.json'),
                assembly_sha256=sha(run/'split/assembly.json'), estimate_only=True, physical_print_verified=False, parts=parts,
                totals=totals(parts), price_per_kg=price, currency=plan['currency'], slicer_sha256=sha(exe),
                profile_differences=differences, comparison_scope='supplied_slicer_presets_only',
                presets={name: dict(name=settings[name].get('name'), sha256=hashlib.sha256(data).hexdigest())
                         for name, data in presets.items()},
                enable_support=settings['process.json'].get('enable_support'))
