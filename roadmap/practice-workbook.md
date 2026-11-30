# GridLens Practice Workbook

Use this workbook with the weekly notes. The repository code is the answer key,
so try each task on paper or in a scratch file **before** opening
`roadmap/exercises.py`. Keep scratch work on your `learning/week-NN` branch.

## Week 1 — Replay a Battery Schedule

1. Starting with 50 kWh and $\eta_{\text{rt}}=0.90$, calculate the internal
   SoC change for each `(charge, discharge)` pair: `(40, 0)`, `(10, 0)`,
   `(0, 45)`.
2. For each hour, calculate the bus net `demand + charge - solar - discharge`.
   Positive means import; negative means export in this example.
3. Calculate heat loss and hourly cost. Check that the final SoC equals the
   initial SoC and total loss is 5 kWh.
4. Open `roadmap/exercises.py` and compare the formula, units, and rounding
   against your own calculation. Run:

   ```bash
   python -m pytest -q tests/test_roadmap_exercises.py -k week1
   ```

**Expected checks:** post-hour SoC `[87.95, 97.43, 50.00]` kWh (within
rounding), grid imports `[100, 0, 35]` kWh, and total heat loss `5.00` kWh.

## Week 2 — Assemble and Solve a Tiny LP

Use variable order `[C0, D0, import0, export0, curtail0, SoC0, C1, D1,
import1, export1, curtail1, SoC1]`.

1. Write four equations: one bus balance and one SoC transition per hour.
2. Convert each equation into a row of `A_eq`; list the right-hand values in
   `b_eq`. Do not skip zero coefficients.
3. Set the import-price coefficients in `c`, then add the small charge/discharge
   tie-breaker. Write each variable's lower and upper bound.
4. Predict how much to charge in the cheap hour and discharge in the peak hour.
5. Compare your arrays with `week2_two_hour_lp_inputs()` and run:

   ```bash
   python -m pytest -q tests/test_roadmap_exercises.py -k week2
   ```

**Expected checks:** `A_eq.shape == (4, 12)`, `b_eq == [50, 0, 50, 0]`,
and the solver's operating cost is approximately `$13.60` (the objective also
includes a `$0.000095` cycling tie-breaker).

## Week 3 — Calculate the Benchmark Metrics

Use the four cases in Week 3's learning notes. A case is a violation if its
plan is invalid; recovery only counts an initially invalid case that becomes
valid without using fallback.

1. Count raw and final invalid cases and convert each count to a percentage.
2. Count recovered invalid cases; divide by initially invalid cases.
3. Calculate regret for each valid final plan and average those percentages.
4. Count fallback cases separately. A fallback can make the final schedule
   valid, but it does not mean the model repaired its own output.
5. Compare your arithmetic with `week3_metric_example()` and run:

   ```bash
   python -m pytest -q tests/test_roadmap_exercises.py -k week3
   ```

**Expected checks:** raw violation `50%`, final violation `25%`, repair
recovery `50%`, fallback `0%`, and mean valid-plan regret `13.33%`.

## Week 4 — Connect and Inspect the MCP Server

1. Follow `mcp_server.py::verify_dispatch_plan` into
   `engine/verifier.py::verify_dispatch_plan`. Identify which layer owns the
   physics and which layer only converts tool input/output.
2. Add the `.vscode/mcp.json` configuration from the Week 4 notes, start the
   server from VS Code, and list its five tools.
3. Call `simulate_scenario` for a 2-hour horizon and confirm two records are
   returned. Then call `solve_optimal_schedule` for the same horizon.
4. In the Inspector or a protocol response, find the wire key `inputSchema`.
   Compare it with the Python SDK attribute `input_schema`.
5. Run the same stdio discovery and call check locally:

   ```bash
   python -m pytest -q tests/test_mcp_server.py
   ```

If you cannot install a host or Node.js, the stdio integration test still
checks the real server process, JSON-RPC handshake, tool schema, and invocation.

