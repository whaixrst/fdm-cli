"""CLI command registration and plan output."""
import json
from pathlib import Path
from . import common as C
from .pipeline import pipeline
from .execution import execute, import_artifacts
from .run_service import approve_command
from .geometry_repair import submit_repaired_source
from .pipeline_refresh import refresh_run_pipeline
from .repair_harness import repair_brief as harness_brief, evaluate_repair_candidate
from .release import compare, release, verify_release
from .agent_handoff import next_action
from .run_policy import action_for_run
from .run_view import run_snapshot, print_report
from ..validators.gate import validate
from ..slicing.package_receipt import receipt_draft
S=C.STAGES

def plan(a):
    w=C.workspace()
    p=C.project(w,a.project)
    d=C.load(p/'design.json')
    from .dialogue import cad_blocked
    if d.get('text_kind') in ('engineering', 'organizer', 'planetary', 'mechanical'):
        from .session import ensure
        if (active := ensure(p, persist=False).get('active_run')):
            from .runtime import load_run
            run, _, pipe = load_run(p, active)
            print(json.dumps({'project': a.project, 'design': C.load(run / 'design.snapshot.json'),
                              'pipeline': pipe}, ensure_ascii=False, indent=2))
            return
    if cad_blocked(d):
        print(json.dumps({'project': a.project, 'design': d, 'pipeline': None,
                          'blocked': 'cad_unavailable'}, ensure_ascii=False, indent=2))
        return
    pipe=pipeline(w,p,d['route'])
    print(json.dumps({'project':a.project,'design':d,'pipeline':pipe},ensure_ascii=False,indent=2))
def agent_next(args):
    print(json.dumps(next_action(args),ensure_ascii=False,indent=2))


def package_receipt(args):
    from .runtime import get, lock
    from .v3 import is_v3, stage_name, require_dependencies
    with lock(C.workspace()):
        _, _, run, manifest, pipe = get(args)
        if not is_v3(pipe):
            raise ValueError('Package receipts require Pipeline v3')
        stage = stage_name(pipe, args.stage)
        require_dependencies(run, manifest, pipe, stage)
        draft = receipt_draft(run, manifest, pipe['stages'][stage], Path(args.file).absolute())
    print(json.dumps(draft, ensure_ascii=False, indent=2))


def report(args):
    from .runtime import get
    if args.run is None:
        workspace = C.workspace()
        project = C.project(workspace, args.project)
        from .session import ensure
        state = ensure(project)
        if not state['active_run']:
            raise ValueError('No active Run; create one with fdm session ' +
                             args.project + ' --new-run')
        args.run = state['active_run']
    _, _, run, manifest, pipe = get(args)
    data = run_snapshot(run, manifest, pipe)
    next_step = action_for_run(run, manifest, pipe)
    if args.json:
        print(json.dumps({**data, 'next': next_step}, ensure_ascii=False, indent=2))
    else:
        print_report(data, next_step)


def repair_brief(args):
    print(json.dumps(harness_brief(C.workspace(), args.project, args.run), indent=2))


def repair_eval(args):
    report = evaluate_repair_candidate(
        C.workspace(), args.project, args.run, args.file,
        render=args.render, promote=args.promote)
    print(json.dumps(report, indent=2))
    if args.require_pass and not report['ready']:
        raise ValueError('Repair candidate is not ready: ' +
                         ', '.join(report.get('screen_blockers') or
                                   [w for w in report.get('warnings', [])] or
                                   [(report.get('plan') or {}).get('decision', 'unknown')]))


def refresh_pipeline_cmd(args):
    result = refresh_run_pipeline(C.workspace(), args.project, args.run,
                                  reason=getattr(args, 'reason', None))
    print(json.dumps(result, ensure_ascii=False, indent=2))


def repair(args):
    result = submit_repaired_source(C.workspace(), args.project, args.run, args.file or None)
    print('Loaded repaired GLB into run ' + result['run_id'])
    if result['approved']:
        print('Source stage is already approved. This command did not resume manufacture.')
        return
    print('Explicit approval is required. This command did not approve or resume manufacture.')
    print('  Approve: fdm approve ' + args.project + ' --run ' + result['run_id'] +
          ' ' + result['source_stage'] + ' --by NAME --note "..."')
    print('  Then: fdm resume ' + args.project + ' --run ' + result['run_id'] + ' --until plan')
    print('  A plan that still requires manual geometry review will stop there.')


def register(sp):
    from .metrics import metrics_command
    p = sp.add_parser('metrics', help='Summarize retained workspace timing, conflicts and retry events as JSON')
    p.add_argument('project', nargs='?', help='Filter by SERIES/SLUG')
    p.add_argument('--run', help='Filter a project by Run ID')
    p.set_defaults(fn=metrics_command)

    from . import assembly, cad, candidates, dialogue, versions
    assembly.register(sp)
    candidates.register(sp)
    cad.register(sp)
    dialogue.register(sp)
    versions.register(sp)
    p=sp.add_parser('plan',help='Show design and resolved route plan')
    p.add_argument('project')
    p.set_defaults(fn=plan)
    def cmd(name,fn,help):
        p=sp.add_parser(name,help=help)
        p.add_argument('project')
        p.add_argument('--run',required=True)
        p.set_defaults(fn=fn)
        return p
    from .changes import impact_command, fork_command
    p = cmd('impact', impact_command, 'Preview declared dependencies and downstream impact as JSON')
    p.add_argument('--stage', required=True)
    p = cmd('fork-recolor', fork_command, 'Branch a frozen recolor source for a new color plan')
    p.add_argument('--painted', action='store_true', help='Use verified painted output instead of original source')
    p.add_argument('--base-sha256', required=True, help='Manifest digest from impact')
    p.add_argument('--request-id', required=True, help='32 lowercase hex characters for idempotency')
    for name in ('run','resume'):
        p=cmd(name,execute,'Execute pending stages; stop at manual gates')
        goal = p.add_mutually_exclusive_group()
        goal.add_argument('--target', help='Execute only this stage and its dependencies')
        goal.add_argument('--until',help='Stop after stage ID (v2 aliases or v3 stage name)')
        p.add_argument('--retry',action='store_true',help='Retry failed external command after verifying it stopped; archives partial outputs')
    p=cmd('slice',lambda a:execute(a,only='slice'),'Run through slicing; respects preceding gates')
    p.add_argument('--retry',action='store_true',help='Retry failed external command after verifying it stopped')
    p=cmd('refresh-pipeline', refresh_pipeline_cmd,
          'Refresh frozen Run pipeline options for failed or pending stages; does not execute')
    p.add_argument('--reason', help='Optional audit reason recorded in pipeline_history')
    p=sp.add_parser('repair', help='Load the project repaired GLB into the current Run; does not approve or manufacture')
    p.add_argument('project')
    p.add_argument('--run', required=True)
    p.add_argument('file', nargs='?', help='Defaults to assets/repaired/source.glb, or the single repaired GLB already in the project')
    p.set_defaults(fn=repair)
    p=cmd('import',import_artifacts,'Import manual outputs')
    p.add_argument('stage')
    p.add_argument('files',nargs='+')
    p=sp.add_parser('repair-brief', help='Show repair requirements, analysis metrics and plan blockers for a manual_required Run')
    p.add_argument('project')
    p.add_argument('--run', required=True)
    p.set_defaults(fn=repair_brief)
    p=sp.add_parser('repair-eval', help='Evaluate a repaired GLB with the DFAM analyze profile and plan gate')
    p.add_argument('project')
    p.add_argument('--run', required=True)
    p.add_argument('file')
    p.add_argument('--render', action='store_true', help='Render cached four-view previews for source and candidate')
    p.add_argument('--promote', action='store_true', help='Copy a passing candidate to assets/repaired/source.glb')
    p.add_argument('--require-pass', action='store_true', help='Exit nonzero unless the candidate passes the screen and plan gate')
    p.set_defaults(fn=repair_eval)
    p=cmd('approve',approve_command,'Record actual human review')
    p.add_argument('stage')
    p.add_argument('--by',required=True)
    p.add_argument('--note',required=True)
    p.add_argument('--review-text', help='Create the declared Markdown/text review before approval')
    p=cmd('package-receipt', package_receipt, 'Show a Bambu package receipt draft and observed object metadata; does not approve')
    p.add_argument('file', help='Actual unsliced Bambu Studio 3MF to inspect')
    p.add_argument('--stage', default='package')
    cmd('validate',validate,'Check hashes and artifact structure')
    cmd('next',agent_next,'Emit read-only next-stage action as machine-readable JSON')
    p=sp.add_parser('report',help='Show Run progress, artifacts, checks, blockers and log paths')
    p.add_argument('project')
    p.add_argument('--run',help='Run ID (defaults to the latest Run for the project)')
    p.add_argument('--json',action='store_true',help='Return the complete Run report as JSON for Agents')
    p.set_defaults(fn=report)
    p=cmd('compare',compare,'Compare two runs')
    p.add_argument('--other',required=True)
    p=cmd('release',release,'Publish immutable reviewed run')
    p.add_argument('--version',required=True)
    p.add_argument('--include-evidence', action='store_true',
                   help='Include original Run inputs and frozen workflows for independent verification')
    p = sp.add_parser('verify-release', help='Verify a complete evidence Release without the original workspace')
    p.add_argument('path', help='Release directory created with --include-evidence')
    p.set_defaults(fn=verify_release)
