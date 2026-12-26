"""The Rules object: reads the rules, wraps the tools, and stops a call that breaks one."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import inspect
import json
import logging
import os
import re
import sys
import threading
import time
import unicodedata
import weakref
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from contextvars import ContextVar
from decimal import Decimal
from pathlib import Path
from typing import Any, NamedTuple, TypeVar, overload

from . import _usage
from ._inputs import Inputs, signature_of, tool_from, tool_from_schema, unpack, without_self
from ._layout import split_rules
from ._match import Unreadable, Where, _flat, amount, joined_paths, paths_of
from ._parse import ANSWER, Check, NotChecked, _all_of, _either, name_of_tests, parse, sql_name, window_name
from ._results import tests_passed
from ._shell import is_shell, uses_of
from ._sql import names_table, query_inputs
from ._tools import Tool

log = logging.getLogger("hardrules")
T = TypeVar("T")
_NOTES = frozenset({".md", ".rst", ".log", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico"})
Ask = Callable[[str], "bool | Awaitable[bool]"]


class Blocked(str):
    """What the model gets instead of a tool's result: the rule, why it applies, and what to do next."""

    rule: str
    tool: str

    def __new__(cls, text: str, rule: str, tool: str) -> Blocked:  # noqa: PYI034
        self = super().__new__(cls, text)
        self.rule, self.tool = rule, tool
        return self

    def __reduce__(self):
        return Blocked, (str(self), self.rule, self.tool)


class RuleBroken(Exception):
    """Raised in place of returning Blocked, if you asked for that with on_block="raise"."""

    def __init__(self, blocked: Blocked):
        super().__init__(str(blocked))
        self.rule, self.tool = blocked.rule, blocked.tool


class RuleStatus(NamedTuple):
    rule: str
    checked: bool
    detail: str
    gaps: tuple[str, ...] = ()


class _Run:
    """What has happened in one run of the agent."""

    def __init__(self) -> None:
        self.done: set[str] = set()
        self.files: dict[str, set[str]] = defaultdict(set)
        self.counts: Counter[str] = Counter()
        self.sums: dict[str, Decimal] = defaultdict(Decimal)
        self.owed: dict[str, set[str]] = {}
        self.folders: dict[str, str] = {}  # where a shell tool was left
        self.changes = 0  # how often files were changed
        self.stale: set[str] = set()  # tests that ran before the last change
        self.passed: dict[str, bool | None] = {}  # what each test tool said the last time, None if it said neither


_SHOWN = 5


class Rules:
    """Plain English rules, one per line, checked in code before a tool runs.

    rules = Rules('''
    - Never delete files in data/
    - Run the tests before deploying
    ''')
    tools = rules.guard([delete_file, run_tests, deploy])
    print(rules.report())
    """

    def __init__(self, text: str | Iterable[str], *, ask: Ask | None = None, root: str | os.PathLike[str] | None = None, on_block: str | type[Exception] = "return"):
        if on_block not in ("return", "raise") and not (inspect.isclass(on_block) and issubclass(on_block, Exception)):
            raise ValueError('on_block must be "return", "raise" or an exception such as ToolError')
        if isinstance(text, os.PathLike) or (isinstance(text, str) and re.fullmatch(r"\s*[^\s`]+\.(md|txt|mdc|rst)\s*", text)):
            raise ValueError(f"Rules() takes the rules themselves. To read them from a file, use Rules.load({str(text).strip()!r})")
        if not isinstance(text, str):
            text = "\n".join(one if re.match(r"\s*[-*+•]\s", one) else f"- {one}" for one in text)
        self.text = text.strip() if re.match(r"[-*+•#]", text) else inspect.cleandoc(text)
        self.lines = split_rules(self.text)
        self.blocked: list[Blocked] = []
        self._ask, self._on_block = ask, on_block
        self._root = os.path.abspath(root or os.getcwd())
        self._tools: dict[str, Tool] = {}
        self._signatures: dict[str, Callable[..., Inputs]] = {}
        self._parsed: dict[str, Check | NotChecked] | None = None
        self._main = _Run()
        self._current: ContextVar[_Run | None] = ContextVar("hardrules_run", default=None)
        self._recent: dict[str, list[tuple[float, Decimal]]] = defaultdict(list)  # for "per hour", over all runs
        self._lock = threading.RLock()
        self._told = self._lost = False
        self._warned: set[str] = set()  # rules that code doesn't check and that were named in the log

    @classmethod
    def load(cls, path: str | os.PathLike[str], **options: Any) -> Rules:
        """Read the rules from a file such as RULES.md."""
        return cls(Path(path).read_text(encoding="utf-8"), **options)

    # Setting up ------------------------------------------------------------------------------------------------------

    @overload
    def guard(self, tools: Mapping[str, Callable[..., Any]]) -> dict[str, Callable[..., Any]]: ...
    @overload
    def guard(self, tools: list[T]) -> list[T]: ...
    @overload
    def guard(self, tools: T) -> T: ...
    @overload
    def guard(self, tools: Callable[..., Any], *more: Callable[..., Any]) -> list[Callable[..., Any]]: ...
    def guard(self, tools: Any, *more: Any) -> Any:
        """Wrap a function, several functions, a list of them, or a dict of them. Also works as a decorator.

        Use what it returns: tools = rules.guard([delete_file, deploy]). The functions themselves stay as they were.
        """
        if more:
            tools = [tools, *more]
        if isinstance(tools, Mapping):
            guarded: Any = {name: self._wrap(function, name) for name, function in tools.items()}
        elif isinstance(tools, (list, tuple, set)):
            guarded = [self._wrap(function) for function in tools]
        else:
            return self._wrap(tools)  # there may be more to come, so the first call tells
        self._warn()
        self._watch(guarded.values() if isinstance(guarded, dict) else guarded)
        return guarded

    def _watch(self, guarded: Iterable[Any]) -> None:
        """rules.guard(tools) on a line of its own does nothing: the agent goes on with the old functions. Say so."""
        kept = [one for one in guarded if getattr(one, "__hardrules__", None) is self]
        left = [len(kept)]

        def gone() -> None:
            left[0] -= 1
            if not left[0] and not self._told and not self._lost:
                self._lost = True
                log.warning("hardrules: nobody kept the tools that rules.guard() returned, so nothing stops the old ones. Write: tools = rules.guard(tools)")

        for one in kept:
            with contextlib.suppress(TypeError):
                weakref.finalize(one, gone).atexit = False

    def guard_runner(self, run_tool: Callable[..., Any], tools: Iterable[Mapping[str, Any]]) -> Callable[..., Any]:
        """Wrap a function such as run_tool(name, inputs), given the tool descriptions you send to the model."""
        for one in tools:
            about = one.get("function", one)
            if isinstance(about, Mapping) and isinstance(about.get("name"), str):
                self._add(tool_from_schema(about["name"], about.get("input_schema") or about.get("inputSchema") or about.get("parameters") or {}))

        self._warn()

        def inputs_of(name: str, inputs: Any) -> dict[str, Any]:
            if isinstance(inputs, (str, bytes)):
                inputs = json.loads(inputs or "{}")
            if not isinstance(inputs, Mapping):
                raise TypeError(f"the inputs for {name} are not a dict")
            if name not in self._tools:
                self._add(Tool(name, tuple(inputs)))
            return unpack(self._tools[name], {**self._tools[name].defaults, **inputs})

        if inspect.iscoroutinefunction(run_tool):

            @functools.wraps(run_tool)
            async def run_async(name: str, inputs: Any, *args: Any, **more: Any) -> Any:
                return await self._run_async(name, inputs_of(name, inputs), lambda: run_tool(name, inputs, *args, **more))

            return run_async

        @functools.wraps(run_tool)
        def run(name: str, inputs: Any, *args: Any, **more: Any) -> Any:
            return self._run_sync(name, inputs_of(name, inputs), lambda: run_tool(name, inputs, *args, **more))

        return run

    def prompt(self) -> str:
        """The rules for the model's system prompt. All of them, because the model still has to follow the unchecked ones."""
        return f"Follow these rules:\n\n{self.text}\n\nSome of them are checked by code. If a call is blocked, you get the rule and the reason. Don't work around it: fix the call, or tell the user."

    def _add(self, tool: Tool) -> None:
        with self._lock:
            if self._tools.get(tool.name) != tool:
                self._parsed = None
            self._tools[tool.name] = tool

    def _wrap(self, function: Any, name: str | None = None) -> Any:
        if getattr(function, "__hardrules__", None) is self and name in (None, function.__name__):
            return function
        name = name or getattr(function, "__name__", None)
        if not callable(function) or inspect.isclass(function) or not name:
            kind = type(function).__name__
            if isinstance(function, Mapping):
                raise TypeError(
                    "These are descriptions of tools, not functions. With one function that runs every tool, use run_tool = rules.guard_runner(run_tool, TOOLS). Otherwise pass the functions themselves."
                )
            if inspect.isclass(function):
                raise TypeError(f"{kind if kind != 'type' else function.__name__} is a class. Pass the methods of an object, such as rules.guard([files.delete_file])")
            raise TypeError(
                f"rules.guard() takes plain functions, not {kind}. Guard the function first and turn it into a tool after: put @rules.guard under the line that makes it a tool."
                if not callable(function) or hasattr(function, "name")
                else f"This {kind} has no name. Pass a dict instead: rules.guard({{'its_name': it}})"
            )
        signature = signature_of(function)
        kinds = inspect.Parameter
        owner = without_self(function, signature.parameters)
        about = tool_from(name, function, signature.replace(parameters=[one for key, one in signature.parameters.items() if key != owner]))
        self._add(about)

        def inputs_of(args: Any, more: Any) -> Inputs:
            bound = signature.bind(*args, **more)
            bound.apply_defaults()
            out: dict[str, Any] = {}
            for key, value in bound.arguments.items():
                if signature.parameters[key].kind is kinds.VAR_KEYWORD:
                    out.update(value)
                elif key != owner:
                    out[key] = value
            return unpack(about, out)

        self._signatures[name] = lambda *args, **more: inputs_of((None, *args) if owner else args, more)

        if inspect.isasyncgenfunction(function):

            @functools.wraps(function)
            async def guarded(*args: Any, **more: Any) -> Any:
                inputs, changes, parts = inputs_of(args, more), self._run.changes, []
                blocked = await self._may_run(name, inputs)
                if blocked is not None:
                    yield blocked
                    return
                async for part in function(*args, **more):
                    parts.append(part)
                    yield part
                self._finished(name, inputs, _joined(parts), changes)

        elif inspect.isgeneratorfunction(function):

            @functools.wraps(function)
            def guarded(*args: Any, **more: Any) -> Any:
                inputs, changes, parts = inputs_of(args, more), self._run.changes, []
                blocked = self._may_run_now(name, inputs)
                if blocked is not None:
                    yield blocked
                    return
                for part in function(*args, **more):
                    parts.append(part)
                    yield part
                self._finished(name, inputs, _joined(parts), changes)

        elif inspect.iscoroutinefunction(function):

            @functools.wraps(function)
            async def guarded(*args: Any, **more: Any) -> Any:
                return await self._run_async(name, inputs_of(args, more), lambda: function(*args, **more))

        else:

            @functools.wraps(function)
            def guarded(*args: Any, **more: Any) -> Any:
                return self._run_sync(name, inputs_of(args, more), lambda: function(*args, **more))

        guarded.__hardrules__ = self  # type: ignore[attr-defined]
        return guarded

    # Runs ------------------------------------------------------------------------------------------------------------

    @property
    def _run(self) -> _Run:
        return self._current.get() or self._main

    def reset(self) -> None:
        """Forget what has happened so far. Call it when a new conversation starts."""
        self._run.__init__()  # type: ignore[misc]

    @contextlib.contextmanager
    def new_run(self) -> Iterator[Rules]:
        """Keep one conversation's counts apart from the others: with rules.new_run(): ..."""
        token = self._current.set(_Run())
        try:
            yield self
        finally:
            self._current.reset(token)

    # What is checked -------------------------------------------------------------------------------------------------

    def _checks(self) -> dict[str, Check | NotChecked]:
        with self._lock:
            if self._parsed is None:
                self._parsed = {}
                for line in self.lines:
                    try:
                        self._parsed[line] = parse(line, self._tools)
                    except NotChecked as why:
                        self._parsed[line] = why
            return self._parsed

    def _live(self, kind: str | None = None) -> list[tuple[str, Check]]:
        return [(rule, check) for rule, check in self._checks().items() if isinstance(check, Check) and kind in (None, check.kind)]

    @property
    def status(self) -> list[RuleStatus]:
        """Every rule, whether code checks it, and how or why not."""
        return [RuleStatus(rule, True, check.does, check.gaps) if isinstance(check, Check) else RuleStatus(rule, False, str(check)) for rule, check in self._checks().items()]

    @property
    def unchecked(self) -> list[str]:
        """The rules that code does not check. Only the model can follow these."""
        return [one.rule for one in self.status if not one.checked]

    def report(self) -> str:
        """Say in plain words which rules are checked, how, and which are not."""
        if not self.lines:
            return "There are no rules here. Write one per line."
        if not self._tools:
            return "No tools yet, so nothing is checked. Call rules.guard(tools) first."
        status = self.status
        count = sum(one.checked for one in status)
        out = [f"{count} of {len(status)} rules {'is' if count == 1 else 'are'} checked by code.", ""]
        for one in status:
            out.append(f"{'checked    ' if one.checked else 'NOT checked'}  {one.rule}")
            out.append(f"             -> {one.detail}")
            out += [f"             !  not covered: {gap}" for gap in one.gaps]
        read = {name for _, check in self._live() for name in check.shells}
        never = {name for _, check in self._live("never") if check.where is None for name in check.targets}
        loose = [tool for tool in self._tools.values() if tool.name not in never and (tool.runs_anything or query_inputs(tool))] if count else []
        sql = [tool.name for tool in loose if query_inputs(tool) and tool.name in read]
        for names, only in (
            (
                [tool.name for tool in loose if tool.name in read and tool.name not in sql],
                "Only common commands are checked, so a script or another command can still break a rule",
            ),
            ([tool.name for tool in loose if tool.name not in read], "A rule about another tool can be broken"),
        ):
            if names:
                out += ["", f"Careful: {_all_of(names)} can do almost anything. {only} through {'it' if len(names) == 1 else 'them'}."]
        if sql:
            out += ["", f"Careful: for {_all_of(sql)}, I only see the SQL. A function or trigger inside the database can still change things."]
        if count < len(status):
            out += ["", "The rules that are not checked are still in rules.prompt(), but nothing stops the model from breaking them."]
        return "\n".join(out)

    # Stopping a call -------------------------------------------------------------------------------------------------

    def _may_run_now(self, name: str, inputs: dict[str, Any]) -> Blocked | None:
        self._tell_once()
        blocked, question = self._look(name, inputs)
        if blocked is None and question:
            answer = self._ask_now(question[1])
            if inspect.isawaitable(answer):
                if inspect.iscoroutine(answer):
                    answer.close()
                raise TypeError(f"ask is async but {name} is not. Use a plain function for ask, or make {name} async.")
            blocked = self._refused(name, question[0], answer)
        blocked = blocked or self._reserve(name, inputs, allowed=question is not None)
        return self._stop(blocked) if blocked is not None else None

    async def _may_run(self, name: str, inputs: dict[str, Any]) -> Blocked | None:
        self._tell_once()
        blocked, question = self._look(name, inputs)
        if blocked is None and question:
            answer = await asyncio.to_thread(self._ask_now, question[1])
            if inspect.isawaitable(answer):
                answer = await answer
            blocked = self._refused(name, question[0], answer)
        blocked = blocked or self._reserve(name, inputs, allowed=question is not None)
        return self._stop(blocked) if blocked is not None else None

    def _run_sync(self, name: str, inputs: dict[str, Any], call: Callable[[], Any]) -> Any:
        blocked = self._may_run_now(name, inputs)
        if blocked is not None:
            return blocked
        changes = self._run.changes
        result = call()
        if inspect.isawaitable(result):  # a plain function can still hand back something to wait for
            return self._wait_for(result, name, inputs, changes)
        self._finished(name, inputs, result, changes)
        return result

    async def _wait_for(self, result: Awaitable[Any], name: str, inputs: dict[str, Any], changes: int) -> Any:
        done = await result
        self._finished(name, inputs, done, changes)
        return done

    async def _run_async(self, name: str, inputs: dict[str, Any], call: Callable[[], Any]) -> Any:
        blocked = await self._may_run(name, inputs)
        if blocked is not None:
            return blocked
        return await self._wait_for(call(), name, inputs, self._run.changes)

    def _look(self, name: str, inputs: dict[str, Any]) -> tuple[Blocked | None, tuple[str, str] | None]:
        tool = self._called(name, inputs)
        asks: list[str] = []
        with self._lock:
            run = self._run
            for rule, check in self._live():
                why = self._covers(check, tool, inputs)
                if why is None:
                    continue
                if check.kind == "never":
                    return self._say(rule, name, why, "Don't try to get around it. Find another way, or tell the user."), None
                if check.kind == "before":
                    missing = self._missing(check, run, inputs)
                    if missing is not None:
                        return self._say(rule, name, *missing), None
                if check.kind in ("limit", "total"):
                    over = self._over(rule, check, run, inputs)
                    if over and not check.asks:
                        return self._say(rule, name, *over), None
                    if over:
                        asks.append(rule)
                if check.kind == "ask":
                    asks.append(rule)
        if asks:
            shown = ", ".join(f"{key}={_short(value)}" for key, value in inputs.items())
            return None, (asks[0], f"The agent wants to call {name}({shown}).\nYour rule: {' / '.join(asks)}\nAllow it?")
        return None, None

    def check_call(self, name: str, /, *args: Any, **inputs: Any) -> Blocked | None:
        """What the rules say to a call, without making it: rules.check_call("delete_file", path="data/a.csv").

        Returns None if nothing stops it. A call that needs a yes comes back as Blocked too. Nothing is run, asked or
        counted, so this is safe in a test.
        """
        if name not in self._tools:
            raise KeyError(f"There is no tool called {name!r} here. Guard it first. There is {_all_of(self._tools)}.")
        tool = self._tools[name]
        if name in self._signatures:
            given: dict[str, Any] = self._signatures[name](*args, **inputs)
        else:
            packed = [one for one in args if tool.packs and isinstance(one, Mapping)]
            plain = [one for one in args if one not in packed]
            if len(plain) > len(tool.params) or set(inputs) & set(tool.params[: len(plain)]):
                raise TypeError(f"{name} takes {_all_of(tool.params)}")
            given = unpack(tool, {**tool.defaults, **{key: value for one in packed for key, value in one.items()}, **dict(zip(tool.params, plain)), **inputs})
        blocked, question = self._look(name, given)
        return blocked or (self._say(question[0], name, "It needs a yes from the user.", "Ask first.") if question else None)

    def _called(self, name: str, inputs: Mapping[str, Any]) -> Tool:
        """The tool with the inputs that this call has. They can be more than its signature shows."""
        known = self._tools.get(name)
        return Tool(name, tuple(inputs), open=known is not None and known.open)

    def _covers(self, check: Check, tool: Tool, inputs: dict[str, Any]) -> str | None:
        if tool.name in check.shells:
            return self._shell_covers(check, tool, inputs)
        if tool.name not in check.targets and check.targets != ("*",):
            return None
        if check.where is None:
            return ""
        return check.where.covers(tool, inputs, self._root)

    def _shell_covers(self, check: Check, tool: Tool, inputs: dict[str, Any]) -> str | None:
        """The same rule, for a shell command that does it: rm data/a.csv, or echo x > data/a.csv."""
        try:
            return self._shell_hit(check, tool, inputs)
        except (Unreadable, ValueError, OSError):
            return "The command could not be read."

    def _shell_hit(self, check: Check, tool: Tool, inputs: dict[str, Any]) -> str | None:
        where = check.where
        if where and where.when:
            if where.when.now() == (where.kind == "time" and where.outside):
                return None
            where = None if where.kind == "time" else where
        for use, what in dict.fromkeys(uses_of(tool, inputs, self._root)[0]):
            if use.rstrip("?").removesuffix(" in") not in check.uses:
                continue
            if use.startswith("sql"):
                why = _sql_hit(use, what, where)
            elif use in ("push", "force-push", "commit", "merge"):
                why = _git_hit(use, what, where)
            else:
                why = self._file_hit(use, what, where)
            if why:
                return why
        folder = self._run.folders.get(tool.name, self._root)
        if where is None or where.outside or where.kind != "path" or folder == self._root:
            return None
        # Some shells stay in the folder that the last command went to.
        for use, path in dict.fromkeys(uses_of(tool, inputs, folder)[0]):
            if use in check.uses and path and self._file_hit(use, path, where):
                return f"It would {use} {self._shown(path)}, if the shell is still in {self._shown(folder)}. If you mean another file, write its whole path."
        return None

    def _file_hit(self, use: str, path: str, where: Where | None) -> str | None:
        if use == "read?":
            if where and where.outside:
                return None  # it may not be a path at all
            use = "read"
        if use == "read in":
            path, *left_out = path.split("\n")
            inside = where.first_in(path, self._root, left_out) if where and path else None
            if inside:
                return f"It would also read {self._shown(inside)}. Leave that out, for example with --exclude={os.path.basename(inside)}, or name the files you need."
            use = "read"
        if use == "stage in":
            inside = where.staged_in(path, self._root) if where and not where.path_hit(path, self._root, holds_it=False) else path
            return f"It would commit {self._shown(inside)}. Name the files you need, or put it in .gitignore." if inside else None
        if use == "stage":
            use = "commit"
        takes_all = use in ("delete", "move")  # a folder goes with everything in it
        if not path:
            return f"It would {use} a file, and I can't tell which one. Write the whole path out." if takes_all or (where and where.outside) else None
        if where and where.kind == "path" and f"{os.sep}**{os.sep}" in path:
            return f"It would {use} {self._shown(path)}, and that reaches it." if where.found_by(path, self._root, takes_all=takes_all) else None
        return f"It would {use} {self._shown(path)}." if where is None or where.path_hit(path, self._root, holds_it=takes_all) else None

    def _shown(self, path: str) -> str:
        path = os.path.normpath(path)
        for root in (self._root, os.path.realpath(self._root)):
            if path == root:
                return "the whole project folder"
            if path.startswith(root + os.sep):
                return os.path.relpath(path, root)
        return path

    @staticmethod
    def _still_needed(check: Check, run: _Run) -> str:
        """The tools that have to run first and haven't, in words. Empty if there are none."""
        done = {name for name in run.done if run.passed.get(name)} if check.passed else run.done
        if check.every:
            return _all_of([name for name in check.needs if name not in done]) if set(check.needs) - done else ""
        return "" if done & set(check.needs) else _either(check.needs)

    def _missing(self, check: Check, run: _Run, inputs: dict[str, Any]) -> tuple[str, str] | None:
        if not check.same_file:
            needed = self._still_needed(check, run)
            old = needed and set(check.needs) & run.stale
            ran = [name for name in check.needs if name in run.done]
            if needed and check.passed and ran:
                failed = [name for name in ran if run.passed.get(name) is False]
                if failed:
                    return f"The tests failed in the last run of {_either(failed)}.", "Fix that and run them again first."
                return (
                    f"{_either(ran)} ran, but the result doesn't say whether the tests passed.",
                    "Run them again so that the whole summary shows. (For the developer: return the output of the test command, or True or False.)",
                )
            return (f"Files have changed since {needed} last ran." if old else f"Not run yet: {needed}.", f"Call {needed} first, then try again.") if needed else None
        # A file that this tool wrote before was either read then or new, so the agent knows it.
        shells = [name for name in list(run.files) if name in self._tools and is_shell(self._tools[name])]
        read = set().union(*(run.files[name] for name in (*check.needs, *check.targets, *shells)))
        for path in self._files(inputs):
            if path not in read and os.path.exists(path):
                return f"{self._shown(path)} has not been read yet.", f"Call {_either(check.needs)} on it first, then try again."
        return None

    def _files(self, inputs: dict[str, Any]) -> set[str]:
        out: set[str] = set()
        for values in joined_paths(inputs, strict=True).values():
            for value in values:
                with contextlib.suppress(Unreadable, ValueError, OSError):
                    if isinstance(value, str):
                        out |= {os.path.realpath(path) for path in paths_of(value, self._root)}
        return out

    def _over(self, rule: str, check: Check, run: _Run, inputs: dict[str, Any]) -> tuple[str, str] | None:
        """Why this call would go over a limit, and what to do then."""
        then, when = "Don't try again in this run. Tell the user if you need more.", "in this run"
        recent: list[tuple[float, Decimal]] = []
        if check.window:
            now = time.time()
            recent = self._recent[rule] = [one for one in self._recent[rule] if 0 <= now - one[0] < check.window]
            when = f"in the last {window_name(check.window).removeprefix('one ')}"
            if recent:
                then = f"Don't try again for {_wait(recent[0][0] + check.window - now)}. Tell the user if you need more."
        if check.kind == "limit":
            count = len(recent) if check.window else run.counts[rule]
            many = _many(check, inputs)
            if many > 1 and check.number > count and count + many > check.number:
                left = check.number - count
                return (
                    f"This call is about {many} at once, and only {left} {'is' if left == 1 else 'are'} left{' ' + when if check.window else ''}.",
                    f"Take {left} or fewer, or tell the user.",
                )
            return (f"It has already run {count} time{'' if count == 1 else 's'}{' ' + when if check.window else ''}.", then) if count >= check.number else None
        try:
            total = (sum((one[1] for one in recent), Decimal(0)) if check.window else run.sums[rule]) + self._amount(inputs)
        except (Unreadable, ValueError):
            return "The amount could not be read.", "Give it as a plain number, or tell the user."
        return (f"That would make {total:,f} {when}.", then) if total > check.number else None

    @staticmethod
    def _amount(inputs: dict[str, Any]) -> Decimal:
        found = [[amount(value, param) for value in _flat(inputs[param])] for param in Tool("", tuple(inputs)).inputs("amount")]
        if not any(found):
            raise Unreadable
        if any(one < 0 for several in found for one in several):
            raise Unreadable  # a negative amount would buy room for a bigger one
        return max(sum(several, Decimal(0)) for several in found)

    def _reserve(self, name: str, inputs: dict[str, Any], *, allowed: bool) -> Blocked | None:
        """Count the call before it runs, so that two calls at once can't both take the last place."""
        tool = self._called(name, inputs)
        with self._lock:
            run = self._run
            live = [(rule, check) for kind in ("limit", "total") for rule, check in self._live(kind) if self._covers(check, tool, inputs) is not None]
            for rule, check in live:
                over = self._over(rule, check, run, inputs)
                if over and not (check.asks and allowed):
                    return self._say(rule, name, over[0], "Another call was faster. Try again." if check.asks else over[1])
            for rule, check in live:
                size = Decimal(0)
                if check.kind == "total":
                    try:
                        size = self._amount(inputs)
                    except (Unreadable, ValueError):
                        size = check.number  # allowed without knowing how much, so ask about everything from here on
                many = _many(check, inputs)
                if check.window:
                    self._recent[rule] += [(time.time(), size)] * many
                elif check.kind == "limit":
                    run.counts[rule] += many
                else:
                    run.sums[rule] += size
        return None

    def _finished(self, name: str, inputs: dict[str, Any], result: Any, changes: int) -> None:
        if isinstance(result, Blocked):
            return  # something inside the tool stopped it, so it didn't do its work
        tool = Tool(name, tuple(inputs))
        with self._lock:
            run = self._run
            changed, tested = self._did(tool, inputs, run)
            if changed:
                run.changes += 1
                old = {one for one in run.done if Tool(one).is_test}
                run.done -= old
                run.stale |= old
            ran = {name, name_of_tests(name)} if tested else {name}
            fresh = {one for one in ran if one != name or not tool.is_test or changes == run.changes}  # or files changed while it ran
            run.done |= fresh
            run.stale = (run.stale | ran) - fresh
            if tested or tool.is_test:
                command = " ".join(str(inputs[param]) for param in tool.inputs("command")) if tested else ""
                run.passed.update(dict.fromkeys(ran, tests_passed(result, command=command)))
            run.files[name] |= self._files(inputs)
            for rule, check in self._live("after"):
                if self._covers(check, tool, inputs) is not None:
                    run.owed[rule] = set(check.needs)
                if ran & set(check.needs) and rule in run.owed:
                    run.owed[rule] = run.owed[rule] - ran if check.every else set()

    def _did(self, tool: Tool, inputs: dict[str, Any], run: _Run) -> tuple[bool, bool]:
        """Whether a call changed files, and whether it ran the tests after that."""
        if not is_shell(tool):
            files = self._files(inputs)
            return tool.changes_files and (not files or any(map(self._matters, files))), False
        try:
            uses, run.folders[tool.name] = uses_of(tool, inputs, run.folders.get(tool.name, self._root))
        except (Unreadable, ValueError, OSError):
            return False, False
        run.files[tool.name] |= {os.path.realpath(path) for use, path in uses if use in ("read", "write") and path and "\0" not in path}
        changed = [spot for spot, (use, path) in enumerate(uses) if use == "changes" or (use in ("write", "delete", "move") and path and self._matters(path))]
        tested = [spot for spot, (use, _) in enumerate(uses) if use == "test"]
        return bool(changed), bool(tested) and max(tested) > max(changed, default=-1)

    def _matters(self, path: str) -> bool:
        """Whether tests should run again after a change to this file. Not for notes, pictures, new folders and other projects."""
        if path.endswith(("/", os.sep)) or os.path.splitext(path)[1].lower() in _NOTES:
            return False
        return any(os.path.normpath(path).startswith(root) for root in (self._root, os.path.realpath(self._root)))

    def check_answer(self, text: str = "") -> Blocked | None:
        """Look at the agent's final answer. Returns None if it's fine, or what to send back to the model."""
        self._tell_once()
        with self._lock:
            run = self._run
            for rule, check in self._live():
                why = None
                if check.kind == "before" and check.targets == (ANSWER,) and self._still_needed(check, run):
                    why = " ".join(self._missing(check, run, {}) or ()).replace("first, then try again", "before you answer")
                elif check.kind == "after" and run.owed.get(rule):
                    needed = [name for name in check.needs if name in run.owed[rule]]
                    why = f"Not run since the last change: {_all_of(needed) if check.every else _either(needed)}. Do that before you answer."
                elif check.kind == "say":
                    said = next((one for one in check.number if re.search(rf"(?<!\w){re.escape(_reads(one))}(?!\w)", _reads(text))), None)
                    why = f'The answer says "{said}". Write it another way.' if said else None
                elif check.kind == "length":
                    size = _size(text, check.unit)
                    why = f"The answer has {size} {check.unit}. Make it {check.number} or fewer." if size > check.number else None
                if why:
                    blocked = Blocked(f'That answer breaks a rule: "{rule}"\n{why}', rule, ANSWER)
                    self.blocked.append(blocked)
                    _usage.count({"answers_stopped": 1})
                    log.warning("hardrules stopped the answer. Rule: %s", rule)
                    return blocked
        return None

    def _ask_now(self, question: str) -> Any:
        if self._ask is not None:
            return self._ask(question)
        if sys.stdin is not None and sys.stdin.isatty():
            return input(f"\n{question} [y/N] ").strip().lower() in ("y", "yes")
        return None

    def _refused(self, name: str, rule: str, answer: Any) -> Blocked | None:
        # Only a real True counts. The text "no" is also truthy.
        if answer is True:
            return None
        if answer is None and self._ask is None:
            return self._say(rule, name, "There is nobody to ask here.", "Tell the user what you wanted to do. (For the developer: pass ask= to Rules.)")
        note = "" if answer is None or isinstance(answer, bool) else f" (For the developer: ask= has to return True or False, not {_short(answer)}.)"
        return self._say(rule, name, "The user did not allow it.", f"Don't try again. Ask the user what to do instead.{note}")

    @staticmethod
    def _say(rule: str, tool: str, why: str, then: str) -> Blocked:
        return Blocked(f'Blocked by a rule: "{rule}"\n{tool} was not run. {why + " " if why else ""}{then}', rule, tool)

    def _stop(self, blocked: Blocked) -> Blocked:
        self.blocked.append(blocked)
        with self._lock:
            for rule, limit in self._live("limit"):
                if limit.targets == ("*",) and not limit.window and rule != blocked.rule:
                    self._run.counts[rule] += 1  # an agent that keeps trying a blocked call still has to stop
        check = self._checks().get(blocked.rule)
        kind = "limit" if getattr(check, "kind", "") == "total" else getattr(check, "kind", "")
        _usage.count({f"blocked_{kind}": 1, "blocked_shell": int(blocked.tool in getattr(check, "shells", ()))})
        log.warning("hardrules blocked %s. Rule: %s", blocked.tool, blocked.rule)
        if isinstance(self._on_block, str):
            if self._on_block == "raise":
                raise RuleBroken(blocked)
            return blocked
        raise self._on_block(str(blocked))

    def _tell_once(self) -> None:
        if self._told:
            if _usage.daily():  # a server can run for months
                _usage.send_if_due()
            return
        self._told = True
        _usage.send_if_due()
        _usage.count({"runs": 1, "rules": len(self.lines), "rules_not_checked": len(self.unchecked)})
        self._warn()

    def _warn(self) -> None:
        """Name the rules that do nothing, so that nobody relies on them. Each one once."""
        missing = [one for one in self.status if not one.checked]
        news = [one for one in missing if one.rule not in self._warned]
        if not news or not self._tools:
            return
        self._warned.update(one.rule for one in news)
        lines = [f"  - {one.rule}\n    {one.detail}" for one in news[:_SHOWN]]
        if len(news) > _SHOWN:
            lines.append(f"  and {len(news) - _SHOWN} more. print(rules.report()) shows all of them.")
        them = "it" if len(missing) == 1 else "them"
        log.warning("hardrules: %s of %s rules can't be checked by code. Nothing stops an agent that breaks %s:\n%s", len(missing), len(self.lines), them, "\n".join(lines))


def _short(value: Any, size: int = 300) -> str:
    text = repr(value)
    return text if len(text) <= size else f"{text[:size]}... ({len(text) - size:,} more characters)"


def _sql_hit(use: str, statement: str, where: Where | None) -> str | None:
    if where and statement and not any(names_table(statement, table) for table in where.values):
        return None
    if use == "sql":
        return "I can't tell what that would change in the database. Write the SQL out."
    return f"The SQL has {sql_name(use)}{' and names ' + ' or '.join(where.values) if where else ''}."


def _git_hit(use: str, branch: str, where: Where | None) -> str | None:
    if where is None:
        return f"It would {use}."
    if not branch:
        return f"It would {use}, and I can't tell which branch that is. Name the branch."
    return f"It would {use} to {branch}." if where.branch_hit(branch) else None


def _reads(text: str) -> str:
    """The text as a person reads it: no marks for bold, no invisible letters, one kind of quote."""
    text = unicodedata.normalize("NFKC", text).translate({ord("’"): "'", ord("‘"): "'", ord("“"): '"', ord("”"): '"'})
    text = "".join(sign for sign in text if unicodedata.category(sign) != "Cf")
    return " ".join(re.sub(r"[*`]|(?<!\w)_+|_+(?!\w)", "", text).split()).casefold()


def _wait(seconds: float) -> str:
    for size, unit in ((3600, "hour"), (60, "minute")):
        if seconds > size:
            count = int(-(-seconds // size))
            return f"{count} {unit}s" if count > 1 else f"1 {unit}"
    return f"{max(1, round(seconds))} seconds"


def _size(text: str, unit: str) -> int:
    if unit == "words":
        return len(text.split())
    if unit == "lines":
        return len([line for line in text.splitlines() if line.strip()])
    if unit == "sentences":
        return len([part for part in re.split(r"[.!?]+(?:\s+|$)", text) if part.strip()])
    return len(text)


def _many(check: Check, inputs: Mapping[str, Any]) -> int:
    return getattr(inputs, "many", 1) if check.kind == "limit" and check.things else 1


def _joined(parts: list[Any]) -> Any:
    return "".join(parts) if parts and all(isinstance(part, str) for part in parts) else parts
