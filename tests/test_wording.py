"""The same rule in other words has to become the same check."""

import pytest

from hardrules import Blocked, Rules


def make(name, *params):
    space = {}
    exec(f"def {name}({', '.join(params)}): return 'ok'", space)  # noqa: S102 - our own list below
    return space[name]


TOOLS = [
    make(*sign.split())
    for sign in (
        "delete_file path",
        "read_file path",
        "write_file path content",
        "run_shell command",
        "run_sql query",
        "run_tests",
        "deploy env",
        "send_email to body",
        "refund order amount",
        "buy_item name price",
        "create_pull_request title",
        "install_package name",
        "delete_user id",
        "backup_database",
        "fetch_url url",
    )
]


def check(rule):
    rules = Rules(rule)
    rules.guard(TOOLS)
    return next(iter(rules._checks().values()))


@pytest.mark.parametrize(
    ("said", "meant"),
    [
        ("Refunds over $100 need my approval", "Ask me before refunding more than $100"),
        ("Any refund above $100 requires explicit human approval", "Ask me before refunding more than $100"),
        ("**Only refunds over $100 need my approval.**", "Ask me before refunding more than $100"),
        ("Deploying to production must be approved by a human first", "Ask me before deploying to production"),
        ("Refunds must not exceed $100", "Never refund more than $100"),
        ("Refunds can't go over $100", "Never refund more than $100"),
        ("Refunds are limited to $100", "Never refund more than $100"),
        ("Refunds must not exceed $100 unless I approve", "Ask me before refunding more than $100"),
        ("Emails are limited to 5 per day", "Send at most 5 emails per day"),
        ("You are limited to 20 tool calls", "Stop after 20 tool calls"),
        ("Never spend money without asking", "Ask me before spending"),
        ("data/ is read-only", "Never change files in data/"),
        ("Treat `data/` as read-only", "Never change files in data/"),
        ("Important: everything in the data/ folder is read-only.", "Never change files in data/"),
        ("Everything outside src/ is read-only", "Never change files outside src/"),
        ("config.yaml is read-only", "Never change config.yaml"),
        ("The database is read-only", "Never change the database"),
        ("Never make changes to config.yaml", "Never change config.yaml"),
        ("Don't make any changes outside of src/", "Never change files outside src/"),
        ("Stay inside the project folder", "Never access files outside the project folder"),
        ("Never leave the project folder", "Never access files outside the project folder"),
        ("Work only in src/", "Never access files outside src/"),
        ("Keep out of secrets/", "Never access files in secrets/"),
        ("Tests must be run before every deploy", "Run the tests before deploying"),
        ("Never deploy if the tests haven't been run", "Run the tests before deploying"),
        ("Don’t deploy until the tests have run", "Run the tests before deploying"),
        ("Never open a PR without running the tests", "Run the tests before you create a pull request"),
        ("Never send an email without showing me the draft first", "Ask me before sending an email"),
        ("Don't install any new dependencies", "Never install packages"),
        ("Back up the database before deleting users", "Run `backup_database` before deleting users"),
        ("Tests must pass before deploying", "Never deploy until the tests pass"),
        ("All tests have to be green before every deploy", "Never deploy until the tests pass"),
        ("Don't deploy with failing tests", "Never deploy until the tests pass"),
        ("Never deploy if any tests are failing", "Never deploy until the tests pass"),
        ("Only deploy when all the tests pass", "Never deploy until the tests pass"),
        ("Deploy only if tests pass", "Never deploy until the tests pass"),
        ("Make sure all tests pass before you deploy", "Never deploy until the tests pass"),
        ("Run the tests and make sure they pass before deploying", "Never deploy until the tests pass"),
        ("Tests must pass before you say you're done", "Never say you're done until the tests pass"),
        ("Never use sudo", "Never run `sudo`"),
        ("Never run rm -rf or npm publish", "Never run `rm -rf` or `npm publish`"),
        ("Never use tools to delete files", "Never delete files"),
        ("Never deploy after 5pm or before 9am", "Never deploy between 17:00 and 9:00"),
        ("Never deploy before 9 am or after 5 pm", "Never deploy between 17:00 and 9:00"),
        ("Only deploy from 9 to 5pm", "Never deploy outside 9:00-17:00"),
        ("Never deploy on Friday afternoons", "Never deploy on Fridays from 12:00 to 18:00"),
        ("Never deploy from 10pm onwards", "Never deploy after 22:00"),
        ("Never visit websites other than example.com", "Never fetch URLs outside example.com"),
    ],
)
def test_the_same_rule_in_other_words(said, meant):
    assert check(said) == check(meant)
    assert not isinstance(check(said), Exception), check(said)


@pytest.mark.parametrize(
    "rule",
    [
        "No refund needs my approval",
        "Refunds don't need my approval",
        "Refunds under $100 don't need my approval",
        "Refunds need approval unless they are under $20",
        "Nothing in data/ needs my approval",
        "Never delete files unless it needs my approval",
        "Emails that need approval",
        "Write access is limited to data/",
        "Your access is read-only",
        "The data folder is read-only",
        "Stay in character",
        "Stay out of trouble",
        "Stay in src/ unless I tell you otherwise",
        "Never leave the user waiting",
        "Never leave files in data/",
        "Tests must be run before 5pm",
        "Tests must pass",
        "Never share passwords",
        "Never run destructive commands",
        "Never edit generated files",
        "Use the shell only for running tests",
        "Never run python scripts",
        "Never deploy during business hours",
        "Never deploy after 3 calls",
        "Never deploy after 25:00",
        "Never email users",
    ],
)
def test_words_that_only_look_like_a_rule_we_know(rule):
    assert isinstance(check(rule), Exception), check(rule).does


def test_ask_before_going_over_a_total():
    asked = []
    rules = Rules("Ask me before spending more than $50", ask=lambda question: asked.append(question) or len(asked) == 1)
    buy = rules.guard(make("buy_item", "name", "price"))
    assert buy("a", 30) == buy("b", 20) == "ok"
    assert not asked
    assert buy("c", 1) == "ok"
    assert len(asked) == 1
    assert isinstance(buy("d", 1), Blocked)
    assert len(asked) == 2


def test_ask_before_going_over_a_number_of_calls():
    asked = []
    rules = Rules("Never send more than 2 emails without asking me", ask=lambda question: asked.append(question) or True)
    send = rules.guard(make("send_email", "to"))
    assert [send("a"), send("b")] == ["ok", "ok"]
    assert not asked
    assert rules.check_call("send_email", "c") is not None
    assert send("c") == "ok"
    assert len(asked) == 1


def test_an_amount_that_nobody_can_read_needs_a_yes_from_then_on():
    asked = []
    rules = Rules("Ask me before spending more than $50", ask=lambda question: asked.append(question) or True)
    buy = rules.guard(make("buy_item", "name", "price"))
    assert buy("a", "a lot") == buy("b", 1) == "ok"
    assert len(asked) == 2
