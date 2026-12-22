"""Execution contract shared by all automatic adapters."""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

ADAPTER_KINDS = frozenset(('manual','skip','command','comfy','blender','bambu','dfam','parts','slice-audit','recolor','cad','silhouette','assembly'))

def timeout_seconds(options):
    value=options.get('timeout',1800)
    if type(value) is int and value>0:
        return value
    if isinstance(value,str) and value.isascii() and value.isdecimal() and int(value)>0:
        return int(value)
    raise ValueError('timeout must be a positive integer (seconds)')


@dataclass
class AdapterContext:
    workspace: Path
    project: Path
    run: Path
    stage: str
    options: dict
    config: dict
    manifest: dict

    @property
    def timeout(self):
        return timeout_seconds(self.options)

class EngineAdapter(ABC):
    @staticmethod
    def validate_stage(options):
        """Validate adapter-specific stage options before creating a Run.

        Adapters that do not have extra schema constraints may inherit this.
        """
        return None

    # True only for an adapter that can safely resume its existing submission.
    reusable_submission = False

    @abstractmethod
    def execute(self, context: AdapterContext) -> None:
        raise NotImplementedError

    def resume(self, context: AdapterContext) -> None:
        self.execute(context)
