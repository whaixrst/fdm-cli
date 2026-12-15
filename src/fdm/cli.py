"""Command-line entry point; business logic is delegated to core modules."""
import argparse, subprocess
from .core.common import STAGES, ROUTES, dump, load, create, slug, workspace, project
from .core.workspace import ROOT_AGENT, init, doctor
from .core.project import PROJECT_AGENT, new, new_run, status
def main(argv=None):
    ap=argparse.ArgumentParser(prog='fdm',description='AI FDM production workbench')
    from . import __version__
    ap.add_argument('--version',action='version',version='fdm '+__version__)
    sp=ap.add_subparsers(dest='cmd',required=True)
    p=sp.add_parser('init',help='Initialize workspace without overwriting existing files'); p.add_argument('path',nargs='?',default='.'); p.set_defaults(fn=init)
    p=sp.add_parser('new',help='Create a model project'); p.add_argument('name'); p.add_argument('--series',default='misc'); p.add_argument('--title'); p.add_argument('--route',choices=ROUTES,default='reconstruction'); p.set_defaults(fn=new)
    p=sp.add_parser('new-run',help='Create a versioned run and design snapshot'); p.add_argument('project'); p.add_argument('--route',choices=ROUTES); p.set_defaults(fn=new_run)
    p=sp.add_parser('status',help='List projects and latest run'); p.add_argument('project',nargs='?'); p.set_defaults(fn=status)
    p=sp.add_parser('doctor',help='Check configured tools and local GPU'); p.set_defaults(fn=doctor)
    from .core.commands import register
    register(sp)
    args=ap.parse_args(argv)
    try: args.fn(args)
    except (ValueError,OSError,KeyError,subprocess.SubprocessError,RuntimeError) as e: ap.exit(1,f'Error: {e}\n')
    return 0

if __name__=='__main__': raise SystemExit(main())
