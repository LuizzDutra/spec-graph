---
name: spec-graph
description: "Behaviour specs as YAML + reviewable graph, before code."
license: MIT
metadata:
  version: "2.3.5"
---

# spec-graph

**`spec.yaml` is the source of truth.** Generate the graph, test skeletons and evidence mapping from that file, never from chat prose.

Draft → `specg preview` (lint, review, render) → **stop for human review** → implement and verify one behaviour at a time → archive.

## When to use

- A new feature with observable behaviour, or a **behaviour change** to shipped code (delta spec).
- Anything with states, guards or an order of operations.
- Adopting the skill in a repo that already has tests: bootstrap the links with `spec_link.py` (`references/workflows.md`).
- A **refactor** with a checkable structural target and more than a couple of steps (`kind: refactor`).
- The user says "spec this", "what should it do first", "show me the behaviour", "implement this spec".
- The user asks for a **demo or mock graph** that exercises every status bucket: start from `templates/demo.spec.yaml` and back it with a real test run, never with hand-painted colours.

**Not for:** typos, formatting, dependency bumps, a one-step refactor, or a refactor whose goal cannot be expressed as a command ("clean up X"). Open-ended exploration goes to `spike` first, then comes back with what it learned.

Four tiers — pick the smallest honest one and say which you picked:

| tier | shape | use for |
|---|---|---|
| `micro` | behaviours only, no graph | one endpoint, one rule, 2-4 behaviours |
| `standard` | behaviours + conventions/context | a feature without a lifecycle |
| `machine` | states + transitions | lifecycles, statuses, permission flows |
| `flow` | steps + branches | pipelines, request paths, ingestion |

## Modes

One row per mode; the exact wording, the ASSUMPTIONS/OPEN QUESTIONS blocks and the autonomous fallback live in `references/workflows.md`.

| mode | what you do | the gate |
|---|---|---|
| **propose** | discover the repo, state assumptions, write `spec.yaml` as `proposed`, run `specg preview` | stop. Approval comes in a later message |
| **ingest** | normalise a spec the user handed over without changing intent; label every inference | stop. An ingested spec is not an approved spec |
| **amend** | delta spec for shipped behaviour: only the affected subgraph, own HTML, `--diff` for rings | stop. Fold into the main spec only after it ships |
| **implement** | one behaviour per red-green cycle: skeleton → real test → link → minimal code, step by step with `specg plan` / `next` / `done` | the suite green, per behaviour |
| **verify** | run the repo's tests, map JUnit onto behaviours, re-render | suite green and every behaviour `pass` |
| **refactor** | plan with a checkable goal, invariants, checks, ordered steps (`kind: refactor`) | every check green, no step `done` while its check is red |

The refactor mode is where plans go wrong in practice — read `references/refactor-playbook.md` before the second step of any plan bigger than a couple of files.

### If a spec already exists

Before editing, follow the matching procedure in `references/workflows.md`:

- **Evaluate against a plan or decision document:** report gaps and stop. A verdict is not permission to edit.
- **Correct a spec in place:** snapshot first, batch answers into one version bump, lint and preview again. Drafts stay `proposed`; approved clarifications stay `approved`. New or rewritten behaviour needing implementation reopens review: set the spec and affected behaviours to `proposed`, preserve unchanged `pending` and `implemented` behaviours and wait for fresh approval.
- **Change shipped behaviour:** use `amend` (a separate delta), not an in-place correction.

## Hard rules

- **Scope:** at most 15 behaviours per spec. Split larger capabilities. A refactor needs a command that proves its goal.
- **Rules:** include `SHALL` in every `rule`. Split independent triggers into separate behaviours.
- **Scenarios:** give each behaviour at least one. Each scenario has exactly one `when`; each `then` describes an observable output, stored state, message or status, not an internal call.
- **Refs:** open every cited file in this session. Cite existing symbols (`Class.method`, test name) rather than line numbers. Use sibling specs for style, not paths.
- **Tests:** use `link_style: explicit` by default. Put links in the YAML, not `BEH-NNN` in test names. Add no dependencies to the target repo.
- **Approval:** never approve your own spec. A request to implement is not approval of an unseen draft.

## Quick start

Set `SKILL` to the absolute directory containing this file. Run from the target repository. Below, `specg` means `python "$SKILL/scripts/specg.py"`. Pass a spec path when `.specs/` contains more than one spec.

**Draft.** Inspect the repo and state assumptions first. For a new capability:

```sh
python "$SKILL/scripts/specg.py" new order-lifecycle
# Fill in .specs/order-lifecycle/spec.yaml as proposed.
python "$SKILL/scripts/specg.py" preview
```

Share the exact `file:///` URI on its own line, preserving URL encoding. Ask open questions and **stop**. Answers clarify the draft; only explicit approval starts implementation.

**After approval.** Record the fingerprint shown at review as top-level `approval: sha256-…` and set the spec to `status: approved`. In the same edit, change every `proposed` behaviour to `pending` and leave all other behaviours unchanged. Never copy a new fingerprint over a stale approval without fresh review. Create the plan once. Repeat from `next` for each ready step, using the returned step id:

```sh
python "$SKILL/scripts/specg.py" plan
python "$SKILL/scripts/specg.py" next --brief
python "$SKILL/scripts/specg.py" start S-1
# Link a failing test, implement minimally, then mark the behaviour implemented.
python "$SKILL/scripts/specg.py" verify
python "$SKILL/scripts/specg.py" done S-1
```

When all steps are closed and verification is green, run `specg archive --note "as built"`.

## Artifacts

```
.specs/<capability>/
  spec.yaml      # commit this — source of truth and review artifact
  graph.html     # generated: interactive review surface (do not commit)
  results.json   # generated: test evidence (do not commit)
  plan.json      # generated: implementation steps and their status (do not commit)
  checks.json    # generated: refactor checks (do not commit)
  history/       # commit this — dated copies of every archived version
```

The ignore rules that follow from it:

```
.specs/**/graph.html
.specs/**/results.json
.specs/**/plan.json
.specs/**/checks.json
.specs/**/delta-*.html
.specs/**/delta-*.plan.json
.specs/**/delta-*.results.json
```

A plan document the user asked for (e.g. `plano.md`) lives next to the spec: ordered steps, each
ending with a spec checkpoint (update the YAML and re-lint whenever a step moves refs or statuses).
It follows the same shipping rules as the spec — it goes only where the spec goes.

A step that changes a behaviour also rewrites every surface that *describes* it (runbook section,
UI copy) — but only in that step: while it is pending, leave the prose alone, because it must keep
describing what the code does today, and text rewritten early lies about the running system. When a
surface is frozen (a frontend under freeze, a generated file owned by another pipeline), record the
freeze as a plan restriction and repeat it in every implementer's brief — the plan must not promise
edits the codebase will not accept, and stale prose on a frozen surface is routing information for a
later step, not an error to fix now. And a
finding from verifying a step goes into the plan's risk section with enough context for the step
that will act on it — never fixed silently out of scope, never left only in chat.

**Commit `spec.yaml` and `history/`, and nothing else.** The YAML is the decision a reviewer needs
and the snapshots are the record of how it got there; everything else next to them is rebuilt by the
scripts, so `graph.html`, `results.json`, `plan.json` and `checks.json` go in `.gitignore`.

**Respect the ignore.** `spec_lint.py` prints a `git` line saying whether the spec is tracked, untracked, or ignored. If it is ignored — by `.gitignore` or `.git/info/exclude` — the file is deliberately local: report that and stop. Never `git add -f` a spec, and never edit `.gitignore` or `.git/info/exclude` to make your spec show up.

## Commands (stdlib only, Python 3.9+)

`specg.py` is the surface. `[spec]` is optional when exactly one spec lives under `.specs/`, which is
the normal case; anything after the command is forwarded to the underlying script, flags included.

| command | does |
|---|---|
| `specg new <capability> [--tier …]` | scaffold from `templates/spec.spec.yaml`; `micro`/`standard` drop the lifecycle block |
| `specg status [spec \| --all] [--json]` | lint, approval, progress, evidence and history for one spec or the whole repository |
| `specg preview [spec] [--base file] [--json]` | lint, review and write the graph in one pass. JSON: `ok`, `lint`, `review`, `render.uri`. Deltas use the sibling base; refactor plans show saved checks with `review: null`. Neither accepts `--base`. |
| `specg lint [spec] [--json]` | schema, wiring, refs, git state, declared coverage gaps and advisory consistency checks |
| `specg review [spec] [--base file] [--json]` | read-only approval fingerprint and impact since the last snapshot or chosen base; deltas preview the fold into sibling `spec.yaml` |
| `specg render [spec] [--json]` | writes HTML; JSON reports the URI, counts, lint and diff. Invalid specs still render with a banner |
| `specg view [spec] [--tab graph\|behaviours\|scenarios\|trace\|plan\|checks]` | terminal listing, or `--json` for the full review payload; never the approval gate |
| `specg verify [spec] [--json] [--no-render]` | runs `repo.commands.test`, parses JUnit and refreshes the graph by default |
| `specg link [--check\|--apply --yes]` | suggest, apply and check the `tests:` links |
| `specg test --only BEH-003` | failing skeleton for one behaviour |
| `specg checks [spec]` | run a `kind: refactor` plan's checks |
| `specg plan / next / brief / start / done / block` | the implementation loop, below |
| `specg archive / list / show / restore / diff` | the dated history, below |

The scripts behind it stay callable on their own — `spec_lint.py`, `spec_render.py`, `spec_text.py`,
`spec_verify.py`, `spec_link.py`, `spec_checks.py`, `spec_tests.py`, `spec_plan.py`, `spec_archive.py` — and
`spec_model.py` and `spec_lifecycle.py` share validation, projection and freshness rules.

Exit codes, because "it printed something" is not a result:

| script | 0 | 1 | 2 |
|---|---|---|---|
| `specg preview` | graph written, lint and applicable review clean (not approval) | graph written with lint or review issues | discovery, input, comparison setup or usage error |
| `spec_lint.py` | no errors (warnings are fine) | schema, ref or wiring error | — |
| `spec_render.py` | written, lint clean | written **with a red banner** — lint failed, not evidence | — |
| `spec_text.py` | printed, lint clean | printed **with a red banner** — lint failed, not evidence | the spec does not load |
| `spec_verify.py` | suite and all behaviours passed | suite failure or any `fail`, `missing` or `untested` behaviour | invalid spec, runner setup error or missing/unreadable JUnit |
| `spec_checks.py` | every step's check satisfied | at least one check failed | — |
| `spec_link.py --check` | every declared test id resolves | stale, moved or ambiguous id | collection failed |
| `spec_plan.py next` | a step is runnable | nothing runnable, or the plan is stale | usage, unknown step |
| `spec_plan.py done` | active step closed with current evidence or a recorded exception | refused — the step is not done, whatever a child reported | usage, unknown step |
| `spec_archive.py archive` | snapshot written | lint refused it (use `--force` to keep it anyway) | usage, missing spec |
| `spec_archive.py diff` | the two versions match | they differ | no snapshot to compare against |

**Reuse a JUnit the repo's gate already produced.** When the repo's own gate has to run
anyway (`make check`, CI), point it at a report file and verify from that run instead of
paying a second full suite: `PYTEST_ADDOPTS="--junitxml=$TMPDIR/spec-evidence.xml" make
check`, then `python $SKILL/scripts/spec_verify.py .specs/<cap>/spec.yaml --no-run --junit
$TMPDIR/spec-evidence.xml`. `--no-run` maps the external report onto behaviours without
running anything, and the exit codes above still hold — a behaviour whose test did not
run is `missing`, not green. `spec_link.py --check --collect '<collection command>'`
takes the same kind of override for collection (e.g. `'uv run pytest --collect-only -q'`)
when the repo's test command is not a plain pytest invocation.

### Implementing in steps

`specg plan` writes `plan.json`: one step per behaviour, in spec order, plus the dependency each step
inherits from a behaviour's `after:`. `specg next --brief` prints the steps whose dependencies are
`done`, each as a self-contained brief (rule, scenarios, refs, commands, rules) — that block is what
a delegated child receives. Dispatch a whole wave at once when the steps are independent; serialise
when they are not.

1. `specg plan` requires an approved or implemented spec with a current review fingerprint. `--force` allows preview only; it cannot authorise execution.
2. `specg next --brief` → hand each brief to a child (or do it yourself), one behaviour at a time.
3. `specg start S-2` before work. Planning and starting a step leave the behaviour `pending`; mark it `implemented` only once the change is built and its linked test passes. Follow the red-green cycle in `references/workflows.md`, then run `specg verify` to refresh `results.json` and the graph.
4. `specg done S-2` only when the behaviour is `implemented` and its linked test evidence says `pass`. Pending behaviours can keep `verify` at exit 1 during development; inspect the rows before closing the current step. Never close on a setup error. `--force --why "…"` records an exception, not evidence.
5. `specg block S-2 --note "why"` when a step stops — the note lands in the plan, not only in chat.

A child flips only its own behaviours and never the spec's `version` or `status`; every brief says
so. Rebuild with `specg plan` after a version or planning change. Unchanged behaviours keep their step ids and valid progress. New or rewritten steps start at `todo`; use `start` before `done`, even for existing implementations. Resume a blocked step with `start`.

Changing a test link requires fresh verification, not a new plan. `specg status` reports stale evidence and regressions. A completed step without current passing evidence reopens, as do its completed dependents. See `references/format.md` for the reconciliation rules.

Closing a delegated implementation is the parent's last pass over the spec: after the final code
lands, re-run `lint` and sweep the refs and count-bearing notes before reporting done — the
implementation renames composition internals, swaps manifest and adapter paths, and every ref that
named the old shape fails lint in bulk. Re-derive measured counts (tests collected, scenarios) from
the final run instead of carrying the planning-phase number. The parent owns this final sweep.

### History

`specg archive --note "as built"` copies `spec.yaml` to `history/<YYYY-MM-DD>-v<N>/spec.yaml` with a
`meta.json` (version, status, counts, note, sha256). The directory name carries the date and version,
so the folders sort chronologically; a second snapshot of the same version that day gets `-2`. Lint
must pass first — a version worth keeping is a version that lints (`--force` keeps a red one anyway).

- `specg list` — every snapshot, oldest first, with its note.
- `specg show <id> [--meta]` — one snapshot.
- `specg restore <id> --preview [--json]` — inspect the changes, dependents and passing evidence that would be invalidated. No writes.
- `specg restore <id>` — snapshot the current file first, then write this one back. Re-render and verify the restored version.
- `specg diff [from] [to]` — semantic: version, status, behaviours added or removed, and the fields
  that changed inside a behaviour. `--text` for the raw unified diff. Exits 1 when they differ, so
  it doubles as a check.

Snapshot at the milestones worth re-reading later: as built (verify green), before an amendment that
changes approved behaviour, and before a restore. `history/` is committed — it is the record, not a
generated artifact.

## Review surface

Re-render before opening a named graph. Share the URI, not a prose copy of the spec. A red lint banner allows discussion but is never evidence. Never hand-edit `graph.html` or reshape behaviour to fit the screen. Use pan, zoom and refit; skip screenshots, viewport comparisons and layout reports during review.

- **Graph** — states as nodes, events as labelled edges; edge colour = worst attached behaviour, dashed = transition with no behaviour; a node click lists the **behaviours attached to it first**, then the transitions in and out; an edge click shows guard, effect, behaviours, refs. The status filter and the search box dim everything that does not match, so typing `BEH-010` points at the step that owns it.
- **Behaviours** — invariants and context first, then behaviour cards grouped by status.
- **Scenarios** — one row per scenario; a row opens the full `given`/`when`/`then`. Hidden on a refactor plan.
- **Trace** — behaviours → tests → cited files, with orphans highlighted.
- **Table** — a plain reading view for review.
- **Plan / Steps / Checks** — for `kind: refactor`: steps as a dependency graph, each step card with its check, and the last check run. A behaviour spec with a `plan.json` next to it gets a **Steps** tab instead: one card per implementation step, status-coloured, linking to the behaviour it closes; a stale plan is flagged, an orphan step stays visible.
- **Needs review** — jump to unresolved behaviours, dead refs, unowned graph elements or blocked steps.
- **Inspector** — see evidence reasons and changed fields (`--diff`). Behaviour, scenario and step selections persist across tabs; **Copy link** includes the entity id in the file URI.

**Read status carefully.** Teal means implemented without verification; green requires passing evidence. Orange means `pending` (including legacy behaviour `approved`), purple means `proposed`, and a failing test or check stays red even on a closed step.

For terminal review, use `specg view` (`--tab trace`, `--width`, `NO_COLOR`). It shows the same data but does not replace the interactive preview for approval.

## Red flags by stage

### Drafting

- **Error cases deferred:** specify them now or explicitly exclude them.
- **Precedence exists only in prompt prose:** write an invariant and an observable `then`, e.g. “the revision does not replace the confirmed spec”.
- **Estimated size or budget:** measure the final artifact with `wc -m` or the relevant script after the last edit.

### Approval

- **New behaviour already coded in the proposal turn:** stop implementation and return to review.
- **Approved cap omits part of the output:** recalculate with every component, including headers and separators. Disclose the change and seek fresh approval.

### Implementation

- **A failing test expects a number copied from the plan:** derive it from current constants before starting or delegating.
- **A growing catalog test asserts exact membership:** check required entries as a subset and verify per-entry invariants such as id, digest and cap.
- **A fail-open branch is dormant with one entry or mode:** make the external port fail fast in the shared test fixture and test the deterministic path explicitly. Otherwise catalog growth can trigger real network retries.

### Verification

- **Unlinked test:** inspect `specg link` scores and matching reasons. Resolve ties and moved links manually. A link counts towards declared coverage, not passing evidence.
- **A fallback test mocks the value producer:** trace the real call path. If the producer returns `None` upstream, the tested branch may be unreachable. Exercise the real producer before accepting the result.

## Verification checklist

- [ ] **Draft:** check the hard rules, pass `specg lint` and review warnings.
- [ ] **Approval:** share the current render, obtain explicit user approval in a later turn and record the reviewed fingerprint before implementation.
- [ ] **Implementation:** after the final edit, refresh refs and measured counts, then re-lint.
- [ ] **Behaviour evidence:** `specg link --check` passes; `specg verify` exits 0 for the completed spec. Close passing steps with `specg done`.
- [ ] **Refactor evidence:** `specg checks` passes for every completed step. Triage unmapped tests.
- [ ] **Record:** archive before substantive amendments and at green completion. Fold in shipped deltas and follow the commit rules in Artifacts.

## Maintaining the skill

Work in the source repository. Compare any separate installation before syncing and preserve unrelated changes.

- **Scripts:** test with a bare interpreter (`python spec_lint.py --help`) to catch non-stdlib imports. Use `spec_model.run_command()` rather than direct `subprocess` calls for repo commands; it handles Windows executable paths and child output decoding.
- **Renderer:** read `references/renderer.md` before changing either view. Its measurement and click tests apply to renderer changes, not routine spec reviews.

## Files

- `references/format.md` — the schema: fields, ids, EARS patterns, refs, linking, status lifecycle
- `references/workflows.md` — the exact wording of each mode, review etiquette, autonomous mode
- `references/refactor-playbook.md` — what running a plan costs: checks, consolidation, delegation, moves
- `references/renderer.md` — invariants for maintaining the HTML review surface, and the rules for any second projection (text/TUI) of the same payload
- `templates/spec.spec.yaml`, `templates/refactor.plan.yaml`, `templates/delta.spec.yaml`, `templates/demo.spec.yaml`
- `scripts/` — specg (the surface), lint, render, verify, link, checks, plan, archive, test skeletons (stdlib only)
