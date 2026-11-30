# Week 0: Set Up, Navigate, and Learn from the Reference Project

## What this repository is (and is not)

This checkout contains the **finished GridLens implementation**. Its Git history
does not contain the earlier `GridLens-main` starter or one commit per roadmap
week. Therefore, the weekly implementation guides are explanations of the
finished reference implementation, **not patches that can be applied to a
historical starter**. Do not expect to find a `week-00-baseline` tag here.

The practical route in this repository is a code-along: first learn to run and
trace the existing system, then implement the weekly calculations and small
changes in your own branch, and compare your work with the reference source.
If an instructor supplies a separate starter repository, use its matching
baseline and weekly commits instead; do not combine its patch history with this
reference checkout.

## What the app does

GridLens models an hourly microgrid with solar panels, a building load, a
battery, and a utility connection. The project is organized into layers:

| Layer | Where to look | What it does |
| :--- | :--- | :--- |
| Contracts | `domain/models.py` | Validates requests, schedules, and results |
| Deterministic engine | `engine/` | Simulates, verifies, and optimizes energy schedules |
| Weather adapter | `integrations/weather.py` | Fetches hourly weather/solar data and supports offline tests |
| Language-model boundary | `llm/` | Calls a configured provider; does not own battery physics |
| REST API | `app/main.py` | Exposes engine operations over HTTP |
| MCP adapter | `mcp_server.py` | Exposes tools to MCP-compatible AI hosts |
| Browser UI | `ui/gradio_app.py` | Presents the system in a web interface |
| Tests | `tests/` | Checks contracts, physics, adapters, and end-to-end paths |

Start with `engine/verifier.py`, not the UI. Follow one request from a
`ScenarioRequest` in `domain/models.py` to `verify_dispatch_plan()` and its
`HourlyRecord` results. Then trace the same engine through the API or MCP
adapter. This is the key design boundary: the adapters translate input/output;
the engine owns the deterministic calculations.

## Prerequisites and setup

You need Python 3.11 or newer, a terminal, and basic familiarity with Python
functions, lists, dictionaries, and running commands. No API key is needed for
the offline exercises. Hosted model calls are optional and are covered in Week
3.

From the repository root:

```bash
python --version
python -m venv .venv
```

Activate the environment:

```bash
# macOS / Linux
source .venv/bin/activate

# Windows PowerShell
.venv\Scripts\Activate.ps1
```

Install the declared project dependencies and prove the checkout works:

```bash
python -m pip install -r requirements.txt
python -m pytest -q
```

The project currently has **154 passing tests**. If your environment reports a
different count, use the result from your own checkout and inspect the failing
test output rather than assuming the documentation is newer.

## A safe weekly Git workflow

Keep your work in a personal branch so the reference branch stays untouched:

```bash
git switch -c learning/week-01
git status --short
```

At each week's end, save your work:

```bash
git add roadmap tests
git commit -m "Complete Week 1 learning exercises"
```

For the next week, create a branch from your previous learning branch:

```bash
git switch -c learning/week-02
```

These are learner branches, not published curriculum tags. Avoid merging to
`main` unless you intentionally want to contribute your work. Before editing
any existing application behavior, run the focused tests and check `git diff`.

## How to work through each week

1. Read that week's `learning-notes.md` and write down what each variable means,
   including its unit.
2. Do the small numerical example on paper before looking at its executable
   check in `tests/test_roadmap_exercises.py`.
3. Use the `implementation-guide.md` to inspect the named reference files.
   The complete implementation is present in this checkout; the guide is not
   an applicable patch series.
4. Make one small change or build the same calculation in your own scratch
   module. Add or run a test that would catch a wrong result.
5. Run the focused test, then `python -m pytest -q` before moving on.
6. Answer the checkpoint questions without reading the inline answers first;
   use the answers to check your reasoning afterward.

## Debugging when a test fails

Start with the **first** failure, not the last:

```bash
python -m pytest -q tests/test_roadmap_exercises.py
python -m pytest -q tests/test_verifier.py -x
```

- `ModuleNotFoundError`: activate `.venv` and install `requirements.txt`.
- `AssertionError`: compare units, sign conventions, and expected rounding;
  pytest's `approx` output shows the actual and expected numbers.
- `ValidationError`: inspect the Pydantic field path and the constraints in
  `domain/models.py`.
- A physics violation: read the `rule`, `hour_index`, and expected/actual
  values in `PhysicsViolation`, then trace the SoC transition in
  `engine/verifier.py`.
- A solver failure: inspect `OracleResult.solver_status` and the input bounds
  before changing the objective or constraints.
- A remote-provider failure: first reproduce the same path offline; never put
  an API key in source code, a test fixture, a screenshot, or a commit.

Use `git diff --check` to find whitespace errors and `git status --short` to
confirm which files you changed.

## Verified learning exercises

Use the [Practice Workbook](practice-workbook.md) to work through the weekly
tasks before looking at the solution module. The following checks tie the
notes' arithmetic to executable code:

```bash
python -m pytest -q tests/test_roadmap_exercises.py
```

The tests cover Week 1's three-hour energy table, Week 2's complete two-hour
LP input matrices and HiGHS solution, and Week 3's small set of benchmark
metrics. They are deliberately small enough to inspect line by line.

