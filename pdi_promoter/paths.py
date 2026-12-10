from __future__ import annotations

import os
from pathlib import Path

DEFAULT_FORBID_PATTERNS = ("10.23.30.74", "appcnndev")

_HOME_ENV = "PDI_PROMOTER_HOME"
_WORKSPACE_ENV = "PDI_PROMOTER_WORKSPACE"


def workspace_root() -> Path:
    """The checkout that holds PRD.md, work/ and build/."""
    override = os.environ.get(_WORKSPACE_ENV)
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    for candidate in (here, *here.parents):
        if (candidate / "PRD.md").is_file():
            return candidate
    return Path.cwd()


def config_home() -> Path:
    override = os.environ.get(_HOME_ENV)
    if override:
        return Path(override)
    return Path.home() / ".pdi-promoter"


def profiles_dir(home: Path | None = None) -> Path:
    return (home or config_home()) / "profiles"


def settings_path(home: Path | None = None) -> Path:
    return (home or config_home()) / "settings.json"


def work_source_dir() -> Path:
    return workspace_root() / "work" / "source"


def work_target_dir() -> Path:
    return workspace_root() / "work" / "target"


def default_build_dir() -> Path:
    return workspace_root() / "build"
