"""Shared Run decisions. Reading an action never authorizes a write or approval."""
from .delivery_policy import check_completion
from .v3 import stage_order
from .run_view import plan_detail, source_mesh_stage
from .stage_transactions import pending_transactions


FINISHED = ('done', 'approved', 'skipped')


def next_gate_stage(manifest, pipe):
    """Bound a continuation at the next planner or manual stage."""
    for name in stage_order(pipe):
        if manifest['stages'][name]['status'] in FINISHED:
            continue
        config = pipe['stages'][name]
        if config['kind'] == 'manual' or (config['kind'] == 'dfam' and
                                         config.get('operation') in ('plan', 'plan_v2')):
            return name
    return None


def retry_blocker(config, record):
    if record['status'] not in ('failed', 'running'):
        return 'No failed or interrupted stage to retry'
    if config['kind'] in ('manual', 'skip'):
        return 'Manual stages use artifact import and confirmation instead of retry'
    if record.get('prompt_id') or record.get('submission_uncertain'):
        return 'ComfyUI job state is uncertain; inspect the external queue before retrying'
    return None


def manual_plan(run, manifest, pipe, config):
    if config['kind'] == 'dfam' and config.get('operation') in ('manufacture', 'manufacture_v2'):
        plan = plan_detail(run, manifest, pipe)
        if plan and plan.get('decision') == 'manual_required':
            return plan
    return None


def action_for_run(run, manifest, pipe, *, validate_completed=True):
    order = stage_order(pipe)
    result = {
        'schema': 'fdm.agent.next.v1', 'run_id': run.name,
        'run_status': manifest['status'], 'retry_allowed': False,
        'stage': None, 'action': 'release_reviewed_run',
        'requires_human': True, 'reason': 'All stages have completed',
    }
    try:
        pending = pending_transactions(run)
    except (ValueError, OSError) as exc:
        result.update(action='inspect_invalid_evidence', reason=str(exc))
        return result
    if pending:
        result.update(stage=pending[0], action='recover_stage_commit', requires_human=True,
                      reason='Resume the Run or retry the import to recover the interrupted stage commit')
        return result
    if validate_completed:
        if (set(manifest['stages']) != set(order) or
                all(row['status'] in FINISHED for row in manifest['stages'].values())):
            from ..validators.gate import report as validate_run
            validation = validate_run(run, manifest)
            if validation['ok']:
                result['validation_grade'] = validation['validation_grade']
            else:
                result.update(action='inspect_invalid_evidence', requires_human=True,
                              reason='Final validation blocked: ' + '; '.join(validation['issues'][:5]))
            return result
        # Keep the lightweight Web path separate. The CLI should not tell an
        # operator to resume when a required frozen input is already missing.
        from ..validators.frozen_evidence import verify_frozen_evidence
        try:
            verify_frozen_evidence(run, manifest, pipe)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            result.update(action='inspect_invalid_evidence', reason=str(exc))
            return result
    for name in order:
        record = manifest['stages'][name]
        status = record['status']
        if status in FINISHED:
            if status != 'skipped':
                try:
                    check_completion(pipe, name, record)
                except ValueError as exc:
                    result.update(stage=name, action='inspect_invalid_evidence', reason=str(exc))
                    return result
            continue
        kind = pipe['stages'][name]['kind']
        result['stage'] = name
        plan = manual_plan(run, manifest, pipe, pipe['stages'][name])
        if plan:
            repair = manifest.get('geometry_repair')
            if isinstance(repair, dict) and repair.get('successor'):
                result.update(stage=plan['stage'], action='review_repaired_run',
                              requires_human=True, repair_run=repair['successor'],
                              reason='Repaired source is waiting in run ' +
                                     str(repair['successor']))
                return result
            result.update(stage=plan['stage'], action='manual_manufacturing_required',
                          requires_human=True,
                          reason='No safe automatic geometry operator: ' +
                                 ', '.join(plan.get('blockers', [])))
            return result
        if status in ('running', 'failed'):
            blocker = retry_blocker(pipe['stages'][name], record)
            result['retry_allowed'] = blocker is None
            if blocker:
                result['retry_blocker'] = blocker
        if status in ('running', 'failed') and record.get('submission_uncertain'):
            result.update(action='inspect_ambiguous_submission', requires_human=True,
                          reason='ComfyUI may have accepted a prior prompt; do not resubmit')
        elif status in ('running', 'failed') and record.get('prompt_id'):
            result.update(action='inspect_or_resume_existing', requires_human=True,
                          reason='Existing ComfyUI prompt. Inspect the queue and use CLI resume without --retry')
        elif status == 'failed':
            result.update(action='inspect_failed_stage', requires_human=True,
                          reason=record.get('error', 'Check stage logs and archived artifacts'))
        elif status == 'running':
            result.update(action='inspect_or_resume_existing', requires_human=True,
                          reason='Check process state before resuming an interrupted stage')
        elif kind == 'manual' or status == 'awaiting_review':
            repair = manifest.get('geometry_repair')
            source = None
            repaired = (isinstance(repair, dict) and repair.get('predecessor')) or bool(
                manifest.get('repair_history'))
            if status == 'awaiting_review' and repaired:
                try:
                    source = source_mesh_stage(pipe)
                except ValueError:
                    source = None
            if source and name == source:
                result.update(action='approve_repaired_source', requires_human=True,
                              reason='Repaired source.glb is waiting for human approval')
            else:
                result.update(action='human_import_and_approve', requires_human=True,
                              reason='Manual evidence and explicit approval are required')
        else:
            result.update(action='execute_pending_stage', requires_human=False,
                          reason='Ready for normal FDM CLI dependency and quality checks')
        break
    else:
        if not validate_completed:
            result.update(action='validate_run', requires_human=True,
                          reason='Dashboard status only; run fdm validate to recheck the current evidence')
            return result
    return result
