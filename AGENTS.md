# Repository Guidelines

## Shared Acquisition PC

- Always verify the resolved checkout and Python executable against designated
  machine paths before edits, branch switches, installs or tests. From stable,
  change to the separate test directory first. Never guess from folder names.
  If isolation is uncertain, perform read-only checks only.
- During testing, leave stable code, dependencies, shortcuts, settings and
  experimental data untouched. Use a separate environment for dependency
  changes. Verify test output paths and isolated settings before launch. Source runs share
  per-user Qt `SSVEP/PandaSender` settings across checkouts.
- Default to offline replay with sending disabled. For live tests, verify human
  authorization, device availability and no active experiment. Run only the
  authorized test from the test copy. Never interrupt Recorder or a live session.
  Avoid the combined arm launcher. Check the destination before enabling output.
- Report the tested path, revision, interpreter, devices and results. Release
  updates are separate maintainer tasks limited to tested stable versions.

## Development Workflow

Follow the [README workflow](README.md#开发流程) for every change, including
documentation. Never commit or push directly to `main`.

1. Check `git status` and preserve existing work. For a new task, run
   `git fetch origin main`, then create a personal branch from the fetched
   commit, e.g. `git switch --no-track -c lin/mi-cues origin/main`.
2. Develop and test on that branch. Use imperative commit subjects. Exclude
   environments, private data, local paths and run artifacts.
3. Push the personal branch and open a PR targeting `main`. Include test
   results, replay evidence and relevant screenshots. Push fixes to the same
   branch to update the PR.
4. PR submission alone does not authorize execution. Obtain maintainer
   authorization for AI review and trial runs. Record the tested commit and
   results. If the PR changes, repeat both checks on the new head.
5. Merge through GitHub only with maintainer authorization and passing checks
   on the exact PR head. Merging never deploys to the acquisition PC.

## Project Structure

In `SSVEP-Experiment/_internal/ssvep_project/`, read
[bci/DEVELOPMENT.md](SSVEP-Experiment/_internal/ssvep_project/bci/DEVELOPMENT.md)
and [bci/modules.py](SSVEP-Experiment/_internal/ssvep_project/bci/modules.py)
for current interfaces. ARCHITECTURE.md includes future designs.

`bci/` runs offline. `tests/` covers replay and Qt. Preserve legacy launchers,
`data/ssvep/` recordings, simulation assets and bundled libraries.

## Module Tasks for Agents

Configure existing components through plans. Add modules under `bci/algorithms/`, `bci/paradigms/` or `bci/feedback/`. Keep `module.json`, code, example, README and test together.
Document gaps and review shared changes separately.

Use four spaces, `snake_case` identifiers and folders, `PascalCase` classes
and `UPPER_SNAKE_CASE` constants. No formatter or linter is configured.
Keep state on instances. Never use target labels as model inputs or send
device commands from offline modules.

## Local Development and Testing

Use Python 3.12. Set `$py` and `$out` per the guide and run from source.

```powershell
& $py -B -m bci.new_module algorithms lab_spectrum
& $py -B -m unittest bci.algorithms.lab_spectrum.test_replay -v
& $py -B -m bci --headless --fast --plan bci/algorithms/lab_spectrum/example.json --output $out
& $py -B -m unittest discover -s tests -v
```

Check exit codes, snapshot module IDs, window ranges and feedback events.
FBSCCA confirms 13.25 Hz on window three by default.
No coverage threshold is configured.
