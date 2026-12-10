# Manual Acceptance

Two PRD criteria need a live Pentaho environment and cannot be proven by the
automated suite. This document is the operator script for both, plus the
instructions for running the tool and the errors you are most likely to hit.

| Criterion | What it proves | Where |
| --- | --- | --- |
| AC 3 | The promoted artifact keeps `DB_Cinnamon` pointing at the Target MySQL instance and passes Spoon's **Connection > Test** | Step 1 below |
| AC 19 | Every PUC schedule keeps its `Repeats`, `Source File`, and `Paused` / `Normal` state | Step 2 below |

Record the date, operator, artifact, and outcome next to each step. Keep the
Target repository export you used as input (`target_backup.xml`): it is also the
rollback file.

---

## How to run the tool

Requirements: Python 3.8 or newer **with tkinter**, standard library only.
No `pip install` step.

```bash
python3 -m venv .venv
.venv/bin/python -c "import tkinter; print('Tk', tkinter.TkVersion)"
.venv/bin/python -m pdi_promoter
```

The second command is the smoke check: if it prints a Tk version the window will
open. If it raises `ModuleNotFoundError: No module named 'tkinter'`:

- macOS with Homebrew Python: Homebrew ships tkinter separately. Match the
  minor version of the Python that created the venv, then recreate the venv:

  ```bash
  brew install python-tk@3.15        # or your python@3.x minor version
  python3 -m venv --clear .venv
  .venv/bin/python -c "import tkinter"
  ```

- Linux (Debian/Ubuntu): `sudo apt install python3-tk`
- Fedora: `sudo dnf install python3-tkinter`

The three screens are **Inputs → Review → Write**. Choose the mode and route
profile, load the source and target exports, confirm the inputs, resolve every
mapping row, review the diff, then promote.

A repository-mode promotion writes four files into `build/`:

| File | Contents |
| --- | --- |
| `ready_for_target_repository.xml` | the promoted export to import into Target Spoon |
| `artifact_inventory.xlsx` | Inventory / Tables / Connections / Summary sheets |
| `changes.xlsx` | one row per changed artifact, its connections and counts |
| `promotion_report.json` | mode, profile, inputs, SHA-256 checksums, mapping rules, changed list, warnings |

A single-file promotion writes the promoted `.kjb` / `.ktr` and
`promotion_report.json`. The report never contains a password or an
`Encrypted ...` value; it names inputs by path and hash only.

The output name is `ready_for_target_repository.xml` in repository mode and
`ready_for_target.kjb` or `ready_for_target.ktr` in single mode.

---

## Step 1 — AC 3: Spoon **Connection > Test**

Do this in the **Target** environment, after importing the promoted artifact.
Expected result: the connection test succeeds and the connection still points at
the Target MySQL instance, not the source.

1. Sign in to Target Spoon and open the repository.
2. Import the promoted file: `Tools > Repository > Import`, select
   `build/ready_for_target_repository.xml` (repository mode) or the promoted
   `.kjb` / `.ktr` (single mode). Importing writes into the Target repository.
3. In the View pane, open `Database connections`.
4. Select each connection the artifact uses — for the sample that is
   `DB_Cinnamon` — and run **Connection > Test** (right-click also offers
   *Test*). Do not open **Connection > Edit**; the test is enough and edit risks
   a save.
5. Confirm the success dialog (`Connection tested successfully` / green check).
6. Optionally open **Connection > Edit** read-only to read the parity fields and
   close without saving:

   | Field | Expected in Target |
   | --- | --- |
   | Server | the Target host, e.g. `10.23.20.230` |
   | Database | the Target schema, e.g. `cinnamon` |
   | Username | the Target user, e.g. `pentaho` |
   | Password | the Target's password (never recorded here) |

7. Repeat for every connection the report's `connections_swapped` and
   `mapping.effective` name.
8. Record: date, operator, artifact filename, connection name, test result.

If the test fails, run `Tools > Repository > Export` on the Target to get a
fresh target file, reload it in the tool, and promote again. Do not hand-edit
the output.

---

## Step 2 — AC 19: PUC schedules keep Repeats, Source File, and state

Do this in **PUC on the Target** before and after the import. The checklist the
Write screen shows is the short version of this procedure.

1. Sign in to Target PUC and open **Schedules**.
2. Set the schedule filter so that every schedule under `/pentaho/Home` is
   visible, including `PAUSED` ones.
3. Record a row per schedule whose `Source File` is under the imported path:

   | Schedule name | Source File | Repeats | State (NORMAL/PAUSED) |
   | --- | --- | --- | --- |
   | … | … | … | … |

   Also record the *Next Run* for NORMAL schedules if you need to explain a
   skipped tick.
4. Pause every schedule whose state is NORMAL and whose `Source File` is under
   the imported path. Do this one by one and leave already-PAUSED schedules
   alone; they must stay paused.
5. Import the promoted artifact into Target Spoon:
   `Tools > Repository > Import`, select the promoted file.
6. Test each connection in Target Spoon: **Connection > Test** (Step 1 above).
7. Resume exactly the schedules you paused in step 4. A schedule that was
   PAUSED before the import must remain PAUSED.
8. Re-read the Schedules page and compare with the table from step 3:
   - every `Source File` path is unchanged (no moved directory, no duplicated
     `/pentaho/Home` prefix);
   - every `Repeats` value is unchanged (e.g. a 1-minute interval is still
     1 minute);
   - every state matches the recorded state.
9. Record: date, operator, artifact filename, row count before/after, and any
   schedule whose state or interval differs. Any difference is a failed
   acceptance, not a tolerable one.

Rollback: import `target_backup.xml` (the Target export taken before the
promotion) following the same checklist.

The tool cannot see PUC. Repository mode deliberately keeps each job's own
`Start` schedule and writes one `start_timer_not_adopted` warning per job to
`promotion_report.json`; the Write screen and step 8 above are what prove the
schedules are intact.

---

## Troubleshooting

These are the five failures operators hit most often. Every one of them turns
the first line of **Promote** into the reason, so read that line and the
validation panel before changing anything.

| Message (abridged) | Cause | Fix |
| --- | --- | --- |
| `… is a repository export, not a single artifact; switch to Repository mode` or `… is not a repository export; this is a single artifact, use Single-file mode` | The mode selector does not match the file's root element (`<repository>` vs `<job>` / `<transformation>`) | Switch mode in the Inputs screen and load the file again; the mode only controls the pickers, never a conversion. |
| `unmapped: the source connection 'X' has no rule and no connection of that name in the target; map it to a target connection before importing` | The profile has no rule for `X` and the target export does not define it either | In the Review mapping table select the Target connection for `X`, or edit the profile's `connection_map`, then promote again. `Accept all suggestions` resolves the unambiguous rows. |
| `missing_target: the mapping sends connection 'X' to 'Y', which the target does not define; add that connection in Target Spoon or pick an existing target name` | A saved profile rule points at a target name that no longer exists in the chosen target export (stale or wrong target file) | Export the current Target repository, reload it, and either pick an existing target name or add `Y` in Target Spoon. The rule remains a stub until `Y` exists. |
| `dev_leak: the rendered artifact '…' still contains the forbidden pattern '10.23.30.74'; remove or remap every use of it before importing` | A connection block or reference was not swapped and still names the source host / source-only name | Map every source connection, or remove the leftover use in the source artifact. Do not disable `forbid_patterns` to get past the gate. |
| `… changed on disk since it was loaded; reload it before promoting` | The source or target export was replaced, re-exported, or touched after the inputs were loaded | Press **Reload inputs**, re-check the mapping and diff, then promote. The tool refuses the write to protect the already-loaded run; restarting the app is not necessary. |

Other validation codes you may see:

- `same_file` / `same_environment` — both sides are the same file or define the
  same hosts. Pick the Target export from the other environment.
- `profile_direction` — the selected profile declares a different source/target
  environment than the loaded files. Check the route.
- `source_orphan` / `target_orphan` — a connection is referenced but never
  defined in that export. Add the definition in Spoon.
- `sql_schema` — a SQL step hardcodes a source schema (`cinnamon_dev.…`). Fix it
  in the source artifact before importing; the rewrite cannot see inside SQL.
- `start_timer_not_adopted` — repository mode kept the job's own Start schedule;
  verify it in Spoon (AC 19 step 8).
