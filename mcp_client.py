import sys
import asyncio
from typing import Optional, Any
from contextlib import AsyncExitStack
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
import json
from pydantic import AnyUrl


class MCPClient:
    def __init__(
        self,
        command: str,
        args: list[str],
        env: Optional[dict] = None,
    ):
        self._command = command
        self._args = args
        self._env = env
        self._session: Optional[ClientSession] = None
        self._exit_stack: AsyncExitStack = AsyncExitStack()

    async def connect(self):
        server_params = StdioServerParameters(
            command=self._command,
            args=self._args,
            env=self._env,
        )
        stdio_transport = await self._exit_stack.enter_async_context(
            stdio_client(server_params)
        )
        _stdio, _write = stdio_transport
        self._session = await self._exit_stack.enter_async_context(
            ClientSession(_stdio, _write)
        )
        await self._session.initialize()

    def session(self) -> ClientSession:
        if self._session is None:
            raise ConnectionError(
                "Client session not initialized or cache not populated. Call connect_to_server first."
            )
        return self._session

    async def list_tools(self) -> list[types.Tool]:
        result = await self.session().list_tools()
        return result.tools

    async def call_tool(
        self, tool_name: str, tool_input: dict
    ) -> types.CallToolResult | None:
        return await self.session().call_tool(tool_name, tool_input)

    async def list_prompts(self) -> list[types.Prompt]:
        result = await self.session().list_prompts()
        return result.prompts

    async def get_prompt(self, prompt_name, args: dict[str, str]):
        result = await self.session().get_prompt(prompt_name, args)
        return result.messages

    async def read_resource(self, uri: str) -> Any:
        result = await self.session().read_resource(AnyUrl(uri))
        resource = result.contents[0]

        if isinstance(resource, types.TextResourceContents):
            if resource.mimeType == "application/json":
                return json.loads(resource.text)
            
        return resource.text

    async def cleanup(self):
        await self._exit_stack.aclose()
        self._session = None

    async def __aenter__(self):
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.cleanup()


def _text(result: types.CallToolResult) -> str:
    """Return the text of a tool result, prefixed with "ERROR:" when it failed."""
    text = "\n".join(
        c.text for c in result.content if isinstance(c, types.TextContent)
    )
    return f"ERROR: {text}" if result.isError else text


# For testing
async def main():
    async with MCPClient(
        # If using Python without UV, update command to 'python' and remove "run" from args.
        command="uv",
        args=["run", "mcp_server.py"],
    ) as client:
        result = await client.list_tools()
        print(result)

        # --- Redmine sprint assistant (T4). Read-only: never creates or updates issues.
        print("\nTools:", [t.name for t in result])

        print("\nlist_my_issues(status='open', limit=5):")
        print(_text(await client.call_tool(
            "list_my_issues", {"status": "open", "limit": 5}
        )))

        print("\nlist_my_issues(status='maybe') -> expect a clear error:")
        print(_text(await client.call_tool("list_my_issues", {"status": "maybe"})))

        # Replace 1234 with a real issue id from your Redmine.
        for uri in ("redmine://projects", "redmine://issues/661487"):
            print(f"\n{uri}:")
            try:
                print(await client.read_resource(uri))
            except Exception as e:
                print(f"ERROR: {e}")

        prompts = await client.list_prompts()
        print("\nPrompts:", [p.name for p in prompts])
        messages = await client.get_prompt("daily_standup", {})
        print("\ndaily_standup prompt:")
        print(messages[0].content.text)


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    asyncio.run(main())
