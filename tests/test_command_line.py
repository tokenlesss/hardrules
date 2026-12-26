from hardrules.__main__ import main, tools_in

AGENT = """
import anthropic
raise SystemExit("this file must not be run")

@tool
def delete_file(path): ...

@rules.guard
def deploy(): ...

def helper_that_deletes(path): ...
"""


def test_it_reads_the_tools_without_running_the_file(tmp_path, capsys):
    (tmp_path / "RULES.md").write_text("- Never delete files in data/\n- Be kind\n", encoding="utf-8")
    (tmp_path / "agent.py").write_text(AGENT, encoding="utf-8")
    files = [str(tmp_path / "RULES.md"), str(tmp_path / "agent.py")]
    assert main(files) == 0
    assert "1 of 2 rules is checked by code" in capsys.readouterr().out
    assert main([*files, "--strict"]) == 1
    assert main([files[0], str(tmp_path / "missing.py")]) == 2


def test_trying_a_call(tmp_path, capsys):
    (tmp_path / "RULES.md").write_text("- Never delete files in data/\n- Ask me before deploying to production", encoding="utf-8")
    (tmp_path / "agent.py").write_text("def delete_file(path): ...\ndef deploy(env='production', *, dry=False): ...", encoding="utf-8")
    files = [str(tmp_path / "RULES.md"), str(tmp_path / "agent.py")]
    assert main([*files, "--try", "delete_file('data/a.csv')", "--try", "delete_file(path='b')", "--try", "deploy()"]) == 0
    out = capsys.readouterr().out
    assert "delete_file('data/a.csv')\nBlocked by a rule" in out
    assert "delete_file(path='b')\nNo rule stops this call." in out
    assert "It needs a yes from the user." in out
    for wrong in ("delete_file", "nope(1)", "delete_file(1, 2, 3)", "delete_file(open('x'))", "a.b(1)", "x("):
        assert main([*files, "--try", wrong]) == 2, wrong
    assert "Traceback" not in capsys.readouterr().err


def test_which_functions_are_tools():
    assert [tool.name for tool in tools_in(AGENT)] == ["delete_file", "deploy"]
    assert [tool.name for tool in tools_in("def a(x): ...\ndef b(): ...\ndef c(): ...\nt = rules.guard([a, b])")] == ["a", "b"]
    assert [tool.name for tool in tools_in("def a(x): ...\ndef _b(): ...\ndef main(): ...")] == ["a"]
