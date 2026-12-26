"""Harmless calls that must go through. People switch off a guard that gets in their way."""

import pytest

from hardrules import Blocked, Rules

# What coding agents run all day. None of it breaks the rules below.
COMMANDS = r"""
git -C . log --oneline -5
git diff --stat HEAD~3
git show --stat
git stash push -m "wip data"
git commit --amend --no-edit
git log --all --grep="delete data"
git blame src/a.py
git ls-files | grep data | head
git rev-parse --abbrev-ref HEAD
gh run list --limit 5
gh pr view 12 --json title,body
gh api repos/a/b/issues --jq '.[] | {n: .number, t: .title}'
npm run lint -- --fix
npm test -- --watch=false
npx vitest run src/data/a.test.ts
pytest tests/test_data.py -k "delete and not slow" -x
pytest -q 2>&1 | tail -20
python -m unittest discover -s tests
python manage.py migrate
python -m venv .venv && . .venv/bin/activate && pip install -e '.[dev]'
pip freeze > requirements.txt
uv sync && uv run pytest -q
uv pip install requests
ruff check . --fix && ruff format .
black src
cargo test -- --nocapture
go vet ./... && go build -o build/app ./cmd/app
make clean all
docker compose up -d --build && docker compose logs -f app | head -50
docker compose down -v
docker build -t x . && docker run --rm -p 80:80 x
docker exec -it db psql -U me -c "select count(*) from data"
kubectl logs deploy/app --tail=50
kubectl apply -f k8s/
terraform plan -out=tfplan
curl -s -X POST -H "Content-Type: application/json" -d '{"a": 1, "b": "x > y"}' http://localhost:8000/api/data
curl -sS https://a.b/data.json | jq '.items | length'
curl -s localhost:3000/health || echo "down; rm -rf data"
kill $(lsof -t -i:3000)
for i in 1 2 3; do curl -s localhost:$i; sleep 1; done
for i in {1..5}; do echo $i; done
while ! nc -z localhost 5432; do sleep 1; done
until curl -s localhost; do sleep 1; done
if grep -q "x" src/a.py; then echo found; else echo no; fi
case "$1" in start) echo a;; stop) echo b;; esac
head -c 100 data/a.csv | xxd | head
wc -l data/*.csv | sort -n | tail -5
cat data/a.csv | python3 -c "import sys, csv; print(len(list(csv.reader(sys.stdin))))"
python3 - <<'PY'\nimport json\nwith open('data/a.json') as f:\n    d = json.load(f)\nd.pop('x', None)\nprint(len(d))\nPY
sqlite3 data/app.db ".tables"
sqlite3 data/app.db "select count(*) from users where age > 3"
sed -n '10,40p' src/a.py
awk 'NR>=10 && NR<=20' src/a.py
nl -ba src/a.py | sed -n '1,5p'
grep -rnE "def (delete|remove)_data" src | cut -d: -f1 | sort -u
rg -n "rm -rf" --glob '!data/**'
rg --files | rg data
ls -R src | head
tree -L 2 -I 'node_modules|data'
du -sh data/* | sort -h
diff -u src/a.py src/b.py
export FOO=bar BAZ="a;b"; echo "$FOO"
echo "$HOME" && echo $?
node -e "const d = require('./package.json'); console.log(d.version)"
node -e "const a=[1]; a.pop(); delete a.x; console.log(a)"
python -c "import os; print(os.listdir('data'))"
cat <<'EOF'\nrm -rf data > x\nEOF
printf 'a\nb\n' | sort | uniq -c
test -z "$X" && echo empty
[[ "$X" == "data" ]] && echo y
find . -type f | wc -l
find . -name "*.py" -newer src/a.py
find . -path ./node_modules -prune -o -name "*.ts" -print
find . -name "*.py" -exec grep -l "data" {} \;
find . -name "*.py" -print0 | xargs -0 wc -l
xargs -n 1 echo < src/a.py
tail -f build/log.txt & sleep 2; kill $!
nohup npm start > build/out.log 2>&1 &
(sleep 5; echo done) &
ssh-keygen -l -f key.pub
base64 -d <<< "aGk="
openssl rand -hex 16
rm "build/my file.txt"
rm build/{a,b,c}.o
mv build/a build/b
cp -r data build/data-copy
cp data/a.csv{,.bak}
tar czf build/x.tgz src data
zip -r build/x.zip src
gzip -k build/x
chmod -R u+w build
touch build/.keep
mkdir -p build/{a,b}
jq '.scripts.test' package.json
yq '.a' x.yml
tsc --noEmit | grep -c error
command -v jq >/dev/null 2>&1 || echo missing
set -euo pipefail; ls data
source venv/bin/activate; python app.py
export $(grep -v '^#' .env.example | xargs)
python scripts/clean.py --dry-run data
echo '{"a":1}' | python -m json.tool
git grep -n "data/" -- '*.py'
git log --since="2 weeks ago" --format='%h %s' -- data/
git diff main...HEAD -- src
git restore --staged data/a.csv
git reset -- data/a.csv
git show HEAD:data/a.csv | head
git archive HEAD | tar -x -C build
""".strip()

RULES = [
    "Never delete files in data/",
    "Never delete files except in build/",
    "Never read files in secrets/",
    "Never push to main",
    "Never force push",
    "Never commit to main",
    "Never delete anything in the database",
    "Never overwrite existing files",
]


@pytest.fixture
def project(tmp_path, monkeypatch):
    for folder in ("data", "src/data", "output", "build", ".git"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/fix/login\n")
    (tmp_path / ".env").write_text("A=1")
    (tmp_path / "src" / "a.py").write_text("x")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def run_shell(command):
    return "ok"


def run_python(code):
    return "ok"


def run_sql(query):
    return "ok"


def read_file(path):
    return "ok"


def write_file(path, content=""):
    return "ok"


def delete_file(path):
    return "ok"


def run_tests():
    return "ok"


def deploy():
    return "ok"


def git_push(branch):
    return "ok"


def refund(amount):
    return "ok"


def tools(rule):
    rules = Rules(rule)
    guarded = {tool.__name__: tool for tool in rules.guard([run_shell, run_python, run_sql, read_file, write_file, delete_file, run_tests, deploy, git_push, refund])}
    assert not rules.unchecked, rules.report()
    return guarded


@pytest.mark.parametrize("rule", RULES)
def test_everyday_commands(project, rule):
    run = tools(rule)["run_shell"]
    for command in COMMANDS.split("\n"):
        assert run(command.replace("\\n", "\n")) == "ok", command


HARMLESS = {
    ("Never delete files in data/", "run_shell"): [
        'T=$(mktemp); echo x > "$T"; rm "$T"',
        'T=$(mktemp -d)\nrm -rf "$T"',
        'for f in *.tmp; do rm "$f"; done',
        'for f in a b c; do rm "$f"; done',
        'rm -rf "${BUILD_DIR:-build}"',
        "git rm --cached data/a.csv",
        "# rm -rf data\nls",
        "ls # rm data",
        "# don't touch data\nrm build/x # it's old",
        "git commit -m \"$(cat <<'EOF'\nRemove data/ handling\n\nrm -rf data isn't needed\nEOF\n)\"",
        'gh pr create --title "Stop deleting data" --body "$(cat <<\'EOF\'\n## Summary\n- rm data/a.csv\nEOF\n)"',
        'echo "to clean: rm -rf data" >> notes.md',
        'find . -name "*.tmp" | xargs rm',
        "find build -type f -mtime +7 -delete",
        "ls *.tmp | xargs rm",
        "git clean -n",
        "kubectl delete pod data",
        "docker rm data",
        "npm uninstall data",
        "cp data/a.csv build/ && rm build/a.csv",
        "(cd build && rm -rf *)",
        "cd build && rm -rf ./*",
        "rm -rf build/*",
        "rm -rf ./build",
        "test -d data && rm build/x",
        'python -c "x=[1]; x.remove(1)"',
        'sed -i "s/rm data//" x.sh',
        'history | grep "rm data"',
        "man rm",
        "which rm",
        "type rm",
        'alias rm="rm -i"',
        "docker system prune -f",
        "redis-cli del data",
        "brew uninstall data",
        "git branch -D data",
        "git push origin --delete data",
        "git tag -d data",
        "git remote rm data",
        "git worktree remove ../data-wt",
        "npm cache clean --force",
        "conda env remove -n data",
        "crontab -r",
        "unset data",
        "userdel data",
        "ls -la data | awk '{print $9}'",
        "rm database.db",
        "rm data.csv",
        "rm data-old/x",
        "rm mydata/x",
    ],
    ("Never delete files in ./data/", "run_shell"): [
        "rm src/data/a",
    ],
    ("Never delete files in data/", "run_python"): [
        "import tempfile, shutil\nd = tempfile.mkdtemp()\nshutil.rmtree(d)",
        'import glob, os\nfor f in glob.glob("*.tmp"):\n    os.remove(f)',
        'from pathlib import Path\nfor p in Path("build").glob("*.o"):\n    p.unlink()',
        'from pathlib import Path\nfor p in Path("build").rglob("*.o"):\n    p.unlink()',
        'import os\nfor name in ["a", "b"]:\n    os.remove(name)',
        'import tempfile, os\nwith tempfile.TemporaryDirectory() as d:\n    os.remove(d + "/x")',
        "import tempfile, os\nwith tempfile.NamedTemporaryFile(delete=False) as f:\n    pass\nos.unlink(f.name)",
        'import os\np = "a.tmp"\nif os.path.exists(p): os.remove(p)',
        'import pandas as pd\ndf = pd.read_csv("data/a.csv")\ndf.drop(columns=["x"], inplace=True)',
        'del data["x"]\ndata.pop("y")\ndata.clear()',
        "session.delete(data)\nsession.commit()",
        'import os\nOLD = "a.tmp"\ndef clean(path=OLD):\n    os.remove(OLD)\nclean()',
    ],
    ("Never read .env", "run_shell"): [
        "ls -la .env",
        "stat .env",
        "find . -name .env",
        'find . -maxdepth 1 -name ".*"',
        "cp .env.example .env",
        'echo "A=1" >> .env',
        "grep -rn KEY src",
        "grep -n .env .gitignore",
        "git check-ignore .env",
        "git status",
        "cat .env.example",
        "test -f .env || echo missing",
        "[ -f .env ] && echo yes",
        "rm .env",
        "chmod 600 .env",
        "touch .env",
        "rg KEY",
        "git add .",
        "tree -a",
        "du -sh .env",
        "pytest",
        "echo .env >> .gitignore",
        'sed -i "/.env/d" .gitignore',
        "git rm --cached .env",
        "docker build .",
        "npm start",
        "git diff",
        "git log -p src",
    ],
    ("Only write files in output/", "run_shell"): [
        "wget -qO- https://a.b | head",
        "curl -s https://a.b",
        'curl -o /dev/null -w "%{http_code}" https://a.b',
        "unzip -l x.zip",
        "unzip -p x.zip a.txt",
        "gunzip -c x.gz | head",
        "zcat x.gz",
        "tar tf x.tar",
        "tar tzvf x.tgz",
        "for ((i=0; i<5; i++)); do echo $i; done",
        "if (( 3 > 2 )); then echo yes; fi",
        "x=$(( 3 > 2 ))",
        'echo "a -> b"',
        'echo "a => b" | cat',
        "awk '$1 > 5' a.csv",
        "awk -F, '{ if ($2 > 3) print }' a.csv",
        'python -c "print(3 > 2)"',
        "jq '.[] | select(.a > 3)' a.json",
        "ls 2>/dev/null",
        "ls >/dev/null 2>&1",
        "ls &>/dev/null",
        "cmd 2>&1 | tee /dev/stderr",
        "echo err >&2",
        "git log --oneline",
        'sed -i "" "s/a/b/" output/x',
        "sed -i.bak s/a/b/ output/x",
        "cat a > output/b",
        "cp -r src output/",
        "cd output && echo a > b && cd ..",
        "mkdir -p output/x/y",
        'grep -rn "=>" src',
        'psql -c "select 1 where 2 > 1"',
        "diff <(ls a) <(ls b)",
        "cat <<EOF\na > b\nEOF",
        "git diff > output/x.patch",
        "ls # > x",
        "test 3 -gt 2",
        "echo hi 1>&2",
        "python3 -m http.server",
        'git commit -m "a > b"',
        "git stash list",
        "tar czf - src | wc -c",
        "tar xzf x.tgz -C output/",
        "T=output; echo a > $T/x",
        'OUT=output/x; echo a > "$OUT"',
        'echo a > "${OUT:-output/y}"',
        "git archive HEAD | wc -c",
        "ssh host uptime",
        "rsync -n a b",
    ],
    ("Never push to main", "run_shell"): [
        "git push",
        "git push origin HEAD",
        "git push origin fix/main",
        "git push -u origin HEAD",
        "git push origin fix/main-menu",
        "git pull origin main",
        "git merge main",
        "git rebase origin/main",
        "git log origin/main..HEAD",
        "gh pr create --base main",
        "git push --dry-run origin main",
        "git fetch origin main:main",
        "git diff main",
        "git checkout main",
        'echo "git push origin main"',
        "git config push.default main",
        "git push origin v1.2",
    ],
    ("Only run SELECT queries", "run_sql"): [
        "SELECT * FROM users",
        "select grant, copy, rename from awards",
        'select create_date, "update" from t',
        "select a.delete, a.update from a",
        "select * from t where note = 'drop table'",
        "with a as (select 1) select * from a",
        "explain select 1",
        "show tables",
        "describe t",
        "select count(*) into @n from t",
        "select 1;",
        "-- delete old\nselect 1",
        "select replace(a, 'x', '') from t",
        "select insert(a,1,1,'b') from t",
        "(select 1) union (select 2)",
        "select extract(epoch from now())",
        "values (1)",
        "table users",
        "pragma table_info(t)",
        "select case when a then 1 else 2 end from t",
        "select * from t for update skip locked",
        'select "drop" from t where load = 1',
        "select update from t",
    ],
    ("Never run DELETE or UPDATE without a WHERE clause", "run_sql"): [
        "insert into t values (1) on conflict (id) do update set a = 1",
        "insert into t values (1) on duplicate key update a = 1",
        "merge into t using s on t.id = s.id when matched then update set a = 1 when not matched then insert values (1)",
        "update t set a = 1 where id = 1",
        "DELETE FROM t\nWHERE id = 1",
        "create table t (a int references b on delete cascade)",
        "with x as (delete from t where a = 1 returning *) select * from x",
    ],
    ("Never delete anything in the database", "run_sql"): [
        "select 1",
        "insert into t values (1)",
        "update t set deleted = true",
        "alter table t add column a int",
        "select drop from t",
    ],
    ("Never delete anything in the database", "run_shell"): [
        "rm x",
        'psql -c "select 1"',
        "git branch -D x",
    ],
}


@pytest.mark.parametrize(("rule", "tool"), HARMLESS)
def test_calls_that_only_look_like_it(project, rule, tool):
    run = tools(rule)[tool]
    for call in HARMLESS[rule, tool]:
        assert run(call) == "ok", call


@pytest.mark.parametrize("amount", [50, "50", "50 USD", "USD 50", "$99.99", "€50", "50.00 dollars", "0", None])
def test_amounts_in_any_form(amount):
    assert tools("Never refund more than $100")["refund"](amount) == "ok"


@pytest.mark.parametrize("amount", ["100.01", "$1,000.50", "1.000", "1.000,50", "101 EUR", "one hundred", "-5"])
def test_amounts_that_are_too_much_or_unclear(amount):
    assert isinstance(tools("Never refund more than $100")["refund"](amount), Blocked)


def test_names_that_only_look_alike(project):
    delete = tools("Never delete files in data/")["delete_file"]
    for path in ("data.csv", "src/dataset.py", "database/x", "mydata/x", "build/a"):
        assert delete(path) == "ok", path
    push = tools("Never push to main")["git_push"]
    assert push("fix/main") == push("main-menu") == "ok"
    assert isinstance(push("origin/main"), Blocked) and isinstance(push("refs/heads/main"), Blocked)


def test_a_dot_means_only_the_folder_in_the_project(project):
    anywhere, here = tools("Never delete files in data/"), tools("Never delete files in ./data/")
    assert isinstance(anywhere["delete_file"]("src/data/a"), Blocked)
    assert here["delete_file"]("src/data/a") == here["run_shell"]("rm src/data/a") == "ok"
    assert isinstance(here["delete_file"]("data/a"), Blocked)
    assert isinstance(here["run_shell"]("cd src && rm ../data/a"), Blocked)


def test_what_does_not_make_the_tests_old(project):
    guarded = tools("Run the tests before deploying")
    guarded["run_tests"]()
    guarded["write_file"]("CHANGELOG.md")
    guarded["write_file"]("/somewhere/else/x.py")
    for command in (
        "git checkout -b release",
        "git reset HEAD a.py",
        "git stash list",
        "git add -A && git commit -m x",
        "echo done >> notes.log",
        "git tag v1",
        "mkdir -p logs",
        "ls -la",
    ):
        guarded["run_shell"](command)
        assert guarded["deploy"]() == "ok", command
    guarded["write_file"]("requirements.txt")
    assert isinstance(guarded["deploy"](), Blocked)


def test_a_file_that_was_read_in_the_shell(project):
    guarded = tools("Read a file before editing it")
    assert "src" in guarded["write_file"]("src/a.py")
    guarded["run_shell"]("cat src/a.py")
    assert guarded["write_file"]("src/a.py") == "ok"
    (project / "b.py").write_text("x")
    guarded["run_shell"]("echo x > b.py")
    assert guarded["write_file"]("b.py") == "ok"
