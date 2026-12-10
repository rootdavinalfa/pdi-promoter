from __future__ import annotations

import getpass
import json
from dataclasses import dataclass, field
from pathlib import Path

from . import paths
from .atomic import atomic_write
from .document import InputError
from .model import MODES

_FIELDS = ("last_profile", "mode", "last_source_dir", "last_target_dir", "product_dir", "operator")
_OPTIONAL_TEXT = ("last_profile", "last_source_dir", "last_target_dir", "product_dir", "operator")


@dataclass
class Settings:
    last_profile: str | None = None
    mode: str = "single"
    last_source_dir: str | None = None
    last_target_dir: str | None = None
    product_dir: str | None = None
    operator: str = field(default_factory=getpass.getuser)


def load_settings(home: Path | None = None) -> Settings:
    path = paths.settings_path(home)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return Settings()
    except OSError as exc:
        raise InputError("%s could not be read (%s); check its permissions and try again."
                         % (path, exc))
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise InputError("%s is not valid JSON (%s); delete it to start from defaults."
                         % (path, exc))
    if not isinstance(data, dict):
        raise InputError("%s must be a JSON object; delete it to start from defaults." % path)
    values = {}
    for key in _OPTIONAL_TEXT:
        value = data.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise InputError("%s has a non-text %r; edit it to text or delete it."
                             % (path.name, key))
        values[key] = value
    mode = data.get("mode")
    if mode is not None:
        if not isinstance(mode, str) or mode not in MODES:
            raise InputError("%s has the unknown mode %r; edit it to one of %s."
                             % (path.name, mode, ", ".join(MODES)))
        values["mode"] = mode
    return Settings(**values)


def save_settings(settings: Settings, home: Path | None = None) -> None:
    path = paths.settings_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {key: getattr(settings, key) for key in _FIELDS}
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    atomic_write(path, text.encode("utf-8"))
