import json
from typing import List, Tuple
from mcp.types import Prompt, PromptMessage
from anthropic.types import MessageParam

from core.chat import Chat
from core.claude import Claude
from mcp_client import MCPClient


class CliChat(Chat):
    def __init__(
        self,
        doc_client: MCPClient,
        clients: dict[str, MCPClient],
        claude_service: Claude,
    ):
        super().__init__(clients=clients, claude_service=claude_service)

        self.doc_client: MCPClient = doc_client

    async def list_prompts(self) -> list[Prompt]:
        return await self.doc_client.list_prompts()

    async def list_docs_ids(self) -> list[str]:
        return await self.doc_client.read_resource("docs://documents")

    async def get_doc_content(self, doc_id: str) -> str:
        return await self.doc_client.read_resource(f"docs://documents/{doc_id}")

    async def get_prompt(
        self, command: str, doc_id: str
    ) -> list[PromptMessage]:
        return await self.doc_client.get_prompt(command, {"doc_id": doc_id})

    async def list_mentions(self) -> Tuple[List[str], dict[str, str]]:
        """Everything @ can complete: document ids, plus the server's other
        direct resources (e.g. redmine://projects) and my open Redmine issues.
        Returns (names, descriptions shown next to them)."""
        names: List[str] = list(await self.list_docs_ids())
        meta: dict[str, str] = {}

        try:
            result = await self.doc_client.session().list_resources()
            for r in result.resources:
                uri = str(r.uri)
                if not uri.startswith("docs://"):
                    names.append(uri)
                    scheme, _, path = uri.partition("://")
                    meta[uri] = r.description or f"{scheme.capitalize()} {path}"
        except Exception:
            pass

        # My open issues, as redmine://issues/<id>. Skipped quietly when Redmine
        # isn't configured or can't be reached.
        try:
            result = await self.doc_client.call_tool(
                "list_my_issues", {"status": "open", "limit": 50}
            )
            if result and not result.isError:
                text = "".join(c.text for c in result.content if c.type == "text")
                for issue in json.loads(text).get("issues", []):
                    uri = f"redmine://issues/{issue['id']}"
                    names.append(uri)
                    meta[uri] = f"#{issue['id']} {issue.get('subject') or ''}"[:60]
        except Exception:
            pass

        return names, meta

    async def _extract_resources(self, query: str) -> str:
        mentions = [word[1:] for word in query.split() if word.startswith("@")]

        doc_ids = await self.list_docs_ids()
        mentioned_docs: list[Tuple[str, str]] = []

        for doc_id in doc_ids:
            if doc_id in mentions:
                content = await self.get_doc_content(doc_id)
                mentioned_docs.append((doc_id, content))

        attached = "".join(
            f'\n<document id="{doc_id}">\n{content}\n</document>\n'
            for doc_id, content in mentioned_docs
        )

        # Other resources, mentioned by URI: @redmine://projects, @redmine://issues/1234
        for uri in dict.fromkeys(m for m in mentions if "://" in m):
            if uri.startswith("docs://"):
                continue
            try:
                content = await self.doc_client.read_resource(uri)
                if not isinstance(content, str):
                    content = json.dumps(content, indent=2)
                attached += f'\n<resource uri="{uri}">\n{content}\n</resource>\n'
            except Exception as e:
                attached += f'\n<resource uri="{uri}" error="true">\n{e}\n</resource>\n'

        return attached

    async def _process_command(self, query: str) -> bool:
        if not query.startswith("/"):
            return False

        words = query.split()
        command = words[0].replace("/", "")

        # Send the typed value under the prompt's own first argument name
        # (doc_id for /format, since for /daily_standup); send none if omitted.
        args = {}
        if len(words) > 1:
            prompt = next(
                (p for p in await self.doc_client.list_prompts() if p.name == command),
                None,
            )
            if prompt and prompt.arguments:
                args[prompt.arguments[0].name] = words[1]

        messages = await self.doc_client.get_prompt(command, args)

        self.messages += convert_prompt_messages_to_message_params(messages)
        return True

    async def _process_query(self, query: str):
        if await self._process_command(query):
            return

        added_resources = await self._extract_resources(query)

        prompt = f"""
        The user has a question:
        <query>
        {query}
        </query>

        The following context may be useful in answering their question:
        <context>
        {added_resources}
        </context>

        Note the user's query might contain references to documents like "@report.docx". The "@" is only
        included as a way of mentioning the doc. The actual name of the document would be "report.docx".
        If the document content is included in this prompt, you don't need to use an additional tool to read the document.
        Answer the user's question directly and concisely. Start with the exact information they need. 
        Don't refer to or mention the provided context in any way - just use it to inform your answer.
        """

        self.messages.append({"role": "user", "content": prompt})


def convert_prompt_message_to_message_param(
    prompt_message: "PromptMessage",
) -> MessageParam:
    role = "user" if prompt_message.role == "user" else "assistant"

    content = prompt_message.content

    # Check if content is a dict-like object with a "type" field
    if isinstance(content, dict) or hasattr(content, "__dict__"):
        content_type = (
            content.get("type", None)
            if isinstance(content, dict)
            else getattr(content, "type", None)
        )
        if content_type == "text":
            content_text = (
                content.get("text", "")
                if isinstance(content, dict)
                else getattr(content, "text", "")
            )
            return {"role": role, "content": content_text}

    if isinstance(content, list):
        text_blocks = []
        for item in content:
            # Check if item is a dict-like object with a "type" field
            if isinstance(item, dict) or hasattr(item, "__dict__"):
                item_type = (
                    item.get("type", None)
                    if isinstance(item, dict)
                    else getattr(item, "type", None)
                )
                if item_type == "text":
                    item_text = (
                        item.get("text", "")
                        if isinstance(item, dict)
                        else getattr(item, "text", "")
                    )
                    text_blocks.append({"type": "text", "text": item_text})

        if text_blocks:
            return {"role": role, "content": text_blocks}

    return {"role": role, "content": ""}


def convert_prompt_messages_to_message_params(
    prompt_messages: List[PromptMessage],
) -> List[MessageParam]:
    return [
        convert_prompt_message_to_message_param(msg) for msg in prompt_messages
    ]
