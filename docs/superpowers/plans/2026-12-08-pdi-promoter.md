# Pentaho Promoter (`pdi-promoter`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the Phase-1 desktop application in `PRD.md`: a Tkinter GUI that rewrites PDI connection definitions and references in one artifact or a full repository export using a named route profile, with provenance guards, a diff gate, and a stdlib-only product folder.

**Architecture:** All XML work is byte-offset splicing. `xmlscan.py` walks the document once with `pyexpat`, recording byte ranges for artifacts, connection definitions, reference leaves, steps, and selected fields; nothing is ever reserialized, so CDATA, entities, CRLF, and the XML declaration survive untouched. `rewrite.py` turns a mapping plus target connection blocks into a sorted splice list, streams the output through one sequential copy, and proves by byte comparison that every difference falls inside a splice. A thin `flow.py` facade (`load_inputs → prepare_run → write_products`) is the only API the Tkinter screens call, so both modes share one code path and the engine is testable headless.

**Tech Stack:** Python standard library only — `pyexpat`, `tkinter`/`ttk`, `json`, `hashlib`, `difflib`, `zipfile`, `unittest`. No runtime and no dev dependencies; no `pip install` on any host. Development happens inside the existing `.venv` (Python 3.15.2, Tk 9.1); the shipped code still targets 3.8+.

**Spec:** `PRD.md` (Draft v2.1, GUI, two modes). Phase 2 (PyInstaller, run history, selective promotion) and Phase 3 (PUC scheduler REST) are **out of scope** for this plan.

---

## Global Constraints

Every task below implicitly includes these. Copy values verbatim from the PRD.

- **Every command in this plan runs as `.venv/bin/python`** (or `.venv\Scripts\python.exe` on Windows), never bare `python3`. The venv is Python 3.15.2 with Tk 9.1. If a task's agent sees `ModuleNotFoundError` for an installed module, it is running outside the venv — fix the interpreter, not the code.
- **tkinter prerequisite (macOS + Homebrew).** Homebrew's `python@3.x` does not bundle tkinter; it lives in a separate formula. On this machine `.venv` is 3.15.2 and required `brew install python-tk@3.15` (installed, verified: `import tkinter` → Tk 9.1, Tk root creates and destroys). A fresh clone on macOS needs the same one-line install before any GUI task. Linux distros need `python3-tk` from the package manager. The engine tests never import tkinter, so a broken Tk only blocks Task 14 onward.
- Python 3.8+ compatible source, standard library only. `.venv/bin/python -m unittest discover -s tests` must pass with no network and no installed packages.
- The 3.8 floor is enforced by discipline plus one cheap mechanical check, because this machine has no 3.8 interpreter to run: after the suite passes on 3.15, run `.venv/bin/python -c "import ast,pathlib,sys; [ast.parse(p.read_text(encoding='utf-8'), feature_version=(3,8)) for p in pathlib.Path('pdi_promoter').rglob('*.py')]"` — a 3.8 syntax error fails it. Verified working: `ast.parse(..., feature_version=(3,8))` accepts the plan's style and rejects 3.10+ syntax.
- `from __future__ import annotations` at the top of every module. No `X | Y` in runtime expressions (3.8 compatibility), only in annotations.
- UTF-8 in and out. XML declaration, line endings, CDATA, entity escaping, attribute order, and comment/PI content byte-identical everywhere a splice does not land.
- Never a password, `Encrypted ...` string, or credential in a log line, the clipboard, `promotion_report.json`, or an exception message.
- Timestamps are `datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")`. `datetime.utcnow()` is deprecated in 3.12+ and **raises** under `-W error` while warning in 3.15, and it returns a naive string that sorts wrong against the operator's local clock. Format once in `pdi_promoter/report.py` as `now_iso() -> str`, and reuse it for the report, the log pane, the XLSX `Summary` sheet, and the keep-both filename.
- `import tkinter as tk` and `from tkinter import ttk, filedialog, font, messagebox`. A bare `import ttk` is never correct and fails on 3.15.
- Atomic writes only: temp file in the destination directory, then `os.replace()`. A failed run leaves prior `build/` contents intact.
- Never write into `work/source` or `work/target`.
- Perf: single artifact ≤ 10 MB in < 1 s; the 67 MB / 787-artifact sample export in < 30 s.
- Windows 10+ and Linux (X11/Wayland) with a stock Python. Full keyboard operation; `Escape` cancels a run.
- Global default forbid patterns: `10.23.30.74`, `appcnndev` (overridden per profile).
- Config home `~/.pdi-promoter` (override `PDI_PROMOTER_HOME`); `profiles/<name>.json`, `settings.json`.
- Product folder default `build/`; XLSX written with `zipfile` + minimal SpreadsheetML, every cell an inline string.

---

## Review Focus

Inputs and conditions the PRD implies but no single requirement states, ordered by how likely they are to bite an operator. Each has a test in the task that owns the code.

1. A source connection name appears twice in one artifact (two definition blocks, same name) — the operator expects one mapping to fix both, and a splice planner that assumes unique names drops one.
2. A reference leaf is self-closing (`<connection/>`) — 4,171 of 4,171 empty leaves in the sample are this shape; a string-based rewriter turns them into `<connection>X</connection>` or crashes.
3. A connection name contains `&`, `<`, or a quote — the name is escaped in the document and must be re-escaped in the replacement, so the decoded dictionary name is never written raw.
4. An artifact has zero connection definitions (41 of 184 sample jobs) — the mapping table must still list its referenced names, and the unchanged count must include it.
5. The output file lands on the same path as the input (operator pointed the product folder at `work/source`) — the run must refuse rather than replace its own input.

## Calls Made (decisions the PRD leaves open)

These are settled here so tasks do not guess. Change one and every dependent task changes with it.

1. **Test runner is `unittest`.** The PRD promises a zero-install host; pytest is not installed in `.venv` and must not be added. `.venv/bin/python -m unittest` always exists.
2. **Config home is `~/.pdi-promoter`** on every OS, holding both `settings.json` and `profiles/`. `PDI_PROMOTER_HOME` overrides it for tests.
3. **Artifact identity is `(kind, directory, name)`.** The sample has 8 `(name, directory)` pairs shared by a job and a transformation, so name+directory alone collides. Duplicate `(name, directory)` across kinds is a warning, not an error.
4. **Identity mapping is implicit.** A source connection whose name exactly exists in the target dictionary maps to itself even without a profile rule; the definition block is still replaced by the target block so credentials come from Target. The Unmapped gate follows the PRD text literally: "no rule **and** no matching Target name".
5. **Single-mode picker accepts `*.kjb *.ktr *.xml`.** The provided samples are `.xml` exports; kind is detected from the root element, never from the extension. Rejection is content-based.
6. **Default output name is `ready_for_target.<ext>`** in single mode (FR-6/FR-12) and `ready_for_target_repository.xml` in repository mode. The `<name>_ready_for_target.ktr` wording in acceptance #4 is inconsistent with FR-6; the source name goes in the report instead.
7. **Host patterns are glob-if-`*`-else-prefix.** `10.23.30.` matches `10.23.30.74`; `fagadbuat.*` matches its domain.
8. **`EVAL_TABLE_CONTENT` tables count as input** (the entry reads a row count).
9. **The diff gate is byte-span verification.** Diffs are presentation (`difflib`); the blocking guarantee comes from comparing source and output bytes against the declared splice list, so no serializer can hide a change.
10. **Schedule-path warning is profile-driven.** It runs only when `extra["scheduled_paths"]` is present; the PRD never defines a schedule source, and guessing would produce noise.
11. **Repository memory ceiling is 512 MB of input bytes**; above that the run fails with a size message instead of risking a partial product. The document is held as one `bytes` copy and the output is streamed, so peak RSS is about 1.1× the input, never input + output.
12. **Start timer is copied field-by-field, not as a whole entry.** The target's `SPECIAL` start entry supplies `repeat, schedulerType, intervalSeconds, intervalMinutes, hour, minutes, weekDay, DayOfMonth`; the source entry keeps its `name, xloc, yloc, draw, nr`. Replacing the whole entry would move the operator's layout for no reason.
13. **Reason labels are part of the contract:** `exact`, `variant`, `fuzzy`, `ambiguous`, `unmapped`, `stub`, `orphan`.
14. **Tk 9.1, not 8.6.** The venv links Tk 9.1.0 (Homebrew `tcl-tk` 9.1). Every widget the GUI uses is verified working on it: `Treeview` (incl. `bbox` and tags), `Notebook`, `Combobox` (readonly and editable), `Progressbar`, `Text` tags, `after`/`after_cancel`, clipboard, `tkraise`, `PanedWindow`, `LabelFrame`, `font.nametofont`. Two Tk 9 rules follow: never pass a `float` where a pixel/row integer is expected, and do not rely on Tk 8.6's permissive option names — the option must exist in `ttk` or it raises at widget creation, which `helpers.have_tk()` will surface as a failing GUI test rather than a silent skip.

---

## Spec Notes

- AC #8 says the sample source has 19 connections. The single-file samples (`WOOD_RED0_UPLOAD_JOB.xml`, `WOOD_RED0_UPLOAD.xml`) define exactly one (`DB_Cinnamon` @ `10.23.30.74`); the 19 names live in `dev_export_repository.xml`. Task 19 tests both facts.
- AC #11 says 787 rows = 184 jobs + 603 transformations; confirmed against the sample.
- 41 of 184 jobs define no connection block at all; never assume an artifact has one.
- No sample file contains CDATA, comments, DTDs, or non-ASCII bytes, so CDATA/entity/comment preservation must be tested with synthetic fixtures in Tasks 2 and 4.
- 7,000 `<connection>` elements exist in the sample: 847 definitions and 6,153 leaves, of which 4,171 are self-closing. A string matcher on `<connection>...</connection>` misses 59.6% of them; the scanner must be event-based.

---

## Execution Topology (parallel agents + worktrees)

Tasks are partitioned so parallel agents edit **disjoint files**. Each parallel task runs in its own worktree created with `tools.opencode.worktree_create`; the agent gets the absolute worktree path and runs `.venv/bin/python -m unittest discover -s tests` inside it. Merge back to `main` in task order (`git merge --no-ff task-N`) as soon as a wave's tests pass; do not let a worktree drift past two waves.

| Wave | Tasks | Agents | Why it can run concurrently |
| --- | --- | --- | --- |
| W0 | 1 | 1 | Scaffold everything else imports |
| W1 | 2 | 1 | Scanner is the shared foundation |
| W2 | 3 | 1 | Document model builds on the scanner |
| W3 | 4 | 1 | Splice rewrite builds on the document model |
| W4 | 5, 7 | 2 | `profiles.py` and `introspection.py` are separate modules |
| W5 | 6, 8, 10 | 3 | `matching.py`, `xlsx.py` (needs Task 7), `diff.py` do not import each other |
| W6 | 9, 12 | 2 | `gates.py` and `repository.py` touch different files |
| W7 | 11 | 1 | `report.py` + `products.py` consume gates and diff |
| W8 | 13 | 1 | `flow.py` facade ties the engine together |
| W9 | 14, 16 | 2 | Shell defines the lazy screen registry; mapping table is the only widget two other screens import |
| W10 | 15, 17, 18 | 3 | Each agent owns its own GUI files; `review.py` has exactly one owner per wave |
| W11 | 19 | 1 | End-to-end acceptance on merged `main` |

Rule that keeps W10 conflict-free: `gui/app.py` is written once, in Task 14, and resolves screens lazily by module path (`pdi_promoter.gui.inputs:InputsFrame`). Tasks 15–18 never edit `app.py`; a missing module shows a placeholder screen. `pdi_promoter/gui/viewmodels.py` is created in Task 16 and extended in Task 17, which is safe because they are in different waves.

Rules for every dispatched agent: never touch another task's files, never change a published signature, run the task's own tests plus the whole suite, commit inside the worktree, and report the worktree path and test output. Merge conflicts are a bug in the plan, not a merge to resolve by hand — report it.

---

## File Map

| File | Responsibility |
| --- | --- |
| `pdi_promoter/model.py` | `ArtifactKey`, `Finding`, `Cancelled`, shared constants |
| `pdi_promoter/paths.py` | Workspace, config home, profiles dir, defaults |
| `pdi_promoter/xmlscan.py` | One-pass expat scanner with byte offsets |
| `pdi_promoter/document.py` | `SourceDocument`, `ConnDef`, `ConnRef`, input validation |
| `pdi_promoter/targetdict.py` | Target connection dictionary |
| `pdi_promoter/rewrite.py` | Splice planning, streaming render, span verification |
| `pdi_promoter/atomic.py` | Atomic file writes |
| `pdi_promoter/profiles.py` | Profile load/save/validate/duplicate/delete/legacy |
| `pdi_promoter/settings.py` | `settings.json` load/save |
| `pdi_promoter/matching.py` | Normalizer, ranked suggestions, `MappingModel` |
| `pdi_promoter/introspection.py` | Table extraction, inventory |
| `pdi_promoter/xlsx.py` | Stdlib SpreadsheetML writer, CSV fallback, inventory/changes sheets |
| `pdi_promoter/gates.py` | Provenance guards, mapping gates, leak/SQL/schedule checks, audit |
| `pdi_promoter/diff.py` | Per-artifact diff model and unified rendering |
| `pdi_promoter/report.py` | `promotion_report.json` builder |
| `pdi_promoter/products.py` | `build/` writer, collision policy, two-phase commit |
| `pdi_promoter/repository.py` | Repository-mode orchestration, changes list, progress |
| `pdi_promoter/flow.py` | `load_inputs` / `prepare_run` / `promote_blockers` / `write_products` |
| `pdi_promoter/formatting.py` | Human size, short hash, environment label, card rows |
| `pdi_promoter/gui/app.py` | Tk root, screen registry, screen switching, worker thread, queue, cancel |
| `pdi_promoter/gui/state.py` | `AppState` |
| `pdi_promoter/gui/widgets.py` | `scrub`, `LogPane`, `InputsStrip` (shared across waves) |
| `pdi_promoter/gui/viewmodels.py` | Pure row/line builders (`validation_lines`, `mapping_values`, `artifact_rows`, `inventory_rows`, `changes_rows`) |
| `pdi_promoter/gui/inputs.py` | Inputs screen |
| `pdi_promoter/gui/profile_dialog.py` | New/Duplicate/Edit/Delete profile |
| `pdi_promoter/gui/mapping_table.py` | Editable mapping table + target panel |
| `pdi_promoter/gui/review.py` | Review frame, tabs, validation |
| `pdi_promoter/gui/diff_pane.py` | Diff tab |
| `pdi_promoter/gui/inventory_tab.py` | Introspection tab |
| `pdi_promoter/gui/changes_tab.py` | Changes tab |
| `pdi_promoter/gui/write.py` | Write screen, product list, checklist |
| `tests/fixtures.py` | XML builders used by every test |
| `tests/helpers.py` | `TempDirTest` base + document/target factories |
| `tests/test_*.py` | One file per module, plus `test_samples.py`, `test_acceptance.py` |
| `README.md` | Run instructions, acceptance checklist, PUC pre-import checklist |

---

## Test conventions (read before Task 1)

- Every test snippet is a method body inside `helpers.TempDirTest`, which provides `self.tmp: Path` (fresh `mkdtemp`, removed on `tearDown`).
- In snippets, `tmp` means `self.tmp`; `write(tmp, name, data)` means `fixtures.write(tmp, name, data)`; `helpers.have_tk()` guards GUI tests.
- Objects named `doc`, `target`, `plan`, `model`, `inv`, `run`, `repo_doc`, `src`, `tgt` come from `helpers.make_doc(...)`, `helpers.make_target(...)`, `rewrite.plan_document(...)`, `diff.DiffModel.build(...)`, `introspection.build_inventory(...)`, `repository.prepare_repository(...)` — the enclosing test builds them in its first lines. Snippets that already show their construction are the full test.
- `pytest` never appears; `unittest` only. GUI tests import `tkinter` at the top of the test module; on a host without it the import itself can fail, so wrap it: `try: import tkinter as tk` / `except ImportError: tk = None`. `helpers.have_tk()` returns `False` when `tk is None` **or** when creating a `Tk()` root raises (no display). Its message names the fix (`brew install python-tk@3.15` / `apt install python3-tk`) so a skip is never mistaken for a pass — before merging any GUI task, whoever merges checks the GUI test actually **ran**, not skipped.

---

## Task 1: Package scaffold, paths, model, fixture builders

**Files:**
- Create: `pdi_promoter/__init__.py`, `pdi_promoter/__main__.py`, `pdi_promoter/paths.py`, `pdi_promoter/model.py`
- Create: `tests/__init__.py`, `tests/fixtures.py`, `tests/helpers.py`, `tests/test_paths.py`
- Create: `README.md`
- Modify: `build/.gitignore` (add `*.json`)
- Modify: `.gitignore` (add `.venv/`; it is currently only ignored by the venv's own inner `.gitignore`, which a recreate can lose)

**Interfaces:**
- Consumes: nothing.
- Produces:
  ```python
  # paths.py
  DEFAULT_FORBID_PATTERNS: tuple[str, ...]          # ("10.23.30.74", "appcnndev")
  def workspace_root() -> Path                      # PDI_PROMOTER_WORKSPACE or repo root (has work/ or PRD.md)
  def config_home() -> Path                         # PDI_PROMOTER_HOME or ~/.pdi-promoter
  def profiles_dir(home: Path | None = None) -> Path
  def settings_path(home: Path | None = None) -> Path
  def work_source_dir() -> Path
  def work_target_dir() -> Path
  def default_build_dir() -> Path
  # model.py
  @dataclass(frozen=True, order=True)
  class ArtifactKey: kind: str; directory: str; name: str
      def label(self) -> str                      # "transformation:/dir/name"
  @dataclass(frozen=True)
  class Finding: code: str; severity: str; message: str; artifact: str | None = None; connection: str | None = None
  class Cancelled(Exception): pass
  MODES = ("single", "repository")
  # fixtures.py
  def connection_block(name, host="10.23.30.74", db="cinnamon", type_="MYSQL", port="3306", password="Encrypted 2be98afc", attrs=()) -> bytes
  def trans_xml(name="T1", directory="/d", connections=(), steps=(), cdata=False, crlf=False, sql=None) -> bytes
  def job_xml(name="J1", directory="/d", connections=(), entries=(), crlf=False) -> bytes
  def repo_xml(transformations=(), jobs=()) -> bytes   # args are dicts or prebuilt artifact bytes
  def write(tmp: Path, name: str, data: bytes) -> Path
  # helpers.py  -- every test class in this plan extends helpers.TempDirTest
  class TempDirTest(unittest.TestCase):
      tmp: Path                                   # fresh mkdtemp, removed on cleanup
  def have_tk() -> bool                           # True only when tkinter imports AND a Tk root can be created
  def require_tk() -> None                        # raises unittest.SkipTest with the install hint for this platform
  ```
  `helpers.make_doc` / `make_target` / `make_target_file` are added in Task 3, and `helpers.make_run` in Task 13, each inside the single task that owns that wave. Every factory imports its module **inside the function** so importing `tests.helpers` never pulls a module that does not exist yet.

  ```python
  # helpers.py additions, copied in by the task named at the end of each line
  def make_doc(tmp, mode="single", connections=(("DB_Cinnamon_Dev", "10.23.30.74"),), steps=(), name="T1", **kw) -> SourceDocument   # Task 3
  def make_target(tmp, connections=(("DB_Cinnamon", "10.23.20.230"),), name="TT") -> TargetDictionary                                # Task 3
  def make_target_file(tmp, connections=(("DB_Cinnamon", "10.23.20.230"),), name="TT", mode="single") -> Path                       # Task 3
  def make_run(tmp, mapping=None, mode="single") -> flow.PreparedRun                                                              # Task 13
  ```

- [ ] **Step 1: Verify the interpreter and Tk before writing anything**

```bash
.venv/bin/python -VV                      # expect 3.15.2 on this machine
.venv/bin/python -c "import tkinter; print('Tk', tkinter.TkVersion)"
.venv/bin/python -c "import tkinter; r=tkinter.Tk(); r.withdraw(); r.destroy(); print('Tk root OK')"
```
Expected here: `3.15.2`, `Tk 9.1`, `Tk root OK`. If the `tkinter` import fails, stop and install it — do not start coding around it: `brew install python-tk@3.15` on macOS (already done on this machine), `sudo apt install python3-tk` on Debian/Ubuntu. If `.venv/bin/python` does not exist, the venv was deleted; recreate with `python3 -m venv .venv` and re-check.

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_paths.py
class PathsTest(unittest.TestCase):
    def test_config_home_env_override(self):
        with mock.patch.dict(os.environ, {"PDI_PROMOTER_HOME": "/tmp/x"}):
            self.assertEqual(paths.config_home(), Path("/tmp/x"))
            self.assertEqual(paths.profiles_dir(), Path("/tmp/x/profiles"))

    def test_workspace_root_has_prd(self):
        self.assertTrue((paths.workspace_root() / "PRD.md").exists())

    def test_fixture_builders_parse(self):
        import xml.etree.ElementTree as ET
        self.assertEqual(ET.fromstring(fixtures.trans_xml()).tag, "transformation")
        self.assertEqual(ET.fromstring(fixtures.job_xml()).tag, "job")
        self.assertEqual(ET.fromstring(fixtures.repo_xml()).tag, "repository")
```

- [ ] **Step 3: Run to verify it fails**

Run: `.venv/bin/python -m unittest tests.test_paths -v`
Expected: `ModuleNotFoundError: No module named 'pdi_promoter'`

- [ ] **Step 4: Implement the modules**

`__main__.py` is `from pdi_promoter.gui.app import main; raise SystemExit(main())` (the import lands in Task 14; until then it fails loudly, which is correct). Fixture builders write minimal but structurally real Pentaho XML: job metadata as direct children, transformation metadata under `<info>`, `<entries>`/`<hops>` for jobs, `<step>` list for transformations. `trans_xml(..., cdata=True)` wraps its `<sql>` in `<![CDATA[...]]>`; `crlf=True` joins with `\r\n`.

- [ ] **Step 5: Run tests**

Run: `.venv/bin/python -m unittest tests.test_paths -v` → PASS. Then `.venv/bin/python -m unittest discover -s tests` → PASS.

- [ ] **Step 6: Commit**

```bash
git add pdi_promoter tests README.md build/.gitignore .gitignore
git commit -m "chore: scaffold package, paths, model, test fixtures"
```

---

## Task 2: Byte-offset XML scanner

**Files:**
- Create: `pdi_promoter/xmlscan.py`, `tests/test_xmlscan.py`

**Interfaces:**
- Consumes: nothing (bytes in, records out).
- Produces:
  ```python
  def tag_end(data: bytes, i: int) -> int            # index just past the '>' of the tag starting at i
  @dataclass
  class ArtifactSpan: kind: str; start: int; end: int; depth: int; meta: dict[str, str]; step_indices: list[int]; definition_indices: list[int]
  @dataclass
  class ConnectionSpan: start: int; end: int; depth: int; artifact: int; owner_step: int | None; is_definition: bool; text: str
  @dataclass
  class StepSpan: kind: str; start: int; end: int; artifact: int; fields: dict[str, str]
  @dataclass
  class ScanResult: root_kind: str; artifacts: list[ArtifactSpan]; connections: list[ConnectionSpan]; steps: list[StepSpan]
  def scan(data: bytes, repository: bool) -> ScanResult
  ```
  Rules pinned by this task:
  - `artifact_depth` = 3 when a `<repository>` root, else 1. A definition is a `<connection>` at `artifact_depth + 1`; every other `<connection>` with depth greater is a reference leaf.
  - Artifact meta: jobs read `name, directory, created_user, created_date, modified_user, modified_date` as direct children; transformations read the same names under `<info>`.
  - Step fields captured: `name, type, table, sql, custom_sql, is_custom_sql, tablename, schemaname, filename, transname, repeat, intervalSeconds, intervalMinutes, schedulerType` for transformations' `<step>` and jobs' `<entries>/<entry>`.
  - Text is captured with `CharacterDataHandler` (entity-decoded) into the innermost indexed element. Bytes are never re-encoded for reading.
  - DTD/entity declarations are rejected: `StartDoctypeDeclHandler` raises `ValueError("DTD not allowed")`, `SetParamEntityParsing(XML_PARAM_ENTITY_PARSING_NEVER)`.
  - Self-closing tags fire start and end at the same `CurrentByteIndex`; `tag_start_end == tag_end(data, start)`, text is `""`.
  - Comments, PIs, and CDATA are skipped by expat and can never produce records.

- [ ] **Step 1: Write the failing test**

```python
class ScanTest(unittest.TestCase):
    def test_definition_vs_reference_and_self_closing(self):
        data = fixtures.trans_xml(
            connections=(("DB_Cinnamon_Dev", "10.23.30.74"),),
            steps=(("Table input", "TableInput", "DB_Cinnamon_Dev"), ("Dummy", "Dummy", "")),
        )
        r = xmlscan.scan(data, repository=False)
        self.assertEqual(r.root_kind, "transformation")
        self.assertEqual(len(r.artifacts), 1)
        defs = [c for c in r.connections if c.is_definition]
        refs = [c for c in r.connections if not c.is_definition]
        self.assertEqual(len(defs), 1)
        self.assertEqual([c.text for c in refs], ["DB_Cinnamon_Dev"])
        self.assertEqual(refs[0].owner_step, 0)
        # the self-closing reference in the Dummy step is recorded with empty text
        self.assertEqual([c.text for c in r.connections if c.owner_step == 1], [""])

    def test_definition_is_not_read_from_sql_or_attributes(self):
        data = fixtures.trans_xml(steps=(("S", "ExecSQL", ""),),
                                  sql="SELECT '<connection>x</connection>' FROM t")
        r = xmlscan.scan(data, repository=False)
        self.assertEqual([c for c in r.connections if c.is_definition], [])

    def test_comment_containing_connection_tag_ignored(self):
        data = b'<job><name>J</name><!-- <connection>x</connection> --></job>'
        self.assertEqual(xmlscan.scan(data, repository=False).connections, [])

    def test_cdata_text_is_captured_decoded(self):
        data = b'<transformation><step><name>S</name><type>TableInput</type><sql><![CDATA[SELECT 1 FROM t WHERE a < 2]]></sql></step></transformation>'
        r = xmlscan.scan(data, repository=False)
        self.assertEqual(r.steps[0].fields["sql"], "SELECT 1 FROM t WHERE a < 2")

    def test_dtd_rejected(self):
        with self.assertRaises(ValueError):
            xmlscan.scan(b'<!DOCTYPE x [<!ENTITY e "x">]><job/>', repository=False)

    def test_repository_depths(self):
        data = fixtures.repo_xml(transformations=[fixtures.trans_xml()], jobs=[fixtures.job_xml()])
        r = xmlscan.scan(data, repository=True)
        self.assertEqual([a.kind for a in r.artifacts], ["transformation", "job"])
        self.assertEqual(r.artifacts[0].meta["directory"], "/d")
        self.assertEqual(r.artifacts[1].meta["name"], "J1")
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/python -m unittest tests.test_xmlscan -v`
Expected: import error.

- [ ] **Step 3: Implement `scan`**

Keep one stack of `(tag, depth, record_index_or_None, text_parts)`. Record only whitelisted elements: artifacts, connections, steps/entries, and the field tags above while inside a step/entry or at artifact meta level. Nothing else is allocated. On a 67 MB export this must allocate on the order of 50k records, not 1.87M.

- [ ] **Step 4: Run tests and the sample timing check**

Run: `.venv/bin/python -m unittest tests.test_xmlscan -v` → PASS.
Run: `.venv/bin/python -c "import time,pathlib,pdi_promoter.xmlscan as x; d=pathlib.Path('work/source/dev_export_repository.xml').read_bytes(); t=time.time(); r=x.scan(d, True); print(len(r.artifacts), len(r.connections), len(r.steps), round(time.time()-t,2))"`
Expected: `787 7000 8307` (or 7153 steps + 1154 entries summed as 8307) and under 2.5 s. Skip when the sample is absent.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/xmlscan.py tests/test_xmlscan.py
git commit -m "feat: byte-offset XML scanner for PDI exports"
```

---

## Task 3: Source document model and input validation

**Files:**
- Create: `pdi_promoter/document.py`, `tests/test_document.py`
- Modify: `tests/helpers.py` (add `make_doc`, `make_target`, `make_target_file`)
- Modify: `tests/fixtures.py` (only if a builder needs another knob)

**Interfaces:**
- Consumes: `xmlscan.scan`, `model.ArtifactKey`.
- Produces:
  ```python
  class InputError(Exception): ...                   # message is user-facing, one sentence + next action
  @dataclass(frozen=True)
  class ConnDef: name: str; host: str; database: str; type: str; access: str; port: str; block: bytes; artifact: int
  @dataclass(frozen=True)
  class ConnRef: name: str; artifact: int; step: int | None
  def detect_kind(data: bytes) -> str                # "job" | "transformation" | "repository" | "unknown"
  def load_source(path: Path, mode: str) -> SourceDocument

  class SourceDocument:
      path: Path; data: bytes; sha256: str; size: int; mtime: float
      kind: str; scan: xmlscan.ScanResult
      def artifact_key(self, i: int) -> ArtifactKey
      def meta(self, i: int) -> dict[str, str]
      def definitions(self) -> list[ConnDef]
      def references(self) -> list[ConnRef]
      def names_defined(self) -> list[str]           # first-appearance order
      def names_referenced(self) -> list[str]
      def hosts(self) -> tuple[str, ...]             # sorted unique servers from definitions
      def counts(self) -> dict[str, int]             # jobs, transformations, steps, entries, connections
      def directory_set(self) -> list[str]
  ```
  Validation order, each raising `InputError` with the cause and the next action: missing file → zero bytes → unreadable → not UTF-8 (report line/column derived from the byte offset) → malformed XML (expat `.lineno`/`.offset` in the message) → root kind not allowed for the mode → repository root without `<transformations>` or `<jobs>`.
  Mode rules: `single` accepts `job`/`transformation`; `repository` accepts only `repository`, and a single artifact gets the message "this is a single artifact, use Single-file mode". A `job` source is allowed in single mode regardless of extension.

- [ ] **Step 1: Write the failing tests**

```python
class DocumentTest(unittest.TestCase):
    def test_zero_byte_rejected(self):
        with self.assertRaises(document.InputError) as cm:
            document.load_source(fixtures.write(tmp, "empty.ktr", b""), "single")
        self.assertIn("empty", str(cm.exception).lower())

    def test_malformed_reports_line_column(self):
        with self.assertRaises(document.InputError) as cm:
            document.load_source(fixtures.write(tmp, "bad.ktr", b"<transformation><info></transformation>"), "single")
        self.assertRegex(str(cm.exception), r"line \d+|column \d+")

    def test_non_utf8_rejected(self):
        with self.assertRaises(document.InputError):
            document.load_source(fixtures.write(tmp, "bad.ktr", b"<job>\xff</job>"), "single")

    def test_wrong_mode_names_the_mode(self):
        with self.assertRaises(document.InputError) as cm:
            document.load_source(fixtures.write(tmp, "r.xml", fixtures.repo_xml()), "single")
        self.assertIn("Repository", str(cm.exception))

    def test_single_artifact_in_repository_mode_is_told(self):
        with self.assertRaises(document.InputError) as cm:
            document.load_source(fixtures.write(tmp, "t.ktr", fixtures.trans_xml()), "repository")
        self.assertIn("Single-file", str(cm.exception))

    def test_sha_and_hosts(self):
        doc = document.load_source(fixtures.write(tmp, "t.ktr", fixtures.trans_xml(connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))), "single")
        self.assertEqual(len(doc.sha256), 64)
        self.assertEqual(doc.hosts(), ("10.23.30.74",))
        self.assertEqual(doc.counts()["connections"], 1)

    def test_definitions_keep_raw_block_bytes(self):
        doc = document.load_source(fixtures.write(tmp, "t.ktr", fixtures.trans_xml(connections=(("A &amp; B", "10.23.30.74"),))), "single")
        d = doc.definitions()[0]
        self.assertIn(b"&amp;", d.block)
        self.assertEqual(d.name, "A & B")
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/python -m unittest tests.test_document -v` → import error.

- [ ] **Step 3: Implement**

Parse each definition block with `ET.fromstring(block)` to read `name/server/database/type/access/port`; the block bytes themselves are kept verbatim. Entity-escaped names decode here. `references()` includes only leaves with non-empty text; empty leaves are listed with `name=""`? No — omit empty leaves entirely, and let `check_mapping` treat them as no-ops.

- [ ] **Step 4: Run tests**

Add the three factories to `tests/helpers.py` first (they only call `fixtures.*` and `document.load_source`), then run `.venv/bin/python -m unittest tests.test_document -v` → PASS. Also verify against the sample: `.venv/bin/python -c "... load_source(..., 'repository'); print(doc.counts(), doc.hosts())"` → 184 jobs, 603 transformations, 19 connection names, 12 hosts.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/document.py tests/test_document.py
git commit -m "feat: source document model with input guards"
```

---

## Task 4: Target dictionary, splice rewrite, atomic write

**Files:**
- Create: `pdi_promoter/targetdict.py`, `pdi_promoter/rewrite.py`, `pdi_promoter/atomic.py`
- Create: `tests/test_targetdict.py`, `tests/test_rewrite.py`, `tests/test_atomic.py`

**Interfaces:**
- Consumes: `SourceDocument`, `ArtifactKey`, `Finding`.
- Produces:
  ```python
  # targetdict.py
  @dataclass(frozen=True)
  class TargetConnection: name: str; host: str; database: str; type: str; access: str; port: str; block: bytes
  @dataclass
  class TargetDictionary:
      path: Path; kind: str
      connections: dict[str, TargetConnection]       # insertion order, first wins
      referenced: tuple[str, ...]; conflicts: tuple[str, ...]
      def names(self) -> list[str]
      def hosts(self) -> tuple[str, ...]
  def load_target(path: Path) -> TargetDictionary    # InputError on malformed / zero connections
  # rewrite.py
  @dataclass(frozen=True)
  class Splice: start: int; end: int; replacement: bytes; kind: str   # "definition" | "reference"
  @dataclass
  class RewritePlan:
      splices: list[Splice]; mapping: dict[str, str]
      def render(self, data: bytes) -> bytes
      def write_stream(self, data: bytes, out) -> None            # writes to a binary file object
      def render_fragment(self, data: bytes, start: int, end: int) -> bytes
  def plan_document(source: SourceDocument, target: TargetDictionary, mapping: dict[str, str]) -> RewritePlan
  def plan_start_timer(source: SourceDocument, target_job: SourceDocument | None, target_artifact: int) -> list[Splice]
  def verify_spans(source: bytes, output_path: Path, splices: list[Splice]) -> list[Finding]
  # atomic.py
  def atomic_write(path: Path, data: bytes) -> None
  def atomic_write_chunks(path: Path, chunks: Iterable[bytes]) -> None
  ```
  Rules pinned:
  - Every definition whose name is in `mapping` is replaced wholesale by the target's raw block, even when the names are identical (credentials come from Target). Definitions absent from the mapping are left byte-identical.
  - Every non-empty reference leaf whose text is in `mapping` is replaced by the escaped target name; references already equal to the target get no splice.
  - `_escape_text` escapes `&`, `<`, `>` only. The replacement target name is the decoded name from the dictionary, re-escaped.
  - `render` concatenates `data[pos:s.start] + s.replacement` in sorted order. `write_stream` does the same with a 1 MB write buffer and never materializes the output string.
  - `verify_spans` tracks **two** cursors, `src_pos` and `out_pos`, because a replacement changes length. For each splice in order: compare `source[src_pos:s.start]` with `output[out_pos:out_pos + (s.start - src_pos)]`; on mismatch report `Finding(code="unexpected_change", severity="error")` at that source offset, naming the owning artifact; then advance `src_pos = s.end`, `out_pos += (s.start - src_pos_before) + len(s.replacement)`. After the last splice, the tail must match too, and `out_pos` must equal the output file size. Any length mismatch is the same finding.
  - `plan_start_timer` returns splices for the eight `SPECIAL` start-entry timing fields, using the target job's values only when the target has a job with the same name and directory (FR edge case "Internal Start Entry Timers"). When no target job matches, it returns `[]` and `flow` records the `start_timer_not_adopted` warning. Splice kinds are `"start_timer"`.

- [ ] **Step 1: Write the failing tests**

```python
class TargetTest(unittest.TestCase):
    def test_first_wins_and_conflict_reported(self):
        data = fixtures.repo_xml(transformations=[
            fixtures.trans_xml(connections=(("DB", "10.23.20.230"),)),
            fixtures.trans_xml(name="T2", connections=(("DB", "10.23.99.99"),)),
        ])
        t = targetdict.load_target(fixtures.write(tmp, "target.xml", data))
        self.assertEqual(t.connections["DB"].host, "10.23.20.230")
        self.assertEqual(t.conflicts, ("DB",))

    def test_zero_connections_fails(self):
        with self.assertRaises(document.InputError):
            targetdict.load_target(fixtures.write(tmp, "empty.xml", fixtures.trans_xml(connections=())))

class RewriteTest(unittest.TestCase):
    def setUp(self):
        self.src = fixtures.trans_xml(connections=(("DB_Cinnamon_Dev", "10.23.30.74"),),
                                      steps=(("Read", "TableInput", "DB_Cinnamon_Dev"),))
        self.tgt = fixtures.trans_xml(connections=(("DB_Cinnamon", "10.23.20.230"),))
        self.doc = document.load_source(fixtures.write(tmp, "t.ktr", self.src), "single")
        self.target = targetdict.load_target(fixtures.write(tmp, "tgt.ktr", self.tgt))

    def test_definition_swapped_and_references_rewritten(self):
        plan = rewrite.plan_document(self.doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        out = plan.render(self.doc.data)
        self.assertNotIn(b"10.23.30.74", out)
        self.assertNotIn(b"DB_Cinnamon_Dev", out)
        self.assertIn(b"<server>10.23.20.230</server>", out)
        self.assertEqual(rewrite.verify_spans(self.doc.data, write(tmp, "o.ktr", out), plan.splices), [])

    def test_cdata_and_crlf_survive(self):
        doc = document.load_source(fixtures.write(tmp, "c.ktr", fixtures.trans_xml(
            connections=(("DB_Cinnamon_Dev", "10.23.30.74"),), cdata=True, crlf=True)), "single")
        out = rewrite.plan_document(doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"}).render(doc.data)
        self.assertIn(b"<![CDATA[SELECT 1", out)
        self.assertIn(b"\r\n", out)

    def test_identity_mapping_still_swaps_the_block(self):
        doc = document.load_source(fixtures.write(tmp, "i.ktr", fixtures.trans_xml(
            connections=(("DB_Cinnamon", "10.23.30.74"),), steps=(("Read", "TableInput", "DB_Cinnamon"),))), "single")
        plan = rewrite.plan_document(doc, self.target, {"DB_Cinnamon": "DB_Cinnamon"})
        out = plan.render(doc.data)
        self.assertIn(b"10.23.20.230", out)
        self.assertEqual([s.kind for s in plan.splices], ["definition"])

    def test_duplicate_definition_name_replaced_once_per_block(self):
        # Review Focus 1: two blocks with the same name, both must be replaced
        src = fixtures.trans_xml(connections=(("DB_Cinnamon_Dev", "10.23.30.74"), ("DB_Cinnamon_Dev", "10.23.30.74")))
        doc = document.load_source(fixtures.write(tmp, "d.ktr", src), "single")
        self.assertEqual(len([d for d in doc.definitions() if d.name == "DB_Cinnamon_Dev"]), 2)
        plan = rewrite.plan_document(doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        out = plan.render(doc.data)
        self.assertNotIn(b"10.23.30.74", out)
        self.assertEqual(out.count(b"10.23.20.230"), 2)

    def test_escaped_connection_name_is_re_escaped(self):
        # Review Focus 3: the decoded dictionary name must not be written raw
        src = fixtures.trans_xml(connections=(("A &amp; B", "10.23.30.74"),),
                                 steps=(("S", "Dummy", "A &amp; B"),))
        doc = document.load_source(fixtures.write(tmp, "e.ktr", src), "single")
        tgt = targetdict.load_target(fixtures.write(tmp, "et.ktr", fixtures.trans_xml(connections=(("C &lt; D", "10.23.20.230"),))))
        out = rewrite.plan_document(doc, tgt, {"A & B": "C < D"}).render(doc.data)
        self.assertIn(b"<connection>C &lt; D</connection>", out)
        self.assertNotIn(b"<connection>C < D</connection>", out)

    def test_tampering_outside_a_splice_blocks(self):
        plan = rewrite.plan_document(self.doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        tampered = self.doc.data.replace(self.doc.data[self.doc.scan.steps[0].start:self.doc.scan.steps[0].start + 40],
                                         b"<step><name>Read</name><type>TableInpX", 1)
        findings = rewrite.verify_spans(self.doc.data, write(tmp, "t.ktr", tampered), plan.splices)
        self.assertEqual([f.code for f in findings], ["unexpected_change"])

    def test_self_closing_reference_untouched(self):
        # Review Focus 2: 4,171 self-closing leaves in the sample must stay self-closing
        src = b'<transformation><info><name>T</name></info><connection><name>DB</name><server>10.23.30.74</server></connection><step><name>S</name><connection/></step></transformation>'
        doc = document.load_source(write(tmp, "s.ktr", src), "single")
        out = rewrite.plan_document(doc, self.target, {"DB": "DB_Cinnamon"}).render(doc.data)
        self.assertIn(b"<connection/>", out)

    def test_start_timer_copied_from_matching_target_job(self):
        src = fixtures.job_xml(name="J1", directory="/d")
        tgt = fixtures.job_xml(name="J1", directory="/d")
        src = src.replace(b"<intervalSeconds>60</intervalSeconds>", b"<intervalSeconds>15</intervalSeconds>")
        doc = document.load_source(write(tmp, "sj.kjb", src), "single")
        tj = document.load_source(write(tmp, "tj.kjb", tgt), "single")
        splices = rewrite.plan_start_timer(doc, tj, 0)
        out = doc.data
        for sp in sorted(splices, key=lambda x: -x.start):
            out = out[:sp.start] + sp.replacement + out[sp.end:]
        self.assertIn(b"<intervalSeconds>60</intervalSeconds>", out)
        self.assertIn(b"15</intervalSeconds>", doc.data)

    def test_start_timer_absent_when_no_matching_target_job(self):
        doc = document.load_source(write(tmp, "sj.kjb", fixtures.job_xml(name="J1")), "single")
        self.assertEqual(rewrite.plan_start_timer(doc, None, 0), [])

class AtomicTest(unittest.TestCase):
    def test_existing_file_survives_a_failed_write(self):
        p = fixtures.write(tmp, "keep.txt", b"old")
        with self.assertRaises(RuntimeError):
            def boom():
                yield b"new"
                raise RuntimeError("disk full")
            atomic.atomic_write_chunks(p, boom())
        self.assertEqual(p.read_bytes(), b"old")
        self.assertEqual(sorted(x.name for x in tmp.iterdir() if x.name.startswith(".keep")), [])
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/python -m unittest tests.test_targetdict tests.test_rewrite tests.test_atomic -v` → import errors.

- [ ] **Step 3: Implement**

`atomic_write_chunks` names the temp `.<name>.tmp-<pid>-<random>` in the same directory, `flush()` + `os.fsync()` + `os.replace()`, and unlinks the temp in a `finally` on any exception. `plan_document` asserts `mapping` values all exist in the dictionary (`KeyError` is a programming error, gates prevent it). Sorting splices by `start` is the planner's job.

- [ ] **Step 4: Run tests plus the real sample**

Run: `.venv/bin/python -m unittest tests.test_targetdict tests.test_rewrite tests.test_atomic -v` → PASS.
Manual check on the real sample: load `work/source/WOOD_RED0_UPLOAD_JOB.xml`, plan with `{"DB_Cinnamon": "DB_Cinnamon"}` and a target block on `10.23.20.230`, render, and assert `10.23.30.74` is gone, 1 definition swapped, and the `<entries>` block is byte-identical.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/targetdict.py pdi_promoter/rewrite.py pdi_promoter/atomic.py tests/test_targetdict.py tests/test_rewrite.py tests/test_atomic.py
git commit -m "feat: target dictionary, splice rewrite, span verification, atomic write"
```

---

## Task 5: Profiles and settings

**Files:**
- Create: `pdi_promoter/profiles.py`, `pdi_promoter/settings.py`, `tests/test_profiles.py`

**Interfaces:**
- Consumes: `paths`, `model`.
- Produces:
  ```python
  @dataclass
  class Profile:
      name: str; description: str = ""; source_env: str = ""; target_env: str = ""
      expected_source_hosts: list[str] = field(default_factory=list)
      expected_target_hosts: list[str] = field(default_factory=list)
      connection_map: dict[str, str] = field(default_factory=dict)
      forbid_patterns: list[str] | None = None
      default_source_dir: str | None = None
      default_target_dir: str | None = None
      extra: dict = field(default_factory=dict)      # unknown fields, preserved verbatim
  def is_safe_name(name: str) -> bool                # ^[A-Za-z0-9._-]+$, no "..", not "." or ".."
  def load_profile(path: Path) -> Profile            # InputError on unreadable/malformed
  def save_profile(profile: Profile, directory: Path) -> Path   # atomic, merges extra, never touches siblings
  def list_profiles(directory: Path) -> list[Profile]           # sorted by name, skips unreadable with a warning tuple
  def validate_profile(profile: Profile, existing: Sequence[Profile] = ()) -> list[str]
  def duplicate_profile(src: Profile, new_name: str, directory: Path) -> Profile
  def delete_profile(name: str, directory: Path) -> None
  def profile_from_legacy(path: Path) -> Profile     # name="", connection_map from bare JSON
  def patterns_for(profile: Profile) -> tuple[str, ...]   # forbid_patterns or DEFAULT_FORBID_PATTERNS
  # settings.py
  @dataclass
  class Settings: last_profile: str | None = None; mode: str = "single"; last_source_dir: str | None = None; last_target_dir: str | None = None; product_dir: str | None = None; operator: str = ""
  def load_settings(home: Path | None = None) -> Settings
  def save_settings(settings: Settings, home: Path | None = None) -> None
  ```
  Validation messages are one sentence plus the action: unsafe name, duplicate name, `source_env == target_env`, empty name for a saved profile. A profile with `forbid_patterns: null` means "use global defaults"; an explicit `[]` means "no patterns" and must be preserved.

- [ ] **Step 1: Write the failing tests**

```python
class ProfileTest(unittest.TestCase):
    def test_round_trip_preserves_unknown_fields(self):
        p = profiles.Profile(name="dev2uat", source_env="dev", target_env="uat",
                             connection_map={"A": "B"}, extra={"future": {"x": 1}})
        profiles.save_profile(p, tmp)
        loaded = profiles.load_profile(tmp / "dev2uat.json")
        self.assertEqual(loaded.connection_map, {"A": "B"})
        self.assertEqual(loaded.extra, {"future": {"x": 1}})

    def test_saving_one_profile_leaves_others_byte_identical(self):
        profiles.save_profile(profiles.Profile(name="dev2uat"), tmp)
        profiles.save_profile(profiles.Profile(name="uat2prod", connection_map={"X": "Y"}), tmp)
        before = (tmp / "uat2prod.json").read_bytes()
        profiles.save_profile(profiles.Profile(name="dev2uat", connection_map={"A": "B"}), tmp)
        self.assertEqual((tmp / "uat2prod.json").read_bytes(), before)

    def test_validation(self):
        self.assertIn("source and target", " ".join(profiles.validate_profile(profiles.Profile(name="x", source_env="dev", target_env="dev"))).lower())
        self.assertFalse(profiles.is_safe_name("../x"))

    def test_null_vs_empty_patterns(self):
        self.assertEqual(profiles.patterns_for(profiles.Profile(name="a")), paths.DEFAULT_FORBID_PATTERNS)
        self.assertEqual(profiles.patterns_for(profiles.Profile(name="a", forbid_patterns=[])), ())

    def test_legacy_map(self):
        p = profiles.profile_from_legacy(fixtures.write(tmp, "connection_map.json", b'{"A": "B"}'))
        self.assertEqual(p.name, "")
        self.assertEqual(p.connection_map, {"A": "B"})

    def test_settings_round_trip(self):
        settings.save_settings(settings.Settings(last_profile="dev2uat", mode="repository"), tmp)
        self.assertEqual(settings.load_settings(tmp).mode, "repository")
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/python -m unittest tests.test_profiles -v` → import error.

- [ ] **Step 3: Implement**

Store the raw parsed object on `Profile.extra_raw`? No — keep one dict `extra` holding unknown top-level keys and merge on save; known keys always win. Write with `json.dumps(..., indent=2, sort_keys=False, ensure_ascii=False)` + `atomic_write`.

- [ ] **Step 4: Run tests**

Run: `.venv/bin/python -m unittest tests.test_profiles -v` → PASS.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/profiles.py pdi_promoter/settings.py tests/test_profiles.py
git commit -m "feat: named profiles and settings persistence"
```

---

## Task 6: Normalizer, ranked suggestions, mapping model

**Files:**
- Create: `pdi_promoter/matching.py`, `tests/test_matching.py`

**Interfaces:**
- Consumes: `Profile`, `paths`.
- Produces:
  ```python
  ENV_TOKENS = {"dev", "uat", "prod", "production", "test", "local", "backup", "dummy"}
  def normalize(name: str) -> str                    # lower, [_\-\s.]+ -> space, drop env tokens, strip trailing \d+, collapse
  @dataclass(frozen=True)
  class Suggestion: source: str; target: str | None; reason: str; candidates: tuple[str, ...]; score: float
  def rank_suggestions(sources: Sequence[str], targets: Sequence[str]) -> dict[str, Suggestion]
  @dataclass(frozen=True)
  class MappingRow: source: str; target: str | None; status: str; reason: str; usage: int
  class MappingModel:
      def __init__(self, sources: Sequence[str], targets: Sequence[str], rules: Mapping[str, str] | None = None)
      rules: dict[str, str]
      def set(self, source: str, target: str) -> list[str]        # returns warnings for unknown targets (stub)
      def clear(self) -> None
      def accept_all_exact(self) -> int
      def accept_all_suggestions(self) -> int
      def effective(self) -> dict[str, str]                       # explicit rules + exact identity fallback
      def rows(self, usage: Mapping[str, int] | None = None) -> list[MappingRow]
      def save(self, profile: Profile, directory: Path) -> Profile
  ```
  Ranking rules pinned: exact raw equality → `exact`; equal normalized base with exactly one candidate → `variant`; case/underscore/space-insensitive equality is already covered by `normalize`; otherwise `difflib.SequenceMatcher` ratio ≥ 0.84 on normalized names, labelled `fuzzy 87%`; more than one candidate at the winning rank, or top two within 0.02 → `target=None`, reason `ambiguous`, candidates listed. `normalize("LOCAL")` returns `""`; an empty normalized name falls back to the lowercased raw name so it cannot match everything. `accept_all_suggestions` fills only rows with no explicit rule and skips ambiguous ones; it returns the count filled. `save` writes only `connection_map` and leaves every other profile field and sibling file untouched.

- [ ] **Step 1: Write the failing tests**

```python
class MatchingTest(unittest.TestCase):
    def test_variant_ambiguity_leaves_unselected(self):
        s = matching.rank_suggestions(["MEDALLION"], ["MEDALLION", "MEDALLION DEV", "MEDALLION_UAT"])
        self.assertIsNone(s["MEDALLION"].target)
        self.assertEqual(s["MEDALLION"].reason, "ambiguous")
        self.assertIn("MEDALLION_UAT", s["MEDALLION"].candidates)

    def test_exact_and_case_insensitive(self):
        s = matching.rank_suggestions(["CINNAMON_KIT", "dwh dev"], ["CINNAMON_KIT", "Cinnamon Kit", "DWH DEV"])
        self.assertEqual(s["CINNAMON_KIT"].reason, "exact")
        self.assertEqual(s["dwh dev"].reason, "variant")

    def test_normalize_strips_tokens_and_digits(self):
        self.assertEqual(matching.normalize("MEDALLION_UAT2"), "medallion")
        self.assertEqual(matching.normalize("MFGA DEV"), "mfga")
        self.assertNotEqual(matching.normalize("LOCAL"), "")

    def test_bulk_actions(self):
        m = matching.MappingModel(["A", "B", "C"], ["A", "B2"], {"C": "B2"})
        self.assertEqual(m.accept_all_exact(), 1)         # A
        self.assertEqual(m.effective(), {"A": "A", "C": "B2"})
        m.clear()
        self.assertEqual(m.effective(), {"A": "A"})

    def test_save_only_touches_selected_profile(self):
        m = matching.MappingModel(["A"], ["B"], {"A": "B"})
        p = profiles.Profile(name="dev2uat")
        self.assertEqual(m.save(p, tmp).connection_map, {"A": "B"})
```

- [ ] **Step 2: Run to verify it fails** → `.venv/bin/python -m unittest tests.test_matching -v`

- [ ] **Step 3: Implement**

`normalize` is one function with a regex and a token filter; keep it linear. `rank_suggestions` does exact pass, then normalize-index buckets, then fuzzy against the normalized target list. `MappingModel.set` warns when the target is not in `targets` (stub) but still stores it.

- [ ] **Step 4: Run tests** → PASS.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/matching.py tests/test_matching.py
git commit -m "feat: connection normalizer, ranked suggestions, mapping model"
```

---

## Task 7: Repository introspection (artifact → tables)

**Files:**
- Create: `pdi_promoter/introspection.py`, `tests/test_introspection.py`

**Interfaces:**
- Consumes: `SourceDocument`, `ArtifactKey`.
- Produces:
  ```python
  @dataclass(frozen=True)
  class InventoryRow:
      key: ArtifactKey; termination_name: str; schedule_name: str
      inputs: tuple[str, ...]; outputs: tuple[str, ...]; directory: str
      dynamic: int; steps: int
  @dataclass
  class Inventory:
      rows: list[InventoryRow]
      steps_scanned: int; distinct_tables: int; distinct_inputs: int
      distinct_outputs: int; dynamic_count: int; scanned_at: str
  def tables_from_sql(sql: str) -> tuple[list[str], int]                # (identifiers in encounter order, dynamic count)
  def execsql_direction(sql: str) -> str                                # "input" | "output"
  def build_inventory(document: SourceDocument) -> Inventory
  ```
  Extraction rules pinned:
  - `FROM`/`JOIN` targets: regex `\b(?:FROM|JOIN)\s+([^\s,;()]+)`, strip trailing `;`, `,`, backticks, and double quotes; a token starting with `(` is skipped (the subquery's own `FROM` is caught by the same loop); `${...}` tokens are kept verbatim and counted dynamic; schema-qualified and `[bracket].[schema]` names are kept whole.
  - `TableInput` → input, parsed from `<sql>` (all 802 sample steps keep the table only in SQL) with `<table>` as fallback.
  - `TableOutput`, `InsertUpdate`, `Update`, `Delete` → output from `<table>`.
  - `ExecSQL` → leading verb decides: `TRUNCATE`/`INSERT` output; `DELETE`/`UPDATE`/`SELECT` input; unknown verb → warning row, no table.
  - `EVAL_TABLE_CONTENT` → input from `custom_sql` when `is_custom_sql=Y`, else from `tablename`.
  - Job entry type `SQL` → same as `ExecSQL` (absent from the sample, implemented for completeness).
  - `schedule_name`: for a transformation, the comma-joined names of jobs whose `TRANS` entry `transname` equals the transformation name and whose `directory` is `${Internal.Entry.Current.Directory}` or equal to the transformation directory; otherwise the artifact's own name.
  - Duplicates are deduped preserving first encounter. `dynamic` counts identifiers containing `${` or `?`.

- [ ] **Step 1: Write the failing tests**

```python
class IntrospectionTest(unittest.TestCase):
    def test_sql_extraction(self):
        tables, dyn = introspection.tables_from_sql(
            "SELECT * FROM conv_log_job a JOIN `AMS.CORRESPONDANT` b ON 1=1 "
            "WHERE x IN (SELECT id FROM ${TABLENAME}) AND y < 3")
        self.assertEqual(tables, ["conv_log_job", "AMS.CORRESPONDANT", "${TABLENAME}"])
        self.assertEqual(dyn, 1)

    def test_subquery_paren_skipped(self):
        tables, _ = introspection.tables_from_sql("SELECT * FROM (SELECT 1 FROM inner_t) z")
        self.assertEqual(tables, ["inner_t"])

    def test_execsql_direction(self):
        self.assertEqual(introspection.execsql_direction("TRUNCATE t"), "output")
        self.assertEqual(introspection.execsql_direction("  -- c\n DELETE FROM t"), "input")
        self.assertEqual(introspection.execsql_direction("INSERT INTO t VALUES (1)"), "output")

    def test_tableoutput_and_eval(self):
        data = fixtures.job_xml(entries=[
            {"type": "EVAL_TABLE_CONTENT", "name": "E", "connection": "DB", "is_custom_sql": "Y", "custom_sql": "SELECT * FROM conv_10pihak_schedule"},
            {"type": "TRANS", "name": "call", "transname": "T1", "directory": "${Internal.Entry.Current.Directory}"},
        ], connections=(("DB", "10.23.30.74"),))
        doc = document.load_source(fixtures.write(tmp, "j.kjb", data), "single")
        inv = introspection.build_inventory(document.load_source(fixtures.write(tmp, "r.xml", fixtures.repo_xml(jobs=[data], transformations=[fixtures.trans_xml()])), "repository"))
        self.assertEqual(inv.rows[1].schedule_name, "J1")
        self.assertEqual(inv.rows[0].outputs, ())
```

- [ ] **Step 2: Run to verify it fails** → import error.

- [ ] **Step 3: Implement**

Work per artifact from `StepSpan.fields`; parse SQL once. Strip SQL line comments before the verb check. Keep all names as text, never resolve variables.

- [ ] **Step 4: Run tests plus sample counts**

Run: `.venv/bin/python -m unittest tests.test_introspection -v` → PASS.
Sample: `build_inventory` over the export → 787 rows, `dynamic_count > 0`, and the `WOOD_RED0_UPLOAD` row has input `conv_log_job` and output `conv_wood_red0`.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/introspection.py tests/test_introspection.py
git commit -m "feat: repository introspection and table extraction"
```

---

## Task 8: Stdlib XLSX writer

**Files:**
- Create: `pdi_promoter/xlsx.py`, `tests/test_xlsx.py`

**Interfaces:**
- Consumes: `Inventory`, `InventoryRow`.
- Produces:
  ```python
  @dataclass
  class Sheet: name: str; header: list[str]; rows: list[list[str]]; widths: list[int]; freeze: bool = True; autofilter: bool = False
  def write_workbook(path: Path, sheets: list[Sheet]) -> None
  def inventory_sheets(inventory: Inventory, connections: list[list[str]], summary: dict[str, str]) -> list[Sheet]
  def changes_sheets(rows: list[list[str]]) -> list[Sheet]
  def write_csv(path: Path, header: list[str], rows: list[list[str]]) -> None   # fallback export, FR-7
  MAX_DATA_ROWS = 1_048_575                         # Excel ceiling minus header
  MAX_CELL_UNITS = 32_767                           # UTF-16 code units, not Python chars
  ```
  Pinned SpreadsheetML facts (all verified in Excel 16.x — do not "improve" them):
  - Zip parts: `[Content_Types].xml`, `_rels/.rels`, `xl/workbook.xml`, `xl/_rels/workbook.xml.rels`, `xl/styles.xml`, `xl/worksheets/sheetN.xml`. No `sharedStrings.xml`; inline strings need no rels or content-type entry.
  - `<worksheet>` child order is enforced: `sheetPr?`, `dimension?`, `sheetViews`, `sheetFormatPr?`, `cols`, `sheetData`, `autoFilter`.
  - `<workbook>` child order: `workbookPr?`, `bookViews`, `sheets`, `calcPr?`. Exactly one sheet has `tabSelected="1"` in its `sheetView`.
  - Cells: `<c r="A1" s="2" t="inlineStr"><is><t xml:space="preserve">text</t></is></c>`; empty string writes `<c r="A1" s="2"/>`; no `<f>` anywhere. A leading `=` stays literal because no formula element exists.
  - Freeze requires all three: `<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>` plus `workbookViewId="0"` on `<sheetView>`; a `<selection pane="bottomLeft" activeCell="A2" sqref="A2"/>` is optional but included.
  - Autofilter goes **after** `</sheetData>`: `<autoFilter ref="A1:E{n}"/>`; before it, Excel reports the file as damaged.
  - Widths in character units, **before** `sheetData`: `<cols><col min="1" max="1" width="40" customWidth="1"/>...</cols>`.
  - `styles.xml` defines two cellXfs: 0 default, 1 bold header, 2 wrap text.
  - Sanitize every cell value before writing: strip XML-illegal control chars `[\x00-\x08\x0b\x0c\x0e-\x1f]`, decode-protect the literal sequence `_xHHHH_` by writing `_x005F_` when it appears, and cap at `MAX_CELL_UNITS` UTF-16 code units (`len(s.encode("utf-16-le")) // 2`) — 32,768 units makes Excel offer to repair the file. Row index beyond `MAX_DATA_ROWS` raises `ValueError` naming the sheet; never truncate silently.
  - Sheet names are XML **attributes**: escape `"` and `'` as well as `& < >`.

- [ ] **Step 1: Write the failing tests**

```python
class XlsxTest(unittest.TestCase):
    def test_structure_and_inline_strings(self):
        p = tmp / "b.xlsx"
        xlsx.write_workbook(p, [xlsx.Sheet("Inventory", ["A", "B"], [["=cmd|calc", "t1\nt2"], ["&<>\"'", "00123"]], [20, 30], freeze=True, autofilter=True)])
        with zipfile.ZipFile(p) as z:
            names = set(z.namelist())
            self.assertTrue({"xl/workbook.xml", "xl/styles.xml", "xl/worksheets/sheet1.xml"} <= names)
            sheet = z.read("xl/worksheets/sheet1.xml").decode()
            self.assertIn('t="inlineStr"', sheet)
            self.assertNotIn("<f>", sheet)
            self.assertIn('xml:space="preserve"', sheet)
            self.assertIn('state="frozen"', sheet)
            self.assertIn('activePane="bottomLeft"', sheet)
            self.assertIn("<autoFilter", sheet)
            self.assertLess(sheet.index("<sheetData"), sheet.index("<autoFilter"))   # order matters to Excel
            self.assertIn("=cmd|calc", sheet)
            for n in names:
                if n.endswith(".xml"):
                    ET.fromstring(z.read(n))

    def test_control_chars_and_cell_cap(self):
        p = tmp / "c.xlsx"
        xlsx.write_workbook(p, [xlsx.Sheet("S", ["A"], [["bad\x00\x0btext"], ["_x000A_"]], [10])])
        sheet = zipfile.ZipFile(p).read("xl/worksheets/sheet1.xml").decode()
        self.assertNotIn("\x00", sheet)
        self.assertIn("_x005F_x000A_", sheet)          # literal, not an Excel escape
        with self.assertRaises(ValueError):
            xlsx.write_workbook(tmp / "d.xlsx", [xlsx.Sheet("S", ["A"], [["x" * 40_000]], [10])])

    def test_row_ceiling_raises(self):
        with self.assertRaises(ValueError):
            xlsx.write_workbook(tmp / "big.xlsx", [xlsx.Sheet("Tables", ["A"], [["x"]] * (xlsx.MAX_DATA_ROWS + 1), [10])])

    def test_sheet_name_with_quote_escaped(self):
        xlsx.write_workbook(tmp / "q.xlsx", [xlsx.Sheet('A "B" <C>', ["H"], [["v"]], [10])])
        wb = zipfile.ZipFile(tmp / "q.xlsx").read("xl/workbook.xml").decode()
        self.assertIn("&quot;", wb)

    def test_inventory_sheets_have_four_named_sheets(self):
        sheets = xlsx.inventory_sheets(inv, [], {"scanned": "now"})
        self.assertEqual([s.name for s in sheets], ["Inventory", "Tables", "Connections", "Summary"])

    def test_csv_fallback_quotes_and_keeps_newlines(self):
        p = tmp / "i.csv"
        xlsx.write_csv(p, ["A", "B"], [["t1\nt2", 'say "hi", ok']])
        text = p.read_text(encoding="utf-8-sig")
        self.assertIn('"t1\nt2"', text)
        self.assertIn('"say ""hi"", ok"', text)
```

- [ ] **Step 2: Run to verify it fails** → import error.

- [ ] **Step 3: Implement**

One `_xml_escape` for `& < > "` (attribute form for `r=`/`s=` values, text form for `<t>`). Column letters via `divmod` on 1-based index. Rows assembled per sheet as a list of `<row>` strings, then written into the zip with `ZIP_DEFLATED`. `inventory_sheets` expands `Tables` per `(artifact, table, direction)`, `Connections` per `(artifact, connection)` with server/database/type, and `Summary` from `inventory` counts plus scan timestamp. `write_csv` uses the `csv` module with `QUOTE_MINIMAL`-plus-newline handling (`newline=""`, `encoding="utf-8-sig"`).

- [ ] **Step 4: Run tests**

Run: `.venv/bin/python -m unittest tests.test_xlsx -v` → PASS.
Optional independent read (only if openpyxl is present): `.venv/bin/python -c "import openpyxl; wb=openpyxl.load_workbook('<path>'); print(wb.sheetnames, repr(wb['Inventory']['A2'].value))"` → `['Inventory', ...] '=cmd|calc'`.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/xlsx.py tests/test_xlsx.py
git commit -m "feat: stdlib XLSX writer with formula-safe inline strings"
```

---

## Task 9: Safety gates and audit

**Files:**
- Create: `pdi_promoter/gates.py`, `tests/test_gates.py`

**Interfaces:**
- Consumes: `SourceDocument`, `TargetDictionary`, `Profile`, `MappingModel`, `patterns_for`.
- Produces:
  ```python
  @dataclass(frozen=True)
  class AuditRow: connection: str; status: str; source_usage: int; target_present: bool; note: str
  def audit(source: SourceDocument, target: TargetDictionary, profile: Profile) -> list[AuditRow]
  def check_inputs(source: SourceDocument, target: TargetDictionary) -> list[Finding]
  def check_profile_direction(source, target, profile) -> list[Finding]
  def check_mapping(source, target, effective: dict[str, str], profile, other_profiles: Sequence[Profile] = ()) -> list[Finding]
  def check_leaks(fragments: Iterable[tuple[str, bytes]], patterns: Sequence[str]) -> list[Finding]
  def check_sql_schemas(document: SourceDocument) -> list[Finding]
  def check_schedule_paths(document: SourceDocument, profile: Profile) -> list[Finding]
  def check_artifacts(document: SourceDocument, repository_root: str | None = None) -> list[Finding]
  ```
  Codes and severities pinned:
  - `same_file` (error): source sha == target sha.
  - `same_environment` (error): non-empty source host set equals target host set.
  - `profile_direction` (error): every declared pattern must match at least one host on its side; message lists expected vs actual.
  - `unmapped` (error): source connection has no effective mapping.
  - `missing_target` (error): effective target name absent from the dictionary.
  - `target_orphan` / `source_orphan` (error): a chosen name is referenced but not defined (cross-check both sides).
  - `cross_profile` (warning): a connection has no rule here but one in another profile, naming that profile.
  - `dev_leak` (error): a forbid pattern still occurs in a rendered fragment; message names the artifact and pattern, never a credential.
  - `sql_schema` (warning): `\b\w+_(dev|uat|prod|test)\.\w+` inside `<sql>` or `custom_sql`.
  - `schedule_path` (warning): only when `profile.extra.get("scheduled_paths")` is non-empty and the artifact directory is not a prefix of any entry.
  - `duplicate_name` (warning): the same `(name, directory)` exists as both a job and a transformation; both are promoted. Keys are never merged, because the sample has 8 such pairs.
  - `missing_directory` (warning): `<directory>` is empty or `/`.
  - `outside_root` (warning): `repository_root` is given and the directory is not under it.
  - `no_definitions` is not a finding; 41 of 184 sample jobs define no connection and that is normal.
  Host matching uses `fnmatch` when the pattern contains `*`, else `str.startswith`.

- [ ] **Step 1: Write the failing tests**

```python
class GatesTest(unittest.TestCase):
    def test_same_file_and_same_environment(self):
        src = doc(("DB", "10.23.30.74"))
        self.assertEqual([f.code for f in gates.check_inputs(src, target_of(src))], ["same_file", "same_environment"])

    def test_direction_guard_lists_hosts(self):
        p = profiles.Profile(name="uat2prod", source_env="uat", target_env="prod", expected_source_hosts=["10.23.20."], expected_target_hosts=["10.23.10."])
        f = gates.check_profile_direction(src, tgt, p)
        self.assertEqual([x.code for x in f], ["profile_direction"])
        self.assertIn("10.23.20.", f[0].message)

    def test_unmapped_blocks(self):
        f = gates.check_mapping(src, tgt, {"DB": "DB"}, profiles.Profile(name="p"), ())
        self.assertEqual(f, [])
        f = gates.check_mapping(src, targetdict_without("DB"), {"DB": "DB"}, profiles.Profile(name="p"), ())
        self.assertEqual([x.code for x in f], ["missing_target"])

    def test_cross_profile_advisory(self):
        other = profiles.Profile(name="uat2prod", connection_map={"DB": "X"})
        f = gates.check_mapping(src, tgt, {}, profiles.Profile(name="dev2uat"), (other,))
        self.assertEqual([(x.code, x.connection) for x in f], [("cross_profile", "DB")])

    def test_leak_finds_pattern_but_not_secret(self):
        f = gates.check_leaks([("t:/d/a", b"<server>10.23.30.74</server>")], ["10.23.30.74"])
        self.assertEqual(f[0].code, "dev_leak")
        self.assertNotIn("Encrypted", f[0].message)

    def test_sql_schema_warning(self):
        doc = ...  # fixture with <sql>SELECT * FROM cinnamon_dev.users</sql>
        self.assertEqual([f.code for f in gates.check_sql_schemas(doc)], ["sql_schema"])

    def test_audit_categories(self):
        rows = gates.audit(src, tgt, profiles.Profile(name="p", connection_map={"MEDALLION": "MEDALLION_UAT"}))
        self.assertEqual({r.status for r in rows} >= {"identical", "renamed", "unmapped"}, True)

    def test_duplicate_name_and_directory_warnings(self):
        data = fixtures.repo_xml(transformations=[fixtures.trans_xml(name="OS_HEADER", directory="/d")],
                                 jobs=[fixtures.job_xml(name="OS_HEADER", directory="/d"),
                                       fixtures.job_xml(name="OTHER", directory="")])
        doc = document.load_source(fixtures.write(tmp, "r.xml", data), "repository")
        codes = [f.code for f in gates.check_artifacts(doc)]
        self.assertIn("duplicate_name", codes)
        self.assertIn("missing_directory", codes)
        self.assertEqual([f.code for f in gates.check_artifacts(doc, "/other")], ["outside_root", "outside_root", "duplicate_name", "missing_directory"])
```

- [ ] **Step 2: Run to verify it fails** → import error.

- [ ] **Step 3: Implement**

Every gate returns findings, never raises, except for programming errors (`KeyError`). `check_mapping` iterates `source.names_defined()`, computes effective targets, and adds the orphan checks from `target.referenced` and `source.names_referenced()`. `check_artifacts` groups artifact keys, so it is O(n log n) with no per-pair scan.

- [ ] **Step 4: Run tests** → PASS.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/gates.py tests/test_gates.py
git commit -m "feat: provenance guards, mapping gates, leak and SQL checks, audit"
```

---

## Task 10: Diff model

**Files:**
- Create: `pdi_promoter/diff.py`, `tests/test_diff.py`

**Interfaces:**
- Consumes: `SourceDocument`, `RewritePlan`.
- Produces:
  ```python
  @dataclass
  class ArtifactDiff:
      key: ArtifactKey; status: str                 # "changed" | "unchanged" | "errored"
      definitions: int; references: int
      connections: tuple[str, ...]; error: str | None = None
      def unified(self, data: bytes, plan: RewritePlan, changes_only: bool = False, context: int = 3) -> str
  @dataclass
  class DiffModel:
      artifacts: list[ArtifactDiff]
      @classmethod
      def build(cls, document: SourceDocument, plan: RewritePlan) -> DiffModel
      def counts(self) -> dict[str, int]            # total, changed, unchanged, errored
      def changed(self) -> list[ArtifactDiff]
      def filter_connection(self, name: str) -> list[ArtifactDiff]
      def combined_report(self, data: bytes, plan: RewritePlan) -> str
  ```
  Pinned: unified diff over decoded UTF-8 lines with `difflib.unified_diff(..., lineterm="")`; `changes_only` uses `n=0`; a per-artifact diff renders only `data[artifact.start:artifact.end]` and the splices inside that range; `combined_report` concatenates per-artifact hunks under `=== <label> ===` headers and never line-diffs the whole 67 MB document. `connections` is the sorted set of source names whose splice lands in the artifact.

- [ ] **Step 1: Write the failing tests**

```python
class DiffTest(unittest.TestCase):
    def test_status_and_counts(self):
        model = diff.DiffModel.build(doc, plan)
        self.assertEqual(model.counts()["changed"], 1)
        self.assertEqual(model.counts()["unchanged"], 1)
        self.assertEqual(model.artifacts[0].definitions + model.artifacts[0].references, len(plan.splices))

    def test_changes_only_hides_context(self):
        text = model.artifacts[0].unified(doc.data, plan, changes_only=True)
        self.assertNotIn(" <name>", text)             # changed lines start with -/+ only

    def test_filter_by_connection(self):
        self.assertEqual([a.key.name for a in model.filter_connection("DB_Cinnamon_Dev")], ["T1"])

    def test_combined_report_is_per_artifact(self):
        report = model.combined_report(doc.data, plan)
        self.assertIn("=== transformation:/d/T1 ===", report)
```

- [ ] **Step 2: Run to verify it fails** → import error.

- [ ] **Step 3: Implement**

Build status in one pass over `plan.splices` grouped by artifact index; compare fragment bytes (`render_fragment`) to decide changed. Render lazily.

- [ ] **Step 4: Run tests** → PASS.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/diff.py tests/test_diff.py
git commit -m "feat: per-artifact diff model with changes-only and connection filter"
```

---

## Task 11: Promotion report and product writer

**Files:**
- Create: `pdi_promoter/report.py`, `pdi_promoter/products.py`, `tests/test_report.py`, `tests/test_products.py`

**Interfaces:**
- Consumes: `SourceDocument`, `TargetDictionary`, `ArtifactDiff`, `Finding`, `Profile`.
- Produces:
  ```python
  def build_report(*, mode: str, profile: Profile, operator: str, source: SourceDocument, target: TargetDictionary,
                   output_name: str, output_sha256: str, output_size: int, mapping: dict[str, str],
                   definitions_swapped: int, references_rewritten: int,
                   per_connection_artifacts: dict[str, int], changed: Sequence[ArtifactDiff],
                   findings: Sequence[Finding], products: Sequence[str], product_dir: Path,
                   started_at: str, finished_at: str, inventory_summary: dict | None = None) -> dict
  def now_iso() -> str                                                    # UTC, seconds precision; the ONLY timestamp source
  def write_report(path: Path, report: dict) -> None
  class ProductWriter:
      def __init__(self, folder: Path, on_conflict: Callable[[str], str] | None = None,
                   clock: Callable[[], datetime] = datetime.now)   # "overwrite"|"keep"|"cancel"
      def resolve(self, names: Sequence[str]) -> list[tuple[Path, str]]   # (path, action) for the Write screen
      def stage(self, name: str, data: bytes) -> Path                     # temp file, not yet visible
      def commit(self) -> list[Path]                                      # os.replace all staged, in given order
      def abort(self) -> None                                             # delete staged temps
  def keep_both_name(name: str, when: datetime) -> str                    # stem_YYYYMMDD-HHMM.ext
  ```
  Report keys pinned: `schema_version`, `timestamp`, `operator`, `mode`, `profile{name,source_env,target_env}`, `inputs{source{path,filename,size,mtime,sha256,kind,hosts,counts},target{...}}`, `output{filename,sha256,size}`, `mapping{rules,effective}`, `connections_swapped`, `reference_rewrites`, `per_connection_artifacts`, `changed_artifacts[{artifact,kind,directory,connections,definitions,references}]`, `warnings[{code,message,artifact,connection}]`, `products`, `product_dir`. `operator` defaults to `getpass.getuser()`. No credential field can exist: the report never reads `TargetConnection.block`.
  `ProductWriter.commit` replaces in the order given, with `promotion_report.json` last so a crash never advertises a product that is not there.

- [ ] **Step 1: Write the failing tests**

```python
class ReportTest(unittest.TestCase):
    def test_now_iso_is_utc_aware_and_stable_length(self):
        stamp = report.now_iso()
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")
        self.assertEqual(report.now_iso()[:10], stamp[:10])

    def test_keys_and_no_secrets(self):
        r = report.build_report(mode="single", profile=profiles.Profile(name="dev2uat", source_env="dev", target_env="uat"),
                                operator="op", source=doc, target=tgt, output_name="ready_for_target.ktr",
                                output_sha256="a"*64, output_size=10, mapping={"A": "B"},
                                definitions_swapped=1, references_rewritten=2, per_connection_artifacts={"B": 1},
                                changed=[], findings=[], products=["ready_for_target.ktr"], product_dir=tmp,
                                started_at="t0", finished_at="t1")
        text = json.dumps(r)
        self.assertEqual(r["profile"]["name"], "dev2uat")
        self.assertEqual(r["inputs"]["source"]["sha256"], doc.sha256)
        self.assertNotIn("Encrypted", text)
        self.assertNotIn("password", text.lower())

class ProductsTest(unittest.TestCase):
    def test_collision_keep_both(self):
        fixtures.write(tmp, "ready_for_target.ktr", b"old")
        w = products.ProductWriter(tmp, on_conflict=lambda name: "keep", clock=lambda: datetime(2026, 12, 8, 10, 15))
        target, action = w.resolve(["ready_for_target.ktr"])[0]
        self.assertEqual(action, "keep")
        self.assertEqual(target.name, "ready_for_target_20261208-1015.ktr")
        w.stage(target.name, b"new")
        self.assertEqual(w.commit()[0].read_bytes(), b"new")
        self.assertEqual((tmp / "ready_for_target.ktr").read_bytes(), b"old")

    def test_cancel_leaves_build_untouched(self):
        w = products.ProductWriter(tmp, on_conflict=lambda name: "cancel")
        fixtures.write(tmp, "a.txt", b"old")
        with self.assertRaises(products.ConflictCancelled):
            w.stage("a.txt", b"new")
        self.assertEqual((tmp / "a.txt").read_bytes(), b"old")

    def test_abort_removes_temps(self):
        w = products.ProductWriter(tmp)
        w.stage("a.txt", b"new")
        w.abort()
        self.assertEqual([p.name for p in tmp.iterdir()], [])
```

- [ ] **Step 2: Run to verify it fails** → import error.

- [ ] **Step 3: Implement**

`ProductWriter` creates the folder if missing. `keep_both_name` uses `_%Y%m%d-%H%M` on the stem; `clock` is injected purely so the test can pin the timestamp. `stage` writes a temp named `.<final>.tmp-*` in the folder and `commit` replaces; `resolve` is called by the Write screen first, so the operator sees the exact names before anything is written.

- [ ] **Step 4: Run tests** → PASS.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/report.py pdi_promoter/products.py tests/test_report.py tests/test_products.py
git commit -m "feat: promotion report and two-phase product writer"
```

---

## Task 12: Repository mode orchestration and changes list

**Files:**
- Create: `pdi_promoter/repository.py`, `tests/test_repository.py`

**Interfaces:**
- Consumes: `SourceDocument`, `RewritePlan`, `DiffModel`, `Inventory`, `build_inventory`, `plan_document`.
- Produces:
  ```python
  MAX_INPUT_BYTES = 512 * 1024 * 1024
  @dataclass
  class RepositoryRun:
      document: SourceDocument; plan: RewritePlan; diff: DiffModel
      inventory: Inventory; jobs: int; transformations: int
      @property
      def changes(self) -> list[ArtifactDiff]
      def reconcile(self) -> tuple[int, int, int]        # (total, changed, unchanged)
  def prepare_repository(document, target, mapping, progress=None, cancel=None) -> RepositoryRun
  def group_changes(changes: Sequence[ArtifactDiff], by: str) -> list[tuple[str, list[ArtifactDiff]]]   # "artifact"|"connection"|"directory"
  ```
  Pinned: `progress(done: int, total: int, label: str)` is called at most every 10 artifacts; `cancel` is a zero-arg callable; cancellation raises `model.Cancelled` before any write. `MAX_INPUT_BYTES` is read from this module at call time (so tests can patch it) and checked before scanning, with the message "export is N MB; the safe limit is 512 MB". `group_changes` sorts keys and never drops an artifact; `by="connection"` lists an artifact under every connection it touches.

- [ ] **Step 1: Write the failing tests**

```python
class RepositoryTest(unittest.TestCase):
    def test_reconcile_and_counts(self):
        run = repository.prepare_repository(repo_doc, tgt, {"DB": "DB"})
        total, changed, unchanged = run.reconcile()
        self.assertEqual(total, 3)
        self.assertEqual(total, changed + unchanged)
        self.assertEqual(run.jobs + run.transformations, 3)
        self.assertEqual(len(run.changes), changed)

    def test_artifact_without_definition_is_counted_unchanged(self):
        # Review Focus 4: 41 of 184 sample jobs define no connection; it must appear in the total
        run = repository.prepare_repository(repo_doc, tgt, {"DB": "DB"})
        bare = [a for a in run.diff.artifacts if not a.connections]
        self.assertTrue(bare)
        self.assertTrue(all(a.status in ("unchanged", "errored") for a in bare))

    def test_progress_and_cancel(self):
        seen = []
        with self.assertRaises(model.Cancelled):
            repository.prepare_repository(repo_doc, tgt, {"DB": "DB"},
                                          progress=lambda d, t, l: seen.append(d),
                                          cancel=lambda: bool(seen))
        self.assertTrue(seen)

    def test_size_guard(self):
        with mock.patch.object(repository, "MAX_INPUT_BYTES", 10):
            with self.assertRaises(document.InputError) as cm:
                repository.prepare_repository(repo_doc, tgt, {})
        self.assertIn("safe limit", str(cm.exception))

    def test_group_by_connection_repeats_artifacts(self):
        run = repository.prepare_repository(repo_doc, tgt, {"DB": "DB"})
        groups = repository.group_changes(run.changes, "connection")
        self.assertEqual(sum(len(v) for _, v in groups), sum(len(a.connections) for a in run.changes))
```

- [ ] **Step 2: Run to verify it fails** → import error.

- [ ] **Step 3: Implement**

One scan, one plan, one diff, one inventory pass; no per-artifact re-parse except SQL text already captured. `changes` returns `[a for a in diff.artifacts if a.status == "changed"]`. `prepare_repository` does **not** plan start-timer splices: it receives the target dictionary only, and the repository target is usually a repository export whose jobs would need a second full scan. `flow.prepare_run` owns that merge in single mode only, and repository mode records `start_timer_not_adopted` for every job in the report.

- [ ] **Step 4: Run tests** → PASS.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/repository.py tests/test_repository.py
git commit -m "feat: repository-mode orchestration with progress, cancel, changes grouping"
```

---

## Task 13: Flow facade (the only API the GUI calls)

**Files:**
- Create: `pdi_promoter/flow.py`, `tests/test_flow.py`

**Interfaces:**
- Consumes: everything in Tasks 3–12.
- Produces:
  ```python
  @dataclass
  class Inputs:
      mode: str; profile: Profile; source: SourceDocument; target: TargetDictionary
      findings: list[Finding]; mapping: MappingModel
  @dataclass
  class PreparedRun:
      inputs: Inputs; effective: dict[str, str]; plan: RewritePlan
      diff: DiffModel; inventory: Inventory | None; findings: list[Finding]
  def load_inputs(mode, source_path: Path, target_path: Path, profile: Profile,
                  other_profiles: Sequence[Profile] = ()) -> Inputs
  def prepare_run(inputs: Inputs, progress=None, cancel=None) -> PreparedRun
  def promote_blockers(subject, confirmed: bool, diff_viewed: bool) -> list[str]
  def write_products(run: PreparedRun, product_dir: Path, output_name: str, operator: str,
                     on_conflict=None) -> list[Path]
  def default_output_name(mode: str, source: SourceDocument) -> str
  ```
  Pinned behaviour:
  - `load_inputs` builds the mapping model from `profile.connection_map`, computes suggestions, and runs `check_inputs`, `check_profile_direction`, and `check_mapping` (warnings included).
  - `prepare_run` computes the effective mapping, plans the rewrite, builds the diff, and in repository mode builds the inventory. It appends `check_leaks` over the rendered fragments, `check_artifacts`, `check_sql_schemas`, and `verify_spans` findings. Any error finding means `promote_blockers` is non-empty. It also loads the target as a source document (when the target is a job or a repository containing a matching job) and merges `plan_start_timer` splices into the plan; when no target job matches, it appends the warning `start_timer_not_adopted`.
  - `promote_blockers` returns strings in this exact order: every **error** finding first (deduped, in finding order, formatted `code: message`), then `"confirm the inputs"` when `confirmed` is False, then `"open the Diff tab before promoting"` when the mode is repository and `diff_viewed` is False. Warnings never block. An empty list is the only state in which the GUI enables **Promote**.
  - `write_products` first resolves the final output path and refuses with `document.InputError("the product folder would overwrite the input file; choose another folder")` when the resolved output equals the source or target path. It then re-hashes both inputs and both mtimes, raising `document.InputError("source changed on disk since it was loaded; reload it before promoting")` (same for target) before staging anything. Then: render to a temp file while hashing, verify spans, stage the artifact, `artifact_inventory.xlsx` (repo), `changes.xlsx` (repo), `promotion_report.json`, commit with the report last. Hash comparison uses `sha256` and exact `st_mtime_ns`. The inventory and changes CSVs are **not** automatic; they are written by the GUI export buttons into the same folder.
  - `default_output_name` → `ready_for_target.<source-kind extension>`; repository → `ready_for_target_repository.xml`; extension from the source path, falling back to `.kjb`/`.ktr`.

- [ ] **Step 1: Write the failing tests**

```python
class FlowTest(unittest.TestCase):
    def test_single_end_to_end(self):
        inputs = flow.load_inputs("single", src_path, tgt_path, profiles.Profile(name="dev2uat", connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"}))
        run = flow.prepare_run(inputs)
        self.assertEqual(flow.promote_blockers(run, confirmed=False, diff_viewed=False)[0], "confirm the inputs")
        out = flow.write_products(run, tmp / "build", "ready_for_target.ktr", "op")
        self.assertEqual(len(out), 2)                  # artifact + report
        self.assertNotIn(b"10.23.30.74", (tmp / "build" / "ready_for_target.ktr").read_bytes())
        report = json.loads((tmp / "build" / "promotion_report.json").read_text())
        self.assertEqual(report["mode"], "single")
        self.assertEqual(report["profile"]["name"], "dev2uat")

    def test_repository_products(self):
        run = flow.prepare_run(flow.load_inputs("repository", repo_path, tgt_path, profiles.Profile(name="dev2uat", connection_map={"DB": "DB"})))
        self.assertIsNotNone(run.inventory)
        self.assertEqual(len(flow.write_products(run, tmp / "build", "ready_for_target_repository.xml", "op")), 4)

    def test_unmapped_blocks_promotion(self):
        run = flow.prepare_run(flow.load_inputs("single", src, tgt, profiles.Profile(name="p")))
        self.assertTrue(any("DB_Cinnamon_Dev" in b for b in flow.promote_blockers(run, True, True)))

    def test_start_timer_merges_into_the_plan(self):
        src = fixtures.job_xml(name="J1", directory="/d").replace(b"<intervalSeconds>60", b"<intervalSeconds>15")
        tgt_job = fixtures.job_xml(name="J1", directory="/d")
        inputs = flow.load_inputs("single", fixtures.write(tmp, "s.kjb", src), fixtures.write(tmp, "t.kjb", tgt_job), profiles.Profile(name="p"))
        run = flow.prepare_run(inputs)
        self.assertEqual([s.kind for s in run.plan.splices], ["start_timer"])
        self.assertIn(b"<intervalSeconds>60", run.plan.render(inputs.source.data))

    def test_no_target_job_warns_instead_of_guessing(self):
        inputs = flow.load_inputs("single", fixtures.write(tmp, "s.kjb", fixtures.job_xml(name="J1")),
                                  fixtures.write(tmp, "t.ktr", fixtures.trans_xml(connections=(("DB_Cinnamon", "10.23.20.230"),))),
                                  profiles.Profile(name="p", connection_map={"DB_Cinnamon": "DB_Cinnamon"}))
        run = flow.prepare_run(inputs)
        self.assertIn("start_timer_not_adopted", [f.code for f in run.findings])

    def test_stale_source_aborts_before_writing(self):
        inputs = flow.load_inputs("single", src_path, tgt_path, profile)
        run = flow.prepare_run(inputs)
        os.utime(src_path, (1, 1))
        with self.assertRaises(document.InputError):
            flow.write_products(run, tmp / "build", "ready_for_target.ktr", "op")
        self.assertFalse((tmp / "build").exists() and any((tmp / "build").iterdir()))

    def test_product_folder_cannot_overwrite_the_input(self):
        # Review Focus 5
        inputs = flow.load_inputs("single", src_path, tgt_path, profile)
        run = flow.prepare_run(inputs)
        with self.assertRaises(document.InputError) as cm:
            flow.write_products(run, src_path.parent, src_path.name, "op")
        self.assertIn("overwrite the input", str(cm.exception))
        self.assertNotEqual(src_path.read_bytes(), b"")

    def test_diff_tab_requirement_is_repository_only(self):
        self.assertFalse(any("Diff" in b for b in flow.promote_blockers(single_run, True, False)))
        self.assertTrue(any("Diff" in b for b in flow.promote_blockers(repo_run, True, False)))
```

- [ ] **Step 2: Run to verify it fails** → import error.

- [ ] **Step 3: Implement**

Keep it a facade: no XML logic here. `write_products` stages everything and only commits on full success; any exception calls `abort()` and re-raises.

- [ ] **Step 4: Run tests** → PASS.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/flow.py tests/test_flow.py
git commit -m "feat: flow facade with guard re-check and atomic product commit"
```

---

## Task 14: GUI shell, worker thread, screen switching

**Files:**
- Create: `pdi_promoter/gui/__init__.py`, `pdi_promoter/gui/app.py`, `pdi_promoter/gui/state.py`, `pdi_promoter/gui/widgets.py`, `tests/test_gui_smoke.py`

**Interfaces:**
- Consumes: `flow`, `profiles`, `settings`, `paths`.
- Produces:
  ```python
  @dataclass
  class AppState:
      settings: Settings; profiles: list[Profile]; profile: Profile
      mode: str = "single"; inputs: flow.Inputs | None = None; run: flow.PreparedRun | None = None
      confirmed: bool = False; diff_viewed: bool = False
      # fields the screens read; declared here so no screen ever edits state.py
      product_dir: Path | None = None; output_name: str = ""; log: list[str] = field(default_factory=list)
      findings: list[Finding] = field(default_factory=list); blockers: list[str] = field(default_factory=list)
      active_diff: str | None = None          # ArtifactKey.label() currently open in the Diff tab
      review_tab: str = "mapping"
      def set_inputs(self, inputs: flow.Inputs | None) -> None   # clears run, confirmed, diff_viewed when changed
      def recompute_blockers(self) -> list[str]
  class App(tk.Tk):
      def __init__(self, home: Path | None = None) -> None
      state: AppState
      SCREENS = {"inputs": "pdi_promoter.gui.inputs:InputsFrame",
                 "review": "pdi_promoter.gui.review:ReviewFrame",
                 "write": "pdi_promoter.gui.write:WriteFrame"}
      def show(self, name: str) -> None                 # "inputs" | "review" | "write"; unknown module -> placeholder frame
      def run_worker(self, fn, on_done, on_error=None) -> None
      def cancel_worker(self) -> None
      def log(self, line: str) -> None
  class LogPane(ttk.Frame):
      def append(self, line: str) -> None               # timestamped, credential-scrubbed
      def copy(self) -> str
  def scrub(text: str) -> str
  def main(argv: list[str] | None = None) -> int
  ```
  Pinned: `AppState` is complete here — Tasks 15–18 read it but never edit `state.py`, because a field added later by three parallel agents is the one guaranteed merge conflict. `App` owns one `queue.Queue` and `after(100, self._drain)`; `run_worker` starts a daemon `threading.Thread`, sets a `threading.Event` that `cancel_worker` flips, and passes `cancel=event.is_set` into `flow.prepare_run`. Screens are constructed once and raised with `tkraise()`; each screen has `refresh()`. `Escape` calls `cancel_worker`. `LogPane.append` strips anything matching `Encrypted \S+` and any `password` value before display. On close, save settings.

- [ ] **Step 1: Write the failing tests**

```python
@unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
class GuiSmokeTest(unittest.TestCase):
    def test_screens_and_worker(self):
        app = gui_app.App(home=tmp)
        app.show("review"); app.show("inputs")
        results = []
        app.run_worker(lambda cancel: results.append("done"), lambda v: results.append(v))
        deadline = time.time() + 2
        while time.time() < deadline and len(results) < 2:
            app.update(); time.sleep(0.01)
        self.assertEqual(results[-1], "done")
        app.destroy()

class LogPaneTest(unittest.TestCase):
    def test_credentials_scrubbed(self):
        self.assertEqual(gui_widgets.scrub("password=SECRET Encrypted 2be98afc"), "password=*** Encrypted ***")
```

- [ ] **Step 2: Run to verify it fails** → import error.

- [ ] **Step 3: Implement**

`scrub(text)` is a module-level pure function in `widgets.py` so it is testable without Tk. `main()` loads settings, creates the app, runs `mainloop()`, saves settings, returns 0.

- [ ] **Step 4: Run tests** → PASS (GUI test skips when no display).

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/gui tests/test_gui_smoke.py
git commit -m "feat: Tk shell, worker thread, log scrubbing"
```

---

## Task 15: Inputs screen, detail cards, profile dialog

**Files:**
- Create: `pdi_promoter/gui/inputs.py`, `pdi_promoter/gui/profile_dialog.py`, `pdi_promoter/formatting.py`, `tests/test_formatting.py`

**Interfaces:**
- Consumes: `flow.load_inputs`, `profiles.*`, `gates.audit`.
- Produces:
  ```python
  # formatting.py
  def human_size(n: int) -> str
  def short_hash(sha: str) -> str                     # first 12 chars
  def env_label(hosts: Sequence[str], profile: Profile) -> str     # "dev (10.23.30.74)" when matching, else "unknown"
  def card_rows(doc: SourceDocument | None) -> list[tuple[str, str]]   # the FR-11 field list, in order
  # inputs.py
  class InputsFrame(ttk.Frame):
      def refresh(self) -> None
      def on_promote(self) -> None
  class DetailCard(ttk.LabelFrame):        # lives in inputs.py; only this screen uses it
      def show(self, doc, profile) -> None
  # profile_dialog.py
  class ProfileDialog(tk.Toplevel):
      def __init__(self, master, app, profile: Profile | None, mode: str)   # mode: "new"|"duplicate"|"edit"
  ```
  Pinned UI behaviour: mode selector first clears the incompatible picker and summary and sets `state.inputs = None`; changing profile clears mapping edits, re-runs `load_inputs`, and re-validates; **Confirm inputs** checkbox text includes both filenames, short hashes, and counts; **Promote** is enabled only when `flow.promote_blockers(...)` is empty; the **Audit** button runs `gates.audit` on the worker thread and shows a dialog with identical/renamed/unmapped rows; pickers start in profile defaults, then `work/source`/`work/target`, then last-used.

- [ ] **Step 1: Write the failing tests**

```python
class FormattingTest(unittest.TestCase):
    def test_human_size_and_hash(self):
        self.assertEqual(formatting.human_size(1024), "1.0 KB")
        self.assertEqual(formatting.short_hash("a" * 64), "a" * 12)

    def test_env_label_matches_profile_patterns(self):
        p = profiles.Profile(name="dev2uat", expected_source_hosts=["10.23.30."])
        self.assertTrue(formatting.env_label(["10.23.30.74"], p).startswith("dev"))

    def test_card_rows_have_all_fr11_fields(self):
        rows = dict(formatting.card_rows(doc))
        for key in ("Path", "Size", "Modified", "SHA-256", "Kind", "Directory", "Created by", "Modified by", "Connections", "Hosts"):
            self.assertIn(key, rows)
```

- [ ] **Step 2: Run to verify it fails** → import error.

- [ ] **Step 3: Implement**

Keep all formatting logic in `formatting.py`; the frame only binds widgets to `AppState`. The profile dialog embeds `mapping_table.MappingTable` (Task 16, already merged in the previous wave) so rules are authored in one place; it never reimplements the table.

- [ ] **Step 4: Run tests** → PASS.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/gui/inputs.py pdi_promoter/gui/profile_dialog.py pdi_promoter/formatting.py tests/test_formatting.py
git commit -m "feat: inputs screen, provenance cards, profile dialog"
```

---

## Task 16: Review screen — mapping table and validation

**Files:**
- Create: `pdi_promoter/gui/mapping_table.py`, `pdi_promoter/gui/review.py`, `pdi_promoter/gui/viewmodels.py`, `tests/test_review_view.py`
**Interfaces:**
- Consumes: `MappingModel`, `TargetDictionary`, `Finding`, `promote_blockers`.
- Produces:
  ```python
  # gui/viewmodels.py -- pure functions, no Tk, importable headless
  def validation_lines(findings: Sequence[Finding]) -> list[str]      # "[ERROR] code: message (artifact)"
  def mapping_values(model: MappingModel, usage: dict[str, int]) -> list[tuple[str, str, str, str, str]]   # source, target, status, reason, usage
  # gui/mapping_table.py
  class MappingTable(ttk.Frame):
      def load(self, model: MappingModel, usage: dict[str, int] | None = None) -> None
      def selected_source(self) -> str | None
      def set_target_for_selected(self, target: str) -> None
      def accept_exact(self) -> None
      def accept_suggestions(self) -> None
  class TargetPanel(ttk.Frame):
      def show(self, target: TargetDictionary) -> None
      def selected_name(self) -> str | None
  # gui/review.py
  class ReviewFrame(ttk.Frame):
      def refresh(self) -> None
  ```
  Pinned: `ttk.Treeview` rows; double-click places a `ttk.Combobox` over `tree.bbox(item, "target")`, commits on `<<ComboboxSelected>>`/Return and destroys on focus-out; target panel click fills the selected mapping row; bulk buttons map to `accept_all_exact`, `accept_all_suggestions`, `clear`; **Save mappings** writes the selected profile only and is disabled for an unnamed legacy profile (offering **Save as profile** instead); header always shows the active profile name and the inputs strip; `Promote` button text shows the first blocker as its reason.

- [ ] **Step 1: Write the failing tests**

```python
class ReviewViewTest(unittest.TestCase):
    def test_validation_lines(self):
        f = [Finding("unmapped", "error", "no rule for X", connection="X"),
             Finding("sql_schema", "warning", "cinnamon_dev.users")]
        self.assertEqual(viewmodels.validation_lines(f), ["[ERROR] unmapped: no rule for X (X)", "[WARNING] sql_schema: cinnamon_dev.users"])

    def test_mapping_values_include_reason(self):
        m = matching.MappingModel(["MEDALLION", "A"], ["MEDALLION", "MEDALLION_UAT", "A"])
        rows = viewmodels.mapping_values(m, {"MEDALLION": 3, "A": 1})
        self.assertIn(("MEDALLION", "", "ambiguous", "ambiguous", "3"), rows)
        self.assertIn(("A", "A", "exact", "exact", "1"), rows)

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_bulk_buttons_change_model(self):
        m = matching.MappingModel(["A", "B"], ["A", "B2"])
        root = tk.Tk(); root.withdraw()
        try:
            table = mapping_table.MappingTable(root)
            table.load(m)
            table.accept_exact()
            self.assertEqual(m.effective()["A"], "A")
        finally:
            root.destroy()
```

- [ ] **Step 2: Run to verify it fails** → import error.

- [ ] **Step 3: Implement**

Status column is lowercase text for sorting; reason is display-only. `validation_lines` and `mapping_values` live in `gui/viewmodels.py` (no Tk import) so the tests never need a display; `review.py` and `mapping_table.py` only render them.

- [ ] **Step 4: Run tests** → PASS.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/gui/mapping_table.py pdi_promoter/gui/review.py pdi_promoter/gui/viewmodels.py tests/test_review_view.py
git commit -m "feat: review mapping table, target panel, validation view"
```

---

## Task 17: Review tabs — diff, introspection, changes

**Files:**
- Create: `pdi_promoter/gui/diff_pane.py`, `pdi_promoter/gui/inventory_tab.py`, `pdi_promoter/gui/changes_tab.py`, `tests/test_review_tabs.py`
- Modify: `pdi_promoter/gui/viewmodels.py` (add `artifact_rows`, `inventory_rows`, `changes_rows`)
- Modify: `pdi_promoter/gui/review.py` (add the three tabs)

**Interfaces:**
- Consumes: `DiffModel`, `ArtifactDiff`, `Inventory`, `group_changes`.
- Produces:
  ```python
  # added to gui/viewmodels.py
  def artifact_rows(model: DiffModel) -> list[tuple[str, str, str, str]]   # label, status, "2 defs / 3 refs", connections
  def inventory_rows(inventory: Inventory) -> list[tuple[str, ...]]        # 5 FR-7 columns
  def changes_rows(changes: Sequence[ArtifactDiff], by: str = "artifact") -> list[tuple[str, ...]]
  # gui/diff_pane.py
  class DiffTab(ttk.Frame):
      def show(self, model: DiffModel, document: SourceDocument, plan: RewritePlan) -> None
      def show_artifact(self, label: str) -> None
      def save_diff(self, folder: Path, combined: bool) -> list[Path]
  class InventoryTab(ttk.Frame):
      def show(self, inventory: Inventory) -> None
      def export(self, folder: Path, fmt: str) -> Path       # "xlsx" | "csv"; writes and returns the path
  class ChangesTab(ttk.Frame):
      def show(self, changes: Sequence[ArtifactDiff]) -> None
  ```
  Pinned: **Export XLSX** and **Export CSV** both write the table exactly as displayed (newline-separated multi-table cells) into the product folder, defaulting to `build/`; `artifact_rows` returns `(label, status, "2 defs / 3 refs", connections)` ordered changed, unchanged, errored; the tab renders a `Treeview` whose parent item is the `status` group and whose child items are the artifacts. **Previous/Next changed** walk the changed group; **Changes only** uses `n=0`; **Filter by connection** is a combo of touched connections; **Save diff** offers one file per changed artifact or a single `diff_report.txt`; **Copy diff** copies the visible text; clicking an Introspection or Changes row calls `diff_tab.show_artifact(label)`; the Diff tab sets `app.state.diff_viewed = True` on first open. Rendering is chunked: insert the first hunk, then `after_idle` the rest, 200 lines per tick.

- [ ] **Step 1: Write the failing tests**

```python
class ReviewTabsTest(unittest.TestCase):
    def test_artifact_rows_group_and_counts(self):
        rows = viewmodels.artifact_rows(model)
        labels = [(r[0].split(":")[-1], r[1]) for r in rows]
        self.assertIn(("T1", "changed"), labels)
        self.assertIn(("T2", "unchanged"), labels)

    def test_inventory_rows_shape(self):
        rows = viewmodels.inventory_rows(inv)
        self.assertEqual(len(rows[0]), 5)
        self.assertEqual(rows[0][0], "WOOD_RED0_UPLOAD")

    def test_changes_rows_group_by_connection(self):
        rows = viewmodels.changes_rows(run.changes, by="connection")
        self.assertIn("DB_Cinnamon_Dev", [r[0] for r in rows])

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_inventory_export_csv_matches_display(self):
        root = tk.Tk(); root.withdraw()
        try:
            tab = inventory_tab.InventoryTab(root)
            tab.show(inv)
            path = tab.export(tmp, "csv")
            self.assertEqual(path.suffix, ".csv")
            self.assertEqual(len(path.read_text(encoding="utf-8-sig").splitlines()), len(viewmodels.inventory_rows(inv)) + 1)
        finally:
            root.destroy()
```

- [ ] **Step 2: Run to verify it fails** → import error.

- [ ] **Step 3: Implement**

Keep row builders pure in a new `pdi_promoter/gui/viewmodels.py` shared by the three tabs; the tabs only render. Use one `tk.Text` per pane with tags for `+`/`-`/`@@` colors.

- [ ] **Step 4: Run tests** → PASS.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/gui/diff_pane.py pdi_promoter/gui/inventory_tab.py pdi_promoter/gui/changes_tab.py pdi_promoter/gui/viewmodels.py tests/test_review_tabs.py
git commit -m "feat: diff, introspection, and changes tabs"
```

---

## Task 18: Write screen and pre-import checklist

**Files:**
- Create: `pdi_promoter/gui/write.py`, `tests/test_write_view.py`
**Interfaces:**
- Consumes: `PreparedRun`, `ProductWriter`, `flow.write_products`, `default_output_name`.
- Produces:
  ```python
  def product_plan(run: PreparedRun, folder: Path, output_name: str) -> list[str]   # exact filenames, in write order
  def pre_import_checklist() -> list[str]
  class WriteFrame(ttk.Frame):
      def show(self, run: PreparedRun) -> None
  ```
  Pinned: folder chooser defaults to `settings.product_dir` or `build/`; the file list is computed before **Promote** is enabled; collisions show Overwrite / Keep both / Cancel per file (a single dialog for the batch, with the list); after a successful run, **Open folder** uses `os.startfile` on Windows, `xdg-open` on Linux, `open` on macOS, guarded by `shutil.which`; the checklist text is exactly:
  "1. In PUC, pause every NORMAL schedule whose Source File is under the imported path. 2. Import the artifact into Target Spoon. 3. Test each connection (Connection > Test). 4. Mark the job's schedule NORMAL again. Schedules you paused stay paused unless you resume them."

- [ ] **Step 1: Write the failing tests**

```python
class WriteViewTest(unittest.TestCase):
    def test_product_plan_order(self):
        names = write_view.product_plan(run, tmp, "ready_for_target_repository.xml")
        self.assertEqual(names, ["ready_for_target_repository.xml", "artifact_inventory.xlsx", "changes.xlsx", "promotion_report.json"])

    def test_checklist_mentions_pause_and_resume(self):
        text = " ".join(write_view.pre_import_checklist()).lower()
        for word in ("pause", "import", "test", "resume"):
            self.assertIn(word, text)
```

- [ ] **Step 2: Run to verify it fails** → import error.

- [ ] **Step 3: Implement**

Run `flow.write_products` on the worker thread; on success show the paths and enable **Open folder**; on `document.InputError` show the message and a **Reload** button; on cancel show "cancelled, no files written".

- [ ] **Step 4: Run tests** → PASS.

- [ ] **Step 5: Commit**

```bash
git add pdi_promoter/gui/write.py tests/test_write_view.py
git commit -m "feat: write screen, product list, PUC checklist"
```

---

## Task 19: End-to-end sample acceptance and documentation

**Files:**
- Create: `tests/test_samples.py`, `tests/test_acceptance.py`
- Modify: `README.md`
- Modify: `pdi_promoter/gui/inputs.py` and `profile_dialog.py` only if the Task 16 mapping widget needs wiring after merge; `gui/app.py` and `gui/state.py` must not change

**Interfaces:**
- Consumes: the merged application.
- Produces: no new API. This task proves the PRD.

- [ ] **Step 1: Write the sample tests (skipped when files are absent)**

```python
SAMPLES = paths.workspace_root() / "work" / "source"
@unittest.skipUnless((SAMPLES / "dev_export_repository.xml").exists(), "sample export not present")
class SampleTest(unittest.TestCase):
    def test_repository_counts(self):
        doc = document.load_source(SAMPLES / "dev_export_repository.xml", "repository")
        self.assertEqual(doc.counts()["jobs"], 184)
        self.assertEqual(doc.counts()["transformations"], 603)
        self.assertEqual(len(doc.names_defined()), 19)

    def test_rewrite_leaves_no_dev_host(self):
        tgt_path = helpers.make_target_file(tmp)     # helper writes a target export; added in Task 3
        run = flow.prepare_run(flow.load_inputs("repository", SAMPLES / "dev_export_repository.xml", tgt_path, profiles.Profile(name="dev2uat", connection_map={"DB_Cinnamon": "DB_Cinnamon"})))
        out = tmp / "out.xml"
        with open(out, "wb") as fh:
            run.plan.write_stream(run.inputs.source.data, fh)
        self.assertNotIn(b"10.23.30.74", out.read_bytes())
        self.assertEqual(rewrite.verify_spans(run.inputs.source.data, out, run.plan.splices), [])

    def test_introspection_rows(self):
        inv = introspection.build_inventory(document.load_source(SAMPLES / "dev_export_repository.xml", "repository"))
        self.assertEqual(len(inv.rows), 787)
        row = next(r for r in inv.rows if r.termination_name == "WOOD_RED0_UPLOAD")
        self.assertIn("conv_log_job", row.inputs)
        self.assertIn("conv_wood_red0", row.outputs)
        self.assertGreater(inv.dynamic_count, 0)

    def test_performance(self):
        t = time.time(); flow.prepare_run(...); self.assertLess(time.time() - t, 30)
```

- [ ] **Step 2: Add the acceptance tests for every automatable criterion**

Write `tests/test_acceptance.py` with one test method per criterion below, using `helpers.make_doc`/`make_target`/`make_run` so each test is three to six lines. Every method name follows `test_ac_NN_<what>`: AC 1 (no `10.23.30.74`/`DB_Cinnamon_Dev`, CDATA byte-identical), AC 2 (repository output and counts), AC 4 (`.ktr` source produces `.ktr` output), AC 5 (`Promote` blocker names the connection), AC 6 (card rows non-empty for the sample), AC 7 (same file / same hosts / stale write), AC 8 (19 source names from the repository sample; ambiguous `MEDALLION`/`MFGA` stay unselected), AC 9 (dev2uat/uat2prod isolation and report profile), AC 10 (legacy round-trip), AC 11 (787 rows), AC 12 (four product files; XLSX opens with four sheets via zip parse), AC 13 (`=cmd|calc` literal), AC 14 (tampering blocks), AC 15 (repo diff groups + no out-of-range change), AC 16 (`total = changed + unchanged`, report copy), AC 17 (report hashes, no password), AC 18 (`.venv/bin/python -m unittest` with no third-party import: assert no `openpyxl`/`pytest` in `sys.modules` after a fresh `pdi_promoter` import).

AC 3 (Spoon Connection > Test) and AC 19 (PUC schedule states) are manual; README gets a checklist for both.

- [ ] **Step 3: Run the full suite**

Run: `.venv/bin/python -m unittest discover -s tests -v`
Expected: all pass; **no `skipped=` for GUI tests on a machine with Tk** (a skip there means tkinter is missing, which acceptance #18 forbids); sample tests pass because the files are present; the suite takes under 60 s.

Then the 3.8 grammar check (this machine has 3.13 and 3.15, not 3.8, so grammar is the most that can be proven locally):
```bash
.venv/bin/python -c "import ast,pathlib; [ast.parse(p.read_text(encoding='utf-8'), feature_version=(3,8)) for p in pathlib.Path('pdi_promoter').rglob('*.py')]; print('3.8 grammar OK')"
```
Expected: `3.8 grammar OK`. This catches `match`, `str | None` outside annotations, and parenthesized context managers, which a 3.15 interpreter accepts but a 3.8 host would reject at import.

Then the launch check, which is the only proof the app really starts:
```bash
.venv/bin/python -m pdi_promoter      # window opens; close it
```
Expected: window opens, no traceback, exit code 0.

- [ ] **Step 4: Write README**

Sections: what it does; requirements (Python 3.8+ **with tkinter**, and the macOS/Homebrew gotcha that `python@3.x` omits it — `brew install python-tk@3.15`, then the `.venv` must be recreated or the system python used); setup (`python3 -m venv .venv`, `.venv/bin/python -c "import tkinter"` as the smoke check); run (`.venv/bin/python -m pdi_promoter`); test (`.venv/bin/python -m unittest discover -s tests`); where things live (`work/source`, `work/target`, `build`, `~/.pdi-promoter/profiles`), one profile example, the PUC pre-import checklist, the manual acceptance items, and a troubleshooting table for the five most likely errors (wrong mode, unmapped connection, missing target definition, forbidden host leak, stale input).

- [ ] **Step 5: Commit**

```bash
git add tests/test_samples.py tests/test_acceptance.py README.md
git commit -m "test: sample-based acceptance for PRD criteria"
```

---

## Acceptance Mapping

| PRD criterion | Proven by |
| --- | --- |
| AC 1 single clean rewrite | Task 13 `test_single_end_to_end`, Task 19 |
| AC 2 repository clean rewrite | Task 12, Task 19 `test_rewrite_leaves_no_dev_host` |
| AC 3 Spoon connection test | Manual, README checklist |
| AC 4 `.ktr` flow and extension | Task 3, Task 13 `default_output_name`, Task 19 |
| AC 5 unmapped blocks Promote | Task 6, Task 9, Task 13 |
| AC 6 provenance cards | Task 15 `card_rows`, Task 19 |
| AC 7 wrong-input guards | Task 9, Task 13 `test_stale_source_aborts_before_writing` |
| AC 8 picker-based mapping, 19 names | Task 6, Task 19 |
| AC 9 profile isolation + report | Task 5, Task 6, Task 13 |
| AC 10 legacy round-trip | Task 5 `test_legacy_map` |
| AC 11 introspection 787 rows | Task 7, Task 19 |
| AC 12 four product files | Task 11, Task 12, Task 19 |
| FR-7 XLSX + CSV export | Task 8 `test_csv_fallback...`, Task 17 `test_inventory_export_csv_matches_display` |
| AC 13 formula injection | Task 8 |
| AC 14 single-mode diff gate | Task 4 `test_tampering...`, Task 10 |
| AC 15 repository diff | Task 10, Task 17 |
| AC 16 changed list reconciliation | Task 12, Task 17 |
| AC 17 report hashes, no credentials | Task 11, Task 14 `scrub` |
| AC 18 zero-install start | Task 1, Task 19 |
| AC 19 PUC schedules unchanged | Manual, Task 18 checklist |

## Known limitation to state in the report

Spoon's internal `Start` timer is copied from the target only when a job with the same name exists in both files (PRD edge case). In single mode with no matching target job, the source `Start` schedule is preserved as-is; the Write screen checklist tells the operator to verify it in Spoon. This is a one-line warning in `promotion_report.json` under `warnings`, code `start_timer_not_adopted`.
