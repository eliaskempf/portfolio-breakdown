# AGENTS.md

## Private data and Git

Never commit personal portfolio data, account/broker details, acquisition costs,
targets, classifications, transaction exports, screenshots, reports, backups,
market-data caches, credentials, or local agent/editor configuration. Treat the
entire `data/` directory and the personal `handoff.md` as private. Do not copy
their contents into source, tests, documentation, commit messages, or PR bodies.
Do not use `git add -f` to bypass these protections.

Tests and demos must generate explicitly synthetic data in temporary or ignored
directories, without reading the user's working data. Only public instrument
metadata and deliberately invented examples belong in source code.

Before any commit, run `uv run portfolio-check-private --staged`, inspect the
staged diff for personal information, and keep the repository's pre-commit hook
enabled. The automated check is an additional safeguard, not a substitute for
reviewing the content of otherwise permitted source/documentation files.

Never rewrite Git history or remove local private data as a privacy cleanup
without checking what is affected. Untracking must preserve local data.

## Repository documentation and working notes

Keep ongoing implementation plans, handoffs, session summaries, progress notes,
execution diaries and one-off validation reports outside the repository. This is
a repository-cleanliness rule even when the material contains no private data.
It applies to future work as well as existing notes, regardless of filename.

Use a local notes directory outside every Git checkout/worktree (for example,
`../portfolio-breakdown-notes/`) for material that must survive a session. Do not
create new working notes under `docs/` or append session history to an existing
tracked guide. Existing ignored handoffs may remain local; do not stage them or
relax ignore rules, source-package exclusions or path checks to include them.

Commit durable project documentation: product behavior, architecture, user and
developer guides, reusable procedures and blank checklists. Fold lasting lessons
from working notes into the relevant guide without copying the session narrative,
temporary status, run-specific evidence or completed checklist. Keep that evidence
with the external working notes. Review documentation changes for this distinction
before committing; filename checks alone cannot enforce it.

## Project context

This repository implements a local portfolio-analysis application.

Read the project specification / implementation handoff before making substantial changes. The specification is the source of truth for product behavior, including:

- portfolio and exposure semantics
- hierarchical asset taxonomies
- ETF look-through
- direct + indirect exposure
- filtering and visualization behavior

Do not duplicate those requirements here.

For release preparation and fixes found during validation, follow the
[focused repair procedure](docs/release-plan.md#test-a-repair-before-pushing).

## Interface design

Read and follow the [interface design principles](docs/user/development.md#interface-design)
before changing the UI. These are product requirements: prioritize results and
concise labels, keep routine status compact, and reveal explanations on demand.

Keep routine controls visible. Reveal advanced settings only when relevant
or through a clearly named action beside the affected value. Keep the effect
of active overrides visible.

Follow the [form layout convention](docs/user/workflow-design.md#form-layout).
Keep the dialog width, top edge and shared controls stable across steps.
Fit height to content and scroll the body only at the viewport limit.

Use dropdown selectors for choosing values and flat command menus for actions
when they make the task easier. Keep the current value visible. A normal
selector or command menu needs no special justification.

Avoid controls that expand into whole form sections or open a separate view
when someone expects a list of choices. Replace these in the area you change
unless there is a compelling usability reason to keep them. Apply the same
[exception criteria](docs/user/workflow-design.md#dropdowns-and-expandable-sections)
to new uses and explain each exception in the change review.

Use the shared `command_menu` for all command menus, including dialog headers.
Follow the [menu convention](docs/user/workflow-design.md#menus-and-button-placement)
used by the App menu and portfolio selector. Do not build action menus from
stacks of buttons in a plain popover.

---

## Environment

Use `uv` for all Python environment and dependency management.

Expected commands:

```bash
uv sync
uv run pytest
uv run portfolio-app
```

Use `uv run ...` rather than manually activating a virtual environment.

Commit:

```text
pyproject.toml
uv.lock
```

Do not introduce Poetry, Pipenv, Conda, or manually maintained `requirements.txt` files unless explicitly requested.

---

## Packaging

The project should be a normal installable Python package using `pyproject.toml`.

Prefer a `src/` layout:

```text
src/
└── portfolio_app/
    ├── __init__.py
    └── ...

tests/
data/
```

Application/business logic belongs inside `src/portfolio_app/`, not in loose repository-root scripts.

Imports should work after installation and must not depend on the repository root being implicitly on `PYTHONPATH`.

Prefer a project entrypoint such as:

```toml
[project.scripts]
portfolio-app = "portfolio_app.app:main"
```

if this integrates cleanly with Streamlit.

---

## Preferred stack

Unless there is a good reason to change it, prefer:

- Python
- Streamlit
- pandas
- Plotly
- PyYAML
- yfinance or similarly lightweight market-data access
- pytest

Keep dependencies minimal.

Do not introduce a frontend/backend split, database, authentication, or cloud infrastructure unless explicitly required.

---

## Architecture

Keep calculation/business logic independent from Streamlit wherever practical.

Prefer modules with focused responsibilities, approximately:

```text
src/portfolio_app/
├── app.py
├── holdings.py
├── prices.py
├── exposures.py
├── taxonomy.py
├── aggregation.py
└── etf.py
```

This structure is illustrative rather than mandatory.

Prefer:

- small pure transformation functions
- explicit data flow
- type hints where useful
- testable calculations
- clear separation of data loading, transformations, and rendering

Avoid:

- giant Streamlit modules
- calculations embedded inside chart code
- hidden global state
- duplicated aggregation logic
- premature abstractions

---

## Important architectural constraint

Preserve the general pipeline described in the project spec:

```text
holdings
→ valuation
→ optional ETF expansion
→ normalized exposures
→ classifications
→ aggregation
→ visualization
```

Do not couple UI code or ETF-source-specific code directly into the core aggregation logic.

The hierarchical taxonomy model is a core abstraction. Do not replace it with ad-hoc flat sector columns.

---

## ETF implementation

Do not attempt to build universal ETF support unless explicitly requested.

ETF integrations should be narrowly implemented for ETFs actually needed by the project and normalize into the common internal representation described in the spec.

Keep provider-specific parsing isolated from portfolio calculations.

---

## Testing

Run tests with:

```bash
uv run pytest
```

Calculation logic should be tested independently from Streamlit.

When changing relevant behavior, add or update tests covering the affected transformation.

Particularly important areas include:

- valuation
- hierarchical aggregation
- filtering / percentage normalization
- ETF expansion
- ETF residual `Other` handling
- direct + indirect exposure merging
- missing / unclassified data

Do not make live network access necessary for unit tests. Use fixtures or injected/static price data.

---

## Performance discipline

For ongoing performance work, measure the affected interaction, fix the underlying
cause and verify the change against the same workload. Make a dedicated commit
for each completed improvement before investigating the next outstanding issue.
Continue across the application while evidence identifies another opportunity.
Prioritize the installed apps and verify shared interactions in the browser too.

Treat responsiveness as a standing product requirement in every implementation
and review, not only when the user reports slowness. Actively look for and avoid
unnecessary calculation, repeated parsing and validation, duplicate data loading,
full ledger replays per chart point, and work for inactive views or unused metrics.

- Compute only what the requested view or action needs. Share intermediate results
  across charts, summaries and ranges when their inputs are unchanged.
- Prefer one-pass or incremental processing over repeated scans and reconstruction.
  Keep reuse bounded and invalidate it when relevant evidence or settings change.
- Preserve calculation correctness, financial semantics, coverage checks and
  unknown values. Faster execution must not silently weaken validation.
- Measure cold starts and first visits as well as warm interactions. A fast cached
  rerun does not excuse a slow initial load; profile the actual running app when
  investigating delays, and verify improvements end to end in the browser.
- For material performance changes, use synthetic regression cases that check
  both results and unnecessary repeated work. Keep private runtime inspection
  read-only and report timings without portfolio contents.

## Working style

Before making a non-trivial change:

1. inspect the existing implementation and relevant tests
2. read the applicable section of the project specification
3. preserve good existing abstractions
4. make the smallest coherent change
5. add or update tests
6. run relevant tests
7. perform a lightweight app smoke test when UI behavior changes

### Running-preview verification

The Streamlit `/_stcore/health` endpoint checks process liveness only. It does
not prove that the current code, imported modules, or affected views work.

Before reporting an app change as ready:

- Identify the actual preview URL/port, checkout and data directory being used.
- If Python modules changed while that preview was running, restart that preview
  with the same data directory and launch options. A browser refresh or successful
  test in a separate process does not clear stale server-side imports. Do not
  restart another session's app.
- Open the actual preview in a browser and visit the affected tabs and modes.
  Verify the requested default view, chart rendering, control placement and
  absence of application exceptions, including imports triggered by navigation.
- Keep runtime inspection read-only; do not record private portfolio values or
  screenshots. Automated tests and demos must continue to use synthetic data.
- If browser verification is unavailable, explicitly report the preview as
  unverified rather than treating a healthy endpoint as a successful UI check.

Document assumptions when behavior is not obvious.

Do not silently invent financial semantics when the specification is ambiguous.

---

## Priorities

When tradeoffs arise, prioritize:

```text
correct calculations
> flexible data model
> maintainable package architecture
> useful visualization
> UI polish
```

Avoid expanding project scope without a concrete requirement.

## Autonomy

When the specification is sufficiently clear, work autonomously through
implementation, tests, and smoke checks without asking for confirmation.

Resolve minor implementation choices yourself. Only ask the user when
blocked by genuinely missing information or a materially ambiguous
financial/domain requirement.

Do not stop merely to report intermediate progress if the next required
implementation step is clear.

## Session isolation

Use a separate linked Git worktree by default for each new task or independent
session, unless the user explicitly instructs you to work in an existing tree or
checkout. A branch alone does not isolate sessions sharing a directory.

Before editing, verify the worktree path, branch, base commit and working-tree
status. Start new work from an explicitly chosen base branch (normally `main`),
not whichever branch happens to be checked out in the primary directory. Reuse
an existing worktree only when it is explicitly selected for this task.

Preserve other sessions' working changes. Do not switch, reset, clean or stash a
shared checkout to prepare your own work. When continuing uncommitted work in a
new worktree, deliberately identify the source state to carry over, verify the
copy, and keep the original intact. A copied working state may contain unrelated
changes; isolation does not establish ownership of those changes.

Use each worktree's own Python environment and a distinct preview port. Identify
the owning checkout before restarting a preview. Do not let independent sessions
write to the same private portfolio directory; use independent sandbox copies
when they need to mutate portfolio data. Report the worktree, branch and preview
used when handing work back to the user.

### Session cleanup

Each session owns cleanup of the worktrees, processes and temporary files it
creates. Run final cleanup when the task is complete or the user ends it.

**Pause and resume.** When the user pauses a verification, keep its worktree,
environment, exact candidate builds, inputs, partial results and logs needed
to continue or diagnose a failure. Keep files whose role is uncertain.
The same applies across days and handoffs.
Record the last completed step, retained paths, any outstanding job IDs and
the next step in the external handoff. For multi-day runs, keep irreplaceable
checkpoints in a durable private location outside Git. On resume, verify the
checkpoint before continuing. Elapsed time alone never authorizes deletion.

- Use one identifiable scratch directory per task for test output, browser
  downloads, build products and any task-specific caches. Before a large build
  or audit, check free space on the filesystem that will hold its outputs
  (`df -h PATH`). During repeated runs, remove superseded copies as soon as
  the required evidence is secured.
- Keep required release artifacts and receipts according to `docs/release-plan.md`.
  Prefer a commit, checksum or durable artifact reference when it suffices.
  Keep exact bytes when validation or recovery requires them. External notes
  should explain how to find the evidence without duplicating whole environments
  or downloads.
- Before removing a worktree, check its branch or detached HEAD, staged and
  unstaged changes, untracked and ignored files, and any process or session
  using it. Preserve unique source changes on a branch or verify that a private
  recovery copy outside Git restores them, including untracked files. Leave
  private portfolio data, shared caches and other sessions' files alone.
- Stop session-owned previews and workers once their work is done. Remove
  disposable environments, fixtures and scratch outputs. From another checkout,
  run `git worktree remove PATH` for each finished worktree. Verify removal
  with `git worktree list` and check the scratch path. Avoid forced removal
  and wildcard sweeps.
- When work must stay live, record the path, owner, reason and cleanup trigger
  in the external handoff. Confirm the receiving session accepts ownership
  before transferring it. On resume, review retained paths and remove them
  when the trigger is met. At closeout, report what remains and why. For a
  large run, include its retained size (`du -sh PATH`) and free disk space.
