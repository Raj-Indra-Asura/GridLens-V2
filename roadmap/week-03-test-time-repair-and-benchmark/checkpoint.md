# Week 3 Checkpoint: Test-Time Repair Loop & 40-Case Benchmark

## Conceptual Self-Check Quiz

1. **Why can an unverified AI plan appear to beat the LP Oracle on cost?**
   <details><summary>Answer</summary>
   Because it violates physics (e.g., discharging below 0% SoC or exceeding inverter limits), effectively conjuring free electricity. Only *valid* plans can be fairly compared to the Oracle.
   </details>
2. **What are the 4 stress categories in `evaluation/stress_cases.json`?**
   <details><summary>Answer</summary>
   Cloud Shocks (using real Open-Meteo ERA5 solar data), Tariff Arbitrage Spikes, Boundary Edge Cases (0%/100% SoC, no-export, tight power limits), and Multi-Objective Cost-vs-Carbon Conflicts.
   </details>
3. **What happens if a model still returns invalid physics after all `max_retries=3` rounds?**
   <details><summary>Answer</summary>
   When `fallback_to_greedy=True`, `generate_verified_plan()` returns the deterministic symmetric greedy schedule and sets `used_fallback=True`. This is a safe result, but it does not count as the model repairing its own answer.
   </details>
4. **For the four-case table in the learning notes, what are raw violation rate, final violation rate, repair recovery, fallback rate, and mean regret?**
   <details><summary>Answer</summary>
   $50\%$, $25\%$, $50\%$, $0\%$, and $13.33\%$, respectively.
   </details>

---

## Measured 40-Case Benchmark Results (`docs/benchmark_results.md`)

| Provider | Raw Violation Rate | Verified Violation Rate | Repair Recovery (no fallback) | Fallback Rate | Mean Greedy Cost | Mean Verified Cost | Mean LP Oracle Cost | Mean Verified Regret |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `offline-sim-70b` | 97.5% | **0.0%** | 43.6% | 55.0% | $313.83 | $309.66 | $285.92 | 8.98% |
| `offline-sim-8b` | 97.5% | **0.0%** | 43.6% | 55.0% | $313.83 | $309.66 | $285.92 | 8.98% |

These are deterministic simulator results, not results from an actual hosted LLM. A real-provider run is optional and can produce different metrics.

## Automated Gate Verification

- [ ] `python -m pytest -q tests/test_verified_planner.py` — currently **5 tests**.
- [ ] `python -m pytest -q tests/test_roadmap_exercises.py -k week3` — reproduce the hand-calculated metrics.
- [ ] Inspect all 4 figures in `docs/figures/`:
  - `fig1_energy_balance_residuals.png` (flat at `0.00 kWh`)
  - `fig2_soc_and_tariff_overlay.png` (clean peak arbitrage)
  - `fig3_hallucination_vs_repair.png` (`97.5% -> 0.0%` violation drop)
  - `fig4_cost_carbon_pareto.png` (convex Pareto frontier dominating Greedy)
