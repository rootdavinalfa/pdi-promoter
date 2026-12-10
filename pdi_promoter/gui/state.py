from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .. import flow
from ..model import Finding
from ..profiles import Profile
from ..settings import Settings


@dataclass
class AppState:
    settings: Settings
    profiles: list[Profile]
    profile: Profile
    mode: str = "single"
    inputs: flow.Inputs | None = None
    run: flow.PreparedRun | None = None
    confirmed: bool = False
    diff_viewed: bool = False
    # Fields the screens read; declared here so no screen ever edits state.py.
    product_dir: Path | None = None
    output_name: str = ""
    log: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    active_diff: str | None = None          # ArtifactKey.label() currently open in the Diff tab
    review_tab: str = "mapping"

    def set_inputs(self, inputs: flow.Inputs | None) -> None:
        # Any load invalidates the confirmation and the prepared run: they
        # described the previous files.
        self.inputs = inputs
        self.run = None
        self.confirmed = False
        self.diff_viewed = False
        self.findings = list(inputs.findings) if inputs is not None else []
        self.recompute_blockers()

    def recompute_blockers(self) -> list[str]:
        if self.run is not None:
            self.findings = list(self.run.findings)
            subject = self.run
        else:
            subject = self
        self.blockers = flow.promote_blockers(subject, self.confirmed, self.diff_viewed)
        return self.blockers
