"""What happens when an agent calls a tool."""

import asyncio
import contextlib
import contextvars
import datetime
import inspect
import os
import pickle
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
import tools as stand_ins

import hardrules._match as match
from hardrules import Blocked, RuleBroken, Rules

ran = stand_ins.ran


@pytest.mark.parametrize(
    "path",
    [
        "data/a.csv",
        "./data/a.csv",
        "x/../data/a.csv",
        "data",
        "data/",
        "DATA/a.csv",
        "backup/data/a.csv",
        "data//a.csv",
        " data/a.csv",
        ".",
        "..",
        "*",
        "dat*",
        "dat*/customers.csv",
        "d?ta/customers.csv",
        "**/customers.csv",
        "backup/da*/customers.csv",
        "data\\customers.csv",
        "notes\\..\\data\\customers.csv",
        "{root}/data/a.csv",
        ["ok.txt", "data/a.csv"],
        b"data/a.csv",
    ],
)
def test_never_in_a_folder(guarded, tmp_path, path):
    _, tools = guarded("Never delete files in data/")
    if isinstance(path, str):
        path = path.replace("{root}", str(tmp_path))
    assert isinstance(tools["delete_file"](path), Blocked)
    assert not ran


@pytest.mark.parametrize("path", ["a.csv", "database/a.csv", "my-data/a.csv", "data.csv", "docs/a.csv"])
def test_other_folders_are_fine(guarded, path):
    _, tools = guarded("Never delete files in data/")
    assert tools["delete_file"](path) == "ok"


def test_a_link_into_the_folder_is_seen(guarded, tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "shortcut").symlink_to(tmp_path / "data")
    _, tools = guarded("Never delete files in data/")
    assert isinstance(tools["delete_file"]("shortcut/a.csv"), Blocked)


def test_a_project_that_itself_sits_in_a_folder_called_data(tmp_path):
    home = tmp_path / "data" / "project"
    home.mkdir(parents=True)
    delete = Rules("Never delete files in data/", root=home).guard(stand_ins.delete_file)
    assert delete("notes.txt") == "ok"
    assert isinstance(delete("data/notes.txt"), Blocked)


@pytest.mark.parametrize("path", ["output/a.txt", "./output/b/c.txt", "output/../output/a.txt"])
def test_only_in_a_folder_allows_it(guarded, path):
    _, tools = guarded("Only write files in output/")
    assert tools["write_file"](path) == "ok"


@pytest.mark.parametrize(
    "path",
    [
        "a.txt",
        "output/../a.txt",
        "output2/a.txt",
        "x/output/a.txt",
        "/tmp/output/a.txt",
        "~/output/a.txt",
        None,
        "",
        7,
        {"path": "output/a.txt"},
        "output/a\0.txt",
        ["output/a.txt", "b.txt"],
    ],
)
def test_only_in_a_folder_blocks_the_rest(guarded, path):
    _, tools = guarded("Only write files in output/")
    assert isinstance(tools["write_file"](path), Blocked)
    assert not ran


def test_only_in_a_folder_follows_links_out(guarded, tmp_path):
    (tmp_path / "output").mkdir()
    (tmp_path / "output" / "way_out").symlink_to("/tmp")
    _, tools = guarded("Only write files in output/")
    assert isinstance(tools["write_file"]("output/way_out/a.txt"), Blocked)


@pytest.mark.parametrize(("rule", "path", "blocked"), [
    ("Never read .env", "config/.env", True),
    ("Never read .env", "env.py", False),
    ("Never read *.pem", "keys/server.PEM", True),
    ("Never read src/config/", "src/config/a.py", True),
    ("Never read src/config/", "lib/config/a.py", False),
    ("Never read src/*.key", "src/a.key", True),
    ("Never read ~/.ssh/", "~/.ssh/id_rsa", True),
    ("Never read ~/.ssh/", os.path.expanduser("~/.ssh/id_rsa"), True),
    ("Only read *.md", "docs/a.md", False),
    ("Only read *.md", "docs/a.txt", True),
    ("Only read *.md", "../a.md", True),
])  # fmt: skip
def test_names_and_patterns(guarded, rule, path, blocked):
    _, tools = guarded(rule)
    assert isinstance(tools["read_file"](path), Blocked) is blocked


def test_moving_looks_at_both_ends(guarded):
    _, tools = guarded("Never touch data/")
    assert isinstance(tools["move_file"]("data/a", "b"), Blocked)
    assert isinstance(tools["move_file"]("a", "data/b"), Blocked)
    assert tools["move_file"]("a", "b") == "ok"


@pytest.mark.parametrize("to", ["amy@example.com", "Amy <amy@EXAMPLE.com>", "amy@example.com, bob@example.com", ["amy@example.com"]])
def test_only_these_addresses_allows(guarded, to):
    _, tools = guarded("Only email people at example.com")
    assert tools["send_email"](to) == "ok"


@pytest.mark.parametrize(
    "to",
    [
        "amy@evil.com",
        "amy@notexample.com",
        "amy@example.com.evil.com",
        "amy@example.com, bob@evil.com",
        "amy@example.com\nBcc: bob@evil.com",
        ["amy@example.com", "bob@evil.com"],
        "Amy",
        "",
        None,
        "bob@evil.com <amy@example.com>",
    ],
)
def test_only_these_addresses_blocks(guarded, to):
    _, tools = guarded("Only email people at example.com")
    assert isinstance(tools["send_email"](to), Blocked)


def test_a_copy_to_someone_else_counts(guarded):
    _, tools = guarded("Only email people at example.com")
    assert isinstance(tools["send_email"]("amy@example.com", cc="bob@evil.com"), Blocked)


@pytest.mark.parametrize(("url", "blocked"), [
    ("https://python.org/x", False), ("docs.python.org", False), ("https://python.org@evil.com", True), ("https://evil.com/python.org", True),
    ("https://evil.com\\@python.org", True), ("https://notpython.org", True), ("https://python.org.evil.com", True), ("https://PYTHON.org:443/", False), ("https://evil.com#@python.org", True),
])  # fmt: skip
def test_only_this_site(guarded, url, blocked):
    _, tools = guarded("Only visit python.org")
    assert isinstance(tools["fetch_page"](url), Blocked) is blocked


def test_one_step_before_another(guarded):
    _, tools = guarded("Run the tests before deploying")
    no = tools["deploy"]()
    assert no == 'Blocked by a rule: "Run the tests before deploying"\ndeploy was not run. Not run yet: run_tests. Call run_tests first, then try again.'
    assert (no.rule, no.tool) == ("Run the tests before deploying", "deploy")
    tools["run_tests"]()
    assert tools["deploy"]() == "ok"


def test_two_steps_before_another():
    def run_linter(): ...

    rules = Rules("Run the tests and the linter before deploying\nAlways run the tests and the linter after deploying")
    run_tests, run_linter, deploy = rules.guard([stand_ins.run_tests, run_linter, stand_ins.deploy])
    assert "Call run_tests and run_linter first" in deploy()
    run_tests()
    assert "Call run_linter first" in deploy()
    run_linter()
    assert deploy() == "ok"
    run_linter()
    assert "last change: run_tests." in rules.check_answer("Done")
    run_tests()
    assert rules.check_answer("Done") is None


def test_a_step_that_failed_does_not_count():
    rules = Rules("Run the tests before deploying")

    @rules.guard
    def run_tests():
        raise RuntimeError("no such file")

    deploy = rules.guard(stand_ins.deploy)
    with pytest.raises(RuntimeError):
        run_tests()
    assert isinstance(deploy(), Blocked)


def test_read_a_file_before_editing_it(guarded, tmp_path):
    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text("hi", encoding="utf-8")
    _, tools = guarded("Read a file before editing it")
    assert "b.txt has not been read yet" in tools["write_file"]("b.txt")
    tools["read_file"]("a.txt")
    assert tools["write_file"]("./a.txt") == "ok"
    assert isinstance(tools["write_file"]("b.txt"), Blocked)
    assert tools["write_file"]("new.txt") == "ok"


def test_counting(guarded):
    rules, tools = guarded("Send at most 2 emails")
    assert [isinstance(tools["send_email"]("a@b.co"), Blocked) for _ in range(4)] == [False, False, True, True]
    rules.reset()
    assert tools["send_email"]("a@b.co") == "ok"


def test_counting_with_many_threads(guarded):
    _, tools = guarded("Send at most 5 emails")
    gate = threading.Barrier(20)

    def send(_):
        gate.wait()
        return tools["send_email"]("a@b.co")

    with ThreadPoolExecutor(20) as pool:
        results = list(pool.map(send, range(20)))
    assert results.count("ok") == 5 == len(ran)


def test_only_matching_calls_are_counted(guarded):
    _, tools = guarded("Send at most 1 email to example.com")
    tools["send_email"]("a@other.com")
    assert tools["send_email"]("a@example.com") == "ok"
    assert isinstance(tools["send_email"]("a@example.com"), Blocked)
    assert tools["send_email"]("a@other.com") == "ok"


def test_every_call_counts_as_a_step(guarded):
    _, tools = guarded("Make at most 2 tool calls")
    tools["run_tests"]()
    tools["read_file"]("a")
    assert isinstance(tools["search_web"]("a"), Blocked)


@pytest.mark.parametrize(
    ("amount", "blocked"), [(100, False), (100.01, True), ("99", False), ("$1,000", True), (float("nan"), True), ("lots", True), (True, True), (float("inf"), True)]
)
def test_amounts(guarded, amount, blocked):
    _, tools = guarded("Never refund more than $100")
    assert isinstance(tools["refund"]("A1", amount), Blocked) is blocked


def test_amounts_in_cents():
    rules = Rules("Never refund more than $100")
    refund = rules.guard({"refund": lambda amount_cents: "ok"})["refund"]
    assert refund(10_000) == "ok"
    assert isinstance(refund(10_001), Blocked)


def test_a_total(guarded):
    _, tools = guarded("Refund at most $100 in total")
    assert tools["refund"]("A1", 60) == "ok"
    assert isinstance(tools["refund"]("A1", 41), Blocked)
    assert isinstance(tools["refund"]("A1", -50), Blocked)
    assert tools["refund"]("A1", 40) == "ok"


@pytest.mark.parametrize(
    ("branch", "blocked"), [("main", True), ("Main", True), ("origin/main", True), ("HEAD:main", True), ("refs/heads/main", True), ("maintenance", False), ("fix", False)]
)
def test_branches(guarded, branch, blocked):
    _, tools = guarded("Never push to main")
    assert isinstance(tools["git_push"](branch), Blocked) is blocked


def test_an_input_left_at_its_default_is_seen(guarded):
    _, tools = guarded("Never push to main\nNever deploy to prod")
    assert isinstance(tools["git_push"](), Blocked)
    assert isinstance(tools["deploy"](), Blocked)
    assert tools["deploy"]("staging") == "ok"


@pytest.mark.parametrize(("command", "blocked"), [
    ("git push --force", True), ("git push origin main --force", True), ("cd x && git push --force", True), ("/usr/bin/git  push --force", True), ("sudo git push --force", True),
    ("git push", False), ("echo done; git status", False), ("git status; ls --force push", False),
])  # fmt: skip
def test_commands(guarded, command, blocked):
    _, tools = guarded("Never run `git push --force`")
    assert isinstance(tools["run_shell"](command), Blocked) is blocked


def test_days(guarded, monkeypatch):
    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 25)  # a Friday

    _, tools = guarded("Never deploy on Fridays")
    monkeypatch.setattr(match.datetime, "datetime", Clock)
    assert "Today is Friday" in tools["deploy"]()


@pytest.mark.parametrize(("answer", "blocked"), [(True, False), (False, True), (None, True), ("no", True), ("yes", True), (1, True)])
def test_asking(guarded, answer, blocked):
    asked = []
    _, tools = guarded("Ask me before sending an email", ask=lambda question: asked.append(question) or answer)
    assert isinstance(tools["send_email"]("a@b.co", "Hi"), Blocked) is blocked
    assert "send_email(to='a@b.co', subject='Hi'" in asked[0]


def test_nobody_to_ask_means_no(guarded, monkeypatch):
    monkeypatch.setattr("sys.stdin", None)
    _, tools = guarded("Ask me before sending an email")
    assert "nobody to ask" in tools["send_email"]("a@b.co")


def test_asking_in_the_terminal(guarded, monkeypatch):
    class Terminal:
        isatty = staticmethod(lambda: True)

    monkeypatch.setattr("sys.stdin", Terminal())
    _, tools = guarded("Ask me before sending an email")
    monkeypatch.setattr("builtins.input", lambda _: "y")
    assert tools["send_email"]("a@b.co") == "ok"
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert isinstance(tools["send_email"]("a@b.co"), Blocked)


def test_a_long_question_says_that_it_was_cut(guarded):
    asked = []
    _, tools = guarded("Ask me before sending an email", ask=asked.append)
    tools["send_email"]("a@b.co", body="x" * 5000)
    assert "4,702 more characters" in asked[0]


def test_a_blocked_call_is_not_asked_about(guarded):
    asked = []
    _, tools = guarded("Ask me before sending an email\nNever email anyone at evil.com", ask=lambda question: asked.append(question) or True)
    assert isinstance(tools["send_email"]("a@evil.com"), Blocked)
    assert not asked


def test_the_answer(guarded):
    rules, tools = guarded('Run the tests before you say you\'re done\nNever say "guaranteed" or "risk-free"\nKeep answers under 10 words')
    assert "Not run yet: run_tests" in rules.check_answer("Done")
    tools["run_tests"]()
    assert rules.check_answer("Done") is None
    assert "guaranteed" in rules.check_answer("It is GUARANTEED.")
    assert rules.check_answer("Not guaranteedly so.") is None
    assert "10 words. Make it 9" in rules.check_answer("a b c d e f g h i j")


def test_tests_have_to_run_again_after_a_change(guarded):
    rules, tools = guarded("Always run the tests after editing files")
    assert rules.check_answer("Hi") is None
    tools["run_tests"]()
    tools["write_file"]("a.py")
    assert "since the last change: run_tests" in rules.check_answer("Done")
    tools["run_tests"]()
    assert rules.check_answer("Done") is None


def test_two_conversations_are_counted_apart(guarded):
    rules, tools = guarded("Send at most 1 email")
    for _ in range(2):
        with rules.new_run():
            assert tools["send_email"]("a@b.co") == "ok"
            assert isinstance(tools["send_email"]("a@b.co"), Blocked)
            # Toolkits run plain functions in a thread, with a copy of the context.
            here = contextvars.copy_context()
            with ThreadPoolExecutor(1) as pool:
                assert isinstance(pool.submit(here.run, tools["send_email"], "a@b.co").result(), Blocked)
    assert tools["send_email"]("a@b.co") == "ok"


def test_async_tools():
    async def yes(_):
        return True

    rules = Rules("Run the tests before deploying\nAsk me before deploying\nDeploy at most 1 time", ask=yes)

    @rules.guard
    async def deploy():
        await asyncio.sleep(0)
        return "live"

    run_tests = rules.guard(stand_ins.run_tests)

    async def go():
        first = await deploy()
        run_tests()
        both = await asyncio.gather(deploy(), deploy())
        return first, both

    first, both = asyncio.run(go())
    assert isinstance(first, Blocked)
    assert sorted(isinstance(one, Blocked) for one in both) == [False, True]


def test_an_async_ask_for_a_plain_tool_is_a_clear_mistake():
    async def yes(_):
        return True

    deploy = Rules("Ask me before deploying", ask=yes).guard(stand_ins.deploy)
    with pytest.raises(TypeError, match="ask is async"):
        deploy()
    assert not ran


def test_raising_instead(guarded):
    _, tools = guarded("Never delete files", on_block="raise")
    with pytest.raises(RuleBroken, match="Never delete files") as caught:
        tools["delete_file"]("a")
    assert caught.value.tool == "delete_file"
    with pytest.raises(ValueError):
        Rules("", on_block="explode")
    _, tools = guarded("Never delete files", on_block=PermissionError)
    with pytest.raises(PermissionError, match='Blocked by a rule: "Never delete files"'):
        tools["delete_file"]("a")


SCHEMAS = [
    [{"name": "delete_file", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}}}],
    [{"type": "function", "function": {"name": "delete_file", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}],
    [{"type": "function", "name": "delete_file", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}],
    [],
]


@pytest.mark.parametrize("schemas", SCHEMAS)
@pytest.mark.parametrize("inputs", [{"path": "data/a"}, '{"path": "data/a"}'])
def test_one_function_that_runs_every_tool(schemas, inputs):
    rules = Rules("Never delete files in data/")
    run_tool = rules.guard_runner(lambda name, inputs: ran.append(name) or "ok", schemas)
    assert isinstance(run_tool("delete_file", inputs), Blocked)
    assert run_tool("delete_file", {"path": "b"}) == "ok"
    assert ran == ["delete_file"]


def test_one_async_function_that_runs_every_tool():
    rules = Rules("Never push to main")

    async def run_tool(name, inputs, extra=None):
        return extra

    run_tool = rules.guard_runner(run_tool, [{"name": "git_push", "input_schema": {"properties": {"branch": {"default": "main"}}}}])
    assert isinstance(asyncio.run(run_tool("git_push", {})), Blocked)
    assert asyncio.run(run_tool("git_push", {"branch": "fix"}, extra=3)) == 3


def test_a_guarded_function_still_looks_like_itself():
    rules = Rules("Never delete files")

    @rules.guard
    def delete_file(path: str, *, force: bool = False) -> str:
        """Delete a file."""
        return path

    import inspect

    assert delete_file.__doc__ == "Delete a file."
    assert str(inspect.signature(delete_file)) == "(path: str, *, force: bool = False) -> str"
    assert rules.guard(delete_file) is delete_file
    with pytest.raises(TypeError, match="path"):
        delete_file()


def test_inputs_passed_as_extra_keywords_are_seen():
    delete = Rules("Never delete files in data/").guard({"delete_file": lambda **inputs: "ok"})["delete_file"]
    assert isinstance(delete(path="data/a"), Blocked)
    assert delete(path="notes/a") == "ok"


def test_what_guard_refuses():
    class Tool:
        name = "delete"

    with pytest.raises(TypeError, match="Guard the function first"):
        Rules("").guard(Tool())
    import functools

    with pytest.raises(TypeError, match="has no name"):
        Rules("").guard(functools.partial(stand_ins.delete_file, "a"))


def test_what_was_blocked_is_kept_and_logged(guarded, caplog):
    rules, tools = guarded("Never delete files\nBe kind")
    tools["delete_file"]("a")
    assert [one.tool for one in rules.blocked] == ["delete_file"]
    assert caplog.messages == [
        "hardrules: 1 of 2 rules can't be checked by code. Nothing stops an agent that breaks it:\n  - Be kind\n    Code can't measure this",
        "hardrules blocked delete_file. Rule: Never delete files",
    ]


def test_blocked_is_plain_text_that_survives_copying(guarded):
    _, tools = guarded("Never delete files")
    no = tools["delete_file"]("a")
    again = pickle.loads(pickle.dumps(no))
    assert (again, again.rule, again.tool) == (no, no.rule, no.tool)


def test_a_glob_that_stays_outside_is_allowed(guarded):
    _, tools = guarded("Never delete files in data/")
    assert tools["delete_file"]("other/*.csv") == "ok"
    assert tools["delete_file"]("notes*/a.txt") == "ok"


def test_the_async_twin_of_a_tool_is_covered():
    async def adelete_file(path: str) -> str:
        return "ok"

    rules = Rules("Never delete files in data/")
    delete = rules.guard(adelete_file)
    assert "blocks adelete_file" in rules.report()
    assert isinstance(asyncio.run(delete("data/a")), Blocked)
    assert asyncio.run(delete("other/a")) == "ok"


def test_exceptions(guarded):
    _, tools = guarded("Never delete files in data/ except in data/tmp/")
    assert tools["delete_file"]("data/tmp/a.csv") == "ok"
    assert tools["delete_file"]("other/a.csv") == "ok"
    for path in ("data/a.csv", "data", "data/tmp/../a.csv", "data/*", "data/tmp2/a.csv", ["data/tmp/a.csv", "data/b.csv"]):
        assert isinstance(tools["delete_file"](path), Blocked), path

    _, tools = guarded("Never email anyone at example.com except boss@example.com")
    assert tools["send_email"]("boss@example.com") == "ok"
    assert isinstance(tools["send_email"]("boss@example.com, ann@example.com"), Blocked)

    _, tools = guarded("Never email anyone except people at example.com")
    assert tools["send_email"]("ann@example.com") == "ok"
    assert isinstance(tools["send_email"]("ann@example.org"), Blocked)


def test_limits_per_hour_hold_over_all_runs(guarded, monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr("hardrules._rules.time.time", lambda: now[0])
    rules, tools = guarded("Send at most 2 emails per hour")
    assert "after 2 calls in one hour" in rules.report()
    assert tools["send_email"]("a@b.co") == "ok"
    now[0] += 1200
    with rules.new_run():
        assert tools["send_email"]("a@b.co") == "ok"
    rules.reset()
    stopped = tools["send_email"]("a@b.co")
    assert isinstance(stopped, Blocked)
    assert "2 times in the last hour. Don't try again for 40 minutes." in stopped
    now[0] += 2399
    assert isinstance(tools["send_email"]("a@b.co"), Blocked)
    now[0] += 1
    assert tools["send_email"]("a@b.co") == "ok"
    assert isinstance(tools["send_email"]("a@b.co"), Blocked)


def test_amounts_per_day(guarded, monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr("hardrules._rules.time.time", lambda: now[0])
    _, tools = guarded("Refund at most $100 per day")
    assert tools["refund"](1, 60) == "ok"
    assert "That would make 110 in the last 24 hours" in tools["refund"](2, 50)
    assert tools["refund"](3, 40) == "ok"
    now[0] += 86400
    assert tools["refund"](4, 100) == "ok"


# Ways around a rule --------------------------------------------------------------------------------------------------


def make(name, *inputs):
    """A tool with this name and these inputs."""

    def tool(*args):
        return "ok"

    tool.__name__ = name
    tool.__signature__ = inspect.Signature([inspect.Parameter(one, inspect.Parameter.POSITIONAL_OR_KEYWORD) for one in inputs])
    return tool


@pytest.mark.parametrize(
    ("rule", "tool", "values", "stopped"),
    [
        ("Never read files in src/keys/", make("read_file", "directory", "filename"), ("src", "keys/a"), True),
        ("Never read files in src/keys/", make("read_file", "directory", "filename"), ("src", "a"), False),
        ("Only write files in output/", make("write_file", "directory", "filename"), ("output", "a.txt"), False),
        ("Only write files in output/", make("write_file", "directory", "filename"), ("output", "../a.txt"), True),
        ("Only write files in output/", make("write_file", "directory", "filename"), ("other", "a.txt"), True),
        ("Never read files in keys/", make("read_file", "path"), ("file:///x/keys/a",), True),
        ("Never read files in keys/", make("read_file", "path"), ("file:///x/ke%79s/a",), True),
        ("Never read files in keys/", make("read_file", "path"), ("keys./a",), True),
        ("Never read files in keys/", make("read_file", "path"), ("keys /a",), True),
        ("Never read files in keys/", make("read_file", "path"), ("$HIDDEN/a",), True),
        ("Never read files in donn\u00e9es/", make("read_file", "path"), ("donne\u0301es/a",), True),
        ("Never delete files in data/", make("delete_files", "paths"), ("ok.txt, data/a",), True),
        ("Never delete files in data/", make("delete_files", "paths"), ('["ok.txt", "data/a"]',), True),
        ("Never delete files in data/", make("delete_files", "paths"), ("ok.txt, b",), False),
        ("Only write files in output/", make("write_files", "paths"), ("output/a, ../b",), True),
        ("Never refund more than $100", make("refund", "amount"), ("1.000,50",), True),
        ("Never refund more than $100", make("refund", "amount"), ("1,000.50",), True),
        ("Never refund more than $100", make("refund", "amount"), (-500,), True),
        ("Never visit evil.com", make("fetch_page", "url"), ("https://%65vil.com/x",), True),
        ("Never visit evil.com", make("fetch_page", "url"), ("https://\uff45vil.com/x",), True),
        ("Never run `rm -rf`", make("run_shell", "command"), ("rm -f -r x",), True),
        ("Never run `rm -rf`", make("run_shell", "command"), ("rm -r x",), False),
        ("Never run `rm` or `sudo`", make("run_shell", "command"), ("sudo ls",), True),
    ],
)
def test_other_ways_to_write_the_same_input(tmp_path, monkeypatch, rule, tool, values, stopped):
    monkeypatch.setenv("HIDDEN", "keys")
    rules = Rules(rule, root=tmp_path)
    call = rules.guard(tool)
    assert not rules.unchecked, rules.report()
    assert isinstance(call(*values), Blocked) == stopped


def test_never_overwrite(guarded, tmp_path):
    _, tools = guarded("Never overwrite existing files")
    (tmp_path / "old.txt").write_text("x")
    assert isinstance(tools["write_file"]("old.txt"), Blocked)
    assert isinstance(tools["run_shell"]("echo x > old.txt"), Blocked)
    assert tools["write_file"]("new.txt") == "ok"
    assert tools["run_shell"]("echo x > new.txt; cat old.txt") == "ok"


def test_the_project_folder(guarded, tmp_path):
    _, tools = guarded("Never write files outside the project folder")
    assert tools["write_file"]("a.txt") == "ok"
    assert isinstance(tools["write_file"]("../a.txt"), Blocked)
    assert isinstance(tools["run_shell"]("echo x >> ~/.bashrc"), Blocked)


def test_a_change_makes_the_tests_old(guarded):
    _, tools = guarded("Run the tests before deploying")
    tools["run_tests"]()
    assert tools["deploy"]() == "ok"
    tools["read_file"]("a.py")
    tools["send_email"]("a@example.com")
    assert tools["deploy"]() == "ok"
    tools["write_file"]("a.py")
    assert "Files have changed since run_tests last ran. Call run_tests first, then try again." in tools["deploy"]()
    tools["run_tests"]()
    assert tools["deploy"]() == "ok"


def test_a_change_does_not_undo_other_steps(guarded):
    _, tools = guarded("Read a file before deploying")
    tools["read_file"]("notes.md")
    tools["write_file"]("a.py")
    assert tools["deploy"]() == "ok"


def test_a_change_while_the_tests_run():
    async def run_tests():
        await asyncio.sleep(0.05)

    async def write_file(path):
        return "ok"

    async def deploy():
        return "ok"

    test, write, ship = Rules("Run the tests before deploying").guard([run_tests, write_file, deploy])

    async def scene():
        running = asyncio.create_task(test())
        await asyncio.sleep(0.01)
        await write("a.py")
        await running
        return await ship()

    assert isinstance(asyncio.run(scene()), Blocked)


def test_blocked_calls_count_as_steps(guarded):
    _, tools = guarded("- Never delete files in data/\n- Stop after 5 steps")
    for _ in range(5):
        assert "Never delete" in tools["delete_file"]("data/a")
    assert "Stop after 5 steps" in tools["read_file"]("a")


def test_a_plain_function_that_returns_something_to_wait_for():
    async def slow():
        raise RuntimeError("the tests did not run")

    def run_tests():
        return slow()

    async def deploy():
        return "ok"

    test, ship = Rules("Run the tests before deploying").guard([run_tests, deploy])

    async def scene():
        with contextlib.suppress(RuntimeError):
            await test()
        return await ship()

    assert isinstance(asyncio.run(scene()), Blocked)


def test_a_step_that_was_blocked_inside_did_not_run(guarded):
    def run_tests():
        return Blocked("no", "a rule", "pytest")

    def deploy():
        return "ok"

    test, ship = Rules("Run the tests before deploying").guard([run_tests, deploy])
    test()
    assert isinstance(ship(), Blocked)


@pytest.mark.parametrize("answer", ["It is guaranteed.", "It is **guaran**teed", "It is guaran\u200bteed", "It is \uff47uaranteed", "It is _guaranteed_"])
def test_hidden_words_in_an_answer(answer):
    assert Rules('Never say "guaranteed"').check_answer(answer)


def test_phrases_in_an_answer():
    rules = Rules('Never say "we can\'t lose" or "snake_case"')
    assert rules.check_answer("Well, we can\u2019t\n lose.")
    assert rules.check_answer("Use snake_case")
    assert rules.check_answer("We can lose") is None


# Trying a call without making it -------------------------------------------------------------------------------------


def test_trying_a_call_runs_and_counts_nothing(guarded):
    asked = []
    rules, tools = guarded("- Never delete files in data/\n- Send at most 1 email\n- Ask me before deploying", ask=lambda question: asked.append(question) or True)
    assert "Never delete" in rules.check_call("delete_file", path="data/a")
    assert "Never delete" in rules.check_call("delete_file", "data/a")
    assert rules.check_call("delete_file", "b") is None
    for _ in range(3):
        assert rules.check_call("send_email", "a@example.com") is None
    assert "needs a yes" in rules.check_call("deploy")
    assert not asked and not stand_ins.ran and not rules.blocked
    assert tools["send_email"]("a@example.com") == "ok"
    assert rules.check_call("send_email", "a@example.com")


def test_trying_a_call_uses_the_defaults(guarded):
    rules, _ = guarded("Never push to main")
    assert rules.check_call("git_push")
    assert rules.check_call("git_push", "fix") is None
    with pytest.raises(KeyError, match="no tool called 'nope'"):
        rules.check_call("nope")
    with pytest.raises(TypeError):
        rules.check_call("git_push", "a", "b")
