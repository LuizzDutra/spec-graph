# Spec Graph

Spec Graph turns a feature's rules into a local, interactive HTML graph. Reviewers can click a transition to see what triggers it, which outcomes to expect and which tests cover them. The source is a small YAML file that lives alongside the code.

For example, a customer can cancel an order before it ships. **What happens if the order has already shipped?** A graph makes the missing case easy to spot. Add the rule and its scenario to the YAML, then render again.

![Spec Graph showing the file-tracking lifecycle graph with the Workspace only state selected and its behaviour inspector open](assets/graph.webp)

## Use it in your project

**With a coding agent:** install the entire `spec-graph/` directory in a skills location your agent reads. The [agent instructions](SKILL.md) describe the review and implementation workflow. In Pi, for example, try:

```text
/skill:spec-graph Draft a spec for order cancellation. Check the existing
order states, show me the graph and wait for approval before changing code.
```

**Without an agent:** use Python 3.9+ and the standard library. No Python packages, web server or build step are needed to render the graph. Your project's own test dependencies are needed to run its tests.

Clone this repository once outside your project. Run the remaining commands from the **project root**, not the spec-graph checkout. These examples use Bash or Git Bash:

```bash
git clone https://github.com/LuizzDutra/spec-graph.git "$HOME/spec-graph"
```

If you already have a checkout, point `SKILL` at its directory instead. The `specg` shortcut lasts for the current shell session.

```bash
SKILL="$HOME/spec-graph"
specg() { python "$SKILL/scripts/specg.py" "$@"; }
```

To keep it inside another repository, such as a skills collection, add it as a submodule instead:

```bash
git submodule add https://github.com/LuizzDutra/spec-graph.git spec-graph
```

## Render your first graph

```bash
specg new order-cancellation
```

This creates `.specs/order-cancellation/spec.yaml`. The scaffold contains sample paths and rules. **Replace its contents** with this self-contained example so you can render it without creating any application files:

```yaml
spec: order-cancellation
title: Order cancellation
version: 1
status: proposed
tier: machine
objective: Customers can cancel an order before it ships.

machine:
  initial: pending
  states:
    - id: pending
      name: Pending
    - id: cancelled
      name: Cancelled
  transitions:
    - id: T-1
      from: pending
      to: cancelled
      event: cancel

behaviours:
  - id: BEH-001
    title: Cancel a pending order
    rule: "WHEN a customer cancels a pending order THE SYSTEM SHALL mark it cancelled."
    status: proposed
    transition: T-1
    scenarios:
      - id: SC-001
        given: ["a pending order"]
        when: "the customer cancels it"
        then: ["the order status is cancelled"]
    tests: []
```

```bash
specg preview
```

`preview` runs lint, review and graph generation in one process. It prints the review fingerprint and ends with a `file:///` URL. Open that URL in your browser. Look for **Pending → Cancelled**, then select the transition to inspect the rule and scenario. `tests: []` means there's no test evidence yet. `specg lint --json` lists uncovered behaviours, transitions and flow steps in `stats.coverage`. These counts describe links, not passing tests. Lint warnings flag possible contradictions for review without changing the YAML.

The CLI finds a single spec automatically. If your project has several, pass the path after the command:

```bash
specg preview .specs/order-cancellation/spec.yaml
```

Use `--base previous.yaml` to compare requirements against a specific version instead of the latest snapshot. This changes the review report, not graph highlighting. Deltas use their sibling `spec.yaml` and write their own HTML. Refactor plans display saved checks without running them. Neither accepts `--base`.

`specg preview --json` returns one object with `ok`, `lint`, `review` (null for refactor plans) and `render`. Read the graph URL from `render.uri`. Exit **0** means the preview passed, not that anyone approved the spec or ran the tests. Exit **1** means the graph was written but lint or review found a problem. Exit **2** indicates a setup error; check stderr rather than relying on an old graph. `lint`, `review` and `render` remain available separately.

## From review to passing tests

1. **Review the proposal.** Resolve open questions, such as the shipped-order case, in the YAML. Run `specg preview` again. After the human approves that version, set top-level `status: approved` and copy the reviewed fingerprint into `approval: sha256-…`. In the same edit change only `proposed` behaviours to `pending` (accepted, not yet built). `specg review` lists their IDs. Keep unchanged pending and implemented behaviours as they are. Older behaviour-level `approved` values remain valid. The command never approves or edits the file.
2. **Plan one behaviour at a time.** Run `specg plan`, then `specg next --brief` and `specg start S-1` for the first step.
3. **Link a real test.** Write a failing test, add its ID to the behaviour's `tests` list and implement the rule. Set the behaviour's status to `implemented`. That label alone does not prove the test passed.
4. **Verify and close.** Run `specg verify` to map JUnit XML results back to the graph. `specg done S-1` requires an implemented behaviour with passing test evidence. During development, `verify` can exit 1 because later behaviours are still untested. For final verification, the suite and every behaviour must pass; skipped or absent linked tests count as missing evidence.

For example, in a pytest project, add this **top-level** block to `spec.yaml` before planning:

```yaml
repo:
  commands:
    test: "python -m pytest -q --junitxml=reports/junit.xml"
    junit: reports/junit.xml
```

Use `specg review --base previous.yaml` to see which behaviours, dependent steps, tests and references an amendment affects. By default it compares against the last snapshot. `specg review .specs/order-lifecycle/delta-cancel.yaml --json` previews a delta fold without writing it. See [the format guide](references/format.md) for base fingerprints and conflicts.

`specg link` groups unlinked tests by module and explains each suggestion. Preview changes with `specg link --apply` before adding `--yes`. Resolve tied candidates and stale links manually. `specg link --check` fails on moved paths even when a likely replacement exists.

Use `specg status` to check for stale plans or evidence. Rebuild a stale plan with `specg plan`; rerun `specg verify` when test links change. A regression reopens the affected step and prevents its dependents from closing.

Under `BEH-001`, replace `tests: []` with the actual test ID, for example `tests: ["tests/test_orders.py::test_cancel_pending_order"]`. Review the configured command before running it. If CI already produced a report, use `specg verify --no-run --junit reports/junit.xml` instead.

## Reviewing and resuming work

Open **Needs review** in the graph to jump to missing evidence, failures, broken references, uncovered transitions or blocked work. The inspector explains each behaviour’s evidence and shows before/after fields when you render with `--diff`. Select **Copy link** to return directly to a behaviour, scenario or step. These are local file links; a teammate needs access to the same HTML path.

```sh
specg status --all --json               # one record per spec or delta; no test runs
specg view --json                       # inspect the graph payload in a script
specg archive --note "as built" --json  # record the decision and evidence summary
specg list                              # find the snapshot id
specg restore <id> --preview            # see impact without changing any files
```

When more than one spec exists, pass its path after the command, e.g. `specg restore .specs/orders/spec.yaml <id> --preview`. A real restore backs up the current YAML first. Review the restored contract and run verification again before relying on the graph.

## What belongs in Git?

Commit `.specs/<capability>/spec.yaml` and the `history/` snapshots created by `specg archive --note "as built"`. Edit the YAML, never the generated HTML. Add these patterns to your project's `.gitignore`:

```gitignore
.specs/**/graph.html
.specs/**/plan.json
.specs/**/results.json
.specs/**/checks.json
.specs/**/delta-*.html
.specs/**/delta-*.plan.json
.specs/**/delta-*.results.json
```

## Further reading

- [YAML format](references/format.md) — behaviour-only specs, state machines, flows and test IDs.
- [Workflows](references/workflows.md) — adopt existing tests or propose changes to shipped behaviour.
- [Templates](templates/) — full examples, delta specs and refactor plans.
- [Command reference](SKILL.md#commands-stdlib-only-python-39) — status, terminal views, verification and history.
