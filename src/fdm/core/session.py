"""Persistent project session (Run history + decisions, not an LLM chat transcript)."""
import json
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

from . import common as C
from .artifact import safe
from .diagnostics import event, error_fields
from .runtime import load_run, lock, read_run
from .v3 import stage_order

SCHEMA = 'fdm.project.session.v1'


def now():
    return datetime.now(timezone.utc).isoformat()


def paths(project):
    folder = safe(project, 'session')
    return folder, safe(folder, 'session.json'), safe(folder, 'history.jsonl')


def runs(project):
    folder = safe(project, 'runs')
    return sorted(path for path in folder.glob('*/manifest.json')
                  if not path.parent.name.startswith('.') and safe(folder, path.relative_to(folder)).is_file())


def ensure(project, *, found=None, persist=True):
    found = runs(project) if found is None else found
    newest = found[-1].parent.name if found else None
    ids = {item.parent.name for item in found}
    ident = C.load(safe(project, 'design.json'))['id']
    _, path, _ = paths(project)
    fresh = not path.is_file()
    if not fresh:
        record = C.load(path)
        if (not isinstance(record, dict) or record.get('schema') != SCHEMA or record.get('project') != ident
                or not isinstance(record.get('active_run'), (type(None), str))
                or not isinstance(record.get('latest_run'), (type(None), str))):
            raise ValueError('Invalid project session; cannot overwrite')
    else:
        record = {'schema': SCHEMA, 'project': ident, 'active_run': newest,
                  'latest_run': newest, 'created_at': now(), 'updated_at': now()}
    # If a Run committed before its Session pointer, discover it from disk.
    # latest_run is a watermark; unlike the active pointer, it does not move
    # when a user explicitly selects an older Run.
    watermark = record.get('latest_run')
    new_commit = bool(newest and 'latest_run' in record and (not watermark or newest > watermark))
    if newest and 'latest_run' not in record and record['active_run'] in ids and newest != record['active_run']:
        # Older Session v1 has no watermark. Keep its explicit selection if
        # it was made after the newest Run was created.
        created = C.load(found[-1]).get('created_at')
        selected_at = record.get('updated_at')
        new_commit = isinstance(created, str) and isinstance(selected_at, str) and created > selected_at
    if record['active_run'] not in ids or new_commit:
        record['active_run'] = newest
    record['latest_run'] = newest
    if fresh and persist:
        # Exclusive bootstrap: a lock-free reader may discover a legacy
        # project, but it must never overwrite a concurrent writer's choice.
        from .common import create_json_exclusive
        project_update(create_json_exclusive, path, record)
    return record


def append_event(project, kind, **data):
    _, _, filename = paths(project)
    filename.parent.mkdir(exist_ok=True)
    with filename.open('a+b') as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell():
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b'\n':
                stream.write(b'\n')  # Keep a torn final record isolated.
        stream.write((json.dumps({'at': now(), 'type': kind, **data}, ensure_ascii=False) + '\n').encode('utf-8'))
        stream.flush()
        os.fsync(stream.fileno())


def events(project, *, limit_bytes=None):
    _, _, filename = paths(project)
    if not filename.is_file():
        return []
    result = []
    with filename.open('rb') as stream:
        if limit_bytes:
            end = stream.seek(0, os.SEEK_END)
            start = max(0, end - limit_bytes)
            stream.seek(start)
            data = stream.read(end - start)
            if start:
                data = data.partition(b'\n')[2]
            lines = data.splitlines(keepends=True)
        else:
            lines = stream
        for line in lines:
            if not line.endswith(b'\n'):
                continue  # May be observed while appending or after interruption.
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if isinstance(row, dict):
                result.append(row)
    return result


def project_update(fn, *args, **kwargs):
    """A derived Session/history write cannot reverse a committed operation."""
    try:
        return fn(*args, **kwargs)
    except (ValueError, OSError, KeyError) as exc:
        event('session.projection_failed', level='WARNING', operation=getattr(fn, '__name__', type(fn).__name__),
              **error_fields(exc))
        print('Warning: Session/history update failed; committed Run or input data was not rolled back.', file=sys.stderr)


def select_run(project, run_id):
    read_run(project, run_id)
    state = ensure(project, persist=False)
    if state['active_run'] != run_id:
        state['run_revision'] = state.get('run_revision', 0) + 1
    state['active_run'] = run_id
    state['updated_at'] = now()
    C.dump(paths(project)[1], state)
    project_update(append_event, project, 'run_selected', run_id=run_id)
    return state


def record_new_run(project, run_id):
    select_run(project, run_id)
    append_event(project, 'run_created', run_id=run_id)


def record_run_state(run, manifest):
    project = run.parent.parent
    append_event(project, 'run_state', run_id=run.name,
                 status=manifest.get('status'),
                 stages={name: x.get('status') for name, x in manifest['stages'].items()})


def view(project, *, root=None, summary=False):
    from .run_view import run_snapshot
    from .run_policy import action_for_run
    found = runs(project)
    problems = []
    try:
        state = ensure(project, found=found, persist=not summary)
    except (ValueError, OSError) as exc:
        if not summary:
            raise
        # Read the committed inventory even if the editable Session pointer
        # is damaged. Do not quietly overwrite the user's pointer or notes.
        state = {'project': C.load(safe(project, 'design.json'))['id'],
                 'active_run': found[-1].parent.name if found else None}
        problems.append(str(exc))
    result = {'schema': SCHEMA, 'project': state['project'],
              'session_dir': str(paths(project)[0]),
              'active_run': state['active_run'], 'run_count': len(found),
              'selected_version': state.get('selected_version'),
              'version_revision': state.get('version_revision', 0),
              'runs': [], 'progress': None, 'next': None,
              'notes': [], 'history_path': str(paths(project)[2])}
    for item in reversed(found[-100:] if summary else found):
        manifest = C.load(item)
        result['runs'].append({'id': item.parent.name,
                               'status': manifest.get('status')})
    history = events(project, limit_bytes=512 * 1024 if summary else None)
    result['notes'] = [{'at': h['at'], 'text': h['text']}
                       for h in history if h.get('type') == 'note' and 'text' in h and 'at' in h][-20:]
    result['history_count'] = len(history)
    manifest, pipe = {}, {}
    design = C.load(safe(project, 'design.json'))
    if state['active_run']:
        # Explicit selection can point outside the recent Web window.
        try:
            run, manifest, pipe = load_run(project, state['active_run'], verify_inputs=not summary)
            design = C.load(safe(run, 'design.snapshot.json'))
            if manifest.get('spatial_edit'):
                edit = manifest['spatial_edit']
                result['spatial_edit'] = {k: edit[k] for k in ('parent', 'summary', 'kind', 'source')}
                for key in ('comparison', 'topology_changed', 'tool'):
                    if key in edit:
                        result['spatial_edit'][key] = edit[key]
                result['spatial_edit']['verified'] = manifest.get('edit_verified') is True
            if manifest.get('assembly_base'):
                result['assembly'] = C.load(run / 'design.snapshot.json')['assembly']
            if manifest.get('agent_design'):
                result['agent_design'] = manifest['agent_design']['id']
            if manifest.get('candidate_id'):
                result['candidate_id'] = manifest['candidate_id']
            if (manifest.get('change_set') or {}).get('operation') == 'cad':
                result['cad'] = C.load(run / 'design.snapshot.json')['cad']
            if manifest.get('change_set'):
                result['change_set'] = manifest['change_set']
            if summary and not any(item['id'] == run.name for item in result['runs']):
                result['runs'].append({'id': run.name, 'status': manifest.get('status')})
            result['progress'] = run_snapshot(run, manifest, pipe, verify_artifacts=not summary)
            result['next'] = action_for_run(run, manifest, pipe, validate_completed=not summary)
        except (ValueError, KeyError, OSError) as exc:
            if not summary:
                raise
            problems.append(str(exc))
    else:
        from .pipeline import pipeline
        from .dialogue import cad_blocked
        design = C.load(project / 'design.json')
        if cad_blocked(design):
            result['progress'] = {'completed': 0, 'total': 0, 'status': 'blocked',
                                  'current_stage': None, 'stages': [], 'analysis': None, 'plan': None}
            result['next'] = {'action': 'cad_unavailable', 'requires_human': True,
                              'reason': '请核对变径转接头六项毫米尺寸与 CadQuery 安装情况，可用 fdm cad 预览。'}
            from .capabilities import guidance
            result['guidance'] = guidance(design, result, manifest, pipe)
            return result
        try:
            pipe = pipeline(root if root is not None else C.workspace(), project, design['route'])
            order = stage_order(pipe)
        except (ValueError, KeyError, OSError) as exc:
            if not summary:
                raise
            problems.append(str(exc))
            order = []
        result['progress'] = {'completed': 0, 'total': len(order),
                              'status': 'not_started', 'current_stage': order[0] if order else None,
                              'stages': [{'number': idx, 'id': stage, 'status': 'pending',
                                          'artifacts': [], 'duration': None, 'error': None}
                                         for idx, stage in enumerate(order, 1)],
                              'analysis': None, 'plan': None,
                              'run_dir': '(not created)', 'log_dir': '(not created)'}
        result['next'] = {'action': 'create_run', 'requires_human': False,
                          'reason': 'fdm session ' + state['project'] + ' --new-run'}
        if design.get('text_kind') in ('organizer','planetary','mechanical'):
            result['next'] = {'action': 'plan_design', 'requires_human': True,
                              'reason': 'fdm harness ' + state['project'] + ' --plan params.json'}
        if design.get('text_kind') == 'engineering':
            result['next'] = {'action': 'configure_cad', 'requires_human': True,
                              'reason': 'fdm cad ' + state['project'] + ' --create'}
    if result['progress'] is None:
        result['progress'] = {'completed': 0, 'total': 0, 'status': 'unavailable',
                              'current_stage': None, 'stages': [], 'analysis': None, 'plan': None}
        result['next'] = {'action': 'inspect_invalid_evidence', 'requires_human': True,
                          'reason': problems[-1]}
    from .capabilities import guidance
    result['guidance'] = guidance(design, result, manifest, pipe)
    if problems:
        result['warnings'] = problems
    return result


def print_session(data, *, context=False):
    from .run_view import print_progress_table, print_analysis, print_plan
    print('\nFDM PROJECT SESSION' + (' / AGENT CONTEXT' if context else ''))
    print('  Project: ' + data['project'])
    print('  Active Run: ' + str(data['active_run'] or '(none)'))
    if data.get('selected_version'):
        print('  Selected design: ' + data['selected_version'])
    print('  Run history: ' + str(data['run_count']) + ' attempts')
    print_progress_table(data['progress'])
    if data['progress']['analysis']:
        print('\nGEOMETRY ANALYSIS')
        print_analysis(data['progress']['analysis'])
    if data['progress']['plan']:
        print('\nMANUFACTURING PLAN')
        print_plan(data['progress']['plan'])
    if data['progress']['stages']:
        print('\nARTIFACTS')
        for row in data['progress']['stages']:
            for art in row['artifacts']:
                print('  ' + art['path'] + (' [CHANGED]' if not art['valid'] else ''))
        print('  Run directory: ' + data['progress']['run_dir'])
        print('  Logs: ' + data['progress']['log_dir'])
    print('\nNEXT ACTION')
    print('  ' + data['next']['action'] + ': ' + data['next']['reason'])
    print('  Human required: ' + str(data['next']['requires_human']).lower())
    if data['notes']:
        print('\nPROJECT NOTES')
        for item in data['notes'][-5:]:
            print('  [' + item['at'] + '] ' + item['text'].replace('\n', ' | '))
    if not context and data['runs']:
        print('\nRECENT RUNS')
        for item in data['runs'][:10]:
            print('  ' + ('* ' if item['id'] == data['active_run'] else '  ') +
                  item['id'] + '  ' + str(item['status']))
    print('\n  Session files: ' + data['session_dir'])
    print('  Timeline: ' + data['history_path'])
    print('  Resume: fdm session ' + data['project'] + ' --resume')


def command(args):
    from .execution import execute
    from .project import new_run
    w = C.workspace()
    project = C.project(w, args.project)
    if (args.until or args.retry) and not args.resume:
        raise ValueError('--until and --retry require --resume')
    if args.json and (args.resume or args.new_run or args.use or args.note is not None):
        raise ValueError('--json is a read-only display option')
    if args.new_run:
        new_run(SimpleNamespace(project=args.project, route=None))
        # Preserve the normal stage summary, but don't report a committed
        # creation as unsuccessful if the derived view cannot be rebuilt.
        data = project_update(view, project)
        if data is not None:
            print_session(data)
        return
    elif args.use:
        with lock(w):
            select_run(project, args.use)
    elif args.note is not None:
        if not args.note.strip() or len(args.note) > 4000:
            raise ValueError('Session note length must be 1..4000')
        with lock(w):
            ensure(project)
            append_event(project, 'note', text=args.note.strip())
    elif args.resume:
        data = view(project)
        if not data['active_run']:
            raise ValueError('No active Run; use --new-run')
        print_session(data)
        action = data['next']['action']
        if action == 'manual_manufacturing_required':
            print('  Automatic manufacture is blocked by the current Plan.')
            from .geometry_repair import default_repaired_source, submit_repaired_source
            found = default_repaired_source(project)
            if found is None:
                print('  No stage was modified. Review the plan or create a new Run.')
                print('  fdm repair ' + args.project + ' --run ' + data['active_run'])
                print('  That loads assets/repaired/source.glb when the repaired model is already in the project.')
                return
            try:
                result = submit_repaired_source(w, args.project, data['active_run'], found)
            except ValueError as exc:
                print('  ' + str(exc))
                print('  No stage was modified. Review the plan or create a new Run.')
                return
            print('  Loaded repaired GLB into run ' + result['run_id'])
            print('  Explicit approval is still required. No manufacture was started.')
            return
        if action == 'review_repaired_run':
            print('  A repaired source is waiting in run ' + str(data['next'].get('repair_run')))
            print('  No stage was modified.')
            return
        if action == 'approve_repaired_source':
            stage = data['next'].get('stage') or 'generate'
            print('  The repaired source is waiting for explicit approval.')
            print('  No stage was modified.')
            print('  Approve: fdm approve ' + args.project + ' --run ' + data['active_run'] +
                  ' ' + stage + ' --by NAME --note "..."')
            return
        execute(SimpleNamespace(project=args.project, run=data['active_run'],
                                retry=args.retry, until=args.until))
        return
    data = view(project)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print_session(data, context=args.context)


def add_commands(sp):
    p = sp.add_parser('session', help='Project session: stage map, history, notes and resume')
    p.add_argument('project')
    actions = p.add_mutually_exclusive_group()
    actions.add_argument('--new-run', action='store_true', help='Create another Run in this session')
    actions.add_argument('--resume', action='store_true', help='Continue the selected Run')
    actions.add_argument('--use', metavar='RUN_ID', help='Switch to an existing Run')
    actions.add_argument('--note', metavar='TEXT', help='Save a project decision or instruction')
    actions.add_argument('--context', action='store_true', help='Show handoff context for a new AI conversation')
    p.add_argument('--json', action='store_true', help='Structured session state')
    p.add_argument('--until', help='Only with --resume: stop at a stage')
    p.add_argument('--retry', action='store_true', help='Only with --resume: explicitly retry a failed stage')
    p.set_defaults(fn=command)
