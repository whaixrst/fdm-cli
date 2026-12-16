"""P2 sliced-toolpath audit adapter, after a genuine Bambu slicing stage."""
from .base import EngineAdapter
from ..core import common as C
from ..core.artifact import safe, sha
from ..dfam.contracts import file_sha
from ..parts.contracts import verify_manifest
from ..slicing.audit import audit_3mf


class SlicerAuditAdapter(EngineAdapter):
    @staticmethod
    def validate_stage(options):
        if ({x.get('role') for x in options.get('inputs', [])} !=
                {'sliced-project', 'parts-manifest'} or
                {x.get('role') for x in options.get('outputs', [])} !=
                {'slice-report'}):
            raise ValueError('slice-audit stage requires sliced-project and parts-manifest')
        if options.get('outputs', [{}])[0].get('path') != 'slice-validation.json':
            raise ValueError('slice-audit output must be slice-validation.json')
        for key, minimum, maximum in [('max_tool', 0, 31),
                                      ('min_layer_count', 1, 100)]:
            val = options.get(key, 15 if key == 'max_tool' else 2)
            if type(val) is not int or not minimum <= val <= maximum:
                raise ValueError('Invalid slicing audit policy: ' + key)

    def execute(self, context):
        self.validate_stage(context.options)
        def source(role):
            row = next(x for x in context.options['inputs'] if x['role'] == role)
            rec = context.manifest['stages'][row['from_stage']]
            item = next(x for x in rec['typed_artifacts'] if x['role'] == role)
            path = safe(context.run / row['from_stage'], item['path'])
            if sha(path) != item['sha256']:
                raise ValueError('Slicing input changed')
            return path

        sliced = source('sliced-project')
        parts = source('parts-manifest')
        verify_manifest(parts, require_mapped=True)
        report = audit_3mf(sliced, file_sha(parts),
                           max_tool=context.options.get('max_tool', 15),
                           min_layer_count=context.options.get('min_layer_count', 2))
        report['material_mapping_verified_from_toolpath'] = False
        C.dump(safe(context.run / context.stage, 'slice-validation.json'), report)
        if not report['basic_toolpath_ok']:
            raise ValueError('Sliced G-code failed minimum toolpath checks')
