# Week 3 Learning Notes: Check, Fix, and Compare AI Schedules

> **Start here:** Finish [Week 2](../week-02-lp-oracle-and-live-solar/learning-notes.md). Work through the four-case example in Section 3, then run `python -m pytest -q tests/test_roadmap_exercises.py -k week3`. You should see `1 passed`. The 40-case results below use a scripted simulator, **not a real language model**. The final result includes fallback plans; it is not the model repair rate.

---

## 1. The big idea

An **LLM** (large language model) is an AI that generates text. It can suggest a battery schedule, but it can make arithmetic mistakes. For example, it might ask a nearly empty battery to deliver more energy than it has.

GridLens treats the answer like a first draft:
1. **Generate:** Ask for a schedule.
2. **Verify:** The Week 1 checker finds broken rules and tells us where they occurred.
3. **Repair:** Send that feedback back to the model and ask it to try again, up to three times by default.
4. **Fallback:** If those attempts fail and fallback is enabled, make a simple greedy schedule instead and check that schedule too. Read the returned `valid` flag; a fallback is not the same as a successful model repair.

Doing extra work to check and improve an answer while the program runs is often called **test-time compute**.

---

## 2. What to look at in the code

The old `GridLens-main` starter is not in this checkout. Use the finished code as your reference:

1. `llm/provider.py` gives local and hosted providers a shared way to request an answer: `provider.complete(...)`. Hosted services may need a key and may charge for use.
2. `llm/verified_planner.py` asks for a plan, checks it, and manages retries and fallback.
3. `evaluation/stress_cases.json` lists 40 test cases; `evaluation/stress_benchmark.py` runs them and summarizes the results. A **benchmark** is a repeatable set of tests used for comparison.

---

## 3. How checking and comparison work

### 3.1 Generate, check, and repair
For each attempt:
1. **Ask:** Send the battery details, hourly data, required rules, and the expected JSON format. JSON is a text format for structured data. On a retry, include the previous format error or up to 12 rule violations.
2. **Read the answer:** `extract_json_payload` looks for JSON inside a Markdown code block, or between the first `{` and last `}`. `DispatchPlan.model_validate(...)` checks the resulting data shape.
3. **Check:** `verify_dispatch_plan(...)` checks the schedule. If it is valid, return it and record details such as retry count and time taken.
4. **Stop:** If every attempt fails and `fallback_to_greedy=True`, create and verify a greedy plan. If fallback is off, return the last result instead. In either case, check `valid` in the result.

Attempt `k=0` is the initial generation; with `max_retries=3`, the maximum is four provider calls (initial attempt plus three retries).

### 3.2 Testing 40 different situations
Testing only easy days can hide problems. The benchmark has four groups of ten cases:

| Category | Count | What it tests | Input |
| :--- | :---: | :--- | :--- |
| **Cloud shocks** | 10 | A sudden drop in solar energy | Historical Open-Meteo weather files, with changes for the test |
| **Price spikes** | 10 | Higher prices at peak times and varying demand | `campus-microgrid-a` and `time-of-use-a` |
| **Limits** | 10 | Empty or full batteries, no export, and small inverters | Different battery and grid settings |
| **Cost versus emissions** | 10 | Times when cheaper electricity and lower emissions may conflict | Increased evening carbon intensity |

### 3.3 What the numbers mean
A **rate** is a count divided by the total, shown as a percentage. Multiply the result by 100:

1. **Violation rate** = invalid cases ÷ all cases × 100. A case is invalid if its schedule breaks a rule. Calculate this rate for the first proposal and again for the final result, which may include fallback.
2. **Repair recovery rate** = initially invalid cases fixed without fallback ÷ all initially invalid cases × 100. A fallback does not count as a model repair.
3. **Fallback rate** = cases using fallback ÷ all cases × 100.
4. **Cost regret** = (plan cost − oracle cost) ÷ absolute oracle cost × 100. Compare a **valid** plan with the Week 2 solver for the same case. “Absolute” means ignore a minus sign, if there is one. `0%` means the costs match. This simple formula requires a nonzero oracle cost.
5. **Cost and emissions comparison:** On a chart, a plan is better on both measures if it has lower cost *and* lower emissions than another plan.

### Compute the Metrics for Four Cases

`1` means valid; `0` means invalid. In this example, A was fixed by a repair and none of the cases used fallback. Recovery only counts initially invalid cases fixed without fallback. Average regret uses only valid final plans.

| Case | Raw valid? | Final valid? | Final plan cost | Oracle cost | Final regret |
| :---: | :---: | :---: | :---: | :---: | :---: |
| A | 0 | 1 | $14 | $10 | $(14-10)/10=40\%$ |
| B | 1 | 1 | $10 | $10 | $0\%$ |
| C | 0 | 0 | — | $20 | excluded |
| D | 1 | 1 | $20 | $20 | $0\%$ |

- Raw violation rate: $2/4=50\%$.
- Final violation rate: $1/4=25\%$.
- Repair recovery: $1/2=50\%$.
- Fallback rate for this four-case example: $0/4=0\%$.
- Mean regret over valid final plans: $(40+0+0)/3=13.33\%$.

The exercise test checks these values. In the 40-case offline run, fallback is enabled and the final plans passed verification. Do not treat an invalid plan as a valid one when comparing cost.

---

## 4. Try one repair by hand

**Scenario:** $E_{\max} = 100\text{ kWh}$, $P_{\max} = 50\text{ kW}$, $\eta_{\text{rt}} = 0.90$ ($\eta_c = \eta_d = 0.9487$). Assume the first 18 actions leave $\text{SoC}_{18}=20.0\text{ kWh}$ immediately before dispatch hour 18, which has a peak tariff ($\$0.32/\text{kWh}$).

- **Attempt 0 (Raw LLM):**
  - Model proposes `{"hour_index": 18, "charge_kwh": 0.0, "discharge_kwh": 45.0}`.
  - Internal energy required: $45.0 / 0.9487 = 47.43\text{ kWh}$.
  - Resulting SoC: $20.0 - 47.43 = -27.43\text{ kWh} < 0$.
  - **The verifier reports:**
    `PhysicsViolation(hour_index=18, rule="soc_underflow", expected_limit=18.9737, actual_value=45.0, message="Hour 18: ... max deliverable 18.97 kWh.")`
- **Attempt 1 (Repair Round 1):**
  - Model receives `expected_limit=18.9737` in its instructions and changes hour 18 to `discharge_kwh: 18.97`.
  - Internal energy drawn: $18.97 / 0.9487 = 19.996\text{ kWh} \implies \text{SoC}_{19} = 0.004\text{ kWh} \ge 0$.
  - **The verifier reports** a valid schedule with no violations, assuming the other hours also pass.
- **Result details:** `raw_violation_count=1`, `final_violation_count=0`, `repair_rounds_used=1`, `used_fallback=False`.

---

## 5. Python ideas and an optional real-provider run

1. **Finding JSON:** `_FENCE_RE` is a regular expression: a pattern used to search text. It looks for a JSON object in a Markdown code block. Extraction or validation can still fail, so the planner handles errors and can retry.
2. **Offline simulator:** `SimulatedLLMPlannerProvider` is scripted code, **not an LLM**. It first makes an intentionally risky plan, then tries to adjust it. Its 97.5% initial violation rate and 0.0% final violation rate show the result for this simulator and pipeline, including fallbacks. They do not measure a real model.
3. **Charts:** `evaluation/plot_diagnostics.py` makes PNG images with Matplotlib and interactive HTML charts with Plotly.

### Optional Real-Provider Run

This step is optional. A **provider** is a service that runs a model. An **API key** is a secret that gives your program access to that service. The benchmark accepts `groq` or `openrouter`, selected by `--providers`.

Before starting Python, securely set the matching environment variable (`GROQ_API_KEY` or `OPENROUTER_API_KEY`) using your operating system's secret manager. Environment variables are values a program reads from its environment. Do not commit keys or put them in command history. `app/config.py` reads those variables but does not automatically load `.env.example`.

You may also choose a model with `GRIDLENS_GROQ_MODEL` or `GRIDLENS_OPENROUTER_MODEL`. The app's default setting, `GRIDLENS_LLM_PROVIDER`, is not needed here because the command selects a provider explicitly.

```bash
# Example when the key is already configured securely in the environment:
python -m evaluation.stress_benchmark --providers groq --output-dir /tmp/gridlens-groq-run
```

This can make up to four calls per case (up to 160 calls total). The service may limit the number of requests or charge money. It receives the benchmark scenario data, so read its data policy first. Results go to the chosen output folder instead of replacing the saved offline benchmark. Real results vary; the offline simulator needs no key and is the recommended starting point.

---

## 6. Common mistakes

1. **Comparing an invalid plan's cost with the oracle:** A plan that uses energy an empty battery does not have can appear cheaper than it really is. Check `valid` before interpreting its cost.
2. **Calling fallback a model repair:** Count plans made by fallback separately from plans fixed by the model.
3. **Putting API keys in tests or source code:** Use a fake provider for tests, as in `tests/test_verified_planner.py`. This also lets tests run without the internet.

---

## 7. Glossary & Quick Reference Card

| Term | Plain-English Definition |
| :--- | :--- |
| **Test-time compute** | Extra work done to check or improve an answer while a program runs. |
| **Physical violation rate** | Percentage of cases whose schedule breaks at least one rule. |
| **Repair Recovery Rate** | Percentage of initially invalid schedules fixed without using deterministic fallback. |
| **Fallback Rate** | Percentage of cases where the deterministic safe plan was used after model retries. |
| **Regret** | How much more a valid plan costs than the solver's result, as a percentage. |
| **Benchmark** | A repeatable set of cases used to compare results. |
| **Fallback** | An alternative plan used when earlier attempts fail; it is checked too. |

**Next:** Try the Week 3 tasks in the [practice workbook](../practice-workbook.md), follow the [implementation guide](implementation-guide.md), and answer the [checkpoint](checkpoint.md). Then move to [Week 4](../week-04-mcp-protocol-ui-and-portfolio/learning-notes.md).
