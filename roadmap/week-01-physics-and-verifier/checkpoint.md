# Week 1 Checkpoint: Physics Audit & Deterministic Verifier

## Conceptual Self-Check Quiz

1. **Why did the original `scenario_engine.py` lose only ~5.13% on a full cycle when `battery_round_trip_efficiency=0.90`?**
   <details><summary>Answer</summary>
   It applied $\sqrt{0.90} \approx 0.9487$ on charge and $1.0$ (zero loss) on discharge, so total efficiency was $0.9487 \times 1.0 = 94.87\%$ instead of $90.0\%$.
   </details>
2. **If a battery has $\eta_{\text{rt}} = 0.81$ and $20\text{ kWh}$ stored internally, what is the maximum bus-side energy it can discharge in one hour (assuming $P_{\max} = 50\text{ kW}$)?**
   <details><summary>Answer</summary>
   $\eta_d = \sqrt{0.81} = 0.90$, so max deliverable bus energy is $20 \times 0.90 = 18.0\text{ kWh}$.
   </details>
3. **Why does `verify_dispatch_plan` return structured `PhysicsViolation` objects instead of raising `ValueError`?**
   <details><summary>Answer</summary>
   Structured objects pinpoint the exact hour, rule, limit, and actual value so an automated LLM repair loop can fix the schedule deterministically.
   </details>

---

## Automated Gate Verification

- [ ] `python -m pytest -q tests/test_verifier.py` — **14 tests** currently cover underflow, overflow, power limits, simultaneous charge/discharge, negative values, horizon mismatch, reserve floor, no-export curtailment, symmetric cycle conservation, and 100 random feasible plans.
- [ ] `python -m pytest -q tests/test_roadmap_exercises.py -k week1` — reproduce the hand-worked schedule.
- [ ] `python -m pytest -q` — run the full suite (currently 154 tests, including the roadmap examples and MCP stdio check).

> The diagnostic figure is generated in Week 3 and is optional reference material here; it is not a Week 1 completion gate.
