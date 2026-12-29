"""Driver-neutral types shared by every harness.

A *turn* is one prompt sent to an agent CLI plus everything it does until it
answers. Drivers translate their native protocol into the events below, and
route every tool-permission prompt through an :data:`Approver` so the danger
broker can decide (or ask a human) before anything runs.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

ToolKind = Literal["shell", "write", "read", "mcp", "other"]


@dataclass(frozen=True)
class McpServerSpec:
    """A stdio MCP server the agent should connect to.

    Attributes:
        name: Server name as the agent will see it.
        command: Executable to launch.
        args: Command-line arguments.
        env: Extra environment variables for the server process.
    """

    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class TurnRequest:
    """Everything a driver needs to run one turn.

    Attributes:
        prompt: User-visible text sent to the agent.
        cwd: Working directory of the agent process.
        system_prompt: Bot persona, appended to the CLI's own prompt.
        model: Model id from the driver catalog; ``None`` uses the CLI default.
        effort: Reasoning effort from the driver catalog; ``None`` is default.
        resume: Native session id to continue, if any.
        env: Extra environment variables for the agent process.
        mcp: MCP servers to attach.
        writable_roots: Extra directories the agent may write besides ``cwd``.
        plugins: Claude Code plugin directories (skills, agents, commands, MCP).
        history: Earlier conversation, sent ahead of ``prompt`` only when the
            driver starts a fresh native session (engine switch, lost session,
            or an agent that cannot reload one).
        persona_changed: The persona differs from the one the resumed session
            got; drivers that only send it on a new session resend it.
        memory_update: Fresh memory snapshot sent ahead of ``prompt`` on a
            resumed session when memories changed (for drivers without a
            per-turn system prompt, such as ACP).
    """

    prompt: str
    cwd: str
    system_prompt: str = ""
    model: str | None = None
    effort: str | None = None
    resume: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    mcp: list[McpServerSpec] = field(default_factory=list)
    writable_roots: list[str] = field(default_factory=list)
    plugins: list[str] = field(default_factory=list)
    history: str = ""
    persona_changed: bool = False
    memory_update: str = ""

    def fresh_prompt(self) -> str:
        """Returns the prompt for a new native session, with history ahead."""
        return f"{self.history}\n\n{self.prompt}" if self.history else self.prompt


@dataclass
class ToolRequest:
    """A tool call awaiting permission.

    Attributes:
        tool: Native tool name (e.g. ``Bash``, ``commandExecution``).
        kind: Normalized category used by danger rules.
        input: Raw tool input as reported by the agent.
        command: Shell command line, for ``shell`` requests.
        paths: Files touched, for ``write``/``read`` requests.
        summary: One-line human description.
    """

    tool: str
    kind: ToolKind
    input: dict = field(default_factory=dict)
    command: str | None = None
    paths: list[str] = field(default_factory=list)
    summary: str = ""


Approver = Callable[[ToolRequest], Awaitable[bool]]
"""Decides whether a tool call may run. May wait indefinitely for a human."""


@dataclass(frozen=True)
class TextDelta:
    """A chunk of the agent's reply text."""

    text: str


@dataclass(frozen=True)
class Thinking:
    """A chunk of the agent's visible reasoning."""

    text: str


@dataclass(frozen=True)
class ToolStarted:
    """The agent started a tool call."""

    id: str
    name: str
    summary: str = ""
    input: dict = field(default_factory=dict)
    parent: str | None = None
    """Id of the subagent tool call (e.g. ``Task``) that made this call, if any."""


@dataclass(frozen=True)
class ToolFinished:
    """A tool call finished."""

    id: str
    ok: bool = True
    output: str = ""


@dataclass(frozen=True)
class SessionId:
    """The native session id to pass as ``resume`` next turn."""

    value: str


@dataclass(frozen=True)
class Usage:
    """Token accounting reported during a turn; ``None`` fields are unknown.

    Attributes:
        context_tokens: Tokens in the model's context at the latest call.
        context_window: Context size of the model.
        input_tokens: Input tokens billed for this turn.
        output_tokens: Output tokens generated in this turn.
        cache_read_tokens: Prompt-cache read tokens, when reported separately.
        cache_creation_tokens: Prompt-cache write tokens, when reported.
        cost_usd: Cost of this turn in US dollars.
    """

    context_tokens: int | None = None
    context_window: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    cost_usd: float | None = None


@dataclass(frozen=True)
class TurnDone:
    """The turn finished normally."""

    text: str = ""


@dataclass(frozen=True)
class TurnError:
    """The turn failed or was interrupted."""

    message: str
    interrupted: bool = False


Event = TextDelta | Thinking | ToolStarted | ToolFinished | SessionId | Usage | TurnDone | TurnError


class TurnControl:
    """Lets the caller interrupt a running turn."""

    def __init__(self) -> None:
        """Creates an un-interrupted control."""
        self.interrupted = asyncio.Event()

    def interrupt(self) -> None:
        """Requests the turn to stop as soon as possible."""
        self.interrupted.set()


@dataclass(frozen=True)
class Option:
    """A selectable catalog entry."""

    id: str
    label: str


@dataclass(frozen=True)
class Catalog:
    """Models and reasoning efforts a driver supports.

    ``model_efforts`` optionally maps each model ``id`` to the specific list of
    efforts that model accepts (an empty list means the model has no tunable
    reasoning effort). Models absent from ``model_efforts`` fall back to
    ``efforts``.
    """

    models: list[Option]
    efforts: list[Option]
    default_model: str | None = None
    default_effort: str | None = None
    model_efforts: dict[str, list[Option]] = field(default_factory=dict)


@dataclass(frozen=True)
class DriverStatus:
    """Whether a driver's CLI is usable on this machine.

    Attributes:
        available: The CLI runs.
        version: First line of its version output.
        detail: Path of the CLI, or why it is unavailable.
        found: The executable is on PATH, even if it does not run; such a CLI
            needs repairing rather than installing.
    """

    available: bool
    version: str | None = None
    detail: str = ""
    found: bool = False


class HarnessDriver(Protocol):
    """Interface every harness implements."""

    name: str
    label: str

    async def detect(self) -> DriverStatus:
        """Reports whether the CLI is installed."""
        ...

    async def catalog(self) -> Catalog:
        """Lists the models and efforts the CLI offers."""
        ...

    def run(
        self, req: TurnRequest, approver: Approver, control: TurnControl
    ) -> AsyncIterator[Event]:
        """Runs one turn, yielding events until TurnDone or TurnError."""
        ...


SHELL_TOOLS = {"Bash", "BashOutput", "KillShell", "shell", "execute", "terminal"}
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit", "edit", "write"}
READ_TOOLS = {"Read", "Glob", "Grep", "LS", "read", "search", "fetch", "WebFetch", "WebSearch"}


def classify_tool(tool: str, tool_input: dict) -> ToolRequest:
    """Builds a :class:`ToolRequest` from a native tool name and input.

    Args:
        tool: Native tool name.
        tool_input: Native tool input.

    Returns:
        A normalized request with ``kind``, ``command`` and ``paths`` filled in.
    """
    paths = [
        str(tool_input[k])
        for k in ("file_path", "path", "notebook_path")
        if isinstance(tool_input.get(k), str)
    ]
    if tool in SHELL_TOOLS:
        command = str(tool_input.get("command", ""))
        return ToolRequest(tool, "shell", tool_input, command=command, summary=command[:200])
    if tool in WRITE_TOOLS:
        return ToolRequest(
            tool, "write", tool_input, paths=paths, summary=f"{tool} {' '.join(paths)}"
        )
    if tool in READ_TOOLS:
        return ToolRequest(
            tool, "read", tool_input, paths=paths, summary=f"{tool} {' '.join(paths)}"
        )
    if tool.startswith("mcp__"):
        return ToolRequest(tool, "mcp", tool_input, summary=tool)
    return ToolRequest(tool, "other", tool_input, paths=paths, summary=tool)
