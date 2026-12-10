from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from . import paths
from .atomic import atomic_write
from .document import InputError

# One file per route; the file name is the profile name, so it must be safe to
# join to profiles_dir() on every platform before anything is written.
_SAFE_NAME = re.compile(r"[A-Za-z0-9._-]+")

_KNOWN_FIELDS = (
    "name",
    "description",
    "source_env",
    "target_env",
    "expected_source_hosts",
    "expected_target_hosts",
    "connection_map",
    "forbid_patterns",
    "default_source_dir",
    "default_target_dir",
)


@dataclass
class Profile:
    name: str
    description: str = ""
    source_env: str = ""
    target_env: str = ""
    expected_source_hosts: list[str] = field(default_factory=list)
    expected_target_hosts: list[str] = field(default_factory=list)
    connection_map: dict[str, str] = field(default_factory=dict)
    forbid_patterns: list[str] | None = None
    default_source_dir: str | None = None
    default_target_dir: str | None = None
    extra: dict = field(default_factory=dict)


def is_safe_name(name: str) -> bool:
    return bool(name) and not name.startswith(".") and _SAFE_NAME.fullmatch(name) is not None


def _read_json(path: Path) -> dict:
    path = Path(path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise InputError("%s does not exist; pick a saved profile and try again." % path.name)
    except OSError as exc:
        raise InputError("%s could not be read (%s); check its permissions and try again."
                         % (path.name, exc)) from exc
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise InputError("%s is not valid JSON (%s); open it in an editor and fix it."
                         % (path.name, exc)) from exc
    if not isinstance(data, dict):
        raise InputError("%s must be a JSON object of profile fields; fix its top-level value."
                         % path.name)
    return data


def _is_bare_map(data: dict) -> bool:
    return "connection_map" not in data and all(isinstance(v, str) for v in data.values())


def _text(data: dict, key: str, path: Path) -> str:
    value = data.get(key, "")
    if not isinstance(value, str):
        raise InputError("%s has a non-text %r; edit it to plain text." % (path.name, key))
    return value


def _text_list(data: dict, key: str, path: Path) -> list[str]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise InputError("%s has an invalid %r; edit it to a list of strings." % (path.name, key))
    return list(value)


def _text_or_none(data: dict, key: str, path: Path) -> str | None:
    value = data.get(key)
    if value is not None and not isinstance(value, str):
        raise InputError("%s has a non-text %r; edit it to text or null." % (path.name, key))
    return value


def _profile_from_mapping(data: dict, path: Path) -> Profile:
    if not any(key in data for key in _KNOWN_FIELDS):
        raise InputError("%s is a bare connection map, not a profile; load it as a legacy map."
                         % path.name)
    name = data.get("name")
    if name is None:
        name = path.stem
    elif not isinstance(name, str):
        raise InputError("%s has a non-text \"name\"; edit it to plain text." % path.name)
    mapping = data.get("connection_map", {})
    if not isinstance(mapping, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()):
        raise InputError("%s has an invalid \"connection_map\"; edit it to a mapping of strings."
                         % path.name)
    patterns = data.get("forbid_patterns")
    if patterns is not None:
        patterns = _text_list(data, "forbid_patterns", path)
    return Profile(
        name=name,
        description=_text(data, "description", path),
        source_env=_text(data, "source_env", path),
        target_env=_text(data, "target_env", path),
        expected_source_hosts=_text_list(data, "expected_source_hosts", path),
        expected_target_hosts=_text_list(data, "expected_target_hosts", path),
        connection_map=dict(mapping),
        forbid_patterns=patterns,
        default_source_dir=_text_or_none(data, "default_source_dir", path),
        default_target_dir=_text_or_none(data, "default_target_dir", path),
        extra={k: v for k, v in data.items() if k not in _KNOWN_FIELDS},
    )


def load_profile(path: Path) -> Profile:
    path = Path(path)
    return _profile_from_mapping(_read_json(path), path)


def save_profile(profile: Profile, directory: Path) -> Path:
    if not profile.name:
        raise InputError("A saved profile needs a name; give the route a name before saving.")
    if not is_safe_name(profile.name):
        raise InputError("Profile name %r is not filesystem-safe; use letters, digits, dots, "
                         "underscores or dashes, with no leading dot." % profile.name)
    directory = Path(directory)
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise InputError("The profiles folder %s could not be created (%s); check its "
                         "permissions and try again." % (directory, exc)) from exc
    data = dict(profile.extra or {})
    for key in _KNOWN_FIELDS:  # known keys always win over stale extras
        data[key] = getattr(profile, key)
    path = directory / ("%s.json" % profile.name)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    try:
        atomic_write(path, text.encode("utf-8"))
    except OSError as exc:
        raise InputError("%s could not be written (%s); check its permissions and try again."
                         % (path.name, exc)) from exc
    return path


def list_profiles(directory: Path) -> list[Profile]:
    directory = Path(directory)
    if not directory.is_dir():
        return []
    found = []
    for path in sorted(directory.glob("*.json")):
        found.append(_profile_from_mapping(_read_json(path), path))
    return sorted(found, key=lambda profile: profile.name)


def validate_profile(profile: Profile, existing: Sequence[Profile] = ()) -> list[str]:
    problems = []
    if profile.name and not is_safe_name(profile.name):
        problems.append("Profile name %r is not filesystem-safe; use letters, digits, dots, "
                        "underscores or dashes, with no leading dot." % profile.name)
    if profile.name and any(other.name == profile.name for other in existing):
        problems.append("A profile named %r already exists; choose another name or edit the "
                        "existing profile." % profile.name)
    if profile.source_env and profile.source_env == profile.target_env:
        problems.append("Source and target environments are both %r; choose two different "
                        "environments." % profile.source_env)
    return problems


def duplicate_profile(src: Profile, new_name: str, directory: Path) -> Profile:
    if not is_safe_name(new_name):
        raise InputError("Profile name %r is not filesystem-safe; choose another name." % new_name)
    if (Path(directory) / ("%s.json" % new_name)).exists():
        raise InputError("A profile named %r already exists; choose another name." % new_name)
    copy_ = copy.deepcopy(src)
    copy_.name = new_name
    save_profile(copy_, directory)
    return copy_


def delete_profile(name: str, directory: Path) -> None:
    if not is_safe_name(name):
        raise InputError("Profile name %r is not filesystem-safe; pick a saved profile." % name)
    path = Path(directory) / ("%s.json" % name)
    try:
        path.unlink()
    except FileNotFoundError:
        raise InputError("Profile %r does not exist; refresh the profile list." % name)
    except OSError as exc:
        raise InputError("%s could not be deleted (%s); check its permissions and try again."
                         % (path.name, exc)) from exc


def profile_from_legacy(path: Path) -> Profile:
    data = _read_json(path)
    if "connection_map" in data:
        mapping = data.get("connection_map")
        if not isinstance(mapping, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()):
            raise InputError("%s has an invalid \"connection_map\"; edit it to a mapping of "
                             "strings." % Path(path).name)
        extra = {k: v for k, v in data.items() if k not in ("name", "connection_map")}
    elif _is_bare_map(data):
        mapping = data
        extra = {}
    else:
        raise InputError("%s is not a connection map; load a bare {\"SRC\": \"DST\"} map or a "
                         "profile with \"connection_map\"." % Path(path).name)
    return Profile(name="", connection_map=dict(mapping), forbid_patterns=None, extra=extra)


def patterns_for(profile: Profile) -> tuple[str, ...]:
    if profile.forbid_patterns is None:
        return paths.DEFAULT_FORBID_PATTERNS
    return tuple(profile.forbid_patterns)
