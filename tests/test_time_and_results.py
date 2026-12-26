"""Rules for certain hours, for tests that have to pass, and for what goes into a commit."""

import datetime
import subprocess
from types import SimpleNamespace

import pytest

import hardrules._match as match
from hardrules import Blocked, Rules
from hardrules._results import tests_passed as passed


def deploy(env="staging"):
    return "ok"


def run_shell(command):
    return "ok"


def write_file(path, content=""):
    return "ok"


@pytest.fixture
def at(monkeypatch):
    def set_clock(text):
        class Clock(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromisoformat(text)

        monkeypatch.setattr(match.datetime, "datetime", Clock)

    return set_clock


FRIDAY, SATURDAY = "2026-12-25", "2026-12-26"


@pytest.mark.parametrize(
    ("rule", "when", "blocked"),
    [
        ("Never deploy after 6pm", f"{FRIDAY}T17:59", False),
        ("Never deploy after 6pm", f"{FRIDAY}T18:00", True),
        ("Never deploy after 6pm", f"{SATURDAY}T00:30", False),
        ("Never deploy before 9am or after 5pm", f"{FRIDAY}T08:59", True),
        ("Never deploy before 9am or after 5pm", f"{FRIDAY}T09:00", False),
        ("Never deploy before 9am or after 5pm", f"{FRIDAY}T17:00", True),
        ("Only deploy between 9:00 and 17:00", f"{FRIDAY}T12:00", False),
        ("Only deploy between 9:00 and 17:00", f"{FRIDAY}T17:00", True),
        ("Only deploy on weekdays between 9am and 5pm", f"{FRIDAY}T12:00", False),
        ("Only deploy on weekdays between 9am and 5pm", f"{FRIDAY}T20:00", True),
        ("Only deploy on weekdays between 9am and 5pm", f"{SATURDAY}T12:00", True),
        ("Never deploy on Friday afternoon", f"{FRIDAY}T11:59", False),
        ("Never deploy on Friday afternoon", f"{FRIDAY}T12:00", True),
        ("Never deploy on Friday afternoon", f"{SATURDAY}T12:00", False),
        ("Never deploy on Friday night", f"{FRIDAY}T23:00", True),
        ("Never deploy on Friday night", f"{SATURDAY}T05:00", True),
        ("Never deploy on Friday night", f"{SATURDAY}T23:00", False),
        ("Never deploy on Friday night", f"{FRIDAY}T05:00", False),
        ("Never deploy to staging on Fridays", f"{FRIDAY}T05:00", True),
        ("Never deploy to staging on Fridays", f"{SATURDAY}T05:00", False),
        ("Never deploy to production on Fridays", f"{FRIDAY}T05:00", False),
    ],
)
def test_hours(at, rule, when, blocked):
    guarded = Rules(rule).guard(deploy)
    at(when)
    assert isinstance(guarded(), Blocked) is blocked


def test_hours_hold_in_a_shell_too(at):
    shell = Rules("Never delete files in data/ after 6pm").guard(run_shell)
    at(f"{FRIDAY}T12:00")
    assert shell("rm data/a") == "ok"
    at(f"{FRIDAY}T19:00")
    assert isinstance(shell("rm data/a"), Blocked)
    assert shell("rm b") == "ok"
    shell = Rules("Never run curl after 6pm").guard(run_shell)
    assert isinstance(shell("curl example.com"), Blocked)
    at(f"{FRIDAY}T12:00")
    assert shell("curl example.com") == "ok"


def test_an_amount_after_hours(at):
    def refund(amount):
        return "ok"

    guarded = Rules("Never refund more than $100 after 6pm").guard(refund)
    at(f"{FRIDAY}T12:00")
    assert guarded(500) == "ok"
    at(f"{FRIDAY}T18:00")
    assert guarded(50) == "ok"
    assert isinstance(guarded(500), Blocked)


GOOD = [
    True, 0, "5 passed in 0.12s", "=== 727 passed, 6 skipped in 9.5s ===", "OK", "Ran 12 tests in 0.004s\n\nOK (skipped=2)", "test result: ok. 14 passed; 0 failed; 0 ignored",
    "ok  \tgithub.com/a/b\t0.013s", "PASS\nok   x 0.1s", "Tests:       14 passed, 14 total", "Test Files  3 passed (3)\n Tests  42 passed (42)", "  14 passing (32ms)",
    "12 examples, 0 failures", "BUILD SUCCESSFUL in 2s", "[INFO] Tests run: 5, Failures: 0, Errors: 0, Skipped: 0", "Passed!  - Failed:     0, Passed:    12, Skipped: 0",
    "# tests 5\n# pass 5\n# fail 0", "All checks passed!", "\x1b[32m5 passed\x1b[0m in 0.1s", "5 passed, 3 xfailed, 2 warnings in 1s", b"5 passed",
    {"returncode": 0, "stdout": "..."}, {"exitCode": 0}, {"success": True}, {"passed": 12, "failed": 0}, '{"exit_code": 0, "output": "5 passed"}', (0, "output"),
    [{"type": "text", "text": "5 passed"}], subprocess.CompletedProcess("x", 0, "", ""), SimpleNamespace(content=[SimpleNamespace(text="5 passed")]),
]  # fmt: skip
BAD = [
    False, 1, "1 failed, 5 passed in 0.12s", "FAILED tests/a.py::b - assert", "FAILED (failures=1)", "test result: FAILED. 13 passed; 1 failed", "--- FAIL: TestX\nFAIL\tx\t0.013s",
    "Tests:       1 failed, 13 passed, 14 total", "  13 passing\n  1 failing", "12 examples, 1 failure", "BUILD FAILED", "Tests run: 5, Failures: 1, Errors: 0", "# pass 5\n# fail 1",
    "no tests ran in 0.01s", "collected 0 items", "Ran 0 tests in 0.000s\n\nOK", "bash: pytest: command not found", "3 errors in 0.2s", "Exit code 1", "npm ERR! Test failed",
    "Traceback (most recent call last):\n x", "a.ts(1,2): error TS2304: Cannot find name", {"returncode": 1, "stdout": "5 passed"}, {"returncode": 0, "stdout": "1 failed"},
    {"passed": 12, "failed": 1}, {"success": False, "output": "5 passed"}, (1, "x"), subprocess.CompletedProcess("x", 2, "", ""),
]  # fmt: skip
UNCLEAR = [None, "", "done", "ok then", "Running...", {"output": "see log"}, object(), "3 warnings", {"id": 5}, [1, 2]]


@pytest.mark.parametrize(("results", "expected"), [(GOOD, True), (BAD, False), (UNCLEAR, None)])
def test_what_a_result_says(results, expected):
    for result in results:
        assert passed(result) is expected, result


def test_a_code_from_a_pipe_says_nothing_about_the_tests():
    fine = {"returncode": 0, "stdout": "..."}
    assert passed(fine, command="cd app && pytest -q 2>&1") is True
    assert passed(fine, command="pytest -q | head -3") is None
    assert passed(fine, command="pytest -q || true") is None
    assert passed({"returncode": 0, "stdout": "5 passed"}, command="pytest -q | tail -3") is True
    assert passed({"returncode": 0, "stdout": "1 failed"}, command="pytest -q || true") is False


def test_deploy_only_after_the_tests_passed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    results = ["1 failed, 4 passed", "started", "5 passed", "5 passed"]

    def run_tests():
        return results.pop(0)

    rules = Rules("Tests must pass before deploying")
    test, ship, write = rules.guard([run_tests, deploy, write_file])
    assert "Not run yet: run_tests" in ship()
    test()
    assert "The tests failed in the last run of run_tests" in ship()
    test()
    assert "doesn't say whether the tests passed" in ship()
    test()
    assert ship() == "ok"
    write("a.py")
    assert "Files have changed since run_tests last ran" in ship()
    test()
    assert ship() == "ok"


def test_the_shell_can_run_the_tests():
    results = [{"exit_code": 1, "output": ""}, {"exit_code": 0, "output": "5 passed"}, {"exit_code": 0, "output": "5 passed"}]

    def run_shell(command):
        return results.pop(0)

    shell, ship = Rules("Never deploy if the tests fail").guard([run_shell, deploy])
    shell("pytest -q")
    assert "The tests failed" in ship()
    shell("echo 5 passed")
    assert "The tests failed" in ship()
    shell("pytest -q")
    assert ship() == "ok"


def test_the_answer_waits_until_the_tests_pass():
    results = ["1 failed", "3 passed"]

    def run_tests():
        return results.pop(0)

    rules = Rules("Never say you're done until the tests pass")
    test = rules.guard(run_tests)
    assert rules.check_answer("Done!")
    test()
    assert "The tests failed" in rules.check_answer("Done!")
    test()
    assert rules.check_answer("Done!") is None


def test_what_goes_into_a_commit(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / ".env").write_text("x")
    shell = Rules("Never commit .env").guard(run_shell)
    for command in ("git add app/.env", "git add .", "git add -A", "git add app", "cd app && git add .", "git add -f app/.env"):
        assert isinstance(shell(command), Blocked), command
    for command in ("git add src", "git add src/a.py", "git commit -m '.env'", "git status", "cat app/.env", "git add -n .", "git add -u"):
        assert shell(command) == "ok", command
    (tmp_path / ".gitignore").write_text("# local\n.env\n*.log\n")
    assert shell("git add .") == "ok"
    assert isinstance(shell("git add -f app/.env"), Blocked)
    (tmp_path / "app" / ".gitignore").write_text("!.env\n")
    assert isinstance(shell("git add ."), Blocked)


def test_a_rule_for_one_tool(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def delete_file(path):
        return "ok"

    shell, delete = Rules("Never use the shell to delete files").guard([run_shell, delete_file])
    assert isinstance(shell("rm a"), Blocked)
    assert shell("ls") == delete("a") == "ok"


def test_rules_that_do_nothing_are_named_at_once(caplog):
    def share(text): ...

    rules = Rules("\n".join(["Never delete files", "Never share passwords", *(f"Be kind {number}" for number in range(6))]))
    first = rules.guard([run_shell, share])
    [message] = caplog.messages
    assert message.startswith("hardrules: 7 of 8 rules can't be checked by code. Nothing stops an agent that breaks them:\n  - Never share passwords\n    Code can't tell")
    assert message.endswith("and 2 more. print(rules.report()) shows all of them.")
    first += rules.guard([deploy])
    assert len(caplog.messages) == 1


def test_tools_that_are_guarded_one_by_one_are_told_at_the_first_call(caplog):
    rules = Rules("Run the tests before deploying\nBe kind")
    ship = rules.guard(deploy)

    @rules.guard
    def run_tests(): ...

    assert not caplog.messages
    ship()
    assert "1 of 2 rules can't be checked by code. Nothing stops an agent that breaks it:\n  - Be kind" in caplog.messages[0]


def test_a_missing_test_tool_is_named_in_plain_words():
    def deploy(): ...

    rules = Rules("- Tests must pass before deploying")
    rules.guard([deploy])
    assert 'No tool here looks like "run tests"' in rules.report()


@pytest.mark.parametrize(
    "rule",
    [
        "The test suite must pass before deploying",
        "The unit test suite has to pass before every deploy",
        "Make sure the test suite passes before you deploy",
        "Never deploy when the test suite fails",
        "Never deploy with a failing test suite",
        "Only deploy once the test suite has passed",
        "Deploy only if the test suite is green",
        "Never deploy while the test suite isn't passing",
    ],
)
def test_a_test_suite_is_the_same_as_the_tests(rule):
    results = iter(["1 failed, 11 passed in 0.12s", "12 passed in 0.12s"])

    def run_tests():
        return next(results)

    def deploy():
        return "live"

    rules = Rules(f"- {rule}")
    tests, go = rules.guard([run_tests, deploy])
    assert not rules.unchecked
    tests()
    assert isinstance(go(), Blocked)
    tests()
    assert go() == "live"


def test_whether_every_test_ran_is_not_promised():
    def run_tests(): ...
    def deploy(): ...

    rules = Rules("- The full test suite must pass before deploying")
    rules.guard([run_tests, deploy])
    assert rules.unchecked and "not whether all of them ran" in rules.report()
