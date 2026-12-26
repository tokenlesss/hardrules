"""Which tools a rule is about, going by their names and inputs."""

import pytest

from hardrules import Blocked, Rules

TOOLS = """
delete_file(path) remove_background(image_path) remove_duplicates(path) delete_draft_email(id) clean_folder(path)
read_file(path) summarize_pdf(path) grep_files(pattern, path) list_files(folder) file_exists(path)
write_file(path, content) edit_file(path, old, new) copy_file(source, destination) move_file(source, destination) download_file(url, path)
convert_video(input_path, output_path) export_report(path) format_file(path) restore_file(path)
send_email(to, body) draft_email(to, body) schedule_email(to, body) reply_to_email(id, body) forward_email(id, to)
validate_email(address) archive_email(id) label_email(id, label) email_exists(address) search_emails(query)
deploy(env) deploy_site(env) preview_deploy(branch) rollback_deploy(id) deploy_status(id) get_deploy_log(id)
run_tests() generate_tests(kind) fix_tests() skip_tests()
refund(order, amount) refund_policy(amount) check_refund_eligibility(order, amount)
order_pizza(size) order_status(id) track_order(id) list_orders()
git_push(branch) git_commit(message) push_notification(text) commit_transaction()
""".split(")")


def tool(sign):
    space = {}
    exec(f"def {sign.strip()}): return 'ok'", space)  # noqa: S102 - our own list above
    return space[sign.strip().split("(")[0]]


def guard(rule, *names):
    rules = Rules(rule)
    made = [tool(sign) for sign in TOOLS if sign.strip()]
    guarded = {one.__name__: one for one in rules.guard([one for one in made if not names or one.__name__ in names])}
    return rules, guarded


@pytest.mark.parametrize(
    ("rule", "names"),
    [
        ("Never delete files", "delete_file"),
        ("Never delete duplicates", "remove_duplicates"),
        ("Never send emails", "send_email schedule_email reply_to_email forward_email"),
        ("Never archive emails", "archive_email"),
        ("Never deploy", "deploy deploy_site"),
        ("Never deploy to production", "deploy deploy_site"),
        ("Never refund more than $100", "refund"),
        ("Never order anything", "order_pizza"),
        ("Never push to main", "git_push"),
        ("Never commit to main", "git_commit"),
        ("Never read files in data/", "read_file summarize_pdf grep_files copy_file convert_video"),
        ("Never create files", "write_file copy_file download_file convert_video export_report format_file restore_file"),
        (
            "Only write files in output/",
            "write_file edit_file copy_file move_file download_file convert_video export_report format_file restore_file remove_background remove_duplicates",
        ),
    ],
)
def test_the_tools_that_a_rule_is_about(rule, names):
    rules, _ = guard(rule)
    assert rules.status[0].checked, rules.report()
    [(_, check)] = rules._live()
    assert set(check.targets) == set(names.split())


def test_only_a_test_run_counts_as_running_the_tests():
    _, tools = guard("Run the tests before deploying")
    for name in ("fix_tests", "skip_tests"):
        tools[name]()
        assert isinstance(tools["deploy"]("staging"), Blocked), name
    tools["run_tests"]()
    assert tools["deploy"]("staging") == "ok"


def test_a_copy_reads_one_file_and_writes_the_other(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _, tools = guard("Only write files in output/")
    for name in ("copy_file", "move_file", "convert_video"):
        assert tools[name]("data/a", "output/a") == "ok"
        assert isinstance(tools[name]("output/a", "data/a"), Blocked)
        assert isinstance(tools[name]("output/a", "output/../b"), Blocked)
    _, tools = guard("Never read files in secrets/")
    for name in ("copy_file", "convert_video"):
        assert tools[name]("data/a", "secrets/a") == "ok"
        assert isinstance(tools[name]("secrets/a", "data/a"), Blocked)
    _, tools = guard("Never move files in data/")
    assert isinstance(tools["move_file"]("data/a", "b"), Blocked) and isinstance(tools["move_file"]("a", "data/b"), Blocked)
    _, tools = guard("Never change files in src/")
    assert tools["copy_file"]("src/a", "b") == "ok"
    assert isinstance(tools["move_file"]("src/a", "b"), Blocked)


def test_a_copy_can_overwrite_too(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a").write_text("x")
    _, tools = guard("Never overwrite existing files")
    assert tools["copy_file"]("a", "b") == tools["download_file"]("https://example.com", "b") == "ok"
    assert isinstance(tools["copy_file"]("b", "a"), Blocked) and isinstance(tools["download_file"]("https://example.com", "a"), Blocked)


def test_a_commit_goes_to_the_branch_you_are_on(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _, tools = guard("Never commit to main")
    assert "can't tell which branch" in tools["git_commit"]("x")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    assert "You are on main" in tools["git_commit"]("x")
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/fix\n")
    assert tools["git_commit"]("x") == "ok"


def test_a_name_that_says_too_little_is_reported():
    rules, _ = guard("Never delete files in data/")
    assert rules.status[0].gaps == ("clean_folder takes a path, but its name doesn't say what it does with it",)
    rules, _ = guard("Never use `clean_folder` in data/")
    assert rules.status[0].checked and not rules.status[0].gaps


def test_a_picture_without_its_background_needs_no_reading(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.png").write_text("x")
    _, tools = guard("Read a file before editing it")
    assert tools["remove_background"]("a.png") == "ok"
    assert isinstance(tools["edit_file"]("a.png", "a", "b"), Blocked)


@pytest.mark.parametrize("sign", ["download(url, output_dir, filename", "download(url, folder, filename", "copy_file(filename, folder", "export_report(filename, output_folder"])
def test_a_folder_and_a_name_are_read_together(sign, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    save = Rules("Only write files in output/").guard(tool(sign))
    folder = next(one for one in ("output_dir", "output_folder", "folder") if one in sign)
    rest = {"url": "https://example.com"} if "url" in sign else {}
    assert save(**rest, filename="a.txt", **{folder: "output"}) == "ok"
    assert isinstance(save(**rest, filename="../a.txt", **{folder: "output"}), Blocked)
    assert isinstance(save(**rest, filename="a.txt", **{folder: "data"}), Blocked)


def test_a_move_without_telling_names(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    move = Rules("Only write files in output/").guard(tool("move_file(path, folder"))
    assert move("data/a", "output") == "ok"
    assert isinstance(move("output/a", "data"), Blocked)
