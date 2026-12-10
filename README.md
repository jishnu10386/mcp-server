# MCP Server & Client: From Basics to a Real Use Case

A hands-on build of the **Model Context Protocol (MCP)**, made for the
[Introduction to Model Context Protocol](https://academy.claude.com/courses/introduction-to-model-context-protocol) course.
It's a Python MCP server and client that run locally, completed in four stages.

## Tasks

| Task | Focus | What was built | Pass test |
|------|-------|----------------|-----------|
| **T1** | Tools | MCP server with 2+ tools that read and edit real data | Both tools pass in the MCP Inspector; bad input returns a clear error |
| **T2** | Client | Custom MCP client that connects to the server and calls the tools | Scripted run lists and calls each tool correctly |
| **T3** | Resources & Prompts | 1 direct resource, 1 templated resource, 1 prompt | Client reads both resources and runs the prompt end to end |
| **T4** | Real-world extension | Server extended to a real use case (*your use case here*) and connected to Claude | Live demo of a task a colleague would recognise |

## Tech Stack

- Python
- MCP Python SDK
- MCP Inspector
- Claude

## Run Steps

### 1. Prerequisites

- Python 3.10–3.13
- [uv](https://docs.astral.sh/uv/) (or `pip`)
- [Claude Code](https://code.claude.com/docs) installed and signed in with your Claude subscription:

  ```bash
  claude login
  ```

### 2. Install dependencies

```bash
uv sync
```

Or with pip:

```bash
python3 -m venv venv
source venv/bin/activate
pip install anthropic httpx "mcp[cli]" prompt-toolkit python-dotenv
```

### 3. Create the `.env` file

Create `.env` in the project folder and fill in the values:

```dotenv
CLAUDE_MODEL=
#ANTHROPIC_API_KEY=

# Set to 1 if you're using uv to run the project
# Set to 0 if you're *not* using uv
#USE_UV=
CLAUDE_CODE_BRIDGE_ENABLED=
CLAUDE_CODE_BRIDGE_URL=

REDMINE_URL=
REDMINE_API_KEY=
REDMINE_VERIFY_SSL=
REDMINE_DEFAULT_PROJECT=
```

- `CLAUDE_CODE_BRIDGE_ENABLED=true` uses the Claude Code bridge, so no `ANTHROPIC_API_KEY` is needed.
- `REDMINE_DEFAULT_PROJECT` is the project identifier (the part after `/projects/` in the URL), not the full URL.
- `.env` is in `.gitignore`. Never commit it or share your API key.

### 4. Start the Claude Code bridge

In its own terminal, and leave it running:

```bash
cd ../fir-claude-bridge
./start-bridge.sh
```

Check it from another terminal:

```bash
curl http://127.0.0.1:8791/health
```

### 5. Run the chat app

In a second terminal, in this project folder:

```bash
uv run main.py
```

The app starts `mcp_server.py` for you. In the chat:

- Type a question, for example "What are my open Redmine issues?"
- Type `@` to attach a document or a Redmine resource.
- Type `/` to run a prompt, for example `/daily_standup`.
- Press `Ctrl+C` to quit.

### 6. Optional checks

```bash
# Try the server's tools, resources and prompts in the MCP Inspector
uv run mcp dev mcp_server.py

# Run the scripted client test (the Redmine part is read-only)
uv run mcp_client.py
```
