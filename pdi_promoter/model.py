from __future__ import annotations

from dataclasses import dataclass

MODES = ("single", "repository")


@dataclass(frozen=True, order=True)
class ArtifactKey:
    kind: str
    directory: str
    name: str

    def label(self) -> str:
        return f"{self.kind}:{self.directory}/{self.name}"


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    message: str
    artifact: str | None = None
    connection: str | None = None


class Cancelled(Exception):
    pass
