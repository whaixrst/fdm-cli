"""Run use cases shared by the CLI, local dashboard and confirmed proposals."""
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from . import common as C
from .artifact import safe, sha
from .execution import approve, execute, import_artifacts
from .pipeline import standard_recolor
from .run_policy import action_for_run, next_gate_stage
from .runtime import get, load_run, lock, read_run
from .v3 import stage_name


@dataclass(frozen=True)
class ExecutionRequest:
    project: str
    run: str
    base_sha256: str
    until: str | None
    retry: bool
    proposal: dict | None
    context_id: str | None = None
    paint_only: bool = False


def plan_execution(workspace, project_id, run_id, *, retry=False, confirmed_stopped=False,
                   proof=None, optional=False, workbench=False, expected_stage=None, context_id=None):
    """Inspect a request without refreshing the Pipeline or starting an engine."""
    project = C.project(workspace, project_id)
    run, _ = read_run(project, run_id)
    baseline = sha(safe(run, 'manifest.json'))
    _, manifest, pipe = load_run(project, run_id, verify_inputs=False)
    paint_only = False
    if proof is not None:
        from .assistant import check_proposal
        if retry:
            raise ValueError('Proposals cannot retry interrupted jobs')
        check_proposal(project, run, manifest, pipe, proof)
        until = 'recolor'
    else:
        step = action_for_run(run, manifest, pipe)
        if retry:
            if confirmed_stopped is not True:
                raise ValueError('Confirm the external process or engine has stopped before retrying')
            if not step['retry_allowed']:
                raise ValueError(step.get('retry_blocker') or step['reason'])
        elif step['action'] != 'execute_pending_stage':
            if optional:
                return None
            raise ValueError('Cannot execute the next stage now: ' + step['reason'])
        staged = workbench and pipe.get('route') == 'recolor' and standard_recolor(pipe)
        bound = expected_stage is not None or context_id is not None
        if staged and step['stage'] == 'slice' and not bound:
            raise ValueError('请在当前版本单独确认开始切片')
        paint_only = staged and step['stage'] == 'recolor'
        if bound or paint_only:
            from .dialogue import conversation
            current = conversation(project)
            if (current['binding']['run_id'] != run_id or current['binding']['manifest_sha256'] != baseline
                    or (bound and (step['stage'] != expected_stage or context_id != current['context_id']))):
                raise ValueError('当前版本、步骤或需求已变化，请刷新后重新确认')
            context_id = current['context_id']
        until = 'recolor' if paint_only else next_gate_stage(manifest, pipe)
    return ExecutionRequest(project_id, run_id, baseline, until, retry, proof, context_id, paint_only)


def run_to_gate(workspace, request, on_gate=None):
    """Recheck a queued request under the writer lock and stop at the next decision."""
    with lock(workspace):
        run, manifest, pipe = get(request, workspace=workspace, verify_inputs=False)[2:]
        if sha(safe(run, 'manifest.json')) != request.base_sha256:
            raise ValueError('Run changed after scheduling; refresh before continuing')
        if request.context_id is not None:
            from .dialogue import conversation
            if conversation(C.project(workspace, request.project))['context_id'] != request.context_id:
                raise ValueError('Task context changed after scheduling')
        args = SimpleNamespace(project=request.project, run=request.run,
                               retry=request.retry, until=request.until)
        if request.proposal is not None or request.paint_only:
            args.until, args.target, args.proposal = None, 'recolor', request.proposal
            execute(args, workspace=workspace, locked=True)
            return
        # Each pass must finish at least one new stage to cross another planner.
        for _ in range(len(pipe['stages'])):
            previous = {key: row['status'] for key, row in manifest['stages'].items()}
            execute(args, workspace=workspace, locked=True)
            _, _, run, manifest, pipe = get(args, workspace=workspace, verify_inputs=False)
            if previous == {key: row['status'] for key, row in manifest['stages'].items()}:
                break
            if action_for_run(run, manifest, pipe, validate_completed=False)['action'] != 'execute_pending_stage':
                break
            args.retry = False
            args.until = next_gate_stage(manifest, pipe)
            if on_gate:
                on_gate(args.until)


def approve_stage(workspace, args, *, create_review=False, text=None):
    """Optional text evidence and explicit approval share one lock and one Run."""
    if not isinstance(args.stage, str) or not args.stage:
        raise ValueError('stage is required')
    if not args.by.strip() or not args.note.strip():
        raise ValueError('Human reviewer name and review note required')
    if text is not None and (not isinstance(text, str) or len(text.strip()) > 40000):
        raise ValueError('Review note must be text of at most 40000 characters')
    with lock(workspace):
        _, project, _, manifest, pipe = get(args, workspace=workspace, verify_inputs=False)
        if hasattr(args, 'context_id'):
            from .dialogue import conversation
            current = conversation(project)
            if (current['context_id'] != args.context_id
                    or current['binding']['run_id'] != args.run):
                raise ValueError('需求或版本已变化，请刷新后重新核对验收内容')
        stage = stage_name(pipe, args.stage)
        config, record = pipe['stages'][stage], manifest['stages'][stage]
        result = dict(stage=stage, approved=True)
        if (create_review and config['kind'] == 'manual' and not record.get('artifacts')
                and record['status'] in ('pending', 'awaiting_review', 'failed')):
            outputs = config.get('outputs', [])
            output = PurePosixPath(outputs[0]['path']) if len(outputs) == 1 else None
            if not output or len(output.parts) != 1 or output.suffix.lower() not in ('.md', '.txt'):
                raise ValueError('Import the declared stage artifacts before confirmation')
            with TemporaryDirectory() as folder:
                target = Path(folder) / output.name
                target.write_text(f'# 人工验收记录\n\n- Run: {args.run}\n- Stage: {stage}\n'
                                  f'- Reviewer: {args.by}\n\n{(text or "").strip() or args.note}\n',
                                  encoding='utf-8')
                upload = SimpleNamespace(project=args.project, run=args.run, stage=stage, files=[str(target)])
                import_artifacts(upload, locked=True, workspace=workspace)
                result['review_file'] = target.name
        elif text and text.strip():
            raise ValueError('Review text cannot replace existing evidence')
        approve(args, locked=True, workspace=workspace)
        return result


def approve_command(args):
    text = getattr(args, 'review_text', None)
    return approve_stage(C.workspace(), args, create_review=text is not None, text=text)
