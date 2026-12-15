"""Load installed scaffold resources and copy missing files without overwriting."""
import json
from importlib.resources import files
from pathlib import PurePosixPath
from .common import create


def _resource(scope, name=''):
    if scope not in ('workspace', 'project'):
        raise ValueError('Unknown template scope: '+scope)
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or '\\' in name:
        raise ValueError('Invalid template path: '+name)
    item = files('fdm.resources').joinpath('templates', scope)
    for part in path.parts:
        item = item.joinpath(part)
    return item


def template_text(scope, name):
    return _resource(scope, name).read_text(encoding='utf-8')


def template_json(scope, name):
    return json.loads(template_text(scope, name))


def install_file(scope, name, destination):
    create(destination, template_text(scope, name))


def install_tree(scope, destination):
    def walk(node, target):
        for child in sorted(node.iterdir(), key=lambda x: x.name):
            path = target / child.name
            if child.is_dir():
                walk(child, path)
            elif child.is_file():
                create(path, child.read_text(encoding='utf-8'))
    walk(_resource(scope), destination)
