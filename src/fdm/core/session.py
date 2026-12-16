"""Persistent project session (Run history + decisions, not an LLM chat transcript)."""
import json
import os
from datetime import datetime, timezone
from types import SimpleNamespace

from . import common as C
from .artifact import safe
from .runtime import lock
from .v3 import stage_order

SCHEMA = 'fdm.project.session.v1'


def now():
    return datetime.now(timezone.utc).isoformat()


def paths(project):
    folder = safe(project, 'session')
    return folder, safe(folder, 'session.json'), safe(folder, 'history.jsonl')


def runs(project):
    return sorted((project / 'runs').glob('*/manifest.json'))


def ensure(project):
    folder, path, _ = paths(project)
    if path.is_file():
        record = C.load(path)
        if (record.get('schema') != SCHEMA or
                record.get('project') != C.load(project / 'design.json')['id'] or
                not isinstance(record.get('active_run'), (type(None), str))):
            raise ValueError('Invalid project session; cannot overwrite')
        return record
    folder.mkdir(exist_ok=True)
    found = runs(project)
    record = {'schema': SCHEMA,
              'project': C.load(project / 'design.json')['id'],
              'active_run': found[-1].parent.name if found else None,
              'created_at': now(), 'updated_at': now()}
    C.dump(path, record)
    return record


def append_event(project, kind, **data):
    _, _, filename = paths(project)
    filename.parent.mkdir(exist_ok=True)
    with filename.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'at': now(), 'type': kind, **data},
                                ensure_ascii=False) + '\n')
        stream.flush()
        os.fsync(stream.fileno())


def events(project):
    _, _, filename = paths(project)
    if not filename.is_file():
        return []
    with filename.open(encoding='utf-8') as stream:
        return [json.loads(line) for line in stream if line.strip()]


def select_run(project, run_id):
    state = ensure(project)
    path = safe(project / 'runs', run_id)
    if (path.parent.resolve() != (project / 'runs').resolve()
            or not (path / 'manifest.json').is_file()):
        raise ValueError('Run does not exist in this project: ' + run_id)
    if state['active_run'] != run_id:
        state['active_run'] = run_id
        state['updated_at'] = now()
        C.dump(paths(project)[1], state)
        append_event(project, 'run_selected', run_id=run_id)
    return state


def record_new_run(project, run_id):
    ensure(project)
    select_run(project, run_id)
    append_event(project, 'run_created', run_id=run_id)


def record_run_state(run, manifest):
    project = run.parent.parent
    ensure(project)
    select_run(project, run.name)
    append_event(project, 'run_state', run_id=run.name,
                 status=manifest.get('status'),
                 stages={name: x.get('status') for name, x in manifest['stages'].items()})


def view(project):
    from .run_view import run_snapshot
    from .agent_handoff import next_action
    from .runtime import get
    state = ensure(project)
    found = runs(project)
    result = {'schema': SCHEMA, 'project': state['project'],
              'session_dir': str(paths(project)[0]),
              'active_run': state['active_run'], 'run_count': len(found),
              'runs': [], 'progress': None, 'next': None,
              'notes': [], 'history_path': str(paths(project)[2])}
    for item in reversed(found):
        manifest = C.load(item)
        result['runs'].append({'id': item.parent.name,
                               'status': manifest.get('status')})
    history = events(project)
    result['notes'] = [{'at': h['at'], 'text': h['text']}
                       for h in history if h['type'] == 'note'][-20:]
    result['history_count'] = len(history)
    if state['active_run']:
        if not (project / 'runs' / state['active_run'] / 'manifest.json').is_file():
            raise ValueError('Active Run missing; select an existing Run')
        args = SimpleNamespace(project=state['project'], run=state['active_run'])
        _, _, run, manifest, pipe = get(args)
        result['progress'] = run_snapshot(run, manifest, pipe)
        result['next'] = next_action(args)
    else:
        from .pipeline import pipeline
        design = C.load(project / 'design.json')
        pipe = pipeline(C.workspace(), project, design['route'])
        order = stage_order(pipe)
        result['progress'] = {'completed': 0, 'total': len(order),
                              'status': 'not_started', 'current_stage': order[0],
                              'stages': [{'number': idx, 'id': stage, 'status': 'pending',
                                          'artifacts': [], 'duration': None, 'error': None}
                                         for idx, stage in enumerate(order, 1)],
                              'analysis': None, 'plan': None,
                              'run_dir': '(not created)', 'log_dir': '(not created)'}
        result['next'] = {'action': 'create_run', 'requires_human': False,
                          'reason': 'fdm session ' + state['project'] + ' --new-run'}
    return result


def print_session(data, *, context=False):
    from .run_view import print_progress_table, print_analysis, print_plan
    print('\nFDM PROJECT SESSION' + (' / AGENT CONTEXT' if context else ''))
    print('  Project: ' + data['project'])
    print('  Active Run: ' + str(data['active_run'] or '(none)'))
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
        if data['next']['action'] == 'manual_manufacturing_required':
            print('  Automatic manufacture is blocked by the current Plan.')
            print('  No stage was modified. Review the plan or create a new Run.')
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
