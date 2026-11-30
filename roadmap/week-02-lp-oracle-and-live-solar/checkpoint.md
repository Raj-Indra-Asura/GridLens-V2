# Week 2 Checkpoint: Mathematical Oracle (LP) & Live Solar Data

## Conceptual Self-Check Quiz

1. **Why can no AI planner ever achieve a strictly lower cost than the LP Oracle on the same inputs?**
   <details><summary>Answer</summary>
   The microgrid dispatch problem with symmetric linear efficiency is a Linear Program; HiGHS finds a global optimum for the modeled linear constraints.
   </details>
2. **Why do we add a `1e-6 * (C_t + D_t)` tie-breaker to the LP objective?**
   <details><summary>Answer</summary>
   It discourages unnecessary cycling when the main objective is indifferent. It is not a hard mutual-exclusion constraint; the verifier separately checks that invariant.
   </details>
3. **At $35^\circ\text{C}$ ambient temperature and $1000\text{ W/m}^2$ irradiance, what is `solar_potential_kwh_per_kwp`?**
   <details><summary>Answer</summary>
   $10^\circ\text{C}$ above STC ($25^\circ\text{C}$) causes $10 \times 0.4\% = 4\%$ derating, giving $1.0 \times 0.96 = 0.96\text{ kWh/kW}_p$.
   </details>

---

## Automated Gate Verification

- [ ] `python -m pytest -q tests/test_oracle.py tests/test_weather_adapter.py` — currently **13 tests**.
- [ ] `python -m pytest -q tests/test_roadmap_exercises.py -k week2` — inspect the matrix dimensions and reproduce the two-hour LP solution.
- [ ] Reproduce ToU Arbitrage on `campus-microgrid-a` (`time-of-use-a`, 24h, 200 kWh / 50 kW):
  - **Greedy Baseline Cost:** `$311.09`
  - **LP Oracle Cost:** `$274.40` (saves **`$36.69` / `11.8%`** in a single day!)
- [ ] Confirm the four bundled 336-hour Open-Meteo CSVs and their provenance in `data/real/PROVENANCE.md`.

> The diagnostic figure is generated in Week 3 and is optional reference material here; it is not a Week 2 completion gate.
