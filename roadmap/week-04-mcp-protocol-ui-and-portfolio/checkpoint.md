# Week 4 Checkpoint: MCP Protocol, UI/API & Portfolio Launch

## Conceptual Self-Check Quiz

1. **Why should `mcp_server.py`, `app/main.py`, and `ui/gradio_app.py` never contain battery physics equations?**
   <details><summary>Answer</summary>
   Keeping all physics inside `engine/` prevents divergence across interfaces—one bug fix in `engine/verifier.py` protects REST, UI, and MCP callers simultaneously.
   </details>
2. **Why must an MCP stdio server never print debug logs to `stdout`?**
   <details><summary>Answer</summary>
   `stdout` is reserved exclusively for JSON-RPC protocol frames; stray text breaks the host client parser.
   </details>
3. **What are the 5 tools exposed by `mcp_server.py`?**
   <details><summary>Answer</summary>
   `simulate_scenario`, `verify_dispatch_plan`, `solve_optimal_schedule`, `compare_scenarios`, and `get_live_solar_forecast`.
   </details>
4. **What is the difference between MCP's wire field and the Python SDK attribute for a tool schema?**
   <details><summary>Answer</summary>
   The JSON-RPC wire response uses `inputSchema`; the SDK's Python object exposes `input_schema`.
   </details>

---

## Automated Gate Verification

- [ ] Configure the server in `.vscode/mcp.json` or Claude Desktop using the examples in `learning-notes.md`, then list and invoke a tool.
- [ ] `python -m pytest -q tests/test_mcp_server.py` — currently **4 tests** cover real stdio discovery/calls, tool registration, in-process calls, and API routes.
- [ ] `python -m pytest -q` — run the full suite (currently 154 tests).
- [ ] `python -m ruff check .` — the reference reports `All checks passed!`; keep it clean after your changes.
