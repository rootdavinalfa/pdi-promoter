from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Mapping, Sequence

from . import profiles
from .profiles import Profile

ENV_TOKENS = {"dev", "uat", "prod", "production", "test", "local", "backup", "dummy"}

_SEPARATORS = re.compile(r"[_\-\s.]+")
_TRAILING_DIGITS = re.compile(r"\d+$")

_FUZZY_MIN = 0.84
_FUZZY_MARGIN = 0.02


def normalize(name: str) -> str:
    """Case/separator-insensitive base name with route suffixes and digits removed."""
    raw = name.lower()
    tokens = []
    for token in _SEPARATORS.split(raw):
        token = _TRAILING_DIGITS.sub("", token)
        if token and token not in ENV_TOKENS:
            tokens.append(token)
    base = " ".join(tokens).strip()
    # An unrecognised route (e.g. LOCAL) must not become "" and match everything.
    return base or " ".join(raw.split())


def _canonical(name: str) -> str:
    """Formatting-only key: case and separators are ignored, tokens are kept."""
    return " ".join(_SEPARATORS.split(name.lower())).strip()


def _ratio(source: str, target: str) -> float:
    # Compare both forms: base names catch DWH - DEV ~ DWH, canonical names catch
    # spelling edits such as URS BAKCUP ~ URS_Backup (whose "backup" is an env token).
    base = SequenceMatcher(None, normalize(source), normalize(target)).ratio()
    canonical = SequenceMatcher(None, _canonical(source), _canonical(target)).ratio()
    return max(base, canonical)


def _fuzzy_label(ratio: float) -> str:
    return "fuzzy %s" % format(ratio, ".0%")


@dataclass(frozen=True)
class Suggestion:
    source: str
    target: str | None
    reason: str
    candidates: tuple[str, ...]
    score: float


def _variant(source: str, family: list[tuple[str, str, str]]) -> Suggestion:
    canons = {canon for _, _, canon in family}
    if len(canons) > 1:  # MEDALLION / MEDALLION DEV / MEDALLION_UAT, never guessed
        names = tuple(sorted(raw for raw, _, _ in family))
        return Suggestion(source, None, "ambiguous", names, 0.0)
    exact = next((raw for raw, _, _ in family if raw == source), None)
    if exact is not None:
        return Suggestion(source, exact, "exact", (exact,), 1.0)
    # Formatting-only duplicates (CINNAMON_KIT / Cinnamon Kit) are one name.
    target = sorted(raw for raw, _, _ in family)[0]
    return Suggestion(source, target, "variant", (target,), 1.0)


def rank_suggestions(sources: Sequence[str],
                     targets: Sequence[str]) -> dict[str, Suggestion]:
    target_names = list(dict.fromkeys(targets))
    entries = [(name, normalize(name), _canonical(name)) for name in target_names]
    suggestions = {}
    for source in sources:
        base = normalize(source)
        family = [entry for entry in entries if entry[1] == base]
        if family:
            suggestions[source] = _variant(source, family)
            continue
        scored = sorted(((_ratio(source, name), name) for name in target_names),
                        key=lambda pair: (-pair[0], pair[1]))
        if not scored or scored[0][0] < _FUZZY_MIN:
            suggestions[source] = Suggestion(source, None, "none", (), 0.0)
            continue
        best = scored[0][0]
        near = tuple(sorted(name for ratio, name in scored if best - ratio <= _FUZZY_MARGIN))
        if len(near) > 1:
            suggestions[source] = Suggestion(source, None, "ambiguous", near, 0.0)
        else:
            target = scored[0][1]
            suggestions[source] = Suggestion(
                source, target, _fuzzy_label(best), (target,), best)
    return suggestions


@dataclass(frozen=True)
class MappingRow:
    source: str
    target: str | None
    status: str
    reason: str
    usage: int


class MappingModel:
    def __init__(self, sources: Sequence[str], targets: Sequence[str],
                 rules: Mapping[str, str] | None = None):
        self.sources = tuple(dict.fromkeys(sources))
        self.targets = tuple(dict.fromkeys(targets))
        self.rules = dict(rules or {})
        self._suggestions = rank_suggestions(self.sources, self.targets)

    def set(self, source: str, target: str) -> list[str]:
        self.rules[source] = target
        if target in self.targets:
            return []
        return ["%r is not defined in the target; the rule is kept as a stub until it "
                "exists in Target Spoon." % target]

    def clear(self) -> None:
        self.rules.clear()

    def _fill(self, wanted) -> int:
        count = 0
        for source in self.sources:
            suggestion = self._suggestions[source]
            if source in self.rules or suggestion.target is None:
                continue
            if wanted(suggestion):
                self.rules[source] = suggestion.target
                count += 1
        return count

    def accept_all_exact(self) -> int:
        return self._fill(lambda suggestion: suggestion.reason == "exact")

    def accept_all_suggestions(self) -> int:
        return self._fill(lambda suggestion: suggestion.reason != "ambiguous")

    def effective(self) -> dict[str, str]:
        result = {}
        for source in self.sources:
            if source in self.rules:
                result[source] = self.rules[source]
            elif source in self.targets:  # implicit identity mapping
                result[source] = source
        for source, target in self.rules.items():
            result.setdefault(source, target)
        return result

    def _relation(self, source: str, target: str) -> tuple[str, str]:
        if target not in self.targets:
            return "stub", "not defined in target"
        if target == source:
            return "exact", "exact"
        if normalize(target) == normalize(source):
            return "variant", "variant"
        ratio = _ratio(source, target)
        if ratio >= _FUZZY_MIN:
            return "fuzzy", _fuzzy_label(ratio)
        return "variant", "manual choice"

    def rows(self, usage: Mapping[str, int] | None = None) -> list[MappingRow]:
        usage = usage or {}
        rows = []
        for source in self.sources:
            suggestion = self._suggestions[source]
            if source in self.rules:
                target = self.rules[source]
                status, reason = self._relation(source, target)
            elif suggestion.reason == "ambiguous":
                target, status, reason = None, "ambiguous", "ambiguous"
            elif suggestion.target is None:
                target, status, reason = None, "unmapped", "unmapped"
            else:
                target, reason = suggestion.target, suggestion.reason
                status = "fuzzy" if reason.startswith("fuzzy") else reason
            rows.append(MappingRow(source=source, target=target, status=status,
                                   reason=reason, usage=usage.get(source, 0)))
        return rows

    def save(self, profile: Profile, directory: Path) -> Profile:
        profile.connection_map = dict(self.rules)
        profiles.save_profile(profile, directory)
        return profile
