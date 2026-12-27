"""Local user/Agent handoff. Messages are data, never executable instructions."""
import hashlib
import json
import sys
from uuid import uuid4

from . import common as C
from .artifact import safe, sha
from .changes import scope
from .project import REQUEST_ID
from .runtime import lock, now, read_run
from .session import ensure, view

SCHEMA = 'fdm.dialogue.v1'
KINDS = ('answer', 'clarify', 'proposal')


def clean_text(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 8000:
        raise ValueError('请输入 1 到 8000 个字符')
    return text.strip()


def intent(design):
    if design.get('text_kind'):
        return 'text'
    return {'reconstruction': 'reference', 'recolor': 'edit'}.get(design['route'], 'legacy')


def cad_blocked(design):
    from .cad import available, parse
    if design.get('text_kind') != 'engineering':
        return False
    try:
        parse(design.get('brief'))
    except ValueError:
        return True
    return not available()


def _path(project):
    return safe(project, 'session/dialogue.json')


def _messages(project):
    path = _path(project)
    if not path.exists():
        return []
    data = C.load(path)
    if (not isinstance(data, dict) or data.get('schema') != SCHEMA
            or not isinstance(data.get('messages'), list)):
        raise ValueError('Invalid dialogue file; refusing to replace history')
    rows = data['messages']
    if any(not isinstance(row, dict) or row.get('sequence') != i
           or row.get('role') not in ('user', 'agent') or not isinstance(row.get('text'), str)
           or not isinstance(row.get('id'), str) for i, row in enumerate(rows, 1)):
        raise ValueError('Invalid dialogue entry')
    return rows


def _hash(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def _baseline(project, rows):
    state = ensure(project, persist=False)
    run_id = state['active_run']
    binding = {'project': state['project'], 'run_id': run_id,
               'selected_version': state.get('selected_version'),
               'version_revision': state.get('version_revision', 0),
               'design_sha256': sha(safe(project, 'design.json'))}
    if state.get('run_revision'):
        binding['run_revision'] = state['run_revision']
    if run_id:
        run, _ = read_run(project, run_id)
        binding['manifest_sha256'] = sha(safe(run, 'manifest.json'))
    else:
        pipeline = safe(project, 'pipeline.json')
        if pipeline.is_file():
            binding['pipeline_sha256'] = sha(pipeline)
    return binding, _hash([binding, rows])


def conversation(project, *, limit=50):
    design = C.load(safe(project, 'design.json'))
    rows = _messages(project)
    binding, token = _baseline(project, rows)
    pending = rows[-1] if rows and rows[-1]['role'] == 'user' else None
    return {'schema': SCHEMA, 'context_id': token, 'binding': binding,
            'intent': intent(design), 'text_kind': design.get('text_kind'),
            'brief': design.get('brief'), 'cad_blocked': not binding['run_id'] and cad_blocked(design),
            'count': len(rows), 'messages': rows[-limit:] if limit else rows,
            'pending_id': pending['id'] if pending else None}


def _append(project, request_id, token, text, role, kind, reply_to=None, target=None, *, local_model=None, selection=None, print_feedback=None, slice_risk=None):
    if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
        raise ValueError('Request ID must be 32 lowercase hexadecimal characters')
    text = clean_text(text)
    rows = _messages(project)
    request = {'id': request_id, 'role': role, 'kind': kind, 'text': text,
               'reply_to': reply_to, 'target': target, 'context_id': token}
    if selection is not None:
        request["selection_id"] = _hash(selection)
    if slice_risk is not None:
        request["slice_risk"] = slice_risk
    if print_feedback is not None:
        request["print_feedback"] = print_feedback
    if local_model:
        request['local_model'] = local_model
    for row in rows:
        if row['id'] == request_id:
            if row.get("selection_id") != request.get("selection_id") or any(row.get(key) != value for key, value in request.items()):
                raise ValueError('Request ID already used with different content')
            return row
    binding, current = _baseline(project, rows)
    if token != current:
        raise ValueError('项目或对话已更新，请刷新后重新确认内容')
    if selection is not None:
        from .selection import save_selection
        request['selection'] = save_selection(project, binding['run_id'], selection, request['selection_id'])
    if role == 'agent':
        if (kind not in KINDS or not rows or rows[-1]['role'] != 'user'
                or rows[-1]['id'] != reply_to):
            raise ValueError('Reply must reference the latest unanswered user message')
        if target is not None:
            if kind != 'proposal' or not binding['run_id']:
                raise ValueError('A stage proposal requires an active Run')
            from .runtime import load_run
            from .v3 import stage_name
            _, _, pipe = load_run(project, binding['run_id'])
            selected, affected = scope(pipe, target)
            request['impact'] = {'stage': stage_name(pipe, target),
                                 'target_order': selected, 'affected': affected}
    row = dict(request, sequence=len(rows) + 1, at=now(), binding=binding)
    C.dump(_path(project), {'schema': SCHEMA, 'messages': [*rows, row]})
    return row


def seed(project, brief):
    """Called only inside project creation, before the project is returned."""
    _, token = _baseline(project, [])
    _append(project, uuid4().hex, token, brief, 'user', 'requirement')


def send(workspace, ident, request_id, token, text, selection=None):
    with lock(workspace):
        project = C.project(workspace, ident)
        return _append(project, request_id, token, text, 'user', 'requirement', selection=selection)


def context(workspace, project):
    result = conversation(project, limit=None)
    state = view(project, root=workspace, summary=True)
    design = C.load(safe(project, 'design.json'))
    result.update(schema='fdm.agent.context.v1', design=design, progress=state['progress'],
                  next=state['next'], notes=state['notes'], cad=state.get('cad'), change_set=state.get('change_set'),
                  reply_kinds=list(KINDS), execution_authorized=False)
    if design['route'] == 'reconstruction' and not design.get('text_kind'):
        from .visual_plan import failure
        result['visual_failure'] = failure(project, result['context_id'])
        result['candidate_id'] = state.get('candidate_id')
        from .candidates import inventory
        result['candidates'] = [{'id': row['id'], 'origin': row['origin'], 'quality': row['quality']}
                                for row in inventory(project) if not row.get('invalid')]
    from .cad import available
    result['capabilities'] = {'automatic_model_reply': False, 'parametric_cad': available(),
                              'stage_proposal': False, 'local_messages': True}
    from .capabilities import check, workflows, DELIVERY
    result['delivery_tools'] = [check(name) for name in DELIVERY]
    if design['route'] == 'reconstruction' and not design.get('text_kind'):
        result['design_tools'] = [check(name) for name in ('visual.build','visual.compare','visual.color','visual.mount')]
    result['guidance'] = state['guidance']
    result['design_workflow'] = workflows()[state['guidance']['workflow']]
    if design.get('text_kind') in ('organizer','planetary','mechanical'):
        result['design_tools'] = [check(name) for name in (('gear.envelope','gear.carrier','gear.color','gear.motion') if design['text_kind']=='planetary' else ('solid.build', 'solid.measure'))]
        if design['text_kind'] == 'mechanical':
            from .mechanical import TOOLS
            from .harness import design_inputs
            if result['binding']['run_id']:
                result['design_inputs'] = design_inputs(project, result['binding']['run_id'])
            result['design_tools'] = [check(name) for name in TOOLS]
        result['design_id'] = state.get('agent_design')
        failure=safe(project,'harness/latest-failure.json')
        if failure.is_file():
            latest=C.load(failure)
            if latest['context_id']==result['context_id']:
                from .harness import diagnosis
                result['design_failure']=dict(diagnosis(project,latest['id']),diagnosis_id=latest['id'])
    from .assistant import settings
    try:
        options = settings(workspace)
    except ValueError:
        options = None
    result['capabilities']['configured_local_model'] = options['model'] if options else None
    result['stages'] = []
    if result['binding']['run_id']:
        from .runtime import load_run
        from .v3 import stage_order, is_v3
        run, _, pipe = load_run(project, result['binding']['run_id'])
        if result['cad']:
            from .cad import validate
            spec = C.load(safe(run, 'design.snapshot.json'))['cad']
            result['current_parameters_mm'] = validate(spec['parameters'])
        last = result['messages'][-1] if result['messages'] else {}
        if last.get('print_feedback') and last['binding']==result['binding']:
            result['print_feedback']=last['print_feedback']
        if last.get('selection') and last['binding'] == result['binding']:
            from .selection import read_selection, load_surface, resolve
            meta, _, _, data = load_surface(project, run.name)
            result['current_selection'] = resolve(meta, read_selection(project, last['selection_id']), data)
            if (meta['kind']=='mesh' and not meta.get('parts') and not meta.get('colors') and not meta.get('mount')
                    and pipe['stages']['generate']['kind']=='manual' and not state.get('agent_design')):
                from .capabilities import TOOLS as available_tools
                result['selection_tools'] = [check(key) for key in available_tools if key.startswith('mesh.')]
        result['capabilities']['stage_proposal'] = True
        for key in stage_order(pipe):
            config = pipe['stages'][key]
            result['stages'].append({'id': key, 'kind': config['kind'],
                                     'operation': config.get('operation'),
                                     'input_roles': [item['role'] for item in config.get('inputs', [])] if is_v3(pipe) else [],
                                     'output_roles': [item['role'] for item in config.get('outputs', [])] if is_v3(pipe) else []})
    if conversation(project)['context_id'] != result['context_id']:
        raise ValueError('Project changed while reading context; retry')
    return result


def command(args):
    workspace = C.workspace()
    project = C.project(workspace, args.project)
    if args.operation in ('send', 'reply'):
        text = sys.stdin.read(8001) if args.text == '-' else args.text
    if args.operation == 'context':
        result = context(workspace, project)
    else:
        if args.operation == 'suggest':
            from .assistant import suggest
            row = suggest(workspace, args.project, args.context_id, args.request_id)
        elif args.operation == 'send':
            row = send(workspace, args.project, args.request_id, args.context_id, text)
        else:
            with lock(workspace):
                row = _append(project, args.request_id, args.context_id, text, 'agent',
                              args.kind, args.to, args.target)
        result = {'schema': 'fdm.agent.receipt.v1', 'message': row}
    print(json.dumps(result, ensure_ascii=False, indent=2))


def register(sp):
    parser = sp.add_parser('agent', help='Read project context and exchange messages locally')
    parser.add_argument('project')
    parser.set_defaults(fn=command)
    actions = parser.add_subparsers(dest='operation', required=True)
    actions.add_parser('context', help='Export the full dialogue and current project state as JSON')
    for name in ('send', 'reply', 'suggest'):
        child = actions.add_parser(name)
        child.add_argument('--context-id', required=True)
        child.add_argument('--request-id', required=True)
        if name == 'suggest':
            continue
        child.add_argument('--text', required=True, help='Message or - for stdin')
        if name == 'reply':
            child.add_argument('--to', required=True, help='Pending user message ID')
            child.add_argument('--kind', choices=KINDS, default='answer')
            child.add_argument('--target', help='Preview a stage in a proposal, without executing it')
