import asyncio
import sys
import os
from dotenv import load_dotenv
from contextlib import AsyncExitStack

from mcp_client import MCPClient
from core.claude import Claude

from core.cli_chat import CliChat
from core.cli import CliApp

load_dotenv()

# # Anthropic Config
# claude_model = os.getenv("CLAUDE_MODEL", "")
# anthropic_api_key = os.getenv("ANTHROPIC_API_KEY", "")


# assert claude_model, "Error: CLAUDE_MODEL cannot be empty. Update .env"
# assert anthropic_api_key, (
#     "Error: ANTHROPIC_API_KEY cannot be empty. Update .env"
# )

# Anthropic / Claude Code bridge config
claude_model = os.getenv("CLAUDE_MODEL", "")
anthropic_api_key = os.getenv("ANTHROPIC_API_KEY", "")

bridge_enabled = os.getenv("CLAUDE_CODE_BRIDGE_ENABLED", "false").lower() == "true"
bridge_url = os.getenv("CLAUDE_CODE_BRIDGE_URL", "http://127.0.0.1:8791")

assert claude_model, "Error: CLAUDE_MODEL cannot be empty. Update .env"

if bridge_enabled:
    assert bridge_url, "Error: CLAUDE_CODE_BRIDGE_URL cannot be empty. Update .env"
else:
    assert anthropic_api_key, (
        "Error: ANTHROPIC_API_KEY cannot be empty (or set CLAUDE_CODE_BRIDGE_ENABLED=true). Update .env"
    )


async def main():
    # claude_service = Claude(model=claude_model)
    claude_service = Claude(
    model=claude_model,
    bridge_url=bridge_url if bridge_enabled else None,
)

    server_scripts = sys.argv[1:]
    clients = {}

    command, args = (
        ("uv", ["run", "mcp_server.py"])
        if os.getenv("USE_UV", "0") == "1"
        else ("python", ["mcp_server.py"])
    )

    async with AsyncExitStack() as stack:
        doc_client = await stack.enter_async_context(
            MCPClient(command=command, args=args)
        )
        clients["doc_client"] = doc_client

        for i, server_script in enumerate(server_scripts):
            client_id = f"client_{i}_{server_script}"
            client = await stack.enter_async_context(
                MCPClient(command="uv", args=["run", server_script])
            )
            clients[client_id] = client

        chat = CliChat(
            doc_client=doc_client,
            clients=clients,
            claude_service=claude_service,
        )

        cli = CliApp(chat)
        await cli.initialize()
        await cli.run()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    asyncio.run(main())
