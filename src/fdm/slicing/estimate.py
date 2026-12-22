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


def estimate(workspace, project, run_id, directory):
    run, manifest, pipe = load_run(project, run_id)
    for stage in ('split', 'orient'):
        rec = manifest['stages'].get(stage, {})
        if rec.get('status') != 'done' or pipe['stages'][stage]['kind'] != 'assembly':
            raise ValueError('需要完成拆件和方向比较的版本')
        checked_artifacts(run, stage, rec['artifacts'])
        verify_saved_outputs(run, stage, pipe['stages'][stage], rec)
    from ..adapters.assembly import verify_assembly
    verify_assembly(run)
    exe = location(workspace, config(workspace).get('bambu_studio_exe', '')).resolve()
    if not exe.is_file():
        raise ValueError('请配置本地 bambu_studio_exe')
    presets = {name+'.json': (directory/(name+'.json')).read_bytes()
               for name in ('machine', 'process', 'filament')}
    settings = {name: json.loads(data) for name, data in presets.items()}
    if any(not isinstance(item, dict) or 'inherits' in item for item in settings.values()):
        raise ValueError('请提供已展开继承的完整预设')
    plan = C.load(run/'orient/print-plan.json')
    price = plan['filament']['price_per_kg']
    parts = []
    for row in plan['parts']:
        comparison = dict(name=row['name'], selected=row['selected'])
        for label, stage, field in [('baseline', 'split', 'source_sha256'), ('candidate', 'orient', 'sha256')]:
            path = safe(run/stage, row['file'])
            if sha(path) != row[field]:
                raise ValueError('STL digest mismatch')
            comparison[label] = dict(sha256=row[field], **slice_one(exe, presets, path, price))
        a, b = comparison['baseline'], comparison['candidate']
        comparison['faster_up'] = None
        if a['time_s'] and b['time_s'] and not (a['warning'] or b['warning']):
            comparison['faster_up'] = row['selected'] if b['time_s'] < a['time_s'] else '+Z'
        comparison['lower_mass_up'] = None
        if a['total_g'] and b['total_g'] and not (a['warning'] or b['warning']):
            comparison['lower_mass_up'] = row['selected'] if b['total_g'] < a['total_g'] else '+Z'
        parts.append(comparison)
    return dict(run=run_id, estimate_only=True, physical_print_verified=False, parts=parts,
                totals=totals(parts), price_per_kg=price, currency=plan['currency'], slicer_sha256=sha(exe),
                presets={name: dict(name=settings[name].get('name'), sha256=hashlib.sha256(data).hexdigest())
                         for name, data in presets.items()},
                enable_support=settings['process.json'].get('enable_support'))
