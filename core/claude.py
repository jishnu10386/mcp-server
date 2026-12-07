import json
import urllib.error
import urllib.request
import uuid

from anthropic import Anthropic
from anthropic.types import Message, TextBlock, ToolUseBlock, Usage

# Reply shape the bridge (claude -p --json-schema) must return. Tool inputs are a
# JSON string so the schema stays fixed whatever tools the MCP servers expose.
BRIDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "tool_calls": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "input_json": {"type": "string"},
                },
                "required": ["name", "input_json"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["text", "tool_calls"],
    "additionalProperties": False,
}


def _field(block, key, default=None):
    if isinstance(block, dict):
        return block.get(key, default)
    return getattr(block, key, default)


def _render_content(content) -> str:
    """Render one message's content (string or list of blocks) as plain text."""
    if isinstance(content, str):
        return content
    parts = []
    for block in content:
        kind = _field(block, "type")
        if kind == "text":
            parts.append(_field(block, "text", ""))
        elif kind == "tool_use":
            parts.append(
                f'<tool_call id="{_field(block, "id")}" name="{_field(block, "name")}">'
                f"{json.dumps(_field(block, 'input', {}))}</tool_call>"
            )
        elif kind == "tool_result":
            status = "error" if _field(block, "is_error") else "ok"
            body = _field(block, "content", "")
            if not isinstance(body, str):
                body = _render_content(body)
            parts.append(
                f'<tool_result id="{_field(block, "tool_use_id")}" status="{status}">'
                f"{body}</tool_result>"
            )
    return "\n".join(parts)


class Claude:
    def __init__(self, model: str, bridge_url: str | None = None):
        self.model = model
        self.bridge_url = bridge_url.rstrip("/") if bridge_url else None
        # Bridge mode answers through Claude Code on this machine, so no API key is needed.
        self.client = None if self.bridge_url else Anthropic()

    def add_user_message(self, messages: list, message):
        user_message = {
            "role": "user",
            "content": message.content
            if isinstance(message, Message)
            else message,
        }
        messages.append(user_message)

    def add_assistant_message(self, messages: list, message):
        assistant_message = {
            "role": "assistant",
            "content": message.content
            if isinstance(message, Message)
            else message,
        }
        messages.append(assistant_message)

    def text_from_message(self, message: Message):
        return "\n".join(
            [block.text for block in message.content if block.type == "text"]
        )

    def chat(
        self,
        messages,
        system=None,
        temperature=1.0,
        stop_sequences=[],
        tools=None,
        thinking=False,
        thinking_budget=1024,
    ) -> Message:
        params = {
            "model": self.model,
            "max_tokens": 8000,
            "messages": messages,
            "temperature": temperature,
            "stop_sequences": stop_sequences,
        }

        if thinking:
            params["thinking"] = {
                "type": "enabled",
                "budget_tokens": thinking_budget,
            }

        if tools:
            params["tools"] = tools

        if system:
            params["system"] = system

        if self.bridge_url:
            return self._chat_via_bridge(messages, system, tools)

        message = self.client.messages.create(**params)
        return message

    def _chat_via_bridge(self, messages, system, tools) -> Message:
        """One turn through the Claude Code bridge, returned as an Anthropic Message
        so the existing chat loop and ToolManager work unchanged."""
        instructions = [system or "You are a helpful assistant."]
        if tools:
            tool_lines = "\n".join(
                f"- {t['name']}: {t.get('description') or ''}\n"
                f"  input schema: {json.dumps(t.get('input_schema', {}))}"
                for t in tools
            )
            instructions.append(
                "The application you are answering for has these tools:\n"
                f"{tool_lines}\n\n"
                "You cannot call them directly, and any other tools you can see are not "
                "part of this application: ignore them. To use one of the tools above, "
                "add it to tool_calls in your reply, with input_json set to a JSON object "
                "string that matches its input schema. The application runs it and "
                "sends the output back as a <tool_result> entry in the next turn. While "
                "you are calling tools, keep text short or empty and never say a tool is "
                "unavailable. When you need no more tools, leave tool_calls empty and "
                "put your full answer in text."
            )
        else:
            instructions.append("Put your answer in text and leave tool_calls empty.")

        transcript = "\n\n".join(
            f"[{m['role']}]\n{_render_content(m['content'])}" for m in messages
        )
        prompt = (
            "Conversation so far (you are the assistant):\n\n"
            f"{transcript}\n\n"
            "Write the assistant's next turn."
        )

        payload = json.dumps(
            {
                "system": "\n\n".join(instructions),
                "prompt": prompt,
                "schema": BRIDGE_SCHEMA,
                "model": self.model,
            }
        ).encode()
        request = urllib.request.Request(
            f"{self.bridge_url}/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=900) as resp:
                result = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(
                f"Claude Code bridge error {e.code}: {e.read().decode(errors='replace')}"
            ) from e
        except urllib.error.URLError as e:
            raise RuntimeError(
                f"Cannot reach the Claude Code bridge at {self.bridge_url}: {e.reason}. "
                "Is bridge.py running?"
            ) from e

        output = result.get("output") or {}
        content = []
        if output.get("text"):
            content.append(TextBlock(type="text", text=output["text"]))
        for call in output.get("tool_calls") or []:
            try:
                tool_input = json.loads(call.get("input_json") or "{}")
            except json.JSONDecodeError:
                tool_input = {}
            content.append(
                ToolUseBlock(
                    type="tool_use",
                    id=f"toolu_{uuid.uuid4().hex[:24]}",
                    name=call["name"],
                    input=tool_input if isinstance(tool_input, dict) else {},
                )
            )
        if not content:
            content.append(TextBlock(type="text", text=""))

        usage = result.get("usage") or {}
        return Message(
            id=f"msg_bridge_{uuid.uuid4().hex[:20]}",
            type="message",
            role="assistant",
            model=result.get("model") or self.model,
            content=content,
            stop_reason="tool_use"
            if any(b.type == "tool_use" for b in content)
            else "end_turn",
            stop_sequence=None,
            usage=Usage(
                input_tokens=usage.get("input", 0),
                output_tokens=usage.get("output", 0),
            ),
        )
