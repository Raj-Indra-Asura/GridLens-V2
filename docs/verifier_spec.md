# GridLens Deterministic Physics Verifier Specification

**Status:** Canonical v1.0 Physics Contract  
**Scope:** Hourly microgrid battery dispatch verification (`engine/verifier.py`)

This document defines the five non-negotiable physical invariants enforced by GridLens before any AI-generated, user-supplied, or LP-optimized battery dispatch plan is accepted. No language model may override or approximate these checks.

---

## 1. Input Contract (`DispatchPlan` JSON Schema)

A candidate schedule must specify one action per hour $t \in \{0, 1, \dots, H-1\}$ where $H = \text{request.horizon\_hours}$:

```json
{
  "scenario_id": "tou-arbitrage-day1",
  "actions": [
    {"hour_index": 0, "charge_kwh": 40.0, "discharge_kwh": 0.0},
    {"hour_index": 1, "charge_kwh": 35.0, "discharge_kwh": 0.0}
  ]
}
```

- `len(actions)` MUST equal `request.horizon_hours` and `hour_index` MUST form the contiguous sequence `0, 1, ..., H-1`.
- Both `charge_kwh` ($C_t$) and `discharge_kwh` ($D_t$) are measured at the **AC bus** (outside the battery inverter) for a 1-hour step ($\Delta t = 1\text{ h}$).

---

## 2. The Five Non-Negotiable Physical Invariants

Let $\eta_{\text{rt}} \in (0, 1]$ be `battery_round_trip_efficiency`, $E_{\max} \ge 0$ be `battery_capacity_kwh`, $P_{\max} \ge 0$ be `battery_power_kw`, and $f_{\min} \in [0, 1]$ be the optional reserve floor `min_soc_fraction`.

### Invariant 1 — Bus Energy Conservation
At every hour $t$, total energy entering the microgrid AC bus must equal total energy leaving the bus within $\varepsilon = 10^{-6}\text{ kWh}$:

$$\text{Solar}_t + G^{\text{imp}}_t + D_t = \text{Demand}_t + C_t + G^{\text{exp}}_t + \text{Curt}_t$$

where:
- $\text{Solar}_t = \text{solar\_potential}_t \times \text{solar\_capacity\_kwp} \times \text{solar\_derate}$
- Net bus balance after battery dispatch is $\text{net}_t = \text{Demand}_t + C_t - \text{Solar}_t - D_t$.
- If $\text{net}_t > 0$, then $G^{\text{imp}}_t = \text{net}_t$ and $G^{\text{exp}}_t = \text{Curt}_t = 0$.
- If $\text{net}_t \le 0$, then $G^{\text{imp}}_t = 0$ and the surplus $-\text{net}_t$ routes to $G^{\text{exp}}_t$ (if `allow_export=True`) or $\text{Curt}_t$ (if `allow_export=False`).

### Invariant 2 — Symmetric Round-Trip Efficiency
Define symmetric one-way efficiencies:

$$\eta_c = \eta_d = \sqrt{\eta_{\text{rt}}}$$

- **Charging $C_t$ kWh from the bus** stores $\eta_c C_t$ kWh in internal battery energy and dissipates $(1 - \eta_c) C_t$ kWh as heat.
- **Discharging $D_t$ kWh to the bus** removes $D_t / \eta_d$ kWh from internal battery energy and dissipates $D_t (1/\eta_d - 1)$ kWh as heat.
- **State-of-Charge transition:**
  $$\text{SoC}_{t+1} = \text{SoC}_t + \eta_c C_t - \frac{D_t}{\eta_d}$$
- Over a complete charge-then-discharge cycle of stored energy $\Delta E$, bus-out / bus-in equals $\eta_c \cdot \eta_d = \eta_{\text{rt}}$ exactly (e.g., $0.90$ for $\eta_{\text{rt}} = 0.90$, fixing the legacy v1 asymmetric behavior where discharge had zero loss).

### Invariant 3 — State-of-Charge (SoC) Bounds
At every hour $t \in \{0, \dots, H-1\}$, the post-step internal state of charge must satisfy:

$$f_{\min} \cdot E_{\max} - 10^{-6} \le \text{SoC}_{t+1} \le E_{\max} + 10^{-6}$$

Violations emit `soc_underflow` (attempting to discharge more internal energy than available above the reserve floor) or `soc_overflow` (attempting to store more energy than battery capacity).

### Invariant 4 — Inverter Power Limits & Mutual Exclusion
At every hour $t$:
- Non-negativity: $C_t \ge 0$ and $D_t \ge 0$.
- Power rating cap (with $\Delta t = 1\text{ h}$): $C_t \le P_{\max} + 10^{-6}$ (`charge_power_limit`) and $D_t \le P_{\max} + 10^{-6}$ (`discharge_power_limit`).
- Mutual exclusion: A single inverter cannot simultaneously charge and discharge in the same hour:
  $$\min(C_t, D_t) \le 10^{-6} \quad (\text{rule: }\texttt{simultaneous\_charge\_discharge})$$

### Invariant 5 — Grid Export & Curtailment Rule
- If `allow_export=False`, then $G^{\text{exp}}_t = 0$ for all $t$, and all unstored surplus solar is explicitly recorded as `curtailment_kwh` ($\text{Curt}_t \ge 0$).
- If `allow_export=True`, surplus is exported at `export_credit_per_kwh` and `curtailment_kwh = 0`.

---

## 3. Structured Violation Contract (Machine-Readable Feedback)

Every failure is returned as a `PhysicsViolation` object rather than an opaque exception so both humans and LLM repair loops can localize and fix the exact hour:

```json
{
  "hour_index": 18,
  "rule": "soc_underflow",
  "expected_limit": 12.4,
  "actual_value": 45.0,
  "message": "Hour 18: discharging 45.00 kWh requires 47.43 kWh internal energy, leaving SoC at -35.03 kWh (min allowed 0.00 kWh)."
}
```
