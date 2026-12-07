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

## Getting Started

```bash
# Create and activate a virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Run the server in the MCP Inspector
mcp dev server.py

# Run the client
python client.py
```
