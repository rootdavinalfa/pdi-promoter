# Product Requirements Document (PRD): Pentaho Promoter (`pdi-promoter`)

**Document Status:** Draft v2.1 — GUI, two modes: single file or repository (all)

**Target System:** Pentaho Data Integration (Kettle/Spoon) & Pentaho Server (PUC)

**Primary Environments:** Development (`10.23.30.x`) → UAT / Production (`10.23.20.230`)

**Application Type:** Python desktop GUI (Tkinter/ttk), both modes in one app

---

## 1. Problem Statement & Objective

Promoting a PDI artifact (`.kjb` / `.ktr`) from a source environment to UAT or Production via **Tools > Repository > Export / Import** embeds hardcoded source-environment database connection definitions (`DB_Cinnamon`, etc.) into the exported XML. Importing a raw source export into a Target environment causes three critical issues:

1. **Connection Overwrites:** Target shared database connections are overwritten with source host IPs, ports, and credentials, breaking existing jobs.
2. **Legacy Naming Mismatches (Tech Debt):** Previous maintainers created inconsistent connection names across environments (e.g., `DB_Cinnamon_Dev` in Dev vs. `DB_Cinnamon` in Prod), causing missing-connection errors if swapped purely by identical name. Each route (dev→uat, uat→prod) has its own naming quirks, so the rules cannot be shared.
3. **PUC Schedule Disruption:** Unchecked imports, accidental path changes, or importing while high-frequency Quartz schedules (1-minute / 5-minute intervals) are actively firing can break or race against scheduled executions in Pentaho User Console.

The operator's real workflow has two shapes — promote **one job/transformation** when acting on a single fix, or promote the **whole repository** at release time — and two routes — **dev→uat** and **uat→prod** — that need different connection mappings. This tool makes all four combinations safe, auditable, and repeatable from a desktop window — no command line.

**Objective:** A desktop application with two modes and named route profiles. **Single-file mode** promotes one `.kjb`/`.ktr`. **Repository mode** promotes every job and transformation in a full repository export in one pass. A **profile** (`dev2uat`, `uat2prod`, …) supplies the connection mapping, forbidden-IP patterns, and default folders for the route being run, so the same artifact can be promoted to different environments without editing rules by hand.

---

## 2. User Personas & Core Workflow

* **Primary User:** DevOps / Data Engineer promoting ETL pipelines across Dev, UAT, and Prod on a Windows or Linux jump host. Comfortable in Spoon, not necessarily in a terminal.
* **Mode A — Single-Artifact Promotion (one `.kjb` / `.ktr`):**
  1. Export the artifact from the source repository (`Tools > Repository > Export`).
  2. Obtain a Target artifact (any `.kjb`/`.ktr` exported from the Target, or the last Target backup) to serve as the **connection source of truth**.
  3. Open `pdi-promoter`, select the route profile (e.g. `dev2uat`), choose **Single file**, run the 3-step wizard: **Inputs → Review → Write**.
  4. Optionally import the output into Target Spoon, pausing matching PUC schedules first (manual checklist in this release; automated in Phase 3).
* **Mode B — Repository Promotion (all):**
  1. Export the source repository (`Tools > Repository > Export`, full repository) → e.g. `dev_export_repository.xml`.
  2. Export the Target repository → `target_backup.xml` (this is also the rollback backup).
  3. Open `pdi-promoter`, select the route profile (e.g. `dev2uat` or `uat2prod`), choose **Repository (all)**, pick both files, review the aggregate diff, write `ready_for_target_repository.xml`.
  4. Import the output into Target Spoon with the pre-import PUC checklist.

**Mode scope rule:** a mode promotes exactly what it was given. Single-file mode never touches any other artifact; repository mode rewrites every `<connection>` definition and reference across all jobs and transformations in one output file. There is no batch queue and no mixed selection of arbitrary files.

---

## 3. Functional Requirements

### FR-1: Two Input Modes

The first control on the Inputs screen is the mode selector. The chosen mode determines the file pickers and nothing else — all downstream steps (mapping, gates, report) behave identically.

**Mode A — Single file (`.kjb` or `.ktr`):**

* The file picker accepts exactly one file, filtered to `*.kjb *.ktr`.
* Detect artifact kind from the XML root element: `<job>` → job, `<transformation>` → transformation. Reject any other root with an inline error before any parsing work is promised to the user.
* Reject zero-byte, non-UTF-8, or malformed XML with the parser's line/column in the error text.
* Show a short summary on load: name, directory path, connection count, step/entry count, filesize.
* Exactly one artifact per run. There is no "add another file" affordance.

**Mode B — Repository (all):**

* The input is a full repository export whose root element is `<repository>` containing `<transformations>` and `<jobs>` sections. Any other root is rejected with the message that the file is a single artifact and should use Single-file mode.
* Parse and summarize the whole export before enabling Review: job count, transformation count, distinct connection count, distinct repository directories, duplicate artifact names, filesize.
* Promote **all** jobs and transformations in the export. There is no partial-selection or file-exclusion control in this release.
* Process the export in one streaming pass — never hold 100+ MB of parsed trees plus serialized output in memory at once. If a repository is too large to rewrite safely, fail with a size message rather than risk a partial result.
* Name collisions are reported as warnings (a job and a transformation may share a name; they are distinct entries and both are promoted).
* Artifacts whose `<directory>` is unset or outside the configured repository root are reported as warnings, not silently dropped.

### FR-2: Target Connection Source of Truth

* The second input is a Target artifact (`.kjb`, `.ktr`, or a full repository export `.xml`) used **only** as a connection dictionary. It is never rewritten or imported.
* Parse it to extract all unique `<connection>` blocks (child elements `<name>`, `<server>`, `<type>`, `<access>`, `<database>`, `<port>`, `<username>`, `<password>`, `<attributes>`).
* Deduplicate by `<name>`, preserving all JDBC `EXTRA_OPTION_*` attributes and encrypted password strings (`Encrypted ...`) verbatim.
* Fail immediately, with a readable message, if the target file is malformed or contains zero `<connection>` definitions.

### FR-3: Mapping Profiles (dev→uat, uat→prod, …)

A **profile** is a named, reusable promotion route: *which source environment* is being promoted to *which target environment*, and the connection-name rules for that pair. Dev→UAT and UAT→Prod can use entirely different connection names, so profiles are the primary selector on the Inputs screen.

* Profiles live in `<app config dir>/profiles/<profile_name>.json`, one file per route, e.g. `dev2uat.json`, `uat2prod.json`, `dev2prod.json`.
* Profile file shape:
  ```json
  {
    "name": "dev2uat",
    "description": "Development to UAT promotion",
    "source_env": "dev",
    "target_env": "uat",
    "expected_source_hosts": ["10.23.30."],
    "expected_target_hosts": ["10.23.20."],
    "connection_map": { "DB_Cinnamon_Dev": "DB_Cinnamon", "CINNAMON_KIT": "CINNAMON_KIT" },
    "forbid_patterns": ["10.23.30."],
    "default_source_dir": "work/source",
    "default_target_dir": "work/target"
  }
  ```
* Fields: `name` (unique), `description`, `source_env`, `target_env`, `expected_source_hosts` / `expected_target_hosts` (host patterns used by the input provenance guard, FR-11), `connection_map`, `forbid_patterns` (overrides the global default blocklist), and optional default input folders. Unknown fields are preserved on save, not discarded.
* **Profile selector** on the Inputs screen: dropdown of known profiles with a **New** / **Duplicate** / **Edit** / **Delete** action. Editing a profile opens the same editable mapping table used in Review, so a rule is authored in one place.
* The selected profile is remembered between sessions and stamped into `promotion_report.json` (`profile`, `source_env`, `target_env`) so a promotion is reproducible and attributable.
* **Validation:** profile names are unique and filesystem-safe; `source_env` and `target_env` must differ; a missing or unreadable profile file is an inline error, not a silent empty map.
* **Legacy compatibility:** a bare `connection_map.json` still works — it is loaded as an unnamed ad-hoc profile, and **Save as profile** promotes it to a named route.
* **Separate mappings per route, no cross-contamination:** rules for `dev2uat` never leak into `uat2prod`. The Review mapping table starts from the selected profile, and inline edits are saved back to that profile only on an explicit **Save mappings**.
* **Audit across profiles (advisory):** the Validation tab reports a connection that has no rule in the current profile but does have one in another profile, stating which profile it came from — this catches "I picked the wrong profile" before any write.

### FR-3b: Tech-Debt Connection Name Mapping (Interactive Pickers)

* Load mapping rules from the selected profile's `connection_map` (`{"<source_connection_name>": "<target_connection_name>"}`), or from a bare `connection_map.json` in legacy mode.
* **The operator never types a connection name.** Both columns are populated from files by introspection — the source column from the source artifact/repository, the target column from the Target artifact/repository — so a typo cannot create a phantom rule.
* **Source column:** read-only list of every connection actually defined *and* referenced in the loaded source file(s), with a usage count per artifact.
* **Target column:** a combo box pre-populated with every connection name discovered in the Target file. The operator picks from the list; free text stays possible only as an explicit **stub** escape hatch (with a warning that the stub must exist in Target Spoon before import).
* **Auto-mapping on load** — suggestions are ranked, and each row shows *why* it was suggested:
  1. **Exact name** — source and target names identical (identity).
  2. **Environment-suffix variant** — `MEDALLION` / `MEDALLION_UAT`, `MFGA DEV` / `MFGA UAT`. A normalizer strips `dev|uat|prod|production|test|local|backup|dummy` and trailing digits, then offers the remaining candidates.
  3. **Fuzzy match** — case-insensitive, underscore/space-insensitive equality (`CINNAMON_KIT` ≈ `Cinnamon Kit`), then close-edit-distance matches, each ranked and labelled.
  * Ambiguous suggestions (more than one plausible target) are left **unselected** for the operator to choose, never guessed silently.
  * Suggestions are display-only labels; the stored rule is always the concrete target name.
* **Variant awareness:** when two source connections normalize to the same base (e.g. `MEDALLION` and `MEDALLION_UAT` both in source), both are listed separately and may map to different targets — the mapping table never collapses rows by normalization.
* **Mapping table** (Review → Mapping): source name, target name (combo box), status, and usage count. Inline edits apply to that run only; **Save mappings** writes them back to the selected profile.
* **Bulk actions:** *Accept all exact matches*, *Accept all suggestions*, *Clear selections* — so a 19-connection repository is resolved in one click, with ambiguous rows left for review.
* **Cross-check on both sides:** if a chosen target name is referenced by the Target repository but not defined there (or vice versa), the row is flagged; the same check is made for source names, so an orphan reference cannot slip through as a mapping.
* **Dual-Pass Rewriting (both modes):**
  * **Pass 1 (Definitions):** Replace each `<connection>` definition block in the source artifact with the corresponding full block from the Target artifact.
  * **Pass 2 (References):** Rewrite every leaf reference tag (`<connection>old_source_name</connection>`) inside transformation steps (e.g. `TableInput`, `TableOutput`, `ExecSQL`) and job entries to the mapped Target name.
  * In repository mode, Passes 1 and 2 apply to every job and transformation in the export, and the count in the report is aggregated.

### FR-4: Safety Gates & Pre-Flight Validation

Every gate runs before the Write step becomes enabled; failures appear as a blocking list on the Review screen, not as a crash.

* **Unmapped Connection Gate:** Block the run and list every source connection that has neither a rule in the selected profile nor a matching Target name.
* **Missing Target Definition Gate:** Block the run if a mapped Target name does not exist in the Target artifact (operator must create the stub in Target Spoon first). This is checked against the introspected target list, so it fires before writing rather than at import time.
* **Dev Leak Check:** Scan generated output against the profile's `forbid_patterns` (falling back to the global default `10.23.30.74`, `appcnndev`); abort if any residual forbidden connection string remains. Because UAT→Prod must not leak UAT hosts either, the pattern list is per profile.
* **SQL Schema Warning:** Flag hardcoded source-environment schema prefixes inside `<sql>` tags (e.g. `cinnamon_dev.users`) as non-blocking warnings in the Review screen.
* **Path/Schedule Warning:** Compare the artifact's `<directory>` against known scheduled paths; if a scheduled job may have been renamed or moved, warn before import (advisory only in this release).

### FR-5: Desktop GUI (Tkinter/ttk)

Three screens in one window, linear and re-enterable — the operator can go back and change inputs without restarting.

1. **Inputs**
   * **Profile selector:** dropdown of saved promotion routes (`dev2uat`, `uat2prod`, …) with **New** / **Duplicate** / **Edit** / **Delete**. The profile supplies the connection map, the forbidden-IP patterns, and the default source/target folders. The last-used profile is preselected.
   * **Mode selector:** Single file / Repository (all). Switching mode clears the incompatible picker and summary; switching profile clears the mapping edits and re-runs validation.
   * Source picker: `.kjb`/`.ktr` in single mode, repository export `.xml` in repository mode, starting in the profile's `default_source_dir` (`work/source/`). Target picker starting in `work/target/`. A bare `connection_map.json` is still accepted for ad-hoc runs.
   * **Source and Target detail cards** (FR-11): path, size, mtime, SHA-256, kind, repository directory, created/modified user and date, artifact and connection counts, distinct hosts, and an environment label. Both must be confirmed before **Promote** is enabled.
   * Remember last-used directories, profile, and mode between sessions (`~/.pdi-promoter/settings.json`).
   * **Audit** button: compares the two files and reports identical, renamed, and unmapped connections without writing anything. In repository mode the audit is aggregated per connection with the artifact count that uses it.

2. **Review**
   * Tabs: **Mapping** (editable connection table for the selected profile), **Validation** (errors/warnings), **Diff** (FR-8, present in both modes), and in repository mode **Introspection** (FR-7) and **Changes** (FR-9).
   * The Mapping tab has a **Target connections** side panel listing every connection discovered in the Target file with server/database/type, so the operator can verify a choice without leaving the screen. Selecting a row there fills the target cell of the selected mapping row.
   * In repository mode the mapping table also shows how many artifacts reference each connection.
   * The active profile name is displayed in the header at all times, so a run can never be mistaken for the wrong route.
   * **Promote** is disabled while any blocking error exists, with the reason stated next to it. In repository mode **Promote** stays disabled until the operator has opened the Diff tab at least once, so the evidence is actually reviewed.
* A collapsed **inputs strip** at the top keeps source/target filenames, short hashes, and environment labels visible during review (FR-11).
* **Write** re-checks both input SHA-256 values immediately before writing; if either file changed since it was picked, the run aborts instead of writing.

3. **Write**
   * **Product folder** selector, default `build/`. Lists the exact files that will be written (FR-12) before anything happens.
   * Output name chooser (default: `ready_for_target.<kjb|ktr>` in single mode, `ready_for_target_repository.xml` in repository mode).
   * **Promote** writes every product file and `promotion_report.json`, then shows the folder with an **Open folder** action.
   * Rolling log pane with timestamps showing per-artifact progress in repository mode; **Copy log** button. Logs never contain credentials.

* The XML transformation runs on a worker thread and reports progress to the UI via a queue polled with `root.after()`. The window must never freeze on a large file, and the run must be cancellable before any bytes are written.
* Write is atomic: build to a temp file in the destination directory and `os.replace()` on success, so a failed run never leaves a half-written artifact.

### FR-6: Output Artifacts

* Single mode: `ready_for_target.<kjb|ktr>` — rewritten artifact, same extension as the source.
* Repository mode: `ready_for_target_repository.xml` — one `<repository>` document with every job and transformation rewritten.
* `promotion_report.json` — timestamp, operator (OS username, editable), mode, **profile name + source/target environment**, source/target filenames, **both SHA-256 values, sizes, mtimes, detected environment fingerprints**, artifact kind (single mode) or job/transformation counts (repository mode), the exact mapping rules applied, connections swapped, reference rewrites, per-connection artifact counts, warnings, and SHA-256 checksums of the target and output files.
* `artifact_inventory.xlsx` — the list of all jobs/transformations (FR-7), always written to `build/` in repository mode.
* `changes.xlsx` — the changed-connection list (FR-9) in repository mode.
* All of the above live in `build/` by default (FR-12). A run never deletes or overwrites the source artifact, and never writes output into `work/source` or `work/target`.

### FR-7: Repository Introspection (Artifact → Tables Map)

Yes — this is extractable from the XML without executing anything. It answers "which tables does this job/transformation touch, and where does it live?"

* After Repository mode loads, a **Introspection** tab lists one row per job/transformation, in the shape of the operator's review spreadsheet:

  | Termination Name | Job / Schedule Name | Table Input | Table Output | Path |
  | --- | --- | --- | --- | --- |
  | transformation or job `<name>` | job name when the transformation is invoked via a `TRANS` entry, else the artifact's own name | every table read | every table written | repository `<directory>` |

* **Table extraction rules (table is a list, not a single value):**
  * `TableInput` — this repository stores input tables inside `<sql>`, not `<table>` (0 of 802 steps use `<table>`). Extract identifiers following `FROM` and `JOIN`, strip backticks/quotes, dedupe, and keep them in encounter order.
  * `TableOutput`, `InsertUpdate`, `Update`, `Delete` — use the `<table>` element directly.
  * `ExecSQL` — parse the leading verb: `TRUNCATE`/`INSERT INTO` count as table output; `DELETE FROM`/`UPDATE`/`SELECT ... FROM` count as table input.
  * `EVAL_TABLE_CONTENT` (job entry) — table from the `custom_sql` or, when `is_custom_sql=N`, the entry's `table` element.
  * Job `SQL` entry — same rule as `ExecSQL`.
  * If a cell has more than one table, render as a newline-separated list as in the picture, with the full list available on selection.
* **Dynamic names stay visible:** identifiers containing `${...}` or `?` are listed verbatim (e.g. `${TABLENAME}`, `CONV_${FILECODE}`) and flagged with a separate **Dynamic** count, never silently dropped or resolved.
* **Schema-qualified names** such as `AMS.CORRESPONDANT` are kept whole.
* Column values are searchable and sortable; clicking any row jumps to that artifact's diff in the Review screen.
* A summary line reports: artifacts scanned, steps scanned, distinct tables, distinct input tables, distinct output tables, and dynamic-name count.
* **Export XLSX** (primary) and **Export CSV** (fallback) write the table exactly as displayed, with newline-separated multi-table cells. Both land in the `build/` folder (FR-12) and are also written automatically at the end of every repository-mode run.
* **XLSX layout** (`build/artifact_inventory.xlsx`):
  * `Inventory` sheet — the five columns above, one row per job/transformation, header row frozen, autofilter enabled, column widths sized to content.
  * `Tables` sheet — one row per (artifact, table, direction), so the sheet can be pivoted rather than using newline cells.
  * `Connections` sheet — one row per connection per artifact, mirroring the mapping table.
  * `Summary` sheet — counts plus the scan timestamp and source file hashes.
* **Every cell is written as text, never as a formula.** Table and artifact names are untrusted input; a value beginning with `=` would otherwise execute in Excel. All cells use inline string type.
* This view never mutates anything and is available without running a promotion.

### FR-8: Diff Viewer (Proof of Minimal Change)

The Diff tab is present and fully usable in **both** modes. Repository mode is not a lesser view — the operator must be able to confirm every single change before importing all 787 artifacts.

* Every run — both modes — produces a reviewable diff before **Promote** is enabled. The diff is computed in memory for the whole selection, so it is available even if the operator never writes a file.
* **Single mode:** a side-by-side or unified diff of source vs generated output. Only connection definition blocks and `<connection>` reference values may differ; the viewer supports a **Changes only** filter that hides everything else.

* **Repository mode — two levels, same tab:**
  1. **Artifact list pane** (left): every job and transformation, grouped as **Changed**, **Unchanged**, **Errored**, with per-row change counts (`2 defs / 3 refs`). A "N changed of M artifacts" badge sits above the list. Search box filters by artifact name, directory, or connection name.
  2. **Diff pane** (right): the selected artifact rendered as a unified diff of its source block vs its generated block, using the artifact's own XML fragment rather than the whole 100 MB document. **Previous / Next changed** buttons walk the Changed group without returning to the list.
  3. **Changes only** filter applies here too, collapsing unchanged lines around each hunk.
  4. **Filter by connection:** show only artifacts touched by a chosen connection, so the operator can audit one mapping rule end-to-end.* **Whole-document diff** (collapsible): a repository-level view that shows only the sections whose content changed, for a quick trust check that nothing outside job/transformation bodies moved.
* The diff is computed on the generated text, not on a normalized tree, so whitespace-only or CDATA-reshuffling changes are visible rather than hidden.
* If the diff shows any change outside the whitelisted regions (connection blocks, connection reference tags), it is raised as a **blocking** error — in repository mode the failing artifact is named and double-clicking it opens its diff.
* Diff rendering is incremental: render the visible hunk first, then load the rest, so a 10 MB artifact or a 787-artifact repository never freezes the window.
* Cross-links: clicking an **Introspection** row (FR-7) or a **Changes** row (FR-9) opens that artifact's diff in this tab.
* A **Copy diff** and **Save diff** action are provided for attaching evidence to a change request; in repository mode **Save diff** writes one file per changed artifact or a single combined report, chosen by the operator.

### FR-9: Changed Connection List (Repository Mode)

* A dedicated **Changes** view lists one row per artifact whose content actually changed:
  connection(s) affected, count of definition blocks replaced, count of reference tags rewritten, and the artifact path.
* Grouping toggles: by artifact, by connection, or by repository directory. This answers "who is affected if `DB_Cinnamon_Dev` → `DB_Cinnamon` is wrong?"
* Artifacts with zero changes are listed separately as **Unchanged**, so the count reconciles: `total = changed + unchanged`.
* The same list is written into `promotion_report.json` under `changed_artifacts`, so the evidence survives outside the GUI.

### FR-10: Workspace Layout

* The app treats `work/source/` as the input area for source artifacts and repository exports, `work/target/` as the input area for Target connection sources, and `build/` as the **output/product folder**.
* Both pickers start in the selected profile's `default_source_dir` / `default_target_dir` when set, then in these folders, then in the last-used directory.
* Profiles are stored in `<app config dir>/profiles/` (`dev2uat.json`, `uat2prod.json`, …); UI state (last profile, mode, last folders) in `~/.pdi-promoter/settings.json`.
* `work/source` and `work/target` are Git-ignored (both currently contain only a `*.xml` ignore rule); the app never writes output into them.
* `build/` is Git-ignored by extension (`*.xml`, `*.xlsx`) and holds the finished products — see FR-12.

### FR-12: `build/` Output Contract (Finished Product Folder)

`build/` is the folder the operator hands to the next person, so everything a run produces is written there by default and nowhere else.

* **Automatic on every run (both modes):**
  * `build/promotion_report.json` — the manifest (FR-6), including input hashes, profile, applied rules, changed-artifact list.
  * `build/artifact_inventory.xlsx` — the full list of all jobs/transformations (FR-7), **written on every repository-mode run**, not only on an explicit export.
  * `build/ready_for_target.*` / `build/ready_for_target_repository.xml` — the promoted artifact.
* **Also written in repository mode:**
  * `build/changes.xlsx` — the changed-connection list (FR-9): artifact, connection(s), definition blocks replaced, references rewritten, directory.
  * `build/diff_report.txt` — the combined diff, only when the operator chose **Save diff**.
* **Naming:** every file is written atomically (temp file + `os.replace()`), and a run that aborts leaves the previous good `build/` contents intact.
* **No silent clobbering:** if a target filename exists, the app offers Overwrite / Keep both / Cancel. **Keep both** appends a timestamp suffix (`artifact_inventory_20261208-1015.xlsx`).
* **Folder override:** the operator can point the product folder elsewhere per run, but `build/` is the default, and the chosen folder is recorded in the report.
* **The folder is created if missing**, and the final Write screen shows the exact list of files that will be written before **Promote** is pressed.
* XLSX is generated with the standard library (`zipfile` + minimal SpreadsheetML), so this output adds **no new dependency** and keeps the zero-install NFR intact. Every cell is written as an inline string so an artifact name beginning with `=` cannot execute as a formula in Excel.

### FR-11: Input Provenance & Confirmation (Right File, Right Repo, Right Target)

A file path in a text box proves nothing. Both inputs get a detail card that must be confirmed before **Promote** becomes available.

**Source and Target detail cards** (Inputs screen, side by side, always visible):

| Field | Shown for |
| --- | --- |
| Full path + filename | both |
| Filesize + on-disk modified time | both |
| SHA-256 (short form shown, full value copyable) | both |
| Artifact kind (`job` / `transformation` / `repository`) | both |
| Repository `<directory>` | both |
| Created by / created date, last modified by / last modified date | both |
| Contents: jobs, transformations, step/entry count | both |
| Connections: count and names | both |
| Distinct **server hosts** across connections | both |
| Newest / oldest artifact date in the file | repository mode |

* **Environment fingerprint:** the card lists the distinct connection hosts (e.g. source `10.23.30.74`; target `10.23.20.230`) and labels them so the operator sees at a glance which environment each side belongs to. Passwords are never shown; usernames/hosts are.
* **Same-file guard (blocking):** source and target resolve to the same SHA-256 → error "source and target are the same file".
* **Same-environment guard (blocking):** source and target have identical host sets → error "target looks like the same environment as source".
* **Profile direction guard (blocking):** if the profile declares expected hosts for its environments and the loaded files do not match, the run is blocked with the expected-vs-actual hosts listed. This catches picking `uat2prod` while loading Dev files.
* **Stale-input guard (blocking at write time):** the SHA-256 and mtime captured when the file was picked are re-checked immediately before writing; if the file changed on disk since, the run stops and asks the operator to reload rather than promoting bytes they never reviewed.
* **Confirm inputs** checkbox under the cards, labelled with both filenames, short hashes, and artifact counts. Team-shared SMB/network shares change under you; this is the explicit "yes, these two files" moment.
* Both SHA-256 values, both filenames, sizes, mtimes, and the detected environment fingerprints are written into `promotion_report.json`, so a promotion can be traced to exact inputs later.
* Cards remain visible on the Review step as a collapsed header strip, so the operator cannot forget which files are loaded mid-review.

---

## 4. Non-Functional Requirements

* **Zero External Runtime Dependencies:** Python 3.8+ standard library only — `tkinter`/`ttk` for the GUI, `xml.etree.ElementTree`, `json`, `hashlib`, `threading`, `queue`, and `zipfile` for XLSX output. Runs on any jump host without `pip install`.
* **XML Formatting Preservation:** Preserve UTF-8 encoding, XML declaration header, CDATA sections (critical for SQL in `<sql>` tags), entity escaping in untouched regions, and Pentaho boolean/attribute flags. Elements are edited in place; the document is not reserialized from a normalized tree.
* **Execution Speed:** A single artifact (up to 10 MB) processes in under 1 second. Repository mode processes a 100 MB export in under 30 seconds with progress reported per section, so the UI is never frozen and a long run is visibly alive.
* **Security:** Never print decrypted passwords or raw credentials to the log pane, the clipboard, or `promotion_report.json`. The leak check reports matches by connection name, not by secret value.
* **Portability:** Windows 10+ and Linux desktop (X11/Wayland) with a stock Python install; optional PyInstaller single-file build for hosts without Python (Phase 2).
* **Accessibility:** Full keyboard operation (Tab order, Enter to activate, Escape to cancel a run), readable default font scaling, and error text that states the cause and the next action.

---

## 5. Edge Cases & Mitigations

| Edge Case | Impact if Unhandled | Tool Mitigation |
| --- | --- | --- |
| **CDATA Stripping in SQL Steps** | `ElementTree` serialization converts `<![CDATA[SELECT ...]]>` into escaped entities, altering complex SQL steps. | In-place text replacement on the raw document; never `tostring()` the whole tree. |
| **Hardcoded Schema Prefixes in SQL** | `SELECT * FROM cinnamon_dev.users` fails in Prod even after swapping `DB_Cinnamon`. | SQL schema scanner surfaces these as Review warnings. |
| **Internal `Start` Entry Timers** | Jobs using Spoon's internal `Start` repeat interval get overwritten by Dev intervals. | When both artifacts are jobs with a matching name, copy the Target `<entry><type>SPECIAL</type>` scheduling block into the output. |
| **Job references transformations by name** | Promoting the `.kjb` alone in single mode does not fix connections inside the `.ktr` it calls. | Single mode lists the referenced artifacts and points to Repository mode as the one-run alternative; repository mode covers them all. |
| **Partial repository output** | A crash mid-write on a 100+ MB export leaves nothing importable. | Repository mode writes a temp file and `os.replace()`s only on success, and reports which section failed if the run aborts. |
| **Connection name typos** | `URS BAKCUP`, `Cinamon_Dev_Backup` and other legacy spellings make hand-typed mappings unreliable. | Target names are picked from an introspected list, never typed; source names come from the file itself. |
| **Ambiguous name variants** | `MEDALLION` vs `MEDALLION_UAT` and `MFGA DEV` vs `MFGA UAT` both exist; a guess could map to the wrong environment. | Ranked suggestions with the reason shown; more than one plausible target leaves the row unselected. |
| **Wrong file on a shared drive** | Files on the team SMB share are replaced while the operator reviews; the promotion then writes bytes nobody reviewed. | Input SHA-256 and mtime are captured on pick and re-checked immediately before write; mismatch aborts the run. |
| **Formula injection in XLSX** | An artifact or table name beginning with `=` becomes a live formula when the sheet is opened. | Every cell is written as an inline string, never a formula type. |
| **Excel row ceiling** | A very large repository can exceed 1,048,576 rows if the `Tables` sheet is expanded per step. | Rows are per (artifact, table, direction), not per step; the writer warns rather than truncating silently if the limit is approached. |
| **Wrong environment** | Dev files loaded under a `uat2prod` profile silently produce a Prod import full of Dev hosts. | Environment fingerprint from connection hosts, side-by-side cards, same-environment/ same-file blocking guards, and profile direction check. |
| **Wrong profile selected** | A `uat2prod` run using `dev2uat` rules silently leaves UAT hostnames in a Prod import. | Header always shows the active profile; Validation warns when a connection has a rule in another profile but not this one; leak patterns are per profile. |
| **Profile drift between runs** | Two operators promote different artifacts with different ad-hoc mappings, so the "same" promotion is not reproducible. | Mapping rules live in named profile files, and the profile name plus the exact applied rules are stamped into `promotion_report.json`. |
| **TableInput reports no table** | 802 of 802 TableInput steps in this repository keep the table only inside `<sql>`; reading `<table>` yields an empty column and a useless report. | Input tables are parsed from `FROM`/`JOIN` in the SQL text (FR-7), with a fallback to `<table>` when present. |
| **Dynamic table names** | `${TABLENAME}` / `CONV_${FILECODE}` cannot be resolved offline; guessing would produce wrong rows in the review spreadsheet. | Kept verbatim and counted separately as dynamic; never expanded. |
| **Duplicate transformation names** | 38 names appear more than once (557 distinct names across 603 transformations), so name alone does not identify an artifact. | Keys are `name + directory`; duplicate-name pairs are flagged in introspection and naming warnings. |
| **Diff noise defeats its purpose** | If serialization reshuffles whitespace or CDATA, every artifact looks changed and the "connections only" guarantee is worthless. | Text-level diff against the untouched source, plus a hard gate that fails the run on any change outside connection blocks/references. |
| **1-Minute Quartz Race Condition** | A high-frequency job (`CINN_PTP0_LOADER_JOB`) fires mid-import while dependencies are half-written. | Written pre-import checklist in the Write screen: pause matching `NORMAL` schedules in PUC, import, resume; paused schedules stay paused. |
| **Target artifact is the wrong kind** | Job mapping applied to a transformation, or a target file with no connections. | Kind check on both inputs; a `.kjb` and `.ktr` can both be used as the target dictionary, but a source that does not match the chosen mode is rejected; zero-connection target fails fast on the Inputs screen. |

---

## 6. Implementation Roadmap

* **Phase 1 — Core Engine + GUI MVP:**
  * Engine module (no Tk imports): connection extraction (definitions **and** references), profile loading, ranked auto-suggest, dual-pass rewrite, leak/SQL gates, atomic write, manifest — written once and used by both modes.
  * Connection introspection: source/target name inventories with usage counts, variant normalizer, fuzzy matcher.
  * Profile store: load/save/validate named profiles, duplicate, legacy `connection_map.json` import.
  * Single-file mode: artifact parse, kind detection, wizard, unified diff viewer.
  * Repository mode: `<repository>` section walk, aggregate mapping table, per-artifact progress, streaming rewrite, per-artifact diff, changed-connection list.
  * Introspection engine: step/entry table extraction, stdlib XLSX writer (`Inventory` / `Tables` / `Connections` / `Summary` sheets).
  * `build/` product writer: atomic multi-file output, collision policy, folder override.
  * Tkinter wizard: profile selector, mode selector, Inputs → Review (Mapping / Validation / Diff / Introspection / Changes) → Write, worker thread, editable mapping table, audit mode.
  * Input provenance: SHA-256/mtime capture, detail cards, environment fingerprint, stale-input re-check.
  * Engine tests against the `work/source` samples (one `.kjb`, one `.ktr`, one 67 MB repository export with 184 jobs / 603 transformations) and a profile round-trip test (`dev2uat` and `uat2prod` maps stay independent).

* **Phase 2 — Distribution & Operator Comfort:**
  * PyInstaller single-file build (`pdi-promoter.exe` / Linux binary) for hosts without Python.
  * Persisted mapping library and per-run history in the manifest directory.
  * Repository-mode selective promotion (exclude artifact, or limit to one repository directory) if full-repository imports prove too disruptive.

* **Phase 3 — PUC Scheduler REST Automation:**
  * Optional Target server fields (URL + Basic/Session auth) to query `/pentaho/api/scheduler/jobs`, pause `NORMAL` schedules whose `sourceFile` falls under the imported path, execute the import, and resume only the schedules this run paused.

---

## 7. Acceptance Criteria

1. **Single mode:** selecting a `.kjb` containing `DB_Cinnamon_Dev` (`10.23.30.74`) and a Target artifact containing `DB_Cinnamon` produces an output with zero references to `10.23.30.74` or `DB_Cinnamon_Dev`, leaving original SQL CDATA and untouched XML byte-identical except for the swapped connection blocks and references.
2. **Repository mode:** selecting a `<repository>` export containing `DB_Cinnamon_Dev` and a Target export containing `DB_Cinnamon` produces `ready_for_target_repository.xml` in which **no** job or transformation references `DB_Cinnamon_Dev` or `10.23.30.74`, and the job/transformation counts in the report match the input.
3. Importing the output into Target Spoon keeps `DB_Cinnamon` pointing at Target's MySQL instance and passes Spoon's **Connection > Test** check.
4. Selecting a `.ktr` instead of a `.kjb` (single mode) works with the same three screens and produces `<name>_ready_for_target.ktr`.
5. Attempting to promote with an unmapped connection leaves **Promote** disabled and names the offending connection on the Review screen, in both modes.
6. **Provenance cards:** after loading the sample source (`WOOD_RED0_UPLOAD_JOB.kjb`) and a target file, both cards show path, size, mtime, full SHA-256, artifact kind, repository directory, created/modified by and date, artifact and connection counts, and the distinct hosts (`10.23.30.74` vs the target's). **Promote** stays disabled until **Confirm inputs** is ticked.
7. **Wrong-input guards:** loading the same file for both sides, two files from the same host set, or files that contradict the selected profile's declared environments each block the run with a specific message; replacing either file on disk after loading aborts the write with a stale-input error.
8. **Picker-based mapping:** loading the sample source and target files populates the Source column with all 19 connection names from the source (no typing possible) and the Target column with a combo box over the target's names; **Accept all suggestions** resolves every unambiguous row, and the ambiguous `MEDALLION` / `MFGA` variants remain unselected until the operator chooses.
9. **Profiles:** `dev2uat` and `uat2prod` can hold different rules for the same connection name. Running `uat2prod` never applies a `dev2uat` rule, switching profiles re-runs validation, and `promotion_report.json` records the profile name, source/target environment, and the exact mapping rules applied.
10. **Profile round-trip:** a bare `connection_map.json` can be saved as a named profile and reloaded with identical rules; saving one profile leaves every other profile file byte-identical.
11. **Introspection:** loading the 67 MB sample export produces a table with 787 rows (184 jobs + 603 transformations) whose Table Input column lists tables parsed from SQL (e.g. `WOOD_RED0_UPLOAD` shows `conv_log_job`), Table Output lists its `<table>` values (e.g. `conv_wood_red0`), and dynamic identifiers such as `${TABLENAME}` appear verbatim with a non-zero dynamic count.
12. **Product folder:** every repository-mode run writes `build/artifact_inventory.xlsx`, `build/changes.xlsx`, and `build/promotion_report.json`, and a single-file run writes `build/promotion_report.json` and the promoted artifact. The XLSX opens in Excel with the four sheets, a frozen header, an autofilter, and multi-table cells intact, generated with no third-party library.
13. **XLSX safety:** an artifact named `=cmd|calc` appears as the literal text in the sheet and executes nothing when opened.
14. **Diff gate:** in single mode the Diff tab shows only connection blocks and connection references changed, and a synthetic tampering step (editing any other element) turns the diff into a blocking error rather than a silent pass.
15. **Repository diff:** in repository mode the Diff tab lists every artifact as Changed / Unchanged / Errored with per-artifact change counts, opens any selected artifact's diff, supports **Changes only** and **Filter by connection**, and confirms that the combined diff contains no change outside connection blocks and connection references.
16. **Changed list:** repository mode reports `total = changed + unchanged` artifacts, and every row names the affected connection(s); the same list appears in `promotion_report.json` unedited.
17. A completed run writes `promotion_report.json` with both checksums and the mode used, and the GUI reports success without ever displaying a password value.
18. The application starts and completes a promotion on a machine with only Python 3.8+ installed — no `pip install` step.
19. All existing PUC schedules on `/pentaho/Home` retain their exact `Repeats` intervals, `Source File` paths, and prior `Paused` / `Normal` states after a promotion following the Write screen checklist.
