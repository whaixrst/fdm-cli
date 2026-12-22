"""Read-only, machine-readable Agent handoff for a Run.

This command suggests the *next permitted workflow action*. It never approves,
edits a Run, selects a filament, or submits a print.
"""
from .runtime import get
from .run_policy import action_for_run


def next_action(args):
    _, _, run, manifest, pipe = get(args, verify_inputs=False)
    return action_for_run(run, manifest, pipe)
