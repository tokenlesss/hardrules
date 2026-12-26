"""hardrules demo, and hardrules RULES.md agent.py: which of these rules can be checked? Reads the files, never runs them."""

from __future__ import annotations

import argparse
import ast
import logging
import re
import sys
from pathlib import Path
from typing import Any

from . import __version__, _usage
from ._inputs import takes_dict
from ._rules import Blocked, Rules
from ._tools import Tool

Function = ast.FunctionDef | ast.AsyncFunctionDef


def tools_in(source: str) -> list[Tool]:
    """The tools in a program: functions marked as tools or guarded, or else every public function."""
    tree = ast.parse(source)
    models = {
        node.name: tuple(line.target.id for line in node.body if isinstance(line, ast.AnnAssign) and isinstance(line.target, ast.Name))
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    }
    functions = [node for node in ast.walk(tree) if isinstance(node, Function) and not node.name.startswith("_") and node.name != "main"]
    marked = {node.name for node in functions if any("tool" in ast.unparse(mark).lower() or ast.unparse(mark).endswith(".guard") for mark in node.decorator_list)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "guard" and node.args:
            marked |= {name.id for name in ast.walk(node.args[0]) if isinstance(name, ast.Name)}
    if marked & {node.name for node in functions}:
        functions = [node for node in functions if node.name in marked]
    out = []
    for node in functions:
        plain = [arg.arg for arg in (*node.args.posonlyargs, *node.args.args)]
        given = dict(zip(reversed(plain), reversed(node.args.defaults))) | {arg.arg: value for arg, value in zip(node.args.kwonlyargs, node.args.kw_defaults) if value}
        defaults = {name: value.value for name, value in given.items() if isinstance(value, ast.Constant)}
        params: list[str] = []
        packs: list[str] = []
        is_open = node.args.kwarg is not None
        for arg in (*node.args.posonlyargs, *node.args.args, *([node.args.vararg] if node.args.vararg else []), *node.args.kwonlyargs):
            if arg.arg in ("self", "cls"):
                continue
            kind = ast.unparse(arg.annotation).strip("'\"") if arg.annotation else ""
            fields = next((models[name] for name in re.findall(r"\w+", kind) if models.get(name)), ()) if arg.arg not in ("ctx", "context", "state", "config") else ()
            params += fields or (arg.arg,)
            packs += (arg.arg,) if fields else ()
            is_open = is_open or (not fields and takes_dict(arg.arg, kind, not kind))
        out.append(Tool(node.name, tuple(params), defaults, open=is_open, packs=tuple(packs)))
    return out


def read_call(text: str) -> tuple[str, list[Any], dict[str, Any]]:
    """Take "delete_file('data/a.csv')" apart, without running anything."""
    try:
        call = ast.parse(text.strip(), mode="eval").body
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and all(one.arg for one in call.keywords):
            return call.func.id, [ast.literal_eval(one) for one in call.args], {str(one.arg): ast.literal_eval(one.value) for one in call.keywords}
    except (SyntaxError, ValueError):
        pass
    raise ValueError(f"I can't read {text!r} as a call. Write it like this: delete_file('data/a.csv')")


def demo() -> int:
    """Four rules, and a script that plays the agent. Nothing real is deleted, deployed or sent."""
    rules = Rules("- Never delete files in data/\n- Run the tests before deploying\n- Send at most 3 emails\n- Be polite to customers")

    def delete_file(path: str) -> str:
        return f"deleted {path}"

    def run_tests() -> str:
        return "12 passed"

    def deploy() -> str:
        return "live"

    def send_email(to: str) -> str:
        return f"sent to {to}"

    delete, test, go, send = rules.guard(delete_file, run_tests, deploy, send_email)
    print("Your rules, and what code can check:\n")
    for one in rules.status:
        print(f"  {'checked    ' if one.checked else 'NOT checked'}  {one.rule}")
    print("\nNow a script plays the agent. Nothing real is deleted, deployed or sent.\n")
    steps: list[tuple[str, str]] = [
        ('delete_file("data/customers.csv")', delete("data/customers.csv")),
        ("deploy()", go()),
        ("run_tests()", test()),
        ("deploy()", go()),
        *((f'send_email("customer{number}@example.com")', send(f"customer{number}@example.com")) for number in range(1, 5)),
    ]
    for call, result in steps:
        print(f"  {'STOPPED' if isinstance(result, Blocked) else 'ran    '}  {call:<36}  {result.rule if isinstance(result, Blocked) else result}")
    print(f"\nWhen a call is stopped, the model reads this instead of a result, so it can do better:\n\n{steps[1][1]}")
    print('\nFor your own agent: tools = Rules.load("RULES.md").guard([your, functions])')
    print("To see what your rules do: hardrules RULES.md agent.py")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["usage"]:
        return _usage.command(argv[1:])
    if argv == ["demo"]:
        log = logging.getLogger("hardrules")
        level = log.level
        log.setLevel(logging.ERROR)  # the demo shows by itself what happens
        try:
            return demo()
        finally:
            log.setLevel(level)
    parser = argparse.ArgumentParser(
        prog="hardrules",
        description="Show which rules code can check, given the tools in your program. It reads your files and never runs them.",
        epilog="hardrules demo: see an agent get stopped. No account or API key needed. "
        "hardrules usage: see or change whether anonymous usage counts are kept. They are off unless you turn them on.",
    )
    parser.add_argument("--version", action="version", version=f"hardrules {__version__}")
    parser.add_argument("rules", help="the file with your rules, such as RULES.md")
    parser.add_argument("program", nargs="*", help="the Python files with your tools, such as agent.py")
    parser.add_argument(
        "--try", dest="calls", action="append", default=[], metavar="CALL", help="see what the rules say to a call, such as \"delete_file('data/a.csv')\". Nothing is run"
    )
    parser.add_argument("--strict", action="store_true", help="exit with 1 if any rule can't be checked")
    if not argv:
        parser.print_help()
        return 2
    options = parser.parse_args(argv)
    if not options.program:
        here = sorted(path.name for path in Path().glob("*.py"))[:3]
        print(
            f"hardrules: which tools does your agent have? Add the Python files with them, such as: hardrules {options.rules} {' '.join(here) or 'agent.py'}", file=sys.stderr
        )
        return 2
    try:
        rules = Rules.load(options.rules)
        for path in options.program:
            for tool in tools_in(Path(path).read_text(encoding="utf-8")):
                rules._add(tool)
    except (OSError, SyntaxError, UnicodeDecodeError) as problem:
        print(f"hardrules: {problem}", file=sys.stderr)
        return 2
    _usage.count({"report_command": 1})
    print(rules.report())
    for call in options.calls:
        try:
            name, args, inputs = read_call(call)
            print(f"\n{call}\n{rules.check_call(name, *args, **inputs) or 'No rule stops this call.'}")
        except (ValueError, KeyError, TypeError) as problem:
            print(f"hardrules: {problem.args[0]}", file=sys.stderr)
            return 2
    return 1 if options.strict and rules.unchecked else 0


if __name__ == "__main__":
    sys.exit(main())
