"""Command-line entry point; business logic is delegated to core modules."""
import argparse
from .core.diagnostics import invocation, event, error_fields
from .core.common import STAGES, ROUTES, dump, load, create, slug, workspace, project
from .core.workspace import ROOT_AGENT, init, doctor
from .core.project import PROJECT_AGENT, new, new_run, status

__all__ = [
    "STAGES", "ROUTES", "dump", "load", "create", "slug", "workspace", "project",
    "ROOT_AGENT", "init", "doctor", "PROJECT_AGENT", "new", "new_run", "status", "main",
]

def _repair_file_before_run(args):
    """Move an optional GLB so argparse can see it.

    ``repair PROJECT --run RUN FILE`` puts the optional path after an option.
    argparse then reports that path as unrecognized. The path before ``--run`` parses.
    """
    if '--run' not in args:
        return args
    at = args.index('--run')
    if at + 1 >= len(args) or len(args[:at]) >= 2:
        return args
    tail = args[at + 2:]
    files = [item for item in tail if not str(item).startswith('-')]
    if len(files) != 1:
        return args
    chosen = files[0]
    rest = [item for item in tail if item != chosen]
    return args[:at] + [chosen] + args[at:at + 2] + rest


class _CommandParser(argparse.ArgumentParser):
    def parse_known_args(self, args=None, namespace=None):
        if args is not None and self.prog.rsplit(maxsplit=1)[-1] == 'repair':
            args = _repair_file_before_run(list(args))
        return super().parse_known_args(args, namespace)


def help_command(args):
    args.help_parser.print_help()


def main(argv=None):
    ap=_CommandParser(prog='fdm', description='AI FDM production workbench', add_help=False,
                      epilog='Common commands: fdm help, fdm version, fdm check, fdm update, fdm web.')
    from . import __version__
    ap.add_argument('-h', '--help', action='help', help=argparse.SUPPRESS)
    ap.add_argument('--version', action='version', version='fdm '+__version__, help=argparse.SUPPRESS)
    ap.add_argument('--verbose', action='store_true', help='Echo diagnostic events to stderr; JSONL logs are always saved')
    sp=ap.add_subparsers(dest='cmd',required=True)
    sp.add_parser('help', help='Show all commands and usage').set_defaults(fn=help_command, help_parser=ap)
    from .tool_update import register as register_tool_commands
    register_tool_commands(sp)
    p=sp.add_parser('init',help='Initialize workspace without overwriting existing files')
    p.add_argument('path',nargs='?',default='.')
    p.set_defaults(fn=init)
    p=sp.add_parser('new',help='Create a model project')
    p.add_argument('name')
    p.add_argument('--series',default='misc')
    p.add_argument('--title')
    p.add_argument('--brief', help='Initial project requirement')
    p.add_argument('--text-kind', choices=('art', 'engineering', 'organizer', 'planetary', 'mechanical'), help='Text project, requires --brief')
    p.add_argument('--route',choices=ROUTES,default='reconstruction')
    p.set_defaults(fn=new)
    p=sp.add_parser('new-run',help='Create a versioned run and design snapshot')
    p.add_argument('project')
    p.add_argument('--route',choices=ROUTES)
    p.add_argument('--request-id', help='Reuse the same 32-character hex ID to retry a Run creation safely')
    p.set_defaults(fn=new_run)
    p=sp.add_parser('status',help='List projects and latest run')
    p.add_argument('project',nargs='?')
    p.set_defaults(fn=status)
    p=sp.add_parser('doctor',help='Check configured tools and local GPU')
    p.set_defaults(fn=doctor)
    from .core.log_policy import prune_command
    p=sp.add_parser('logs-prune',help='Remove expired diagnostic logs; preserve active logs and model artifacts')
    p.add_argument('--dry-run',action='store_true')
    p.set_defaults(fn=prune_command)
    from .core.smoke import smoke
    p=sp.add_parser('smoke',help='Run selected real engines in an isolated diagnostic directory; never print')
    p.add_argument('--blender',action='store_true')
    p.add_argument('--bambu-project',metavar='3MF')
    p.add_argument('--comfy-workflow',metavar='API_JSON')
    p.add_argument('--output-node',action='append',default=[])
    p.add_argument('--upload',action='append',default=[],metavar='NODE.inputs.FIELD=FILE')
    p.add_argument('--timeout',type=int,default=1800)
    p.set_defaults(fn=smoke)
    from .core.commands import register
    from .core.workflow_commands import add_commands
    register(sp)
    add_commands(sp)
    from .web.server import add_commands as add_web_commands
    add_web_commands(sp)
    from .core import harness
    harness.add_commands(sp)
    from .core import delivery
    delivery.register(sp)
    from .core.session import add_commands as session_commands
    session_commands(sp)
    for parser in sp.choices.values():
        parser.add_argument('--verbose', action='store_true', default=argparse.SUPPRESS, help='Echo diagnostic events to stderr')
    args=ap.parse_args(argv)
    if args.cmd == 'version' and args.project is not None and args.operation is None:
        sp.choices['version'].error('a design snapshot operation is required when a project is specified')
    with invocation(args) as log:
        event('cli.start', version=__version__, log_path=str(log.path), retry=getattr(args,'retry',False), until=getattr(args,'until',None))
        try:
            args.fn(args)
        except KeyboardInterrupt:
            event('cli.interrupted',level='WARNING',exit_code=130)
            ap.exit(130,f'Interrupted. Diagnostic log: {log.path}\n')
        except Exception as exc:
            fields=error_fields(exc)
            event('cli.failed',level='ERROR',exit_code=1,**fields)
            ap.exit(1,f'Error: {fields["message"]}\nDiagnostic log: {log.path}\n')
        event('cli.finished',exit_code=0)
        return 0

if __name__=='__main__':
    raise SystemExit(main())
