"""Execution contract shared by all automatic adapters."""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

ADAPTER_KINDS = frozenset(('manual','skip','command','comfy','blender','bambu'))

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
        return int(self.options.get('timeout',1800))

class EngineAdapter(ABC):
    # True only for an adapter that can safely resume its existing submission.
    reusable_submission = False

    @abstractmethod
    def execute(self, context: AdapterContext) -> None:
        raise NotImplementedError

    def resume(self, context: AdapterContext) -> None:
        self.execute(context)
