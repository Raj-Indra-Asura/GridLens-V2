# Week 2 Learning Notes: Finding a Better Schedule and Using Solar Data

> **Start here:** Finish [Week 1](../week-01-physics-and-verifier/learning-notes.md) first. Read the two-hour example in Section 4, then try the matrix in Section 3. Run `python -m pytest -q tests/test_roadmap_exercises.py -k week2`; you should see `1 passed`. If the symbols feel new, use the explanations below and take them one at a time.

---

## 1. The big idea

Electricity can cost different amounts at different times:
- **3:00 AM:** $\$0.12/\text{kWh}$ (a cheap, or *off-peak*, time)
- **12:00 PM:** $\$0.20/\text{kWh}$ (a middle-price time)
- **6:00 PM:** $\$0.32/\text{kWh}$ (an expensive, or *peak*, time)

A **greedy schedule** decides what to do one hour at a time. In this project it does not buy grid power just to charge the battery. It may use the battery early and have little left when prices rise.

The **solver** looks at all hours together. It uses a method called **linear programming (LP)**: choose numbers that give the lowest cost while following a list of mathematical rules. In GridLens, this solver is also called the **oracle** because its result gives us a useful comparison. It can also put weight on carbon emissions instead of cost.

**Why compare against it?** If a valid plan costs $305 and the solver's cost on the same inputs is $274.40, we can see how much more the plan costs. This comparison is called **regret**. The solver gives the best value for its mathematical model, within numerical tolerance. Its model is a simplified representation, so the result is checked by the Week 1 verifier too.

---

## 2. What to look at in the code

Read `engine/oracle.py` for the solver and `integrations/weather.py` for hourly solar data. The old `GridLens-main` starter is not in this checkout; use the current code as your reference.

1. **Price data:** `data/fixtures/tariffs.json` contains `time-of-use-a`. A *tariff* is a set of prices. Here it changes with the time of day:
   ```json
   "time-of-use-a": {
     "peak_hours": [16, 17, 18, 19, 20, 21],
     "shoulder_hours": [9, 10, 11, 12, 13, 14, 15],
     "off_peak_rate_per_kwh": 0.12,
     "peak_rate_per_kwh": 0.32,
     "shoulder_rate_per_kwh": 0.20,
     "export_credit_per_kwh": 0.08
   }
   ```
   With 90% round-trip efficiency, the cost to deliver 1 kWh stored at the cheap price is `0.12 / 0.90 = $0.1333`. Using it instead of buying at $0.32 saves about $0.1867 per delivered kWh. This buy-low/use-later idea is called **arbitrage**. For the supplied `campus-microgrid-a` example, greedy costs $311.09 and the solver costs $274.40: a saving of $36.69 (11.8%).
2. **Weather data:** `OpenMeteoAdapter` gets hourly sunlight and air temperature. It turns them into an estimated amount of solar energy. Tests can supply fake responses, so they do not need an internet connection.

---

## 3. How the solver works

### 3.1 Linear Programming (LP) From Zero
First, a few words:

- A **variable** is a number the solver can choose, such as how much to charge.
- The **objective** is the number we want to make as small as possible, such as total cost.
- A **constraint** is a rule the chosen numbers must follow. A **bound** is a minimum or maximum.
- **Linear** means the terms are added together and each variable is multiplied by a fixed number. For example, `2*x + y` is linear; `x*y` is not.

The short mathematical version is:

$$\min_{x \in \mathbb{R}^N} \; c^T x \qquad \text{subject to} \qquad A_{\text{eq}} x = b_{\text{eq}}, \qquad \ell_i \le x_i \le u_i \;\;\forall i$$

Read it like this: $x$ is the list of numbers to choose. $c$ is the list of prices or weights for those numbers. $c^T x$ means multiply matching numbers and add the results. $A_{\text{eq}}$ is a table of numbers, and each row gives one equation. $b_{\text{eq}}$ gives the answer each equation must equal. The final part gives each variable's lower and upper limit.

For example, `x + y = 1`, with both numbers at least zero, allows `x=0, y=1` and `x=0.5, y=0.5`. The solver called **HiGHS** searches the allowed choices for the best objective value, allowing for small computer rounding errors. It solves the model, not every detail of a real battery.

### 3.2 The battery solver: six choices for each hour

For each hour $t$, the solver chooses six non-negative numbers. $H$ is the total number of hours:

$$x_t = \big[\; C_t,\;\; D_t,\;\; G^{\text{imp}}_t,\;\; G^{\text{exp}}_t,\;\; \text{Curt}_t,\;\; \text{SoC}_t \;\big]$$

In order, these are charge, discharge, grid import, grid export, discarded solar, and battery energy at the **end** of the hour. For 24 hours there are `6 × 24 = 144` numbers. Note the indexing change from Week 1: here `SoC0` is the end of hour 0; `SoC_init` is the amount before hour 0.

#### Limits for each number
| Variable | Smallest | Largest | What it means |
| :--- | :---: | :---: | :--- |
| $C_t$ | $0$ | $P_{\max}$ | Energy used to charge in one hour |
| $D_t$ | $0$ | $P_{\max}$ | Energy discharged in one hour |
| $G^{\text{imp}}_t$ | $0$ | $+\infty$ | Grid import ($\text{kWh}$) |
| $G^{\text{exp}}_t$ | $0$ | $+\infty$ if `allow_export` else $0$ | Grid export ($\text{kWh}$) |
| $\text{Curt}_t$ | $0$ | $0$ if `allow_export` else $+\infty$ | Discarded extra solar energy ($\text{kWh}$) |
| $\text{SoC}_t$ | $f_{\min} E_{\max}$ | $E_{\max}$ | Energy stored inside the battery ($\text{kWh}$) |

#### Two equations for each hour
The first says energy in equals energy out. The second keeps track of the battery amount, including energy lost during charging and discharging:
1. **Row $2t$ — Energy in equals energy out:**
   $$G^{\text{imp}}_t + D_t - C_t - G^{\text{exp}}_t - \text{Curt}_t = \text{Demand}_t - \text{Solar}_t$$
2. **Row $2t + 1$ — Update the battery amount** ($\eta_c = \eta_d = \sqrt{\eta_{\text{rt}}}$):
   - For $t = 0$: $\quad \text{SoC}_0 - \eta_c C_0 + \frac{1}{\eta_d} D_0 = \text{SoC}_{\text{init}}$
   - For $t \ge 1$: $\quad \text{SoC}_t - \text{SoC}_{t-1} - \eta_c C_t + \frac{1}{\eta_d} D_t = 0$

#### Build the Two-Hour Example's Actual Solver Inputs

This is the same example solved in Section 4. A **matrix** is just a table of numbers. Each row below is one equation; multiply each number in a row by the variable at the top of its column, then add. For example, the first row means `-C0 + D0 + I0 - E0 - K0 = 50`.

Use the variable order `[C0, D0, import0, export0, curtail0, SoC0, C1, D1, import1, export1, curtail1, SoC1]`. `I`, `E`, and `K` stand for import, export, and curtailment. With demand `[50, 50]`, no solar, initial SoC `0`, and $\eta=\sqrt{0.90}$, the four rows are:

```text
              C0  D0  I0  E0  K0 SoC0  C1  D1  I1  E1  K1 SoC1
bus hour 0:   -1  +1  +1  -1  -1   0    0   0   0   0   0   0  = 50
SoC hour 0:  -η  1/η   0   0   0  +1    0   0   0   0   0   0  = 0
bus hour 1:    0   0   0   0   0   0   -1  +1  +1  -1  -1   0  = 50
SoC hour 1:    0   0   0   0   0  -1   -η  1/η  0   0   0  +1  = 0
```

The cost weights, in the same variable order, are `c = [1e-6, 1e-6, .12, -.08, 0, 0, 1e-6, 1e-6, .32, -.08, 0, 0]`. Here `1e-6` means `0.000001`; the negative export price represents money received. Charge and discharge have limits `[0, 50]`; import and export have `[0, infinity]` (no upper limit in this example); curtailment has `[0, 0]`; and SoC has `[0, 50]`. `A_eq` has 4 rows and 12 columns, and `b_eq = [50, 0, 50, 0]`. The solver receives these values as `c`, `A_eq`, `b_eq`, and `bounds`.

The matching implementation in `roadmap/exercises.py::week2_two_hour_lp_inputs()` builds these arrays with loops rather than hard-coding the displayed matrix. The adjacent test asserts the shapes and the `$13.60` operating-cost result.

#### Choosing between cost and emissions
The solver can also balance the electricity bill against carbon emissions. $\lambda$ (read “lambda”, `carbon_weight`) is a number from 0 to 1 that sets that balance. $\alpha$ (`carbon_price_per_kg`) gives emissions a dollar-like weight. $r_t$ is the import price, $e_{\text{exp}}$ is the export credit, and $\text{CI}_t$ is carbon intensity in grams per kWh:

$$\min \sum_{t=0}^{H-1} \left[ (1 - \lambda)\big(r_t G^{\text{imp}}_t - e_{\text{exp}} G^{\text{exp}}_t\big) + \lambda \cdot \alpha \cdot \frac{\text{CI}_t}{1000} G^{\text{imp}}_t + 10^{-6}(C_t + D_t) \right]$$

- When $\lambda = 0$, the main goal is low cost. When $\lambda = 1$, it is low grid emissions.
- Trying values between 0 and 1 shows cost/emissions trade-offs. A **Pareto frontier** is a set of choices where improving one goal would worsen the other.
- The tiny $10^{-6}(C_t + D_t)$ term discourages unnecessary charging and discharging when the main goal is otherwise tied. It does **not** forbid doing both at once. The verifier checks for that separately; a general model that strictly forbids it needs an extra assumption or integer variables.

### 3.3 Estimating solar energy from weather
Open-Meteo provides `shortwave_radiation`, a measure of sunlight hitting a flat surface. Its unit, $\text{W/m}^2$, means watts of sunlight per square meter. It also provides air temperature in degrees Celsius. **kWp** means a solar panel system's rated peak power.

Panels are rated under standard test conditions: $1000\text{ W/m}^2$ of sunlight and a panel temperature of $25^\circ\text{C}$. This project estimates a loss of 0.4% per degree above 25°C, down to a minimum factor of 0.75. It uses the air temperature as a simple stand-in, **not** a measurement of the panel temperature:

$$\text{temp\_factor}(T) = \max\!\big(0.75,\; 1 - 0.004 \cdot \max(0, T - 25)\big)$$
$$\text{solar\_potential\_kwh\_per\_kwp} = \frac{\max(0, \text{GHI}_{\text{W/m}^2})}{1000} \times \text{temp\_factor}(T)$$

`GHI` in the formula is the sunlight measure. Because it is an hourly average and this calculation covers one hour, dividing by 1000 gives an estimate in kWh per kWp.

**Unit check:** At $1000\text{ W/m}^2$ and $35^\circ\text{C}$, the factor is $0.96$ and the hourly potential is $0.96\text{ kWh/kW}_p$. The Week 2 checkpoint asks you to calculate this before reading its answer.

---

## 4. Try a two-hour example

**Setup:** The building needs 50 kWh in each hour, and there is no solar. The battery starts empty, holds up to 50 kWh, and can charge or discharge at up to 50 kW. Its round-trip efficiency is 0.90; the one-way efficiency is $\sqrt{0.90} = 0.948683$. Grid energy costs $0.12/kWh in hour 0 and $0.32/kWh in hour 1.

### Option 1: The simple greedy schedule
- Hour 0: Import $50\text{ kWh} \times \$0.12 = \$6.00$.
- Hour 1: Import $50\text{ kWh} \times \$0.32 = \$16.00$.
- **Total Greedy Cost = $\$22.00$.**

### Option 2: Charge in the cheap hour
After accounting for battery loss, stored energy costs $0.1333 per delivered kWh, less than $0.32. The solver therefore charges 50 kWh in hour 0, the most the inverter allows:
- **Hour 0:**
  - $\text{SoC}_0 = 0 + 50 \times 0.948683 = 47.434\text{ kWh}$ ($\le E_{\max} = 50$).
  - $G^{\text{imp}}_0 = \text{Demand}_0 + C_0 = 50 + 50 = 100\text{ kWh} \implies \text{Cost}_0 = \$12.00$.
- **Hour 1:**
  - Discharge entire stored energy: $D_1 = 47.434 \times 0.948683 = 45.000\text{ kWh}$, leaving $\text{SoC}_1 = 0.0\text{ kWh}$.
  - $G^{\text{imp}}_1 = \text{Demand}_1 - D_1 = 50 - 45 = 5\text{ kWh} \implies \text{Cost}_1 = 5 \times \$0.32 = \$1.60$.
- **Total LP Oracle Cost = $\$13.60$** — saving **$\$8.40$ ($38.2\%$)** vs. Greedy!

---

## 5. Python ideas you will see

1. **Finding a position:** `scipy.optimize.linprog` takes `c` as a list and `A_eq` as a table. `_idx("soc", t)` gives the position of the SoC number for hour `t` in the list. This helps avoid counting columns by hand.
2. **Calling the solver:** Use `method="highs"`. Check `if not res.success or res.x is None:` before reading the answer.
3. **Checking the answer:** `solve_optimal_dispatch()` turns `res.x` into a `DispatchPlan`, rounds tiny numerical noise to zero, and runs Week 1's verifier. A result from the solver still needs to pass that check.
4. **Testing without the internet:** `httpx.MockTransport` lets `tests/test_weather_adapter.py` provide pretend weather responses. The tests can check retries, cached data, and fallback behavior without calling a website.
5. **Weather files:** `data/real/` contains four 336-hour historical Open-Meteo datasets from June 1–14, 2024. Week 3 uses them to include different weather conditions.

---

## 6. Common mistakes

1. **Removing the small cycle penalty (`1e-6 * (C_t + D_t)`):** When prices are flat and efficiency is 1.0, charging and discharging 20 kWh at once can have the same main cost as doing neither. The verifier flags this. The penalty helps discourage it, but is not a strict ban.
2. **Wrong sign on `A_eq` SoC transition:** Remember $\text{SoC}_t - \text{SoC}_{t-1} - \eta_c C_t + \frac{1}{\eta_d} D_t = 0$. Flipping the sign on $C_t$ or $D_t$ makes charging drain the battery!
3. **Dividing sunlight by 3600:** `shortwave_radiation` is already a power measure in W/m². For this one-hour calculation, divide by 1000 as shown above, not 3600.
4. **Changing a cached object directly:** To return old cached weather data marked as stale, use `model_copy(update={"is_stale": True})`. This leaves the cached object unchanged.

---

## 7. Glossary & Quick Reference Card

| Term | Plain-English Definition |
| :--- | :--- |
| **Linear programming (LP)** | A way to find the best value while following linear equations and limits. |
| **HiGHS** | The solver SciPy uses to find an LP answer. |
| **Arbitrage** | Buying energy when cheap and using it when expensive. |
| **Pareto frontier** | Choices where improving one goal would worsen another. |
| **GHI** | A measure of sunlight hitting a flat surface. |
| **Standard test conditions** | The reference sunlight and temperature used to rate a panel. |
| **Derating** | Reducing an estimate to account for a loss, such as heat. |

**Next:** Try the Week 2 tasks in the [practice workbook](../practice-workbook.md), follow the [implementation guide](implementation-guide.md), and answer the [checkpoint](checkpoint.md). Then move to [Week 3](../week-03-test-time-repair-and-benchmark/learning-notes.md).
