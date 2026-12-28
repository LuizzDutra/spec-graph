# spec.yaml — format reference

One file per capability, at `.specs/<capability>/spec.yaml`. It is the source of truth: `graph.html` and the test evidence are generated from it, never edited by hand.

This file owns the schema. `SKILL.md` owns the gates and the hard rules, `references/workflows.md` owns the wording of each mode, `references/renderer.md` owns the review surface.

## Top level

| field | type | required | notes |
|---|---|---|---|
| `kind` | enum | no | `behaviour` (default) or `refactor` |
| `spec` | string | yes | kebab-case capability id, unique in the repo |
| `title` | string | yes | human name shown in the graph |
| `version` | int | yes | bump when a delta is folded in; starts at 1 |
| `approval` | string | for behaviour execution | `pending` or the `sha256-…` fingerprint from the human-reviewed contract |
| `status` | enum | yes | `draft`, `proposed`, `approved`, `implemented`, `superseded` — see Status lifecycle |
| `tier` | enum | no | `micro`, `standard`, `machine`, `flow` — informational, the graph follows the data |
| `link_style` | enum | no | `explicit` (default) or `name` — how tests find behaviours |
| `objective` | string | yes | who benefits, what changes, what must stay true |
| `repo.commands.test` | string | for verify | the exact command, including the JUnit reporter |
| `repo.commands.junit` | string | no | default `reports/junit.xml` |
| `repo.commands.collect` | string | no | command that lists test ids; default is `pytest --collect-only -q` on the test command's interpreter |
| `repo.root` | string | no | repo root relative to the spec; otherwise discovered — pass `--repo` when the spec lives outside the repo |
| `conventions` | list | no | repo-wide invariants every behaviour inherits (`INV-N`) |
| `context` | list | no | facts a newcomer needs (`CTX-N`): money units, error types, naming |
| `machine` | mapping | one of | states + transitions |
| `flow` | mapping | one of | steps + branches |
| `behaviours` | list | yes | 1–15 entries; more means two capabilities |

Exactly one of `machine` / `flow`, or neither (`micro` / `standard`). A `refactor` plan uses `steps` instead and still needs `version` and `status`.

Ids: `BEH-001` behaviour, `SC-001` scenario, `T-1` transition, `INV-1` convention or invariant, `CTX-1` context, `CHK-1` check, `S-1` step. Ids are stable: never renumber, retire instead.

## Behaviours

```yaml
behaviours:
  - id: BEH-001                     # BEH-NNN, stable, never renumbered
    title: Starting a queued job moves it to running
    rule: "WHEN a queued job is started THE SYSTEM SHALL record started_at and move the job to running."
    status: pending                 # draft | proposed | pending | implemented
    transition: T-1                 # optional link into the machine/flow
    after: [BEH-000]                # optional: this behaviour implements after that one
    scenarios:
      - id: SC-001                  # SC-NNN, unique in the file
        given:                      # string or list; optional
          - "a job in the queue"
        when: "the worker starts the job"     # exactly one action, a string
        then:                                 # list; observable outcomes
          - "the job is running"
          - "started_at is set"
    refs:
      - path: src/worker.py
        symbol: Worker.start        # symbol first; line numbers rot
    tests:
      - tests/test_worker.py::test_start_moves_job_to_running
```

A `given` names the arrangement the test will actually set up — the config key or env var flipped, the seed state created — not a paraphrase of the rule; the test author arranges what the `given` names, so an abstract description sends them hunting for the real knob.

Enforced by `spec_lint.py`: id patterns `BEH-NNN` and `SC-NNN` with no duplicates; `rule` contains `SHALL`; `when` is a string (a list is rejected — one `When` per scenario); `then` is non-empty, and a `then` that says "calls X" gets a warning; `status: implemented` without `tests` gets a warning; `transition` must name a real `T-N` or `S-N`, and an uncovered transition or step gets a warning; `after` must name a behaviour in the same file and must not form a cycle.

`specg lint` reports **declared coverage**, not verification: behaviours with test links, transitions with behaviours and flow steps with behaviours. `--json` exposes totals, covered counts and uncovered ids in `stats.coverage`. Terminal states, flow exits and disconnected groups are review cues, not errors: a valid lifecycle can end or loop. For more than 15 behaviours, independent groups based on `after` and shared transitions or steps are possible split boundaries, not automatic edits.

Quality warnings are deliberately narrow: conflicting persistent and once-only language, an explicit accept/reject choice without a rejection outcome, conflicting assignments to the same named constant in the same unit (e.g. `MAX_UPLOAD = 20 MB`), line-only behaviour refs, or the same test linked to three or more behaviours. Review them in context. Silence does not prove semantic consistency, and lint never rewrites the spec.

`after` is the only ordering information the spec carries: `specg plan` turns it into the step
dependencies in `plan.json` and leaves the rest of the steps independent, so they can run in
parallel. Write it only where the order is real — a behavior that needs another one to exist first,
not merely one that was written later.

## Machine

```yaml
machine:
  initial: idle
  states:
    - id: idle
      name: Idle
      description: "Nothing in flight."
  transitions:
    - id: T-1
      from: idle            # string or list (one edge per source)
      to: running
      event: start          # the trigger; `on` is avoided on purpose (YAML 1.1 booleans)
      guard: "a job is queued"
      effect: "sets started_at"
      refs:
        - path: src/worker.py
          symbol: Worker.start
```

Checks: `initial` must exist; every `from`/`to` must exist; duplicate ids are errors; unreachable states and behaviour-less transitions are warnings.

## Flow

```yaml
flow:
  steps:
    - id: S-1
      name: Receive file
      description: "Validate header and size."
      next: [S-2]
    - id: S-2
      name: Parse
      next: []
```

Step ids must be unique. `next` may be a list (branching). Steps are referenced from `behaviour.transition` the same way transitions are, and a step with no behaviour gets the same warning as an uncovered transition. A step that nothing points at only costs a column in the picture — it lands in the last layer and widens the drawing, which the user pans. That is a layout detail, not a spec defect: do not invent a `next:` link to tidy the graph.

A `next:` list may point backwards: the layered layout is bounded, so a re-evaluation loop (an answers step and a re-evaluation step each listing the other) renders as a back edge. Model the loop as that step pair instead of flattening it into one step's prose — the cycle is the behaviour.

## Delta specs

A behaviour change to code that already shipped gets its own file, `.specs/<capability>/delta-<change>.yaml`, and the shipped `spec.yaml` is not edited until the change lands. A delta carries the shared top-level fields plus the following:

| field | type | notes |
|---|---|---|
| `delta_of` | string | the capability id this delta amends; the renderer keys on it to stop reporting absent behaviours as removed |
| `base_fingerprint` | string | `sha256-…` of the parsed main spec at review time, including version, progress and test links |
| `current` | string | what happens today, observably — the sentence a reviewer checks against the running system |
| `new` | string | what must happen after the change |
| `must_not_change` | list | `BEH-NNN` ids from the main spec that this change must leave alone; they are deliberately absent from the delta |

Run `specg review <delta>` beside the main `spec.yaml`. An unpinned delta reports the current `base_fingerprint` and exits 1. Check the base, record that field and repeat. If the base later changes, reconcile the delta and obtain a fresh review. `specg render <delta> --diff <main>` rings changed and added behaviours, never removals.

`review --json` includes a **read-only** `fold.candidate`: matching behaviour, state, transition and flow-step ids replace whole entries; new ids append. Untouched entries and the main initial state remain. Check `errors` before using the preview. Protected behaviours, duplicate ids, invalid wiring, incompatible bases, changed shared requirements and the 15-behaviour limit can block a fold. Review the merged contract before recording its own approval; the delta fingerprint does not authorise the main file. Fold manually only when shipped.

`delta-<change>.yaml` uses `delta-<change>.html`, `delta-<change>.plan.json`, `delta-<change>.results.json` and `history/delta-<change>/`, separate from the main spec.

## Refactor plans (`kind: refactor`)

A refactor must not change observable behaviour, so the test suite is the contract and writing scenarios for it would only mirror the tests. The plan states the structural target, the steps and the evidence instead.

```yaml
kind: refactor
spec: split-money
title: Extract cent arithmetic into money.py
version: 1
status: approved
goal: "All multiplication of prices lives in orderkit/money.py."

invariants:
  - id: INV-1
    rule: "Order.total_cents SHALL keep its name and stay frozen after submit."
    refs: [{path: orderkit/order.py, symbol: total_cents}]
    tests: [tests/test_order.py::test_total_is_frozen_at_submit]

checks:
  - id: CHK-1
    title: order.py no longer owns the total
    run: python scripts/check_structure.py no-compute-total

steps:
  - id: S-1
    title: Add money.py with line_total
    status: done
    touches: [{path: orderkit/money.py}]
    check: CHK-1
```

| field | type | notes |
|---|---|---|
| `goal` | string | structural property, checkable by a command |
| `invariants` | list | `INV-N`, `rule` containing SHALL, `refs`, optional `tests` |
| `checks` | list | `CHK-N`, `title`, `run`, optional `expect_exit` (default 0) |
| `steps` | list | `S-N`, `title`, `status`, `depends_on`, `touches`, `check`, `note` |

Step status: `todo`, `doing`, `done`, `blocked`. `depends_on` must be acyclic. Validation rejects dependency cycles, unknown check ids, missing `touches` paths, duplicate ids, unknown statuses, and `behaviours` / `machine` / `flow` inside a refactor plan.

Check semantics: `run` executes from the repo root through the shell, and the check passes when the exit code equals `expect_exit` (default `0`). A grep that passes by finding nothing needs `expect_exit: 1`. `spec_checks.py` writes `checks.json`; the plan graph colours the steps and badges the result.

Running plans in anger — upgrading placeholder checks, consolidating checks into a repo suite, amending a plan mid-flight, delegating a big step, proving a no-behaviour-change step, moving files a check cites — is in `references/refactor-playbook.md`.

## EARS phrasing

The `rule` is one sentence, always in the same order: preconditions, trigger, system, response.

| pattern | shape | example |
|---|---|---|
| ubiquitous | The system SHALL response | The API shall reject requests without a token. |
| state-driven | While state, the system SHALL response | While the order is shipped, the system shall reject cancellation. |
| event-driven | When trigger, the system SHALL response | When a payment is recorded, the system shall store the payment id. |
| unwanted | If trigger, then the system SHALL response | If the email is unknown, then the system shall return the same message. |
| optional | Where feature, the system SHALL response | Where SSO is enabled, the system shall hide the password field. |
| complex | While state, when trigger, the system SHALL response | While offline, when a retry fires, the system shall queue the request. |

The token is literal in the YAML: a Portuguese repo writes `O SISTEMA SHALL registrar o horário` — the linter greps for the word, and a fully translated rule (`DEVE`) fails lint. A sentence that needs "and" to describe two triggers is two behaviours.

## Status lifecycle

```
Spec:       draft → proposed → approved → implemented
Behaviour:  draft → proposed → pending  → implemented
```

| status | who sets it | what it means |
|---|---|---|
| `draft` | the agent, while writing | not shown to anyone yet; may not even lint clean |
| `proposed` | propose and ingest, at the end of their turn | rendered and awaiting the human's approval — the agent stops here |
| `approved` | the human, in a later message | spec only: the gate passed, implementation may start |
| `pending` | recorded on human approval | behaviour only: accepted, awaiting implementation. Legacy behaviour `approved` is accepted as an alias. |
| `implemented` | the agent, once a linked test passes | evidence exists; still teal until a run is recorded |
| `divergent` | the report, never the file | an approved behaviour whose test disagrees |
| `superseded` | the human | replaced by another capability or a folded delta |

Only a human moves a spec to `approved`. Record `pending` for all `proposed` behaviours in the same edit. When adding or materially rewriting requirements, reopen the spec and only the new or rewritten behaviours as `proposed`, even if an earlier implementation passed. Keep unchanged behaviours in their current states. `spec_verify.py` never edits the file: it reports pass/fail and the graph paints the difference. `divergent` is the case where the spec was approved and the code does something else — decide *with the user* whether the spec or the code is wrong.

A spec can be born `proposed` while describing behaviour that already ships — a flow of the current request path plus a new feature, for instance. Mark the shipped behaviours `implemented` with their linked tests (teal until a run is recorded) and only the genuinely new ones `proposed`; the spec-level status stays `proposed` until the human approves.

The legend shows `implemented` (teal without a run, green with passing evidence), `untested` (implemented but missing evidence after a run), `proposed` (purple), `pending` (orange, including legacy `approved`) and `failing` (red). Failure takes precedence. `draft` and `divergent` keep their own colours but stay out of the legend. Palette details belong to `references/renderer.md`.

### Recording approval

`specg review` reads the YAML without changing it. Compare against the latest snapshot or `--base <file>` to classify changes and list affected tests, refs and transitive `after` dependents. Shared requirement changes conservatively include all behaviours. `specg diff --json` also reports this impact.

The fingerprint covers the parsed behaviour contract, including rules, scenarios, dependencies and shared policy. Top-level `approval`, `version`, `status`, `title` and `refs`, plus behaviour `title`, `status`, `tests` and `refs`, are excluded. Formatting changes do not affect it. A fingerprint detects changes, not who approved them. Never treat the command returning 0 as permission to implement. After explicit human approval, set `approval` to the reviewed fingerprint and `status: approved`. Legacy unrecorded approvals need the same review. A stale fingerprint blocks execution even if the status still says approved. Test-link changes remain subject to evidence freshness.

## plan.json and history/

Both live next to `spec.yaml`. `plan.json` is generated and gitignored; `history/` is the record and
is committed.

`plan.json` — one step per behaviour, rebuilt by `specg plan`:

```json
{
  "spec": "order-lifecycle",
  "version": 3,
  "status": "approved",
  "fingerprint": "…",
  "generated": "2026-11-30T18:03:11-03:00",
  "steps": [
    {"id": "S-1", "behaviour": "BEH-001", "title": "…", "depends_on": [], "status": "todo", "note": ""}
  ]
}
```

`specg plan` matches steps by behaviour id within a capability, preserves ids and notes, drops removed behaviours with a warning and rebuilds dependencies from `after`. A new version or changed planning fingerprint requires a rebuild, even when the author forgot to bump the version. Per-behaviour `status` and `tests` can change during implementation without invalidating the plan.

- `start`: `todo` or `blocked` → `doing`. `block`: `todo` or `doing` → `blocked`. `done`: `doing` → `done`. Both `start` and `done` require completed dependencies.
- A new or changed planning fingerprint starts a step at `todo`. Unchanged steps retain progress only while their completion remains valid. A regression or missing evidence reopens the step and completed dependents in the current view; the next plan write persists that state.
- `done --force --why` can override evidence, not dependencies or transitions. The reason is independent of the ordinary note. The exception applies only to that behaviour content and verification run.

### Evidence freshness

`results.json` identifies the capability, spec version and verification run. Each row fingerprints the behaviour (including test links and status) and shared spec inputs. Changing one behaviour invalidates its row; changing shared requirements invalidates all rows. A version bump alone flags the report as stale but preserves unchanged rows for reconciliation. Run `specg verify` before shipping. Fingerprints track YAML inputs, not edits to source files or the age of externally supplied JUnit reports.

A failed verification attempt invalidates prior evidence at its output path. Old results without fingerprints cannot close steps. After upgrading, run `specg verify` and rebuild legacy plans with `specg plan`; review any reopened work.

### Snapshot metadata and restore previews

`history/<YYYY-MM-DD>-v<N>/` holds `spec.yaml` byte for byte plus `meta.json`. Behaviour snapshots include the approval state and a compact evidence summary at archive time. Older records without those fields remain readable. Historical summaries do not replace current test results.

```json
{
  "id": "2026-11-30-v3",
  "taken": "2026-11-30T18:03:11-03:00",
  "version": 3,
  "status": "approved",
  "behaviours": 4,
  "implemented": 4,
  "scenarios": 6,
  "approval": "current",
  "evidence": {"pass": 4, "fail": 0, "missing": 0, "untested": 0, "stale": false, "generated": "2026-11-30T18:00:00-03:00", "suite_exit": 0, "failed_tests": 0},
  "note": "as built",
  "sha256": "…",
  "source": "/abs/path/.specs/order-lifecycle/spec.yaml"
}
```

`specg archive --json` returns the new metadata. `specg restore <id> --preview --json` compares current → target, including `impact` and the ids of previously passing behaviours that would lose evidence (`invalidated`). It does not create a backup or write YAML. Preview exits 0 for a successful comparison even when the files differ; `diff` exits 1 for differences.

The snapshot is a copy, not a reference: `specg restore` writes it back after snapshotting the
current file first, and `specg diff` compares two of them semantically — version, status, behaviours
added or removed, and the fields that changed inside a behaviour.

## References

```yaml
refs:
  - path: orderkit/order.py
    symbol: Order.submit
```

- `path` is relative to the repo root; it must exist.
- `symbol` must appear in the file. `Class.method`, `Class::method` and plain names are accepted (the last segment is matched).
- Prefer symbols over line numbers: a moved function should not invalidate a citation.
- `spec_lint.py --no-refs` skips the checks for a spec drafted before the code exists. A spec with unchecked refs is not ready for an implementation gate.
- A dead ref means the code moved: re-resolve it, do not delete the citation.

## Linking tests

`link_style: explicit` (the default) keeps the spec's vocabulary out of the repo: tests are named the way the project already names them, and the mapping lives here, on the behaviour. When writing links by hand, harvest the exact ids by grepping the test tree for `def test_` — a name guessed from memory is a stale id waiting for `spec_link.py --check` to flag.

A pytest test parametrized with `@pytest.mark.parametrize` has no bare node id: link each variant the suite actually collects, in the full `path::test_name[<param>]` form. The bare function name reads as *declared but not collected* while every variant sits unlinked — check the variants against the collect-only output, not against the file.

```yaml
tests:
  - tests/test_order.py::test_add_item_to_draft_updates_total
```

`link_style: name` additionally accepts a `BEH-NNN` token in the test name. Opt into it only when the team wants that convention visible in CI output and grep.

`spec_link.py` maintains the mapping: no flag lists suggestions and unlinked tests, `--check` exits 1 when a declared id no longer exists (use it in pre-commit or CI), `--apply` prints the diff of links it would write, `--apply --yes` writes them (`.bak` kept, links that still resolve are merged).

Collection uses `repo.commands.collect` when set, otherwise the test command's interpreter with `-m pytest --collect-only -q`. A failed collection exits 2 even if it printed some ids. A missing qualified link fails `--check` (exit 1): a unique same-name candidate is a possible move, not proof. Ambiguous candidates are listed for manual review. Bare names resolve only when unique; parameter variants remain distinct.

Suggestions require name overlap with the title or rule. The score is weighted overlap, not a probability. Reference paths, modules, symbols and already linked modules break ties; each suggestion explains its matches. `--apply` skips behaviours with unresolved links or ties across the `--top` cutoff. Inspect the candidates and update ambiguous or moved links manually. `--json` retains the flat `unlinked` list and groups the same ids in `unlinked_by_module`.

When a test is also cited in `refs` as evidence, a rename breaks two things: `spec_lint.py` fails on the `symbol` and `spec_link.py --check` fails on the node id. Fix both — the lint error is not noise, it is the citation rotting.

## Making tests reportable

`spec_verify.py` needs JUnit XML, not console text. Put the reporter in `repo.commands.test` so one command both runs the suite and writes the report.

| stack | fragment |
|---|---|
| pytest | `--junitxml=reports/junit.xml` |
| vitest | `--reporter=junit --outputFile=reports/junit.xml` |
| jest | `--reporters=default --reporters=jest-junit` (output via `JEST_JUNIT_OUTPUT_*`) |
| Go | `gotestsum --junitfile reports/junit.xml -- ./...` |

TRX (dotnet), TAP and plain console output are not JUnit: convert them (`trx2junit`, `tap-junit`) and point `repo.commands.junit` at the result. A missing report is a setup error — the verifier exits 2 and says so; it never reports a green run.

Verification requires every declared id, including class and parameter names. A same-named test in another module cannot satisfy a qualified link. A bare name must resolve to a single JUnit identity. With `link_style: name`, matching tokens supplement explicit links but never replace missing ones.

A failure takes precedence over incomplete evidence. Otherwise an absent, ambiguous or skipped test makes the behaviour `missing`; no links and no matching tokens means `untested`. Both block a passing verdict. The result row lists missing and skipped ids separately. Even an unmapped failure fails the suite without changing unrelated behaviour results.

## Parser subset

The scripts parse a documented YAML subset with their own stdlib parser, so a machine with no PyYAML still works. The grammar, its two quoting rules (`: ` and a leading `-`, `?` or `#` must be quoted; never use `on`/`yes`/`no`/`off` as keys) and the PyYAML round-trip check live in the module docstring of `scripts/spec_model.py`. The shape of `results.json` lives in `scripts/spec_verify.py`. One source each, next to the code that implements it.
