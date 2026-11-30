# GridLens Learning Roadmap

This curriculum is a code-along for learning the finished GridLens project.
Read [Week 0: Orientation](week-00-orientation.md) before starting: this Git
checkout contains the completed implementation, not the historical starter
repository or per-week commits. Each implementation guide points to the
reference code; the runnable exercises in `tests/test_roadmap_exercises.py`
provide work you can do incrementally and verify.

Use the [Practice Workbook](practice-workbook.md) for a task-by-task sequence
that tells you what to calculate or connect before checking the answer code.

## Syllabus

| Week | Theme | Reference files | Runnable proof |
| :---: | :--- | :--- | :--- |
| **0** | Setup, architecture, Git workflow, and debugging | `domain/`, `engine/`, `app/`, `llm/`, `mcp_server.py`, `ui/` | Full suite runs locally |
| **1** | [Battery basics and schedule checking](week-01-physics-and-verifier/learning-notes.md) | `domain/models.py`, `engine/verifier.py`, `docs/verifier_spec.md` | Three-hour schedule matches the verifier math |
| **2** | [Better schedules and solar data](week-02-lp-oracle-and-live-solar/learning-notes.md) | `engine/oracle.py`, `integrations/weather.py`, `data/real/` | Two-hour LP solves to `$13.60` operating cost |
| **3** | [Check, fix, and compare AI schedules](week-03-test-time-repair-and-benchmark/learning-notes.md) | `llm/verified_planner.py`, `evaluation/` | Four-case metrics reproduce by hand |
| **4** | [Connect GridLens to an AI app](week-04-mcp-protocol-ui-and-portfolio/learning-notes.md) | `mcp_server.py`, `app/main.py`, `ui/gradio_app.py` | MCP tools and API endpoints pass tests |

## Learning-notes standard

Each week's `learning-notes.md` is structured around seven sections:

1. The big idea in plain language.
2. Where to look in the reference code.
3. Step-by-step concepts and, where needed, equations with units.
4. A worked example or connection walkthrough.
5. Python ideas used that week.
6. Common mistakes.
7. A short glossary and links to the next tasks.

Read the hand-worked examples before the corresponding executable exercises.
The guides describe how the completed source works; they do not contain a
reproducible series of patches from `GridLens-main`.

## Suggested study rhythm

1. **Paper first:** work the numerical example without running code.
2. **Trace:** follow each input through the listed reference files.
3. **Implement:** reproduce the calculation in a scratch module or complete
   the week's exercise yourself before consulting the test.
4. **Verify:** run the focused test, then `python -m pytest -q`. Diagnostic
   figures are a Week 3 activity; earlier weeks do not depend on them.
5. **Reflect:** answer the checkpoint questions from memory and use the provided
   answers to check your reasoning.

Create personal branches with `git switch -c learning/week-01` and continue
from your previous learner branch each week. These are learner branches; this
repository does not publish week-by-week solution tags.

## Prerequisites and measured project status

- Python 3.11 or newer; see [Week 0](week-00-orientation.md) for virtual
  environment setup and debugging.
- Basic Python functions, lists, dictionaries, and command-line use.
- No electrical-engineering, optimization, or MCP background is assumed; the
  notes introduce the concepts needed for their examples.
- `python -m pytest -q` currently passes **154 tests**.
- `python -m ruff check .` currently reports **All checks passed!** If it
  reports a finding after your exercise, your change introduced it.

## Optional hosted-model evaluation

Week 3's committed benchmark results use deterministic offline simulator
providers. The simulator is useful for repeatable tests, but it is not an
actual language model and its repair logic is deliberately deterministic.
The Week 3 notes include optional commands for running the benchmark with a
configured hosted provider; use those only after reviewing the data-sharing,
rate-limit, and cost notes there.

