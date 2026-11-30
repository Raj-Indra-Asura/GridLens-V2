# GridLens — Technical & Operational Limitations

> **Knowledge Base Source:** System limitations ingested into the RAG knowledge base reside at [`data/knowledge/system_limitations.md`](../data/knowledge/system_limitations.md). Comprehensive audit details are available in [`docs/gridlens_comprehensive_audit_report.md`](gridlens_comprehensive_audit_report.md).

---

## 1. Electrical & Physical Simplifications

- **No AC Power Flow:** GridLens performs deterministic hourly algebraic energy accounting ($\text{kWh}$). It does not compute bus voltages, reactive power ($\text{kVAR}$), power factor, AC frequency, transformer saturation, or transmission line thermal impedance.
- **Efficiency Modes (v1 Legacy vs. v2 Symmetric):** The Week 1 deterministic verifier (`engine/verifier.py`), Week 2 LP Oracle (`engine/oracle.py`), and `ScenarioRequest(symmetric_efficiency=True)` enforce **symmetric round-trip efficiency** ($\eta_c = \eta_d = \sqrt{\eta_{\text{rt}}}$) so full-cycle efficiency equals $\eta_{\text{rt}}$ exactly. Legacy `run_scenario()` defaults to `symmetric_efficiency=False` purely for backward compatibility with v1 regression tests.
- **No Degradation Dynamics:** Battery cycle aging, depth-of-discharge (DoD) nonlinear wear, and thermal runaway dynamics are not modeled.

## 2. Simulation & Data Boundaries

- **Hybrid Real + Synthetic Data:** `data/real/` includes four real 336-hour Open-Meteo ERA5 solar irradiance and weather datasets (San Francisco, Austin, Dhaka, Berlin; CC BY 4.0) used in the 40-case stress benchmark and live `fetch_hourly_solar()` integration. Bundled demand and grid carbon profiles in `data/fixtures/` remain synthetic educational fixtures and should not be used as the sole basis for capital investment decisions.
- **14-Day Cyclic Boundary:** Default fixtures contain 336 hours of continuous data; horizons beyond 336 hours wrap modulo the fixture length.

## 3. RAG Docs Assistant & State Persistence

- **Optional Secondary Docs Assistant:** GridLens's core value is deterministic physics verification, LP optimization, and test-time LLM repair. The RAG module (`rag/`) is kept as an optional secondary "Docs Q&A" tab over a compact 19 KB documentation corpus using zero-dependency 256-bucket hash embeddings (`similarity_threshold=0.30`).
- **Ephemeral In-Memory State:** Vector store chunks, weather TTL caches, and conversational sessions (`SessionRegistry`) live in process memory and reset on server restart.
