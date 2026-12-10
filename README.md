# pdi-promoter

Rewrite Pentaho PDI connection definitions for a target environment.

PDI's **Tools > Repository > Export** embeds the source environment's database
connection blocks — hosts, ports, credentials — into a `.kjb` / `.ktr` or into a
whole repository export. Importing that file into UAT or Production overwrites
Target connections and breaks running jobs.

`pdi-promoter` takes a source artifact, a Target artifact that defines the
connections to use, and a route profile (`dev2uat`, `uat2prod`, …). It replaces
every connection definition with the Target's definition, rewrites every
connection reference, and writes the promoted file together with a promotion
report. A Tkinter desktop window drives the three steps: **Inputs → Review →
Write**. Nothing outside connection blocks is touched; the written file is
verified against the source before it is published.

Two modes, one application:

- **Single file** — promote exactly one `.kjb` / `.ktr` (for a quick fix).
- **Repository (all)** — promote every job and transformation in a full
  repository export in one pass (for a release).

Profiles keep the two routes independent. Each profile holds its own connection
map, forbidden-host patterns, and default folders, so a `uat2prod` run never
applies a `dev2uat` rule.

## Requirements

- Python 3.8 or newer, with **tkinter**.
- Standard library only. There is no `pip install` step.

On macOS, Homebrew's `python@3.x` omits tkinter; it ships as a separate formula.
Install the one matching your Python minor version, then recreate the venv if it
was created before the install:

```bash
brew install python-tk@3.15        # example: match python@3.15
python3 -m venv --clear .venv
.venv/bin/python -c "import tkinter; print('Tk', tkinter.TkVersion)"
```

On Debian/Ubuntu use `sudo apt install python3-tk`; on Fedora
`sudo dnf install python3-tkinter`.

## Setup

```bash
python3 -m venv .venv
.venv/bin/python -c "import tkinter; print('Tk', tkinter.TkVersion)"
```

The second command is the smoke check: a Tk version means the window will open;
`ModuleNotFoundError: No module named 'tkinter'` means install it as above.

## Run

```bash
.venv/bin/python -m pdi_promoter
```

1. **Inputs** — choose the route profile, choose **Single file** or
   **Repository (all)**, load the source export and the Target export (or the
   last Target backup), then tick **Confirm inputs**.
2. **Review** — resolve the mapping rows (the source names are pickers, never
   free text), read the validation panel and the diff. **Promote** stays
   disabled while an error is open.
3. **Write** — pick the product folder and output name, follow the PUC
   pre-import checklist, and press **Promote**.

Product folder contents:

| Run | Files written |
| --- | --- |
| Single file | `ready_for_target.kjb` or `ready_for_target.ktr`, `promotion_report.json` |
| Repository | `ready_for_target_repository.xml`, `artifact_inventory.xlsx`, `changes.xlsx`, `promotion_report.json` |

`promotion_report.json` records the mode, profile, source/target SHA-256
checksums, the applied mapping rules, the changed list, and warnings. It never
contains a password or an `Encrypted …` value.

## Test

```bash
.venv/bin/python -m unittest discover -s tests
```

The suite is standard-library `unittest` only. Sample-based tests read the
git-ignored exports under `work/source/` and skip cleanly when those files are
absent.

## Where things live

| Path | Contents |
| --- | --- |
| `pdi_promoter/` | application package (engine + `gui/`) |
| `tests/` | `unittest` suite and XML fixture builders |
| `work/source/` | source exports; git-ignored (e.g. `dev_export_repository.xml`) |
| `work/target/` | Target connection sources; git-ignored |
| `build/` | default product folder; git-ignored |
| `~/.pdi-promoter/profiles/` | saved route profiles, one JSON file per route |
| `~/.pdi-promoter/settings.json` | last profile, mode, last folders, operator |

Set `PDI_PROMOTER_HOME` to move the `~/.pdi-promoter` folder and
`PDI_PROMOTER_WORKSPACE` to point at a checkout other than the current one.

### One profile example

`~/.pdi-promoter/profiles/dev2uat.json`:

```json
{
  "name": "dev2uat",
  "description": "Development to UAT",
  "source_env": "dev",
  "target_env": "uat",
  "expected_source_hosts": ["10.23.30."],
  "expected_target_hosts": ["10.23.20."],
  "connection_map": {
    "DB_Cinnamon_Dev": "DB_Cinnamon",
    "MFGA DEV": "MFGA_UAT"
  },
  "forbid_patterns": ["10.23.30.74", "appcnndev"],
  "default_source_dir": "/data/dev-exports",
  "default_target_dir": "/data/uat-exports"
}
```

A legacy bare `connection_map.json` (`{"DB_Cinnamon_Dev": "DB_Cinnamon"}`) can
be loaded with **Load ad-hoc map…** and saved as a named profile; the rules
round-trip unchanged and other profile files are not rewritten.

## Manual acceptance and troubleshooting

Two PRD criteria need a live Pentaho environment: AC 3 (Spoon
**Connection > Test**) and AC 19 (PUC schedules keep their Repeats, Source File,
and Paused/Normal state). The exact operator steps, the PUC pre-import
checklist, and the troubleshooting table for the five most likely errors live in
[docs/MANUAL_ACCEPTANCE.md](docs/MANUAL_ACCEPTANCE.md).
