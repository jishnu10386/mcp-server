from typing import List, Optional
from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.filters import Condition
from prompt_toolkit.styles import Style
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.auto_suggest import AutoSuggest, Suggestion
from prompt_toolkit.document import Document
from prompt_toolkit.buffer import Buffer

from core.cli_chat import CliChat


class CommandAutoSuggest(AutoSuggest):
    def __init__(self, prompts: List):
        self.prompts = prompts
        self.prompt_dict = {prompt.name: prompt for prompt in prompts}

    def get_suggestion(
        self, buffer: Buffer, document: Document
    ) -> Optional[Suggestion]:
        text = document.text

        if not text.startswith("/"):
            return None

        parts = text[1:].split()

        if len(parts) == 1:
            cmd = parts[0]

            if cmd in self.prompt_dict:
                prompt = self.prompt_dict[cmd]
                return Suggestion(f" {prompt.arguments[0].name}")

        return None


class UnifiedCompleter(Completer):
    def __init__(self):
        self.prompts = []
        self.prompt_dict = {}
        self.resources = []
        self.resource_meta = {}

    def update_prompts(self, prompts: List):
        self.prompts = prompts
        self.prompt_dict = {prompt.name: prompt for prompt in prompts}

    def update_resources(self, resources: List, meta: dict | None = None):
        self.resources = resources
        self.resource_meta = meta or {}

    @staticmethod
    def _group_of(resource_id: str) -> str | None:
        """'redmine://issues/661719' -> 'redmine://issues/'; None for top-level
        items such as 'redmine://projects' or 'plan.md'."""
        if "://" not in resource_id:
            return None
        scheme, path = resource_id.split("://", 1)
        if "/" not in path:
            return None
        return f"{scheme}://{path.split('/', 1)[0]}/"

    def get_completions(self, document, complete_event):
        text = document.text
        text_before_cursor = document.text_before_cursor

        if "@" in text_before_cursor:
            last_at_pos = text_before_cursor.rfind("@")
            prefix = text_before_cursor[last_at_pos + 1 :]

            # Leave out what this line already mentions elsewhere, so an earlier
            # @redmine://issues/<id> isn't offered again for the next mention.
            other_text = text_before_cursor[:last_at_pos] + " " + document.text_after_cursor
            already_mentioned = {
                word[1:] for word in other_text.split() if word.startswith("@")
            }

            groups_offered = set()
            for resource_id in self.resources:
                if resource_id in already_mentioned:
                    continue
                if resource_id.lower() == prefix.lower():
                    continue  # already typed in full
                if not resource_id.lower().startswith(prefix.lower()):
                    continue

                # Items one level down, like redmine://issues/661719, are shown as
                # one "redmine://issues/" entry until that part has been typed.
                group = self._group_of(resource_id)
                if group and not prefix.lower().startswith(group.lower()):
                    if group not in groups_offered:
                        groups_offered.add(group)
                        count = sum(1 for r in self.resources if r.startswith(group))
                        yield Completion(
                            group,
                            start_position=-len(prefix),
                            display=group,
                            display_meta=f"{count} items, choose to see them",
                        )
                    continue

                yield Completion(
                    resource_id,
                    start_position=-len(prefix),
                    display=resource_id,
                    display_meta=self.resource_meta.get(resource_id, "Resource"),
                )
            return

        if text.startswith("/"):
            parts = text[1:].split()

            if len(parts) <= 1 and not text.endswith(" "):
                cmd_prefix = parts[0] if parts else ""

                for prompt in self.prompts:
                    if prompt.name.startswith(cmd_prefix):
                        yield Completion(
                            prompt.name,
                            start_position=-len(cmd_prefix),
                            display=f"/{prompt.name}",
                            display_meta=prompt.description or "",
                        )
                return

            if len(parts) == 1 and text.endswith(" "):
                cmd = parts[0]

                if cmd in self.prompt_dict:
                    for id in self.resources:
                        yield Completion(
                            id,
                            start_position=0,
                            display=id,
                        )
                return

            if len(parts) >= 2:
                doc_prefix = parts[-1]

                for resource in self.resources:
                    if "id" in resource and resource["id"].lower().startswith(
                        doc_prefix.lower()
                    ):
                        yield Completion(
                            resource["id"],
                            start_position=-len(doc_prefix),
                            display=resource["id"],
                        )
                return


class CliApp:
    def __init__(self, agent: CliChat):
        self.agent = agent
        self.resources = []
        self.prompts = []

        self.completer = UnifiedCompleter()

        self.command_autosuggester = CommandAutoSuggest([])

        self.kb = KeyBindings()

        @self.kb.add("/")
        def _(event):
            buffer = event.app.current_buffer
            if buffer.document.is_cursor_at_the_end and not buffer.text:
                buffer.insert_text("/")
                buffer.start_completion(select_first=False)
            else:
                buffer.insert_text("/")

        @self.kb.add("@")
        def _(event):
            buffer = event.app.current_buffer
            buffer.insert_text("@")
            if buffer.document.is_cursor_at_the_end:
                buffer.start_completion(select_first=False)

        @self.kb.add(" ")
        def _(event):
            buffer = event.app.current_buffer
            text = buffer.text

            buffer.insert_text(" ")

            if text.startswith("/"):
                parts = text[1:].split()

                if len(parts) == 1:
                    buffer.start_completion(select_first=False)
                elif len(parts) == 2:
                    arg = parts[1]
                    if (
                        "doc" in arg.lower()
                        or "file" in arg.lower()
                        or "id" in arg.lower()
                    ):
                        buffer.start_completion(select_first=False)

        self.history = InMemoryHistory()
        self.session = PromptSession(
            completer=self.completer,
            history=self.history,
            key_bindings=self.kb,
            style=Style.from_dict(
                {
                    "prompt": "#aaaaaa",
                    "completion-menu.completion": "bg:#222222 #ffffff",
                    "completion-menu.completion.current": "bg:#444444 #ffffff",
                }
            ),
            complete_while_typing=True,
            complete_in_thread=True,
            auto_suggest=self.command_autosuggester,
        )

        # After choosing a group such as "redmine://issues/", open its list right away.
        def _open_group(buffer):
            if buffer.complete_state is not None:
                return  # still moving through the menu
            before = buffer.document.text_before_cursor
            at = before.rfind("@")
            if at != -1 and " " not in before[at:] and before.endswith("/") and "://" in before[at:]:
                buffer.start_completion(select_first=False)

        self.session.default_buffer.on_text_changed += _open_group

        # Enter on a highlighted group (e.g. "redmine://issues/") opens its list
        # instead of sending the half-written message.
        @Condition
        def _group_highlighted():
            cs = self.session.default_buffer.complete_state
            return bool(
                cs and cs.current_completion and cs.current_completion.text.endswith("/")
            )

        @self.kb.add("enter", filter=_group_highlighted)
        def _(event):
            buffer = event.app.current_buffer
            buffer.complete_state = None  # keep the chosen text, close the old menu
            buffer.start_completion(select_first=False)

    async def initialize(self):
        await self.refresh_resources()
        await self.refresh_prompts()

    async def refresh_resources(self):
        try:
            self.resources, meta = await self.agent.list_mentions()
            self.completer.update_resources(self.resources, meta)
        except Exception as e:
            print(f"Error refreshing resources: {e}")

    async def refresh_prompts(self):
        try:
            self.prompts = await self.agent.list_prompts()
            self.completer.update_prompts(self.prompts)
            self.command_autosuggester = CommandAutoSuggest(self.prompts)
            self.session.auto_suggest = self.command_autosuggester
        except Exception as e:
            print(f"Error refreshing prompts: {e}")

    async def run(self):
        while True:
            try:
                user_input = await self.session.prompt_async("> ")
                if not user_input.strip():
                    continue

                response = await self.agent.run(user_input)
                print(f"\nResponse:\n{response}")

            except KeyboardInterrupt:
                break
