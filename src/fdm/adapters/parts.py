"""P1 independent-part export with explicit filament assignments."""
from pathlib import Path

from .base import EngineAdapter
from ..core import common as C
from ..core.artifact import safe, sha
from ..core.diagnostics import event
from ..core.process import log_command
from ..core.runtime import location
from ..dfam.contracts import file_sha
from ..parts.contracts import stage_config, verify_manifest
from ..dfam.plan_v2 import VERIFICATION_V2


class PartsAdapter(EngineAdapter):
    @staticmethod
    def validate_stage(options):
        stage_config(options)
        refs = options.get('inputs', [])
        outs = options.get('outputs', [])
        if (len(refs) != 2 or {r.get('role') for r in refs} !=
                {'manufactured-mesh', 'verification-report'} or
                len(outs) != 1 or outs[0].get('role') != 'parts-manifest' or
                outs[0].get('path') != 'parts.json'):
            raise ValueError('parts stage requires manufactured mesh + verification report and parts.json')

    def execute(self, ctx):
        self.validate_stage(ctx.options)
        def source(role):
            row = next(x for x in ctx.options['inputs'] if x['role'] == role)
            record = ctx.manifest['stages'][row['from_stage']]
            typed = next(x for x in record['typed_artifacts'] if x['role'] == role)
            p = safe(ctx.run / row['from_stage'], typed['path'])
            if sha(p) != typed['sha256']:
                raise ValueError('Upstream part source changed')
            return p

        model, verification = source('manufactured-mesh'), source('verification-report')
        report = C.load(verification)
        if report.get('decision') == 'no_change':
            ready = (report.get('schema') == VERIFICATION_V2 and report.get('ready_for_parts') is True
                     and report.get('source_preserved_unchanged') is True and report.get('issues') == []
                     and report.get('source_sha256') == report.get('manufactured_sha256'))
        else:
            ready = report.get('operation_effective') is True
        if not ready:
            raise ValueError('Parts require a verified manufactured or unchanged model')
        if report.get('manufactured_sha256') != file_sha(model):
            raise ValueError('Manufactured model hash and verification disagree')
        exe_name = ctx.config.get('blender_exe')
        if not exe_name:
            raise ValueError('Missing blender_exe')
        exe = location(ctx.workspace, exe_name)
        if not exe.is_file():
            raise ValueError('Blender executable is missing')
        worker = Path(__file__).resolve().parents[1] / 'parts' / 'blender_worker.py'
        conf = safe(ctx.run / ctx.stage, 'material-config.json')
        material_config = {'material_map': ctx.options['material_map'],
                           'filaments': ctx.options['filaments']}
        if 'auto_material_assignment' in ctx.options:
            material_config['auto_material_assignment'] = ctx.options['auto_material_assignment']
        C.dump(conf, material_config)
        result = safe(ctx.run / ctx.stage, 'parts.json')
        part_dir = safe(ctx.run / ctx.stage, 'parts')
        log_command([str(exe), '--background', '--factory-startup',
                     '--python-exit-code', '1', '--python', str(worker), '--',
                     str(model), str(part_dir), str(result), str(conf)],
                    ctx.run, ctx.stage, ctx.timeout)
        manifest = verify_manifest(result, require_mapped=True)
        if manifest['source_sha256'] != file_sha(model):
            raise ValueError('Part manifest source hash mismatch')
        event('parts.exported',stage=ctx.stage,count=len(manifest['parts']),
              all_mapped=manifest['all_materials_mapped'])
