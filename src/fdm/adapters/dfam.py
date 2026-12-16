"""DFAM v0.6 adapter: typed Run artifacts -> bounded plan -> Blender -> recheck."""
import json
from pathlib import Path

from ..adapters.base import EngineAdapter
from ..core import common as C
from ..core.artifact import checked_artifacts, safe
from ..core.diagnostics import event
from ..core.process import log_command
from ..core.runtime import location
from ..dfam.manufacturability import profile_config
from ..dfam.contracts import (ANALYSIS, EXECUTION, file_sha, make_plan,
                              make_verification, validate_options, validate_plan)


class DFAMAdapter(EngineAdapter):
    @staticmethod
    def validate_stage(options):
        validate_options(options)

    def _input(self, context, role):
        refs = [x for x in context.options.get('inputs', []) if x['role'] == role]
        if len(refs) != 1:
            raise ValueError('Missing unique DFAM input role: ' + role)
        stage = refs[0]['from_stage']
        record = context.manifest['stages'][stage]
        checked_artifacts(context.run, stage, record['artifacts'])
        matches = [x for x in record.get('typed_artifacts', []) if x['role'] == role]
        if len(matches) != 1:
            raise ValueError('Missing approved typed DFAM source: ' + role)
        entry = matches[0]
        path = safe(context.run / stage, entry['path'])
        if file_sha(path) != entry['sha256']:
            raise ValueError('DFAM input changed since approval: ' + role)
        return path

    @staticmethod
    def _output(context, role):
        matches = [x for x in context.options['outputs'] if x['role'] == role]
        if len(matches) != 1:
            raise ValueError('Missing unique DFAM output role: ' + role)
        path = safe(context.run / context.stage, matches[0]['path'])
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def _blender(context, arguments):
        exe = location(context.workspace, context.config.get('blender_exe', ''))
        if not context.config.get('blender_exe') or not exe.is_file():
            raise ValueError('Configured blender_exe is missing; configure and run fdm doctor')
        worker = Path(__file__).resolve().parent.parent / 'dfam' / 'blender_worker.py'
        if not worker.is_file():
            raise ValueError('Packaged DFAM Blender worker is missing')
        log_command([str(exe), '--background', '--factory-startup',
                     '--python-exit-code', '1', '--python', str(worker), '--',
                     *[str(x) for x in arguments]],
                    context.run, context.stage, context.timeout)

    def execute(self, context):
        validate_options(context.options)
        action = context.options['operation']
        event('dfam.operation.started', stage=context.stage, operation=action)
        if action == 'analyze':
            source = self._input(context, 'source-mesh')
            dest = self._output(context, 'geometry-report')
            profile = profile_config(context.options.get('manufacturability'))
            args = ['analyze', source, dest]
            if profile is not None:
                args.append(json.dumps(profile, sort_keys=True))
            self._blender(context, args)
        elif action == 'plan':
            source = self._input(context, 'source-mesh')
            analysis = self._input(context, 'geometry-report')
            data = C.load(analysis)
            value = make_plan(data, file_sha(source), file_sha(analysis),
                              context.options.get('policy'))
            C.dump(self._output(context, 'manufacturing-plan'), value)
            event('dfam.plan.created', decision=value['decision'], blockers=value['blockers'])
        elif action == 'manufacture':
            source = self._input(context, 'source-mesh')
            analysis = self._input(context, 'geometry-report')
            plan_file = self._input(context, 'manufacturing-plan')
            plan = C.load(plan_file)
            validate_plan(plan, file_sha(source))
            if plan['analysis_sha256'] != file_sha(analysis):
                raise ValueError('Manufacturing plan analysis provenance mismatch')
            if plan['decision'] == 'manual_required':
                raise ValueError('DFAM plan requires manual reconstruction: ' +
                                 ', '.join(plan.get('blockers', [])))
            output = self._output(context, 'manufactured-mesh')
            report = self._output(context, 'execution-report')
            self._blender(context, ['manufacture', source, output, report, plan_file])
            generated = C.load(report)
            if (generated.get('schema') != EXECUTION or
                    generated.get('source_sha256') != file_sha(source) or
                    generated.get('plan_sha256') != file_sha(plan_file) or
                    generated.get('output_sha256') != file_sha(output)):
                raise ValueError('DFAM Blender execution report/provenance mismatch')
        elif action == 'verify':
            source = self._input(context, 'manufactured-mesh')
            plan_file = self._input(context, 'manufacturing-plan')
            execution_file = self._input(context, 'execution-report')
            plan = C.load(plan_file)
            validate_plan(plan, plan['source_sha256'])
            execution = C.load(execution_file)
            if (execution.get('schema') != EXECUTION or
                    execution.get('plan_sha256') != file_sha(plan_file) or
                    execution.get('output_sha256') != file_sha(source) or
                    execution.get('source_sha256') != plan['source_sha256']):
                raise ValueError('Manufactured mesh does not match execution provenance')
            scan = self._output(context, 'geometry-report')
            profile = profile_config(plan['policy'].get('manufacturability'))
            args = ['analyze', source, scan]
            if profile is not None:
                args.append(json.dumps(profile, sort_keys=True))
            self._blender(context, args)
            geometry = C.load(scan)
            if geometry.get('schema') != ANALYSIS:
                raise ValueError('Invalid verification scan schema')
            report = make_verification(geometry, file_sha(source),
                                       file_sha(plan_file), plan)
            C.dump(self._output(context, 'verification-report'), report)
            event('dfam.verification.done', topology_ok=report['topology_ok'],
                  issues=report['issues'])
        else:
            raise ValueError('Unsupported DFAM operation')
        event('dfam.operation.completed', stage=context.stage, operation=action)
