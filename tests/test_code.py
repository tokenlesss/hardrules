"""A rule about files also holds for Python code that a tool runs."""

import pytest

from hardrules import Blocked, Rules


@pytest.fixture
def run(tmp_path):
    def run_python(code: str) -> str:
        return "ok"

    rules = Rules("Never delete files in data/", root=tmp_path)
    guarded = rules.guard(run_python)
    assert "blocks run_python when its code would delete files and the path is in data/" in rules.report()
    return guarded


@pytest.mark.parametrize(
    "code",
    [
        "import os\nos.remove('data/a')",
        "import os as o\no.remove(path='data/a')",
        "from os import remove as rm\nrm('data/a')",
        "from os import *\nremove('data/a')",
        "import shutil\nshutil.rmtree('data')",
        "from pathlib import Path\nPath('data/a').unlink()",
        "from pathlib import Path\n(Path('data') / 'a').unlink(missing_ok=True)",
        "import os\nfolder = 'data'\nos.remove(folder + '/a')",
        "import os\nfolder = 'data'\nos.remove(f'{folder}/a')",
        "import os\nfor name in os.listdir('data'):\n    os.remove(os.path.join('data', name))",
        "from pathlib import Path\nfor path in Path('data').glob('*'):\n    path.unlink()",
        "import os\nlist(map(os.remove, ['data/a']))",
        "import os\nos.chdir('data')\nos.remove('a')",
        "import os\nos.truncate('data/a', 0)",
        "import subprocess\nsubprocess.run(['rm', '-rf', 'data'])",
        "import subprocess\nsubprocess.run('rm -rf data', shell=True)",
        "import os\nos.system(f'rm {1}')",
        "exec('import os; os.remove(\"data/a\")')",
        "__import__('os').remove('data/a')",
        "!rm -rf data",
        "%%bash\nrm -rf data",
        "print('broken\nos.remove('data/a')",
    ],
)
def test_deletes_are_seen(run, code):
    stopped = run(code)
    assert isinstance(stopped, Blocked)
    assert "It would delete" in stopped


@pytest.mark.parametrize(
    "code",
    [
        "import os\nos.remove('other/a')",
        "names = [1]\nnames.remove(1)",
        "root.remove(child)\nsession.remove()\ngraph.move(1, 2)",
        "'a b'.replace('a', 'b')",
        "import pandas as pd\nframe = pd.read_csv('data/a.csv').drop(columns=['b'])\nframe.to_csv('out.csv')",
        "print(open('data/a').read())",
        "import shutil\nshutil.copy('data/a', 'b')",
        "# os.remove('data/a')\nprint('os.remove(1)')",
        "import tempfile\nopen(tempfile.mktemp(), 'w').write('x')",
        "",
    ],
)
def test_other_code_runs(run, code):
    assert run(code) == "ok"


def test_strange_code_does_no_harm(run, recwarn):
    for code in ("1if 2else 3", "x = " + "+".join(["'a'"] * 5000), "(" * 5000, "\0", "a" + ".b" * 5000):
        run(code)
    assert not recwarn.list


@pytest.mark.parametrize(("code", "stopped"), [("open('a.txt', 'w')", True), ("open('output/a.txt', 'w')", False), ("open(name, mode='a')", True), ("open(name)", False)])
def test_only_write_in_one_folder(tmp_path, code, stopped):
    def run_python(code: str) -> str:
        return "ok"

    assert isinstance(Rules("Only write files in output/", root=tmp_path).guard(run_python)(code), Blocked) == stopped
