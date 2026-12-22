"""Compare operator observations with a frozen assembly and saved slicer estimates."""
import hashlib
import json
import re

from ..core import common as C
from ..core.artifact import sha
from ..parts.assembly import number
from .estimate import verified_plan


def _read(data):
    return json.loads(data.decode('utf-8-sig')), hashlib.sha256(data).hexdigest()


def _positive(value, limit):
    if not number(value, 0, limit):
        raise ValueError('Measured and predicted quantities must be positive')
    return value


def _choices(part, predicted):
    if part['name'] != predicted['name'] or part['selected'] != predicted['selected']:
        raise ValueError('Estimate part or orientation mismatch')
    eligible = {o['up'] for o in part['orientations'] if o['eligible']}
    choices = {}
    for key, stage, digest, up in [('baseline', 'split', part['source_sha256'], '+Z'),
                                   ('candidate', 'orient', part['sha256'], part['selected'])]:
        item = predicted[key]
        if item['sha256'] != digest or item['up'] != up:
            raise ValueError('Estimate STL or orientation mismatch: ' + part['file'])
        if (up in eligible and item['status'] == 'sliced' and not item['warning']
                and item['total_g'] is not None and item['time_s'] is not None):
            choices[key] = dict(file=stage+'/'+part['file'], sha256=digest, up=up,
                                total_g=_positive(item['total_g'], 1e7),
                                time_s=_positive(item['time_s'], 1e9))
    if not choices:
        raise ValueError('No usable slice without warnings for ' + part['file'])
    return choices


def _draft(run, plan, estimate, digest):
    if (estimate.get('schema') != 'fdm.assembly.estimate.v1' or estimate['run'] != run.name
            or estimate['estimate_only'] is not True or estimate['physical_print_verified'] is not False
            or estimate['assembly_sha256'] != sha(run/'split/assembly.json')
            or estimate['print_plan_sha256'] != sha(run/'orient/print-plan.json')
            or estimate['price_per_kg'] != plan['filament']['price_per_kg']
            or estimate['currency'] != plan['currency']):
        raise ValueError('Estimate does not match this assembly. Run --estimate again')
    presets = estimate['presets']
    if (set(presets) != {'machine.json', 'process.json', 'filament.json'}
            or not all(re.fullmatch('[0-9a-f]{64}', value) for value in
                       [estimate['slicer_sha256'], *(item['sha256'] for item in presets.values())])):
        raise ValueError('Missing slicer or preset digest')
    parts = [dict(name=part['name'], choices=_choices(part, predicted), choice=None, total_g=None, time_s=None)
             for part, predicted in zip(plan['parts'], estimate['parts'], strict=True)]
    joint = C.load(run/'split/assembly.json')['plan'].get('joint')
    return dict(schema='fdm.assembly.trial.v1', run=run.name, estimate_sha256=digest,
                profile_differences=estimate['profile_differences'], presets=presets,
                price_per_kg=plan['filament']['price_per_kg'], currency=plan['currency'],
                parts=parts, operator='', fit=None, note='',
                joint=dict(pin_diameter_mm=None, hole_diameter_mm=None, pin_length_mm=None,
                           hole_depth_mm=None) if joint else None)


def _delta(expected, actual):
    return dict(estimated=expected, measured=actual, delta=actual-expected,
                delta_percent=100*(actual-expected)/expected if expected else None)


def _compare(grams, seconds, actual_g, actual_s, price):
    return dict(total_g=_delta(grams, actual_g), time_s=_delta(seconds, actual_s),
                material_cost=_delta(grams*price/1000, actual_g*price/1000))


def _clearance(joint, measured):
    if not joint:
        return None
    pin, hole, length, depth = (_positive(measured[key], 1e5) for key in
                               ('pin_diameter_mm', 'hole_diameter_mm', 'pin_length_mm', 'hole_depth_mm'))
    return dict(radial_gap_mm=_delta(joint['radial_gap'], (hole-pin)/2),
                end_gap_mm=_delta(joint['end_gap'], depth-length))


def _compare_sheet(run, draft, sheet, digest):
    if sheet['fit'] not in ('fits', 'too_tight', 'too_loose', 'cannot_assemble'):
        raise ValueError('Specify the observed assembly fit')
    if not isinstance(sheet['operator'], str) or not sheet['operator'].strip() or not isinstance(sheet['note'], str):
        raise ValueError('Operator and text note required')
    expected = dict(draft, parts=[], operator=sheet['operator'], fit=sheet['fit'], note=sheet['note'])
    if draft['joint'] is not None:
        expected['joint'] = {key: sheet['joint'][key] for key in draft['joint']}
    price = draft['price_per_kg']
    rows = []
    for part, actual in zip(draft['parts'], sheet['parts'], strict=True):
        choice = actual['choice']
        if choice not in part['choices']:
            raise ValueError('Select a sliced orientation for ' + part['name'])
        source = part['choices'][choice]
        grams = _positive(actual['total_g'], 1e7)
        seconds = _positive(actual['time_s'], 1e9)
        expected['parts'].append(dict(part, choice=choice, total_g=grams, time_s=seconds))
        rows.append(dict(name=part['name'], choice=choice, file=source['file'], sha256=source['sha256'],
                         up=source['up'], **_compare(source['total_g'], source['time_s'], grams, seconds, price)))
    if sheet != expected:
        raise ValueError('Trial sheet does not match the estimate or original part list')

    def total(key, field):
        return sum(row[key][field] for row in rows)

    totals = _compare(total('total_g', 'estimated'), total('time_s', 'estimated'),
                      total('total_g', 'measured'), total('time_s', 'measured'), price)
    joint = C.load(run/'split/assembly.json')['plan'].get('joint')
    return dict(schema='fdm.assembly.comparison.v1', run=run.name, estimate_sha256=draft['estimate_sha256'],
                measurements_sha256=digest, operator=sheet['operator'], fit=sheet['fit'], note=sheet['note'],
                measurements=sheet['joint'], clearance=_clearance(joint, sheet['joint']),
                profile_differences=draft['profile_differences'], parts=rows, totals=totals,
                currency=draft['currency'], price_per_kg=price, physical_print_verified=False)


def trial(project, run_id, estimates, measurements=None):
    return trial_bytes(project, run_id, estimates.read_bytes(),
                       measurements.read_bytes() if measurements is not None else None)


def trial_bytes(project, run_id, estimates, measurements=None):
    """Consume the exact file bytes for CLI and browser comparisons."""
    run, plan = verified_plan(project, run_id)
    try:
        draft = _draft(run, plan, *_read(estimates))
        if measurements is None:
            return draft
        return _compare_sheet(run, draft, *_read(measurements))
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError('Invalid estimate or trial sheet structure') from exc
