# pdi-promoter

Rewrite Pentaho PDI connection definitions for a target environment.

Given a source job/transformation (`.kjb`/`.ktr`) or a repository export
(`.xml`), a target connection export, and a route profile that maps source
connection names to target names, the tool produces a promoted copy with every
connection definition replaced by the target's definitions and every reference
rewritten, plus a promotion report. A Tkinter GUI drives the three steps:
Inputs → Review → Write.

**Status:** early development. The package scaffold, paths, shared model and
test fixture builders exist; the GUI and the promotion engine do not yet.

## Requirements

- Python 3.8 or newer **with tkinter**.
- No third-party packages. Standard library only.

On macOS with Homebrew Python, tkinter ships separately:
`brew install python-tk@3.15` (match your Python minor version), then verify
with `.venv/bin/python -c "import tkinter"`.

## Setup

```bash
python3 -m venv .venv
.venv/bin/python -c "import tkinter; print('Tk', tkinter.TkVersion)"
```

## Run

Not implemented yet. Once the GUI lands:

```bash
.venv/bin/python -m pdi_promoter
```

## Test

```bash
.venv/bin/python -m unittest discover -s tests
```

## Layout

- `pdi_promoter/` — application package.
- `tests/` — `unittest` suite and the shared XML fixture builders.
- `work/source/` — source artifacts and repository exports (git-ignored).
- `work/target/` — target connection sources (git-ignored).
- `build/` — default product folder (git-ignored).
- `~/.pdi-promoter/` — settings and profiles, or `PDI_PROMOTER_HOME` if set.
