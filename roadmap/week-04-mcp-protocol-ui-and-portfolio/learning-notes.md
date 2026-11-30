# Week 4 Learning Notes: Connect GridLens to an AI App

> **Start here:** Finish [Week 3](../week-03-test-time-repair-and-benchmark/learning-notes.md). In this week, learn how another app can call GridLens, then try the VS Code setup in Section 4. Run `python -m pytest -q tests/test_mcp_server.py`; the tests check the server without a hosted AI or API key. [Week 0](../week-00-orientation.md) explains how to set up Python.

---

## 1. The big idea

Think of the **Model Context Protocol (MCP)** as a shared way for an AI app to find and use tools. Like a common plug, it helps different programs connect without each inventing its own connection.

GridLens provides a small program, `mcp_server.py`. An MCP-compatible app can start it, ask which tools it offers, and call one of them. A **tool** is a function the app can ask to run, such as “check this battery schedule.” The server and app exchange structured messages using a format called JSON-RPC. In this setup, messages travel through the program's standard input and output, called **stdio**.

---

## 2. What to look at in the code

The original `GridLens-main` starter is not in this checkout. Use these current files as your reference:

1. `mcp_server.py` exposes five tools to an MCP app.
2. `app/main.py` offers an HTTP API: other programs can send requests to named URLs, or **routes**.
3. `ui/gradio_app.py` provides a browser interface. The UI, API, and MCP server use shared engine code to do the calculations.

---

## 3. How the pieces fit together

### 3.1 Host, client, and server
- **Host:** The app you use, such as VS Code or Claude Desktop.
- **Client:** The part of the host that connects to the server and exchanges MCP messages.
- **Server:** The GridLens Python program that offers the tools. It runs as a separate process and uses `@mcp.tool()` to make functions available.

### 3.2 One set of calculations, different ways to use it
An **interface** is a way to interact with the program. A **thin adapter** is a small layer that accepts a request and passes the real work to shared code:

| Way to use GridLens | File | Connection | Calls into |
| :--- | :--- | :--- | :--- |
| **MCP server** | `mcp_server.py` | MCP messages over stdio | `engine.*`, `integrations.weather` |
| **Web API** | `app/main.py` | HTTP requests and JSON | `engine.*`, `llm.verified_planner`, `rag.answer` |
| **Web UI** | `ui/gradio_app.py` | Browser | `engine.*`, `llm.verified_planner`, `rag.answer` |

For example, the MCP tool `verify_dispatch_plan` passes the checking work to `engine/verifier.py`. You can trace the call from the tool to the shared function rather than learning the battery math a second time.

### 3.3 The five MCP tools
1. `simulate_scenario` $\to$ `engine.scenario_engine.run_scenario`
2. `verify_dispatch_plan` $\to$ `engine.verifier.verify_dispatch_plan`
3. `solve_optimal_schedule` $\to$ `engine.oracle.solve_optimal_dispatch`
4. `compare_scenarios` $\to$ `engine.compare.compare_scenarios`
5. `get_live_solar_forecast` $\to$ `integrations.weather.OpenMeteoAdapter.fetch_hourly_solar`

---

## 4. Discover and call a tool

When an MCP app starts `python mcp_server.py`, it can:

1. **List tools (`tools/list`):**
   The Python SDK (a library for building MCP programs) uses each function's type hints and docstring to describe its inputs. This description is called a **schema**. Below is a shortened example, not the complete server response:
   ```json
   {
     "name": "verify_dispatch_plan",
     "description": "Audit a proposed hourly battery schedule against all 5 physical invariants...",
     "inputSchema": {
       "type": "object",
       "properties": {
         "scenario_id": {"type": "string"},
         "actions": {"type": "array", "items": {"type": "object"}},
         "horizon_hours": {"type": "integer", "default": 24}
       },
       "required": ["scenario_id", "actions"]
     }
   }
   ```
   The message sent between programs uses the key `inputSchema`. In Python code, the SDK's `Tool` object uses the attribute `input_schema`.
2. **Call a tool (`tools/call`):**
   For example, call `solve_optimal_schedule` with `scenario_id="demo"`, `horizon_hours=24`, and `tariff_id="time-of-use-a"`. GridLens runs the Week 2 solver and checks the plan. Look for `solver_status: "optimal"`, `verification.valid: true`, and an empty `verification.violations` list. With the default site and settings, the reported cost is near `$274.40`.

### Connect from Visual Studio Code

Install the project's dependencies in `.venv` as described in Week 0. In the project folder, create a folder named `.vscode` if it does not exist. Create `.vscode/mcp.json` inside it with:

```json
{
  "servers": {
    "gridlens": {
      "type": "stdio",
      "command": "${workspaceFolder}/.venv/bin/python",
      "args": ["${workspaceFolder}/mcp_server.py"]
    }
  }
}
```

On Windows, replace `command` with `"${workspaceFolder}\\.venv\\Scripts\\python.exe"`. In VS Code, open the Command Palette, run **MCP: List Servers**, start `gridlens`, and approve the workspace server when prompted. If it fails, check the server output in VS Code and confirm the Python path exists. You can also run `.venv/bin/python mcp_server.py` from the project root (on Windows, use `.venv\Scripts\python.exe mcp_server.py`); stop it with Ctrl+C. Errors should go to stderr, not stdout, because stdout carries MCP messages.

### Connect from Claude Desktop

Add a server entry to Claude Desktop's `claude_desktop_config.json` (commonly `~/Library/Application Support/Claude/claude_desktop_config.json` on macOS and `%APPDATA%\\Claude\\claude_desktop_config.json` on Windows). An **absolute path** starts at the root of your computer's file system. Replace both example paths below with the actual paths on your machine. Use the Python executable inside `.venv` so it can find the installed `mcp` package:

```json
{
  "mcpServers": {
    "gridlens": {
      "command": "/absolute/path/to/GridLens-V2/.venv/bin/python",
      "args": ["/absolute/path/to/GridLens-V2/mcp_server.py"]
    }
  }
}
```

On Windows, the command is typically `C:\\absolute\\path\\to\\GridLens-V2\\.venv\\Scripts\\python.exe`; escape backslashes as shown in JSON. Save the config and restart Claude Desktop. Keep API keys out of this config unless a tool genuinely needs them; GridLens's five MCP tools do not require a hosted LLM key.

### Inspect the server without an AI host

With Node.js available, launch the MCP Inspector from the repository root:

```bash
npx -y @modelcontextprotocol/inspector .venv/bin/python mcp_server.py
```

On Windows, use `npx -y @modelcontextprotocol/inspector .venv\Scripts\python.exe mcp_server.py`. The Inspector lets you list tools and call one yourself. The automated test is `python -m pytest -q tests/test_mcp_server.py`.

---

## 5. Python ideas you will see

1. **MCP Python SDK (`mcp>=2.0.0`):** This small example shows how the library exposes a tool. It is an illustration; the actual GridLens server and tools are in `mcp_server.py`.
   ```python
   from mcp.server.mcpserver import MCPServer

   mcp = MCPServer("GridLens")

   @mcp.tool()
   def greet(name: str) -> str:
       """Return a greeting."""
       return f"Hello, {name}"

   if __name__ == "__main__":
       mcp.run()
   ```
   In this project's SDK v2 import, the server class is `MCPServer`. The Python `Tool` object exposes `input_schema`; serialization keeps the MCP wire field `inputSchema`.
2. **Docstrings:** A docstring is the text inside triple quotes below a function definition. Tool descriptions and input types help an AI app decide what the tool does and what to send. Include units such as `kWh` and `kW`.
3. **API errors:** In `app/main.py`, routes check inputs and return useful HTTP errors for certain invalid requests. An HTTP `400` means the request was not accepted. `X-Request-ID` helps find a request in logs.
4. **Docs Q&A:** GridLens also has a documentation question-answering feature in `rag/`. See `docs/limitations.md` for its limits; it is separate from checking battery physics.

---

## 6. Common mistakes

1. **Printing logs to stdout:** In stdio mode, stdout carries MCP messages. An extra `print(...)` there can break the connection. Send logs to stderr instead.
2. **Using the wrong Python:** Configure the Python executable inside `.venv`, where the project's packages were installed.
3. **Changing the UI title without checking tests:** `tests/test_ui.py` expects `demo.title == "GridLens"`. Run the test if you change the UI.

---

## 7. Glossary & Quick Reference Card

| Term | Plain-English Definition |
| :--- | :--- |
| **MCP** | A shared way for AI apps to find and call tools. |
| **Host** | The app you interact with. |
| **Server** | A program that offers tools to the host. |
| **stdio** | A program's standard input and output, used here to exchange messages. |
| **Schema** | A description of the data a tool expects. |
| **Thin adapter** | A small layer that passes work to shared code. |

**Next:** Try the Week 4 tasks in the [practice workbook](../practice-workbook.md), follow the [implementation guide](implementation-guide.md), and answer the [checkpoint](checkpoint.md). You have now followed the journey from battery checks to an external tool connection.
