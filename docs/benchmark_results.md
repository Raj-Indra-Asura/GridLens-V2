# GridLens 40-Case Adversarial Stress Benchmark Results

- **Total Cases:** 40 (10 Cloud Shocks with real Open-Meteo irradiance, 10 Tariff Arbitrage Spikes, 10 Boundary Edge Cases, 10 Multi-Objective Conflicts)
- **Generated At:** `2026-11-30T03:24:06.287364+00:00`

## Summary Table (Offline Simulator vs. Verified Pipeline vs. LP Oracle)

| Planner / Provider | Raw Violation Rate | Verified Violation Rate | Repair Recovery (no fallback) | Fallback Rate | Mean Greedy Cost | Mean Verified Cost | Mean LP Oracle Cost | Mean Verified Regret |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `offline-sim-70b` | 97.5% | **0.0%** | 43.6% | 55.0% | $313.83 | $309.66 | $285.92 | 8.98% |
| `offline-sim-8b` | 97.5% | **0.0%** | 43.6% | 55.0% | $313.83 | $309.66 | $285.92 | 8.98% |
