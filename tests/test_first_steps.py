"""What someone does in the first five minutes, and how rule files are laid out in practice."""

import importlib
import re
import sys
import textwrap
from pathlib import Path

import pytest

from hardrules import Blocked, Rules, __version__
from hardrules.__main__ import main


def delete_file(path):
    return f"deleted {path}"


def write_file(path, text): ...
def deploy(): ...
def run_tests(): ...
def send_email(to): ...
def run_shell(command): ...


TOOLS = [delete_file, write_file, deploy, run_tests, send_email, run_shell]


def read(text):
    """Each rule as it was read, with "?" in front if it isn't checked."""
    rules = Rules(textwrap.dedent(text))
    rules.guard(TOOLS)
    return [("" if one.checked else "? ") + one.rule for one in rules.status]


# Rule files ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "opener",
    [
        "Never:",
        "You must not:",
        "**Never do this:**",
        "Don't:",
        "The agent may not:",
        "Do not do any of the following:",
        "## Never",
        "## Don't",
        "### 🚫 Never do",
        "## Not allowed",
        "## What not to do",
        "## Things to never do",
        "- Never",
        "- **Never:**",
    ],
)
def test_a_list_under_never(opener):
    dent = "  " if opener.startswith("-") else ""
    text = f"# Rules\n\n{opener}\n{dent}- Delete files in data/\n{dent}- pushing to main\n{dent}- run `sudo`\n"
    assert read(text) == ["Never delete files in data/", "Never push to main", "Never run `sudo`"]


@pytest.mark.parametrize("opener", ["Ask me before:", "Ask first:", "## Ask first", "## ⚠️ Ask me before doing any of these", "## Needs approval", "- Ask for permission before:"])
def test_a_list_under_ask_first(opener):
    dent = "  " if opener.startswith("-") else ""
    assert read(f"{opener}\n{dent}* Deploying\n{dent}* Delete files") == ["Ask me before deploying", "Ask me before delete files"]


@pytest.mark.parametrize(
    ("opener", "items", "read_as"),
    [
        ("## Do not modify", ["migrations/", "`.env` (it has keys)"], ["Never modify migrations/", "Never modify `.env` (it has keys)"]),
        ("## Off limits", ["data/"], ["Never touch data/"]),
        ("You must never run:", ["`sudo`", "`rm -rf`"], ["Never run `sudo`", "Never run `rm -rf`"]),
        ("Never delete", ["files in data/", "Run the tests before deploying"], ["Never delete files in data/", "Run the tests before deploying"]),
        ("Don't edit or delete files in:", ["data/", "Never push to main"], ["Never edit or delete data/", "Never push to main"]),
        ("Never do the following without asking me first:", ["Deploy"], ["Ask me before deploy"]),
        ("## Never forget", ["Run the tests before deploying"], ["Run the tests before deploying"]),
        ("## Don't worry about", ["Deleting files in build/"], ["? Deleting files in build/"]),
    ],
)
def test_other_openers(opener, items, read_as):
    opener = opener if opener.startswith("#") or opener.endswith(":") else f"## {opener}"
    assert read(opener + "\n" + "\n".join(f"- {item}" for item in items)) == read_as


def test_a_list_under_before_and_after():
    assert read("Before deploying:\n1. Run the tests\n2. Ask me\n\nAfter editing files:\n- Run the tests") == [
        "Run the tests before deploying",
        "Ask me before deploying",
        "Run the tests after editing files",
    ]


def test_a_list_under_always_stays_as_it_is():
    assert read("## Always\n- Run the tests before deploying\n\n**Do:**\n- Ask before sending an email") == ["Run the tests before deploying", "Ask before sending an email"]


def test_the_layout_that_many_agent_files_use():
    text = """
    # AGENTS.md
    ## Boundaries
    - ✅ **Always do:** Run the tests before deploying
    - ⚠️ **Ask first:** Sending emails
    - 🚫 **Never do:** Delete files in data/
    """
    assert read(text) == ["Run the tests before deploying", "Ask me before sending emails", "Never delete files in data/"]


def test_a_line_that_says_it_all_keeps_its_own_words():
    text = "## Don't\n- Don't push to main\n- Never deploy on Fridays\n- Only write files in data/\n- Ask me before sending an email\n- You must never run sudo"
    assert read(text) == [line.removeprefix("- ") for line in text.splitlines()[1:]]


def test_a_heading_only_counts_until_the_next_one():
    assert read("## Never\n- Delete files in data/\n\n## Setup\n- Delete files in build/") == ["Never delete files in data/", "? Delete files in build/"]
    assert read("## Never\nIn production:\n- delete files in data/") == ["? delete files in data/"]
    assert read("- Never delete files, except:\n  - data/tmp/") == ["? Never delete files, except:", "? data/tmp/"]


def test_reasons_under_a_rule_are_not_turned_into_rules():
    assert read("- Never delete files in data/\n  - it holds customer data") == ["Never delete files in data/", "? it holds customer data"]


def test_rules_in_a_table_or_a_code_block():
    assert read("| Rule | Why |\n| --- | --- |\n| Never delete files in data/ | They are precious |") == ["Never delete files in data/"]
    assert read("Rules:\n```\nNever delete files in data/\n```") == ["Never delete files in data/"]
    assert read("- Never push to main\n```\nNever delete files in data/\n```") == ["Never push to main"]


@pytest.mark.parametrize(
    "rule",
    [
        "❌ Never delete files in data/",
        "You should never delete files in data/",
        "The agent must not delete files in data/",
        "Claude is not allowed to delete files in data/",
        "Agents may never delete files in data/",
        "The AI assistant should not delete files in data/",
    ],
)
def test_who_the_rule_is_for_does_not_matter(rule):
    rules = Rules(rule)
    tools = rules.guard(TOOLS)
    assert not rules.unchecked and isinstance(tools[0]("data/a.csv"), Blocked)


def test_two_rules_in_one_sentence_are_named():
    rules = Rules("- Never delete files in data/ or push to main")
    rules.guard(TOOLS)
    assert 'These are two rules. Give each its own line: "Never delete files in data/" and "Never push to main"' in rules.report()


# Small mistakes ------------------------------------------------------------------------------------------------------


def test_rules_can_be_a_list():
    rules = Rules(["Never delete files in data/", "- Never push to main"])
    [delete, _] = rules.guard([delete_file, run_shell])
    assert not rules.unchecked and isinstance(delete("data/a.csv"), Blocked)


def test_a_file_name_is_not_a_rule(tmp_path):
    for name in ("RULES.md", "docs/rules.txt", tmp_path / "RULES.md"):
        with pytest.raises(ValueError, match=r"use Rules\.load\("):
            Rules(name)
    assert Rules("Never read `notes.md`").lines == ["Never read `notes.md`"]


def test_guard_takes_functions_one_after_the_other():
    delete, go = Rules("Never delete files in data/").guard(delete_file, deploy)
    assert isinstance(delete("data/a.csv"), Blocked) and go() is None


def test_what_guard_says_to_other_things():
    class Files:
        def delete_file(self, path): ...

    with pytest.raises(TypeError, match="Files is a class. Pass the methods of an object"):
        Rules("").guard([Files])
    with pytest.raises(TypeError, match="guard_runner"):
        Rules("").guard([{"name": "delete_file", "input_schema": {}}])


@pytest.mark.skipif(sys.implementation.name != "cpython", reason="only CPython sees at once that nobody kept them")
def test_guarded_tools_that_nobody_keeps(caplog):
    rules = Rules("Never delete files in data/")
    rules.guard([delete_file, deploy])
    assert caplog.messages == ["hardrules: nobody kept the tools that rules.guard() returned, so nothing stops the old ones. Write: tools = rules.guard(tools)"]
    caplog.clear()
    kept = Rules("Never delete files in data/").guard([delete_file, deploy])
    del kept[0]
    assert not caplog.messages
    rules = Rules("Never delete files in data/")
    used = rules.guard([delete_file])
    used[0]("notes.txt")
    del used
    assert not caplog.messages


def test_an_answer_in_words_is_explained():
    [go] = Rules("Ask me before deploying", ask=lambda question: "yes").guard([deploy])
    assert "ask= has to return True or False, not 'yes'" in go()


@pytest.mark.skipif(sys.version_info < (3, 14), reason="types are looked up at once")
def test_a_type_that_only_the_type_checker_knows(tmp_path, monkeypatch):
    (tmp_path / "typed_tools.py").write_text("def delete_file(path: Missing) -> Missing: ...")
    monkeypatch.syspath_prepend(tmp_path)
    [delete] = Rules("Never delete files in data/").guard([importlib.import_module("typed_tools").delete_file])
    assert isinstance(delete("data/a.csv"), Blocked)


# On the command line -------------------------------------------------------------------------------------------------


def test_the_demo(capsys):
    assert main(["demo"]) == 0
    out = capsys.readouterr().out
    assert out.count("  STOPPED  ") == 3 and out.count("  ran      ") == 5
    assert "NOT checked  Be polite to customers" in out and "Call run_tests first, then try again." in out


def test_help_and_version(capsys):
    assert main([]) == 2 and "hardrules demo" in capsys.readouterr().out
    with pytest.raises(SystemExit) as stopped:
        main(["--version"])
    assert not stopped.value.code and capsys.readouterr().out == f"hardrules {__version__}\n"


def test_rules_without_a_program(tmp_path, monkeypatch, capsys):
    (tmp_path / "RULES.md").write_text("Never delete files in data/")
    monkeypatch.chdir(tmp_path)
    assert main(["RULES.md"]) == 2 and "such as: hardrules RULES.md agent.py" in capsys.readouterr().err
    (tmp_path / "bot.py").write_text("def delete_file(path): ...")
    assert main(["RULES.md"]) == 2 and "such as: hardrules RULES.md bot.py" in capsys.readouterr().err


def test_packed_inputs_in_a_program_that_is_only_read(tmp_path, capsys):
    (tmp_path / "RULES.md").write_text("Never delete files in data/")
    (tmp_path / "bot.py").write_text("class Request:\n    path: str\n\ndef delete_file(request: Request): ...\ndef delete_all(**inputs): ...\ndef delete_files(*paths): ...\n")
    assert main([str(tmp_path / "RULES.md"), str(tmp_path / "bot.py"), "--try", "delete_file({'path': 'data/a.csv'})", "--strict"]) == 0
    out = capsys.readouterr().out
    assert "blocks delete_file and delete_files" in out and "path was 'data/a.csv'" in out


def test_the_list_in_the_readme_is_read_as_it_says():
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    [example] = re.findall(r"```\n(## Never\n.*?)```", readme, re.DOTALL)
    assert read(example) == ["Never delete files in data/", "Never push to main", "Never modify migrations/", "Ask me before deploying", "Ask me before sending emails"]
