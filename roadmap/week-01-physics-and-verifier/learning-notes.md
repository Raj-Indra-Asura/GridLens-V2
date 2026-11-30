# Week 1 Learning Notes: Battery Basics and Checking a Schedule

> **Start here:** Read Sections 1–4 with pen and paper. You do not need to understand every formula on your first read. Then run `python -m pytest -q tests/test_roadmap_exercises.py -k week1`. You should see `1 passed`. For setup, read [Week 0](../week-00-orientation.md). The code in this checkout is the finished reference; you will learn by reading it and doing the exercises.

---

## 1. The big idea

Imagine a small electricity system like a water system:

- The **building** uses electricity, like a tap uses water. Its usage is called **demand**.
- **Solar panels** supply electricity, like rain filling a pipe.
- The **battery** stores electricity, like a tank stores water. Its **capacity** is the most it can hold.
- The **inverter** connects the battery to the rest of the system. Like a pump, it limits how fast energy can move in or out.
- Some energy is lost when the battery charges and discharges, like water leaking from a pipe.
- The **grid** is the outside electricity supply. The building can buy energy from it (**import**) or, if allowed, send extra energy to it (**export**). Extra solar that cannot be used or sold is **curtailed**, or discarded.

A **schedule** says how much to charge or discharge in each hour. A language model (an AI that generates text) can suggest a schedule, but it can make mistakes. For example, it might ask an empty battery to supply energy.

The **verifier** in `engine/verifier.py` checks a schedule hour by hour. It reports problems such as `soc_underflow` (not enough stored energy), `soc_overflow` (too much stored energy), `discharge_power_limit` (discharging too fast), and `simultaneous_charge_discharge` (doing both in one hour). **Deterministic** means the same inputs follow the same checking rules. The calculations use ordinary floating-point numbers and a small tolerance, not exact arithmetic.

---

## 2. What to look at in the code

Start with `domain/models.py` for the data shapes and `engine/verifier.py` for the checks. Later, compare `engine/scenario_engine.py` with the verifier. The old `GridLens-main` starter is not in this checkout, so the following history is background, not a local before-and-after exercise.

### Earlier issue 1: Energy loss was only counted while charging
An earlier version counted loss while charging, but not while discharging:
```python
charge_efficiency = math.sqrt(request.battery_round_trip_efficiency)
...
# Discharge branch (net > 0):
soc_kwh -= battery_discharge_kwh            # <-- ZERO discharge loss!
...
# Charge branch (net <= 0):
stored_kwh = battery_charge_kwh * charge_efficiency
soc_kwh += stored_kwh
```
**Why it matters:** A round-trip efficiency of `0.90` means you get back 90% of the energy you put in over a full charge and discharge. With 100 kWh in, that should be 90 kWh out. The old calculation stored about 94.87 kWh and then returned all 94.87 kWh, counting too little loss.

The verifier and the Week 2 solver split the loss between charging and discharging: each uses `sqrt(0.90)`, or about `0.94868`. The older simulation still defaults to `symmetric_efficiency=False` for compatibility with existing results. Set it to `True` when you need the same efficiency rule as the verifier.

### Earlier issue 2: Only one simple schedule was available
The earlier `run_scenario(request)` made an hour-by-hour decision without looking ahead. This is called a **greedy** schedule:
- If `demand > solar`, discharge as much as possible immediately.
- If `solar > demand`, charge as much as possible immediately.

There was no way to check a different schedule. The current code has models named `DispatchPlan`, `HourlyAction`, `PhysicsViolation`, and `VerificationResult`, plus `verify_dispatch_plan()` to check a plan supplied by a person or program.

The current implementation is the answer key: follow `verify_dispatch_plan()` in `engine/verifier.py`, then run the Week 1 exercise test. The complete physics contract is in `docs/verifier_spec.md`.

---

## 3. The rules, step by step

### 3.1 Power ($\text{kW}$) vs. Energy ($\text{kWh}$)
- **Power ($P$)** is how fast energy moves, measured in **kilowatts (kW)**. Think of the speed of water through a pipe.
- **Energy ($E$)** is how much moves over time, measured in **kilowatt-hours (kWh)**. Think of the amount of water.
- For a constant rate, energy = power × time. GridLens uses one-hour steps. A 50 kW inverter can therefore move at most:
  $$E_{\text{step,max}} = P_{\max} \cdot \Delta t = 50\text{ kW} \times 1\text{ h} = 50\text{ kWh per hour}.$$

### 3.2 What the symbols mean
The **AC bus** is the shared electrical connection between the building, solar panels, battery, and grid. The letter $t$ is an hour number, starting at 0. $H$ is the number of hours. The amounts below cannot be negative:
- $C_t \ge 0$: energy taken from the shared connection to charge the battery during hour $t$ (kWh).
- $D_t \ge 0$: energy the battery delivers to the shared connection during hour $t$ (kWh).
- $\text{SoC}_t \ge 0$: energy inside the battery at the **start** of hour $t$ (kWh). The starting amount is $\text{SoC}_0 = f_{\text{init}} \cdot E_{\max}$; $f_{\text{init}}$ is the starting fraction, such as `0.5` for half full. After hour $t$, the amount is $\text{SoC}_{t+1}$. Week 2 uses a different indexing convention and names the *end* of hour 0 `SoC0`.

### 3.3 The five rules the schedule must follow

Here $\eta_{\text{rt}}$ (read “eta”) is round-trip efficiency, $E_{\max}$ is capacity in kWh, and $P_{\max}$ is the inverter limit in kW. $f_{\min}$ is the fraction of capacity to keep in reserve: `0.1` means keep at least 10%. An **invariant** is simply a rule that must stay true.

#### Rule 1 — Energy in must equal energy out
For each hour, the total entering the shared connection must match the total leaving it:
$$\underbrace{\text{Solar}_t + G^{\text{imp}}_t + D_t}_{\text{Sources entering bus (kWh)}} = \underbrace{\text{Demand}_t + C_t + G^{\text{exp}}_t + \text{Curt}_t}_{\text{Sinks leaving bus (kWh)}}$$
Here $G^{\text{imp}}$ is grid import, $G^{\text{exp}}$ is grid export, and $\text{Curt}$ is discarded solar. GridLens estimates solar energy as:
$$\text{Solar}_t = \text{solar\_potential}_t \left[\tfrac{\text{kWh}}{\text{kW}_p}\right] \times \text{solar\_capacity\_kwp}\;[\text{kW}_p] \times \text{solar\_derate}\;[-]$$
`solar_potential` describes the sunlight available in that hour, `solar_capacity_kwp` is the panels' rated size, and `solar_derate` reduces the estimate to account for losses.

To find out whether to buy or send energy to the grid, first calculate:
$$\text{net}_t = \text{Demand}_t + C_t - \text{Solar}_t - D_t$$
- If $\text{net}_t > 0$: $G^{\text{imp}}_t = \text{net}_t$, $G^{\text{exp}}_t = 0$, $\text{Curt}_t = 0$.
- If $\text{net}_t \le 0$: $G^{\text{imp}}_t = 0$, and the surplus $S_t = -\text{net}_t$ goes to $G^{\text{exp}}_t$ (if `allow_export=True`) or $\text{Curt}_t$ (if `allow_export=False`).

The **residual** is the difference between energy in and energy out:
$$r_t = (\text{Solar}_t + G^{\text{imp}}_t + D_t) - (\text{Demand}_t + C_t + G^{\text{exp}}_t + \text{Curt}_t)$$
It should be zero. The code allows a tiny difference of $10^{-6}$ kWh (0.000001 kWh) because computers round decimal numbers.

#### Rule 2 — Count energy lost in both directions
Use the same one-way efficiency for charging and discharging:
$$\eta_c = \eta_d = \sqrt{\eta_{\text{rt}}}$$
- **Charging $C_t$ kWh from the bus** adds $\eta_c C_t$ kWh inside the battery and loses $L^{\text{chg}}_t = (1 - \eta_c) C_t$ kWh as heat.
- **Discharging $D_t$ kWh to the bus** removes $D_t / \eta_d$ kWh from the battery and loses $L^{\text{dis}}_t = D_t \left(\frac{1}{\eta_d} - 1\right)$ kWh as heat.
- **State of charge (SoC)** means the amount stored in the battery. To find the next amount:
  $$\text{SoC}_{t+1} = \text{SoC}_t + \eta_c C_t - \frac{D_t}{\eta_d}$$
- **Full-cycle check:** Start empty, put in $C$ kWh, then take out everything stored. The delivered amount is:
  $$D = \eta_d \eta_c C = \sqrt{\eta_{\text{rt}}} \cdot \sqrt{\eta_{\text{rt}}} \cdot C = \eta_{\text{rt}} C.$$
  For $\eta_{\text{rt}} = 0.90$ and $C = 40\text{ kWh}$, you recover **exactly $36.0\text{ kWh}$** and lose **exactly $4.0\text{ kWh}$** ($2.053\text{ kWh}$ on charge + $1.947\text{ kWh}$ on discharge).

#### Rule 3 — Keep stored energy within its limits
At every hour $t$:
$$f_{\min} E_{\max} - 10^{-6} \le \text{SoC}_{t+1} \le E_{\max} + 10^{-6}$$
- **Maximum energy to deliver** without going below the reserve (when the current amount is already at or above the reserve):
  $$D_{\max}(\text{SoC}_t) = (\text{SoC}_t - f_{\min} E_{\max}) \cdot \eta_d$$
- **Maximum energy to take in for charging** without going over capacity:
  $$C_{\max}(\text{SoC}_t) = \frac{E_{\max} - \text{SoC}_t}{\eta_c}$$

#### Rule 4 — Stay within the inverter limit and use one direction at a time
At every hour $t$:
$$0 \le C_t \le P_{\max}, \qquad 0 \le D_t \le P_{\max}, \qquad \min(C_t, D_t) \le 10^{-6}$$
GridLens treats the inverter as working in one direction during each hour: it must not charge and discharge at the same time.

#### Rule 5 — Follow the export rule and count cost and emissions
- If `allow_export=False`, then $G^{\text{exp}}_t = 0$ and all unstored surplus is recorded as $\text{Curt}_t \ge 0$.
- A **tariff** is the price of electricity. **Carbon intensity** (`CI`) is the grams of emissions per kWh bought from the grid. Hourly cost and emissions are:
  $$\text{Cost}_t = G^{\text{imp}}_t \cdot r_{\text{tariff}}(h) - G^{\text{exp}}_t \cdot e_{\text{export}}, \qquad \text{Emissions}_t = G^{\text{imp}}_t \cdot \frac{\text{CI}_t\;[\text{g/kWh}]}{1000}$$

---

## 4. Try a three-hour example

Use these starting values. A square root is a number that gives the original number when multiplied by itself. For example, $\sqrt{0.90}$ is about 0.948683.
- Battery: $E_{\max} = 100\text{ kWh}$, $P_{\max} = 50\text{ kW}$, $\eta_{\text{rt}} = 0.90 \implies \eta_c = \eta_d = \sqrt{0.90} = 0.948683$.
- Initial SoC: $f_{\text{init}} = 0.50 \implies \text{SoC}_0 = 50.0\text{ kWh}$, reserve floor $f_{\min} = 0.0$.
- Tariff: flat $\$0.18/\text{kWh}$ import, $\$0.06/\text{kWh}$ export credit (`allow_export=True`), Carbon intensity $= 400\text{ g/kWh}$.

### Case A — A valid schedule

Each row uses the battery amount left by the row before it. “Post SoC” means the amount in the battery **after** that hour. A negative cost means money earned from export. Values shown are rounded.

**First, track the battery:**

| Hour | Demand (kWh) | Solar (kWh) | Charge (kWh) | Discharge (kWh) | Change inside battery (kWh) | SoC after hour (kWh) |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 0 | 60.0 | 0.0 | 40.0 | 0.0 | $+40 \times 0.94868 = +37.95$ | $87.95$ |
| 1 | 50.0 | 80.0 | 10.0 | 0.0 | $+10 \times 0.94868 = +9.49$ | $97.43$ |
| 2 | 90.0 | 10.0 | 0.0 | 45.0 | $-45 / 0.94868 = -47.43$ | $50.00$ |

**Then, track the grid and costs for the same hours:**

| Hour | Grid import (kWh) | Grid export (kWh) | Heat loss (kWh) | Cost ($) |
| :---: | :---: | :---: | :---: | :---: |
| 0 | 100.0 | 0.0 | 2.05 | 18.00 |
| 1 | 0.0 | 20.0 | 0.51 | -1.20 |
| 2 | 35.0 | 0.0 | 2.43 | 6.30 |

**Check hour 2 yourself:**
1. Energy in: solar 10 + grid import 35 + battery discharge 45 = 90 kWh.
2. Energy out: building demand 90 + charge 0 + export 0 + discarded solar 0 = 90 kWh.
3. Difference: 90 − 90 = 0, so the energy balance passes.
4. Across all three hours, we charged 50 kWh and discharged 45 kWh. We finish with the same battery energy we started with. The ratio is 45 / 50 = 0.90; about 5 kWh was lost as heat.

**Code check:** `tests/test_roadmap_exercises.py::test_week1_hand_worked_schedule_matches_learning_notes` checks the post-hour SoC, imports, exports, total losses, and costs against this table.

### Case B — A schedule with mistakes

After recording an out-of-range battery amount, the verifier limits the amount it carries into the next hour to the range 0–100 kWh. This lets it continue checking; it does **not** make the schedule valid.

| Hour $t$ | $C_t$ (kWh) | $D_t$ (kWh) | Exact Verifier Diagnosis | Rule Tag(s) |
| :---: | :---: | :---: | :--- | :--- |
| 0 | 20.0 | 15.0 | Both $C_0 > 0$ and $D_0 > 0$ in the same hour | `simultaneous_charge_discharge` |
| 1 | 60.0 | 0.0 | $60 > P_{\max}(50)$, and $\text{SoC}$ jumps to $110.1 > 100$ | `charge_power_limit`, `soc_overflow` |
| 2 | 0.0 | 110.0 | $110 > P_{\max}(50)$, and internal draw $115.95$ drops $\text{SoC}$ to $-15.95 < 0$ | `discharge_power_limit`, `soc_underflow` |

---

## 5. Python ideas you will see

1. **Models:** Pydantic is a Python library that checks data. In `domain/models.py`, `Field(ge=..., le=...)` gives allowed minimums and maximums. `model_copy(update={...})` makes a copy with selected values changed.
2. **Problem reports:** A `PhysicsViolation` records the hour, rule, allowed limit, actual value, and message. This tells a person or repair program what went wrong instead of only saying “invalid.”
3. **Keep checking:** After recording an empty or overfull battery, the verifier limits the stored amount to the battery's physical range for later calculations. It still reports the error. A wrong number of actions is handled separately: the verifier returns early with `horizon_length_mismatch`.
4. **Rounding tolerance:** Computers can represent a value very close to zero as, for example, `-1.77e-15`. `_EPS = 1e-6` gives comparisons a tiny margin so rounding alone does not trigger an error.

---

## 6. Common mistakes

1. **Multiplying instead of dividing by $\eta_d$ on discharge:** Writing `next_soc = soc - d * eta` instead of `soc - d / eta` makes a leaky battery *create* free internal energy! Remember: to deliver 10 kWh *outside* the inverter, you must pull *more* than 10 kWh ($10 / \sqrt{0.90} = 10.54\text{ kWh}$) from *inside* the battery.
2. **Adding battery loss again in the bus equation:** Charge already includes the energy lost while charging. Discharge is the energy delivered after loss. Adding loss to that same balance would count it twice.
3. **Missing or out-of-order hours:** A 24-hour plan needs 24 actions numbered 0 through 23. Check `horizon_length_mismatch` and `hour_index_sequence`.
4. **Changing the old default by accident:** `ScenarioRequest` keeps `symmetric_efficiency=False` for the older simulation. Existing tests help catch changes to this behavior.

---

## 7. Glossary & Quick Reference Card

| Term | Plain-English Definition |
| :--- | :--- |
| **AC bus** | The shared electrical connection between parts of the system. |
| **Power (kW)** | How fast energy moves. |
| **Energy (kWh)** | How much energy is stored or moved. |
| **State of charge (SoC)** | The energy currently inside the battery. |
| **Round-trip efficiency** | The fraction of energy returned after charging and discharging. |
| **Curtailment** | Extra solar energy that is discarded. |
| **Invariant** | A rule that must stay true. |
| **Violation** | A report describing a broken rule. |

**Next:** Try the Week 1 tasks in the [practice workbook](../practice-workbook.md), follow the [implementation guide](implementation-guide.md), and check your understanding with the [checkpoint](checkpoint.md). Then move to [Week 2](../week-02-lp-oracle-and-live-solar/learning-notes.md).
