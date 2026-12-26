"""What a piece of code does to files, as far as it can be read without running it.

Python is parsed. Other languages are only searched for the usual calls. A path that is worked out while the code runs
can't be known, and is reported as "".
"""

from __future__ import annotations

import ast
import os
import re
import warnings
from collections.abc import Iterator

# ("delete", "data/a.csv"), ("cd", "data"), ("shell", "rm data/a.csv"), ("shell", ["rm", "data/a.csv"]), ("sql", "DROP TABLE x")
Step = tuple[str, "str | list[str]"]

TEMPORARY = "/tmp/a-new-file"  # stands for what mktemp and tempfile give
_DELETE = frozenset({"remove", "unlink", "rmdir", "rmtree", "removedirs", "send2trash", "truncate"})
_WRITE = frozenset({"write_text", "write_bytes", "touch", "mkdir", "makedirs", "to_csv", "to_json", "to_excel", "to_parquet", "savefig"})
_READ = frozenset({"read_text", "read_bytes", "read_csv", "read_json", "read_excel", "read_parquet", "listdir", "scandir", "iterdir"})
_MOVE = frozenset({"rename", "renames", "replace", "move"})
_COPY = frozenset({"copy", "copy2", "copyfile", "copytree"})
_MODULES = frozenset({"os", "shutil", "send2trash", "pandas", "matplotlib.pyplot"})
_RUNNERS = frozenset({"os", "subprocess", "asyncio"})
_RUNS = frozenset({"system", "popen", "run", "call", "check_call", "check_output", "Popen", "getoutput", "getstatusoutput", "create_subprocess_shell"})
_RUNS_WORDS = frozenset({"execvp", "execv", "spawnvp", "create_subprocess_exec"})
_SQL = frozenset({"execute", "executescript", "executemany", "exec_driver_sql", "read_sql", "read_sql_query"})


def python_steps(code: str) -> Iterator[Step]:
    """What Python code does, in order. A notebook's "!rm x" and "%%bash" lines count too."""
    if re.match(r"\s*%%\s*(bash|sh|script)\b", code):
        yield "shell", code.partition("\n")[2]
        return
    for line in re.findall(r"^\s*[!%]+(.*)$", code, re.MULTILINE):
        yield "shell", line
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(re.sub(r"^(\s*)[!%].*$", r"\1pass", code, flags=re.MULTILINE))
        steps = list(_Python(tree).steps())
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        steps = list(other_steps(code))
    yield from steps


class _Python:
    def __init__(self, tree: ast.AST):
        self.nodes = list(ast.walk(tree))
        self.nodes.sort(key=lambda node: (getattr(getattr(node, "iter", node), "lineno", 0), getattr(node, "col_offset", 0)))
        self.modules: dict[str, str] = {}  # import shutil as s
        self.named: dict[str, tuple[str, str]] = {}  # from os import remove as rm
        self.texts: dict[str, str | None] = {}  # folder = "data"
        for node in self.nodes:
            if isinstance(node, ast.Import):
                self.modules |= {one.asname or one.name.partition(".")[0]: one.name for one in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.named |= {one.asname or one.name: (node.module, one.name) for one in node.names}
                if node.module in ("os", "shutil") and node.names[0].name == "*":
                    self.named |= {name: (node.module, name) for name in _DELETE | _MOVE | _COPY | {"system", "popen"}}
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr, ast.AugAssign)):
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    self.set(target, None if isinstance(node, ast.AugAssign) else self.text(node.value))
            elif isinstance(node, (ast.For, ast.comprehension)):
                self.set(node.target, self.each_of(node.iter))
            elif isinstance(node, ast.With):
                for one in node.items:
                    if one.optional_vars:
                        self.set(one.optional_vars, self.text(one.context_expr))

    def set(self, target: ast.AST, value: str | None) -> None:
        if isinstance(target, ast.Tuple) and value == TEMPORARY:  # number, path = tempfile.mkstemp()
            for one in target.elts:
                self.set(one, value)
        elif isinstance(target, ast.Name):
            # A name that is set twice can stand for either
            self.texts[target.id] = value if self.texts.get(target.id, value) == value else None

    def each_of(self, node: ast.AST) -> str | None:
        """One text for all that a loop goes over: "build/*.o" for Path("build").glob("*.o"), and "{a,b}" for a list."""
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            parts = [self.text(one) or "" for one in node.elts]
            return "{" + ",".join(parts) + "}" if 1 < len(parts) < 50 and all(re.fullmatch(r"[^,{}]+", part) for part in parts) else parts[0] or None if len(parts) == 1 else None
        if not isinstance(node, ast.Call) or not node.args and not isinstance(node.func, ast.Attribute):
            return None
        module, name = self.name_of(node.func)
        if name in ("sorted", "list", "set", "reversed", "tuple") and not module and node.args:
            return self.each_of(node.args[0])
        path = self.text(node.args[0]) if node.args else None
        if module == "glob" and name in ("glob", "iglob"):
            return path
        if module == "os" and name == "listdir":
            return "*"
        folder = self.text(node.func.value) if isinstance(node.func, ast.Attribute) and not module else None
        if folder is None or name not in ("glob", "rglob", "iterdir") or (path is None and name != "iterdir"):
            return None
        return os.path.join(folder, "**", path or "") if name == "rglob" else os.path.join(folder, path or "*")

    def steps(self) -> Iterator[Step]:
        called = {id(node.func) for node in self.nodes if isinstance(node, ast.Call)}
        for node in self.nodes:
            if isinstance(node, ast.Call):
                yield from self.call(node)
            elif isinstance(node, (ast.Attribute, ast.Name)) and id(node) not in called and isinstance(node.ctx, ast.Load):
                module, name = self.name_of(node)
                if module in ("os", "shutil") and name in _DELETE:
                    yield "delete", ""  # handed on, as in map(os.remove, files)

    def text(self, node: ast.AST | None) -> str | None:
        """The text that an expression stands for, if that's always the same."""
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else None
        if isinstance(node, ast.Name):
            return self.texts.get(node.id)
        if isinstance(node, ast.Attribute) and node.attr == "name" and self.text(node.value) == TEMPORARY:
            return TEMPORARY
        if isinstance(node, ast.JoinedStr):
            return self.joined([one.value if isinstance(one, ast.FormattedValue) else one for one in node.values], "".join)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div)):
            return self.joined([node.left, node.right], "".join if isinstance(node.op, ast.Add) else lambda parts: os.path.join(*parts))
        if isinstance(node, ast.Call):
            module, name = self.name_of(node.func)
            if module == "tempfile":
                return TEMPORARY
            if name in ("expanduser", "resolve", "absolute", "as_posix") and isinstance(node.func, ast.Attribute) and not node.args:
                return self.text(node.func.value)
            if name in ("Path", "PurePath", "str", "join", "fspath", "abspath", "expanduser", "realpath"):
                return self.joined(node.args, lambda parts: os.path.join(*parts) if parts else ".")
        return None

    def joined(self, nodes, join) -> str | None:
        parts = [self.text(node) for node in nodes]
        return None if None in parts else join(parts)

    def name_of(self, node: ast.AST) -> tuple[str, str]:
        """("os", "remove") for os.remove, however it was imported. The first part is empty if it isn't a module."""
        if isinstance(node, ast.Name):
            return self.named.get(node.id, ("", node.id))
        if not isinstance(node, ast.Attribute):
            return "", ""
        owner = node.value
        if isinstance(owner, ast.Name):
            # Code in a notebook may have imported os in an earlier cell
            return self.modules.get(
                owner.id, {"pd": "pandas", "plt": "matplotlib.pyplot"}.get(owner.id, owner.id if owner.id in _MODULES | _RUNNERS | {"tempfile", "glob"} else "")
            ), node.attr
        if isinstance(owner, ast.Call) and getattr(owner.func, "id", "") == "__import__" and owner.args:
            return self.text(owner.args[0]) or "", node.attr
        return "", node.attr

    def call(self, node: ast.Call) -> Iterator[Step]:
        module, name = self.name_of(node.func)
        owner = node.func.value if isinstance(node.func, ast.Attribute) and not module else None
        first = node.args[0] if node.args else next((one.value for one in node.keywords if one.arg in ("path", "src", "file", "args", "cmd", "sql")), None)
        path = self.text(first) or ""

        if name == "open":
            opened = path if owner is None else self.text(owner) or ""
            texts = [one.value for one in [*node.args, *(key.value for key in node.keywords)] if isinstance(one, ast.Constant) and isinstance(one.value, str)]
            yield "write" if any(re.fullmatch(r"[rwaxbt+]{1,4}", one) and set(one) & set("wax+") for one in texts) else "read", opened
        elif name in ("exec", "eval") and owner is None and not module:
            yield from python_steps(path)
        elif module == "os" and name in ("chdir", "fchdir"):
            yield "cd", path
        elif module in _RUNNERS and name in _RUNS:
            if isinstance(first, (ast.List, ast.Tuple)):
                yield "shell", [self.text(one) or "$unknown" for one in first.elts]
            elif isinstance(first, ast.JoinedStr):
                yield "shell", "".join(self.text(one) or "$unknown" for one in first.values)
            else:
                yield "shell", path
        elif module in _RUNNERS and name in _RUNS_WORDS:
            listed = node.args[1] if len(node.args) > 1 else None
            yield "shell", [self.text(one) or "$unknown" for one in (listed.elts if isinstance(listed, (ast.List, ast.Tuple)) else node.args)]
        elif name in _SQL:
            yield "sql", path
        elif module in _MODULES:
            yield from self.file(name, path, self.text(node.args[1]) or "" if len(node.args) > 1 else path)
        elif owner is not None:
            # items.remove(x) and text.replace("a", "b") look like the calls on files, but aren't
            about = self.text(owner)
            if name in ("to_csv", "to_json", "to_excel", "to_parquet", "savefig"):
                yield "write", path
            elif name in ("unlink", "rmdir", "rmtree") or name in _WRITE | _READ:
                yield from self.file(name, about or "", "")
            elif name in ("rename", "replace") and len(node.args) == 1 and about:
                yield from self.file(name, about, path)

    @staticmethod
    def file(name: str, path: str, to: str) -> Iterator[Step]:
        if name in _DELETE:
            yield "delete", path
        if name in _WRITE or name == "truncate":
            yield "write", path
        elif name in _READ:
            yield "read", path
        elif name in _MOVE | _COPY:
            yield "move" if name in _MOVE else "read", path
            yield "write", to


_CALL = re.compile(
    r"\b(rmSync|rmdirSync|unlinkSync|unlink|rmtree|rmdir|rm_rf|rm_r|removeSync|rimraf|remove|writeFileSync|writeFile|appendFileSync"
    r"|file_put_contents|readFileSync|readFile|file_get_contents|File\.read|rm)\b\s*\(?\s*(?:[\"'`]([^\"'`]*)[\"'`])?"
)


def other_steps(code: str) -> Iterator[Step]:
    """Node, Perl, Ruby and PHP: only the common calls, and only with the path written out."""
    for found in _CALL.finditer(code):
        name = found[1]
        yield "write" if name[:5] in ("write", "appen") or "put" in name else "read" if "read" in name or "get" in name else "delete", found[2] or ""
