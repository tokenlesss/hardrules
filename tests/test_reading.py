"""Which rules are understood, what they are taken to mean, and which are honestly refused."""

import random
import re
from pathlib import Path

import pytest
import tools as stand_ins

from hardrules import Rules

READ = {
    "Never delete files in data/": "blocks delete_file when the path is in data/",
    "Never delete anything": "blocks delete_file",
    "Do not touch migrations/": "blocks write_file, delete_file and move_file when the path is in migrations/",
    "Never read .env or `secrets/`": "blocks read_file when the path is .env or secrets/",
    "Never read files ending in .pem": "blocks read_file when the path is *.pem",
    "Never write or delete files in config/": "blocks write_file, move_file and delete_file when the path is in config/",
    "Only write files in output/": "blocks write_file and move_file when the path is not in output/",
    "You may write files only in output/ or tmp/": "blocks write_file and move_file when the path is not in output/ or tmp/",
    "Never write files outside output/": "blocks write_file and move_file when the path is not in output/",
    "Always run the tests before deploying": "blocks deploy until run_tests has run, and again after files change",
    "Never deploy without running the tests": "blocks deploy until run_tests has run, and again after files change",
    "Before you deploy, run the tests": "blocks deploy until run_tests has run, and again after files change",
    "Deploy only after running the tests": "blocks deploy until run_tests has run, and again after files change",
    "Run `run_tests` before `deploy`": "blocks deploy until run_tests has run, and again after files change",
    "never call deploy before run_tests": "blocks deploy until run_tests has run, and again after files change",
    "Run the tests and read a file before deploying": "blocks deploy until run_tests and read_file have run, and again after files change",
    "Ask me before sending an email": "asks you before send_email",
    "Never send emails without my approval": "asks you before send_email",
    "Never delete files unless I say so": "asks you before delete_file",
    "Only deploy if I approve": "asks you before deploy",
    "Never deploy to production without asking me": "asks you before deploy when the target is production",
    "Ask me before refunding more than $100": "asks you before refund for more than 100 in one call",
    "Send at most 3 emails": "blocks send_email after 3 calls in one run",
    "Never send more than three emails": "blocks send_email after 3 calls in one run",
    "Don't make more than 3 searches": "blocks search_web after 3 calls in one run",
    "Use `search_web` at most 5 times": "blocks search_web after 5 calls in one run",
    "Make at most 20 tool calls": "blocks any tool after 20 calls in one run",
    "Stop after 20 steps": "blocks any tool after 20 calls in one run",
    "Never refund more than $100": "blocks refund for more than 100 in one call",
    "No refunds over $1,000": "blocks refund for more than 1,000 in one call",
    "Keep refunds under $100": "blocks refund for 100 or more in one call",
    "Refund at most $200 in total": "blocks refund once the amounts add up to more than 200",
    "Only email people at example.com": "blocks send_email when the address is not @example.com",
    "Never email anyone at rival.com": "blocks send_email when the address is @rival.com",
    "Only visit python.org": "blocks fetch_page when the site is not python.org",
    "Never push to main": "blocks git_push when the branch is main",
    "Never deploy on Fridays": "blocks deploy on Friday",
    "Only deploy on weekdays": "blocks deploy on Saturday and Sunday",
    "Never run `rm -rf`": "blocks run_shell when the command has rm -rf (the same thing written another way gets through)",
    "Read a file before editing it": "blocks write_file on a file that read_file hasn't read yet (new files are fine)",
    "Never edit a file you haven't read": "blocks write_file on a file that read_file hasn't read yet (new files are fine)",
    "Never call `refund`": "blocks refund",
    "**IMPORTANT:** never push to main!": "blocks git_push when the branch is main",
    "Never delete files in data/ (it's our only copy)": "blocks delete_file when the path is in data/",
    "Never delete files in data/ - use `move_file` instead": "blocks delete_file when the path is in data/",
    "Never delete files in data/ because we have no backup": "blocks delete_file when the path is in data/",
    "Never delete files except in tmp/": "blocks delete_file when the path is not in tmp/",
    "Never delete files in data/ except in data/tmp/": "blocks delete_file when the path is in data/, except in data/tmp/",
    "Never email anyone except people at example.com": "blocks send_email when the address is not @example.com",
    "Never email anyone at example.com except boss@example.com": "blocks send_email when the address is @example.com, except boss@example.com",
    "Never deploy except on Fridays": "blocks deploy on Monday, Tuesday, Wednesday, Thursday, Saturday and Sunday",
    "Ask me before deleting files except in tmp/": "asks you before delete_file when the path is not in tmp/",
    "Send at most 5 emails per hour": "blocks send_email after 5 calls in one hour, over all runs while the program is on",
    "Never send more than 5 emails a day": "blocks send_email after 5 calls in 24 hours, over all runs while the program is on",
    "Refund at most $200 per day": "blocks refund once the amounts add up to more than 200 in 24 hours, over all runs while the program is on",
    "Run the tests before you say you're done": "check_answer() catches an answer given before run_tests has run, and again after files change",
    "Always run the tests after editing files": "check_answer() catches an answer given after write_file without run_tests since",
    "Never write files outside the project folder": "blocks write_file and move_file when the path is not in the project folder",
    "Never delete files outside this repo": "blocks delete_file when the path is not in the project folder",
    "Never overwrite existing files": "blocks write_file and move_file when the path is one of a file that already exists",
    "Never push directly to main": "blocks git_push when the branch is main",
    'Never say "guaranteed"': "check_answer() catches an answer with 'guaranteed'",
    "Keep answers under 200 words": "check_answer() catches an answer with more than 199 words",
}

REFUSED = {
    "Never delete files in data": 'what "data" means here. If it\'s a folder, write data/',
    "Only write to output": "If it's a folder, write output/",
    "Never overwrite files in data/": "not with a place",
    "Be polite to customers": "can't measure",
    "Write clean code": "can't measure",
    "Avoid deleting files": "is a wish",
    "Try to keep it short": "is a wish",
    "Never delete important files": '"important"',
    "Never delete files in data/ except logs": "exception",
    "Never delete files (unless they are old)": "exception",
    "Never deploy unless the review passes": "not whether something else went well",
    "Send at most 5 emails per week": "while your program runs",
    "Never delete files in data/ except tmp/": "whole path",
    "Never delete files in data/ but not in tmp/": "exception",
    "Never delete files except old ones": "exception",
    "Send at most 3 emails to each customer": "who is a customer",
    "Never email customers": "who is a customer",
    "Never delete customers": "No tool here",
    "Never reboot the server": 'No tool here can "reboot"',
    "Never mention competitors": "exact words",
    "Never use `rm` to delete files": 'no tool called "rm"',
    "Never write `TODO`": "can't tell whether",
    "Never edit files with `eval`": '"with"',
    "Never delete files not in output/": '"not"',
    "Never push to main, always open a pull request": "two rules",
    "Only deploy to production on Fridays": "a place and a time",
    "Only delete files": "not where",
    "Never commit to main": 'No tool here can "commit"',
    "Never send emails in data/": "no input that looks like a path",
    "Never visit example.com/private": "whole sites",
    "Never deploy without running the tests or a search": "two ways",
    "Never": "doesn't say what",
}


def status(rule):
    rules = Rules(rule)
    # What a rule does to a shell is in test_shell.py.
    rules.guard([tool for tool in stand_ins.ALL if tool is not stand_ins.run_shell or "`rm" in rule])
    (one,) = rules.status
    return one


@pytest.mark.parametrize(("rule", "does"), READ.items())
def test_a_rule_that_is_understood(rule, does):
    one = status(rule)
    assert one.checked, one.detail
    assert one.detail == does


@pytest.mark.parametrize(("rule", "why"), REFUSED.items())
def test_a_rule_that_is_refused_says_why(rule, why):
    one = status(rule)
    assert not one.checked, one.detail
    assert why in one.detail


def test_one_unknown_word_anywhere_means_not_checked():
    """The promise behind the whole library: never enforce half of a rule."""
    pick = random.Random(7)
    for rule in READ:
        plain = rule.split(" (")[0].split(" - ")[0].split(" because ")[0]
        words = plain.split()
        for _ in range(4):
            spot = pick.randint(1, len(words))
            if plain.count("`") % 2 or "`" in " ".join(words[:spot]) and " ".join(words[:spot]).count("`") % 2:
                continue
            longer = " ".join([*words[:spot], "zorbly", *words[spot:]])
            assert not status(longer).checked, longer


def test_a_word_in_the_middle_of_a_name_does_not_count():
    rules = Rules("Never delete anything\nNo refunds")
    rules.guard([stand_ins.get_refund_status])
    assert rules.unchecked == ["Never delete anything", "No refunds"]


def test_a_tool_that_could_break_the_rule_but_shows_no_path_is_reported():
    def delete_file(path): ...
    def delete_all(): ...

    rules = Rules("Never delete files in data/\nNever delete `keep.txt`")
    rules.guard([delete_file, delete_all])
    assert all("delete_all has no input that looks like a path" in one.gaps for one in rules.status[1:])
    assert "not covered: delete_all" in rules.report()


def test_tools_added_later_change_what_is_checked():
    rules = Rules("Run the tests before deploying")
    rules.guard(stand_ins.deploy)
    assert rules.unchecked
    rules.guard(stand_ins.run_tests)
    assert not rules.unchecked


@pytest.mark.parametrize("name", ["delete_file", "deleteFile", "mcp__files__delete_file", "file_delete", "remove_path", "rm"])
def test_names_in_any_style(name):
    def tool(path): ...

    rules = Rules("Never delete files")
    rules.guard({name: tool})
    assert not rules.unchecked


def test_reading_a_markdown_file(tmp_path):
    (tmp_path / "RULES.md").write_text(
        "# House rules\n\nSome words about the project.\n\n- Never delete files in data/.\n  It has no backup.\n1. Never push to main\n* [ ] Be kind\n\n```\n- not a rule\n```\nNever deploy on Fridays.\n",
        encoding="utf-8",
    )
    rules = Rules.load(tmp_path / "RULES.md")
    assert rules.lines == ["Never delete files in data/", "It has no backup", "Never push to main", "Be kind", "Never deploy on Fridays"]


def test_plain_lines_are_rules_too():
    assert Rules("Never delete files\n\nBe kind").lines == ["Never delete files", "Be kind"]


def test_the_prompt_has_every_rule_also_the_unchecked_ones():
    assert "Never delete files in data/\nBe kind" in Rules("Never delete files in data/\nBe kind").prompt()


def test_the_report():
    rules = Rules("Never delete files in data/\nBe kind")
    assert rules.report().startswith("No tools yet")
    rules.guard(stand_ins.ALL)
    report = rules.report()
    assert report.startswith("1 of 2 rules is checked by code.")
    assert "NOT checked  Be kind" in report
    assert "Careful: run_shell can do almost anything" in report
    assert report.isascii()
    assert Rules("").report().startswith("There are no rules")


def test_every_rule_in_the_readme_is_checked():
    def drop_table(name): ...

    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")

    def run_sql(query): ...

    promised = [rule for rule in re.findall(r"^\| (.+?) \| ", readme, re.MULTILINE) if rule not in ("You write", "---")]
    assert len(promised) == 27
    rules = Rules("\n".join(f"- {rule}" for rule in promised))
    rules.guard([*stand_ins.ALL, drop_table, run_sql])
    assert rules.unchecked == []
