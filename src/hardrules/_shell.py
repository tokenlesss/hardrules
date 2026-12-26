"""What a command does, as far as it can be read without running it.

This finds the ordinary ways to read, write, move and delete files, such as rm, find -delete and "> file", also inside
scripts and one-liners. It also sees git push, test runs, and SQL that is sent to a database. It's there for honest
mistakes. A program that isn't listed here gets through, and the report says so.
"""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from ._code import TEMPORARY, other_steps, python_steps
from ._match import Unreadable, checked_out
from ._sql import PROGRAMS as _DATABASES
from ._sql import query_inputs, sql_uses
from ._tools import UNKNOWN, Tool

DELETE = frozenset({"rm", "rmdir", "unlink", "shred", "trash", "trash-put", "del", "erase", "rd", "ri", "remove-item", "rimraf", "srm", "wipe"})
_WRITE = frozenset({"tee", "touch", "mkdir", "truncate", "sponge", "chmod", "chown", "chgrp"})
_EDIT = frozenset({"nano", "vim", "vi", "nvim", "emacs", "ed", "ex"})
_READ = frozenset("cat less more head tail bat nl tac xxd od hexdump strings base64 wc sort uniq cut paste diff cmp comm md5sum sha256sum file".split())
_SEARCH = frozenset({"grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack", "sed", "awk", "gawk", "jq", "yq"})
_ARCHIVE = frozenset({"tar", "zip", "unzip", "gzip", "gunzip", "7z"})
_MOVE = frozenset({"mv", "move", "ren", "rename", "move-item"})
_COPY = frozenset({"cp", "copy", "ln", "install", "rsync", "scp", "copy-item"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "ash", "powershell", "pwsh", "cmd"})
_PYTHONS = frozenset({"python", "python3", "py", "ipython", "pypy3"})
_OTHERS = frozenset({"node", "perl", "ruby", "php", "deno", "bun"})
_NO_FILES = frozenset(
    "echo printf cd pushd popd ls dir export set kill pkill which type test [ [[ exit return true false : pwd date whoami uname ps top df du sleep wait read local declare alias unset stat realpath readlink tree history basename dirname man pip uv npm yarn pnpm cargo go make brew apt apt-get".split()
)
# These run the program that comes after them, with options of their own in between.
_RUNS_IT = frozenset(
    "sudo env nohup time command exec builtin xargs parallel nice ionice doas timeout busybox npx bunx pnpx uvx stdbuf setsid watch then do else if elif while until for in ! {".split()
)
_PROGRAMS = _DATABASES | DELETE | _WRITE | _EDIT | _READ | _SEARCH | _ARCHIVE | _MOVE | _COPY | _SHELLS | _PYTHONS | _OTHERS | {"find", "fd", "git", "dd"}
_NOWHERE = frozenset({"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "nul", "$null"})
_WITH_VALUE = {
    "truncate": ("-s", "-r"),
    "touch": ("-d", "-t", "-r"),
    "mkdir": ("-m",),
    "shred": ("-n", "-s"),
    "head": ("-n", "-c"),
    "tail": ("-n", "-c"),
    "cut": ("-d", "-f", "-c", "-b"),
    "sort": ("-k", "-t", "-S", "-o"),
    "awk": ("-F", "-v"),
    "gawk": ("-F", "-v"),
    "jq": ("--indent",),
    **dict.fromkeys(("grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack"), ("-A", "-B", "-C", "-m", "-e", "-g", "-t", "--include", "--exclude", "--exclude-dir")),
    "curl": ("-o", "--output", "-H", "--header", "-X", "--request", "-u", "-A", "-m"),
    "wget": ("-O", "--output-document", "-P", "--directory-prefix", "--header"),
    "unzip": ("-d", "-x"),
    "git": ("-C", "-c", "-e"),
    "tar": ("-C",),
    "sudo": ("-u", "-g", "-h", "-p", "-C", "-D"),
    "doas": ("-u",),
    "env": ("-u", "-C"),
    "xargs": ("-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a"),
    "parallel": ("-j",),
    "timeout": ("-s", "-k"),
    "nice": ("-n",),
    "ionice": ("-c", "-n"),
    "npx": ("-p", "--package"),
}
_FOLDER = ("cwd", "workdir", "working_dir", "working_directory")
_OPERATOR = re.compile(r"[;&|()<>]+")
_BIG = 200_000
_TESTS = re.compile(
    r"(pytest|py\.test|tox|nox|jest|vitest|rspec|phpunit|ctest|playwright test|cypress run|python[\d.]* -m (pytest|unittest|nose2?)|python[\d.]* manage\.py test"
    r"|(npm|pnpm|yarn|bun|deno|cargo|go|make|mvn|mvnw|gradle|gradlew|dotnet|mix|rake|swift|flutter|hatch|just|rails|sbt|bazel)( run)? (test|check)\b)"
)
Uses = Iterator[tuple[str, str]]


def is_shell(tool: Tool) -> bool:
    """A tool that takes a command line, or Python code."""
    return bool(tool.inputs("command")) and (
        takes_python(tool) or not set(tool.words) & {"sql", "query", "js", "javascript", "node", "code"} and any(_is_command(tool, param) for param in tool.inputs("command"))
    )


def takes_python(tool: Tool) -> bool:
    return bool(set(tool.words) & {"python", "py", "ipython", "jupyter", "notebook"})


def _is_command(tool: Tool, param: str) -> bool:
    return bool(re.search("command|cmd", param.lower())) or bool(set(tool.words) & {"shell", "bash", "terminal"})


def uses_of(tool: Tool, args: Mapping[str, Any], root: str) -> tuple[list[tuple[str, str]], str]:
    """What a call does: ("delete", "/project/data/a.csv"), ("push", "main"), ("sql drop", "DROP TABLE x"), ("test", "").

    A path or a branch that can't be known is "". "read?" is a word that may or may not be a path, and "read in" is a
    folder that is read with all that is in it, then the names that are left out, each on its own line.

    Also gives the folder the command ends in, because some shells stay there for the next call.
    """
    uses: list[tuple[str, str]] = []
    for param in query_inputs(tool):
        queries = args.get(param)
        for query in queries if isinstance(queries, (list, tuple)) else [queries]:
            uses += sql_uses(query) if isinstance(query, str) else [("sql", "")] if query is not None else []
    start = next((args[key] for key in _FOLDER if isinstance(args.get(key), str)), "")
    folder = os.path.join(root, start if "\0" in start else os.path.expanduser(start))
    for param in tool.inputs("command"):
        if param == UNKNOWN:
            raise Unreadable
        value = args.get(param)
        if isinstance(value, (list, tuple)) and all(isinstance(one, str) for one in value):
            commands = list(value) if param.lower().endswith("s") else [shlex.join(value)]
        else:
            commands = [value] if isinstance(value, str) else []
        for command in commands:
            reader = Reader(folder)
            uses += reader.python(command) if takes_python(tool) and not _is_command(tool, param) else reader.shell(command)
            folder = reader.folder
    return uses, folder


class Reader:
    """Follows one command, and the scripts it starts, from folder to folder."""

    def __init__(self, folder: str, depth: int = 0, guess: bool = True):
        self.folder, self.depth = folder, depth
        self.guess = guess  # report paths that can't be known. Not for whole programs: most of them have some.
        self.names: dict[str, str] = {}  # D=data
        self.on = ""  # the branch that the command itself has switched to

    def _inner(self, *, guess: bool | None = None) -> Reader:
        inner = Reader(self.folder, self.depth + 1, self.guess if guess is None else guess)
        inner.names, inner.on = dict(self.names), self.on
        return inner

    def _too_much(self, text: str) -> bool:
        if not self.depth and len(text) > _BIG:
            raise ValueError("too long to read")  # so the rule holds, in case
        return self.depth > 4 or len(text) > _BIG

    def full(self, path: str) -> str:
        """The whole path, or "" if it can't be known."""
        if "\0" in path:
            return ""
        path = re.sub(r"\$\{(\w+):?-([^{}$]*)\}", lambda found: self.names.get(found[1]) or os.environ.get(found[1]) or found[2], path)
        path = re.sub(r"\$(?:(\w+)|\{(\w+)\})", lambda found: self.names.get(found[1] or found[2], found[0]), path)
        path = os.path.expandvars(os.path.expanduser(path))
        return "" if "$" in path or "{}" in path or not path else os.path.join(self.folder, path)

    def known(self, path: str) -> str:
        """Fill in a name that stands for several words: for f in a b c."""
        return re.sub(r"\$(?:(\w+)|\{(\w+)\})", lambda found: self.names.get(found[1] or found[2], found[0]), path) if "$" in path else path

    def each(self, use: str, paths: Iterable[str]) -> Uses:
        for path in map(self.known, paths):
            for one in _braces(path) if path.lower() not in _NOWHERE else ():
                full = self.full(one)
                if full or self.guess:
                    yield use, full

    # Python and other languages --------------------------------------------------------------------------------------

    def python(self, code: str) -> Uses:
        if self._too_much(code):
            return
        for step, what in python_steps(code):
            if step == "shell":
                yield from self._inner().shell(what if isinstance(what, str) else " ".join(word if word == "$unknown" else shlex.quote(word) for word in what))
            elif isinstance(what, str) and step == "cd":
                self.folder = self.full(what) or self.folder
            elif isinstance(what, str):
                yield from self.sql(what) if step == "sql" else self.each(step, [what])

    def sql(self, query: str) -> Uses:
        if query:
            yield from sql_uses(query)
        elif self.guess:
            yield "sql", ""

    def script(self, path: str) -> Uses:
        """A script that is about to run: read what is in it."""
        full = self.full(path)
        try:
            if not full or self.depth > 4 or not os.path.isfile(full) or os.path.getsize(full) > _BIG:
                return
            with open(full, encoding="utf-8", errors="replace") as file:
                text = file.read()
        except (OSError, ValueError):
            return
        inner = self._inner(guess=False)
        top = text[:80].partition("\n")[0]
        if full.endswith(".py") or (top.startswith("#!") and "python" in top):
            yield from inner.python(text)
        elif full.endswith(".sql"):
            yield from inner.sql(text)
        elif full.endswith((".sh", ".bash", ".zsh")) or (top.startswith("#!") and re.search(r"\b(ba|z|da|k)?sh\b", top)):
            yield from inner.shell(text)

    # Shell -----------------------------------------------------------------------------------------------------------

    def shell(self, command: str) -> Uses:
        if self._too_much(command):
            return
        command, bodies = _heredocs(command)
        for program, body in bodies:
            inner = self._inner()
            yield from inner.python(body) if program in _PYTHONS else inner.sql(body) if program in _DATABASES else inner.shell(body)
        command, inside = _substitutions(_mask(command))
        for one in map(_unmask, inside):
            yield from self._inner().shell(one)

        piped: list[str] | None = None
        outer: list[str] = []  # (cd data; ls) goes back to where it was
        words: list[str] = []
        tokens = [*_tokens(command), ";"]
        index = 0
        while index < len(tokens):
            token = tokens[index]
            index += 1
            if not _OPERATOR.fullmatch(token):
                words.append(_unmask(token))
                continue
            if "<" in token or ">" in token:
                target = _unmask(tokens[index])
                index += 1
                if words[:1] == ["[["]:
                    continue  # [[ 2 > 1 ]] compares
                if words and words[-1].isdigit():
                    words.pop()  # the 2 in 2> errors.txt
                if "<<<" in token:
                    if set(words) & _SHELLS:
                        yield from self._inner().shell(target)
                elif "<<" not in token and not (token.endswith("&") and re.fullmatch(r"\d+|-", target)) and target.lower() not in _NOWHERE:
                    yield from self.each("write" if ">" in token else "read", [target])
                    if token in (">", ">|") and (not words or words[0] in (":", "true") or words[-1] == "/dev/null"):
                        yield from self.each("delete", [target])  # "> file" empties it
                continue
            named, words = words, []
            if named:
                yield from self.program(named, piped)
            piped = _names_from(named) if token == "|" else None
            for sign in token:
                if sign == "(":
                    outer.append(self.folder)
                elif sign == ")" and outer:
                    self.folder = outer.pop()

    def program(self, words: list[str], piped: list[str] | None) -> Uses:
        while words and re.match(r"\w+=", words[0]):
            name, _, value = words[0].partition("=")
            self.names[name] = self.full(value) and value
            words = words[1:]
        fed = False
        if words[1:2] == ["run"] and words[0] in ("uv", "poetry", "pipenv", "pdm", "rye", "hatch"):
            words = ["env", *words[2:]]
        while words and os.path.basename(words[0]).lower() in _RUNS_IT:
            start = os.path.basename(words[0]).lower()
            fed = fed or start in ("xargs", "parallel")
            if start in ("for", "in"):
                listed = words[3:] if words[2:3] == ["in"] else []
                if listed and len(listed) < 50 and all(re.fullmatch(r"[^$,{}]+", word) for word in listed):
                    self.names[words[1]] = listed[0] if len(listed) == 1 else "{" + ",".join(listed) + "}"
                elif words[1:]:
                    self.names.pop(words[1], None)
                return
            words = words[1:]
            while words and (words[0].startswith("-") or re.fullmatch(r"\w+=.*|\d[\d.]*[smhd]?", words[0], re.DOTALL)):
                words = words[2:] if words[0] in _WITH_VALUE.get(start, ()) else words[1:]
        if not words:
            return
        name, rest = os.path.basename(words[0]).lower().removesuffix(".exe"), words[1:]
        if fed:
            rest = [*rest, *(piped if piped else ["$unknown"])] if "{}" not in " ".join(rest) else rest
        plain = _plain(rest, _WITH_VALUE.get(name, ()))
        if _TESTS.match(" ".join([name, *plain[:3]]) if "-m" not in rest else f"{name} -m {' '.join(rest[rest.index('-m') + 1 :][:1])}"):
            yield "test", ""

        if name in ("cd", "pushd", "chdir", "set-location"):
            self.folder = (self.full(plain[0]) or self.folder) if plain else os.path.expanduser("~")
        elif name in ("eval", "trap"):
            yield from self._inner().shell(" ".join(rest) if name == "eval" else " ".join(plain[:1]))
        elif name == "ssh":
            yield from self._inner().shell(" ".join(plain[1:]))
        elif name in _SHELLS:
            told = next((spot for spot, word in enumerate(rest) if word.lower() in ("-command", "/c", "/k") or re.fullmatch(r"-\w*c", word)), None)
            if told is not None and rest[told + 1 :]:
                yield from self._inner().shell(rest[told + 1] if name not in ("cmd", "powershell", "pwsh") else " ".join(rest[told + 1 :]))
            elif plain and name in ("powershell", "pwsh") and not plain[0].endswith(".ps1"):
                yield from self._inner().shell(" ".join(plain))
            elif plain:
                yield from self.script(plain[0])
            elif piped:
                yield from self._inner().shell(" ".join(piped))
        elif name in _PYTHONS or re.fullmatch(r"python3?\.\d+", name):
            if "-c" in rest and rest[-1] != "-c":
                yield from self._inner().python(rest[rest.index("-c") + 1])
            elif plain and "-m" not in rest:
                yield from self.script(plain[0])
            else:
                yield from self.maybe(plain)
        elif name in _OTHERS:
            flags = [spot for spot, word in enumerate(rest) if re.fullmatch(r"-\w*[eErp]|--eval|--print|eval", word)]
            code = {rest[spot + 1] for spot in flags if rest[spot + 1 :]}
            for one in sorted(code):
                for use, path in other_steps(one):
                    yield from self.each(use, [str(path)])
            if code:
                paths = [word for word in plain if word not in code]
                yield from self.each("write", paths) if any(re.match(r"-\w*i", word) for word in rest) else self.maybe(paths)
        elif name in ("docker", "podman", "kubectl"):
            # "docker rm" removes a container. "docker exec app rm x" removes a file.
            if {"run", "exec"} & set(rest):
                spot = next((spot for spot, word in enumerate(rest) if os.path.basename(word) in _PROGRAMS and "exec" in rest[:spot] + ["exec"] * ("run" in rest[:spot])), 0)
                yield from self._inner().program(rest[spot:], None) if spot else ()
        elif name in _DATABASES:
            for spot, word in enumerate(rest):
                if word in ("-f", "--file") and rest[spot + 1 :]:
                    yield from self.script(rest[spot + 1])
                elif " " in word or ";" in word:
                    yield from self._inner().sql(re.sub(r"^--?\w+=", "", word))
            yield from self._inner().sql(" ".join(piped or [])) if piped else ()
        elif name == "gh" and plain[:2] == ["pr", "merge"]:
            yield "merge", ""
        elif name in ("source", "."):
            yield from self.each("read", plain[:1])
            yield from self.script(plain[0]) if plain else ()
        else:
            yield from self.files(name, rest, plain)
            if "/" in words[0]:
                yield from self.script(words[0])

    def maybe(self, words: Iterable[str]) -> Uses:
        """Words for a program that isn't known here. They could be paths."""
        for word in words:
            if "://" in word:
                continue
            sure = "/" in word or bool(re.search(r"\w\.\w+$", word)) or os.path.exists(os.path.join(self.folder, word.replace("\0", "")))
            yield from self.each("read" if sure else "read?", [word])
            if "=" in word or "@" in word or ":" in word:
                yield from self.each("read?", [piece for piece in re.split(r"[=@:]", word) if piece])

    def whole(self, folders: Iterable[str], left_out: Iterable[str] = ()) -> Uses:
        """Folders that are read with everything in them."""
        for use, folder in self.each("read in", folders):
            yield use, "\n".join([folder, *left_out]) if folder else ""

    def files(self, name: str, rest: list[str], plain: list[str]) -> Uses:
        options = [word for word in rest if word.startswith("-")]
        if name in ("git", "hub"):
            inner = self._inner()
            where = _value(rest, "-C")
            inner.folder = self.full(where) or self.folder if where else self.folder
            yield from inner.git(plain[0] if plain else "", plain[1:], rest)
            self.on = inner.on
        elif name == "gio":
            yield from self.each("delete", plain[1:] if plain[:1] == ["trash"] else [])
        elif name in DELETE:
            yield from self.each("delete", plain)
        elif name in ("find", "fd"):
            yield from self.find(rest)
        elif name in _MOVE | _COPY and len(plain) > 1:
            yield from self.copy(name, plain, options)
        elif name in _SEARCH:
            yield from self.search(name, rest, plain, options)
        elif name in ("curl", "wget"):
            yield from self.fetch(name, rest, plain)
        elif name in _ARCHIVE:
            yield from self.archive(name, rest, plain)
        elif name in ("chmod", "chown", "chgrp"):
            yield from self.each("write", plain[1:])
        elif name in _WRITE:
            yield from self.each("write", [os.path.join(path, "") for path in plain] if name == "mkdir" else plain)
            if name == "truncate":
                yield from self.each("delete", plain)
        elif name in _EDIT:
            yield from self.each("read", plain)
            yield from self.each("write", plain)
        elif name == "patch":
            yield from self.each("write", plain[:1] or [""])
        elif name == "dd":
            for word in rest:
                if word[:3] in ("of=", "if="):
                    yield from self.each("write" if word[0] == "o" else "read", [word[3:]])
        elif name in _READ:
            yield from self.each("read", plain)
            if name == "sort" and _value(rest, "-o"):
                yield from self.each("write", [_value(rest, "-o")])
        elif name not in _NO_FILES:
            yield from self.maybe([*plain, *(word for word in options if "=" in word)])

    def git(self, does: str, paths: list[str], rest: list[str]) -> Uses:
        if {"-n", "--dry-run"} & set(rest) and does != "commit" or (does == "rm" and "--cached" in rest):
            return
        if does in ("add", "stage"):
            for use, path in self.each("stage", paths or (["."] if {"-A", "--all"} & set(rest) else [])):
                yield f"{use} in" if path and os.path.isdir(path) else use, path
        elif does in ("clean", "rm"):
            yield from self.each("delete", paths or ["."])
        elif does == "push":
            yield from self.push(rest, paths)
        elif does in ("commit", "merge"):
            yield does, self.branch()
        elif does == "mv":
            yield from self.files("mv", paths, paths)
        elif does == "clone":
            yield from self.each("write", [paths[1] if paths[1:] else _last(paths[0]).removesuffix(".git") if paths else ""])
        elif does == "apply":
            yield from self.each("write", [""])
            yield "changes", ""
        elif (does == "restore" and ("--staged" not in rest or "--worktree" in rest)) or (does == "checkout" and "--" in rest):
            yield from self.each("write", paths if does == "restore" else rest[rest.index("--") + 1 :])
        elif does in ("checkout", "switch"):
            if paths and not os.path.exists(os.path.join(self.folder, paths[0].replace("\0", ""))):
                self.on = paths[0] if re.fullmatch(r"\w[\w./-]*", paths[0]) else "?"
            if not {"-b", "-B", "-c", "-C"} & set(rest):
                yield "changes", ""
        elif (
            does in ("pull", "rebase", "cherry-pick", "revert", "am")
            or (does == "reset" and "--hard" in rest)
            or (does == "stash" and paths[:1] not in (["list"], ["show"], ["drop"]))
        ):
            yield "changes", ""
        elif does in ("show", "diff", "blame", "cat-file", "grep", "archive"):
            yield from self.each("read?", [piece for word in paths for piece in {word, word.rpartition(":")[2]}])

    def find(self, rest: list[str]) -> Uses:
        found = _found(rest)
        if "-delete" in rest or any(re.search(r"(^|[\s/;&|])(rm|rmdir|unlink|shred|trash)($|\s)", word) for word in rest):
            yield from self.each("delete", found)
        elif {"-exec", "-execdir", "-ok"} & set(rest):
            yield from self.each("read", found) if any("**" in path for path in found) else self.whole(found)

    def copy(self, name: str, plain: list[str], options: list[str]) -> Uses:
        sources, to = plain[:-1], plain[-1]
        if name == "rsync" and any(re.match(r"-\w*n|--dry-run", word) for word in options):
            return
        if name in _MOVE:
            yield from self.each("move", sources)
        elif name == "rsync" or any(re.match(r"-\w*[rRa]|--recursive|--archive", word) for word in options):
            yield from self.whole(sources, [word.partition("=")[2] for word in options if word.startswith("--exclude=")])
        else:
            yield from self.each("read", sources)
        yield from self.each("write", [to])
        if any(word.startswith("--delete") for word in options) or plain[0] in _NOWHERE:
            yield from self.each("delete", [to])
        if "--remove-source-files" in options or (name in _MOVE and re.match(r"/(var/|private/)?tmp(/|$)|/dev/null$|.*\btrash\b", to, re.IGNORECASE)):
            yield from self.each("delete", sources)

    def search(self, name: str, rest: list[str], plain: list[str], options: list[str]) -> Uses:
        """grep, sed and the like. The first word is what to look for, unless an option says it."""
        plain = [word for word in plain if word]  # sed -i "" on a Mac
        paths = plain if any(re.match(r"-e|-f|--regexp|--expression|--from-file|--file", word) for word in options) else plain[1:]
        if name == "sed" and any(re.match(r"-\w*i|--in-place", word) for word in options):
            yield from self.each("write", paths)
        elif name in ("rg", "ag", "ack") or ("grep" in name and any(re.match(r"-\w*[rR]|--recursive", word) for word in options)):
            left_out = [word.partition("=")[2] for word in options if word.startswith("--exclude")] + [
                rest[spot + 1] for spot, word in enumerate(rest[:-1]) if word in ("--exclude", "--exclude-dir")
            ]
            if "grep" not in name and not any(re.match(r"-\w*[u.]|--hidden|--no-ignore", word) for word in options):
                left_out.append(".*")  # these skip hidden files
            only = any(word.startswith("--include") or word in ("-g", "-t") for word in options)
            yield from self.each("read", paths) if only else self.whole(paths or ["."], left_out)
        else:
            yield from self.each("read", paths)

    def fetch(self, name: str, rest: list[str], plain: list[str]) -> Uses:
        """curl and wget."""
        pages = [word for word in plain if "://" in word]
        to = next((rest[spot + 1] for spot, word in enumerate(rest[:-1]) if re.fullmatch(r"-\w*o|--output" if name == "curl" else r"-\w*O|--output-document", word)), "")
        if any(re.fullmatch(r"-\w*[oO]-", word) for word in rest):
            to = "-"  # wget -qO- shows the page
        if to:
            yield from self.each("write", [] if to == "-" else [to])
        elif name == "wget" and "--spider" not in rest:
            yield from self.each("write", [os.path.join(_value(rest, "-P"), _last(page) or "index.html") for page in pages])
        elif any(re.fullmatch(r"-\w*O|--remote-name", word) for word in rest):
            yield from self.each("write", map(_last, pages))
        yield from self.maybe([word for word in plain if word != to])

    def archive(self, name: str, rest: list[str], plain: list[str]) -> Uses:
        """tar, zip and unzip: which files go in, and where they come out."""
        if name in ("unzip", "gunzip"):
            yield from self.each("read", plain[:1])
            if not any(re.match(r"-\w*[lptvcZ]", word) for word in rest):  # these only show what is in it
                yield from self.each("write", [_value(rest, "-d") or (os.path.dirname(plain[0]) if name == "gunzip" and plain else "") or "."])
            return
        how = rest[0].lstrip("-") if rest and not rest[0].startswith("--") else ""
        if name == "tar" and "f" in how and rest[1:]:
            file, plain = rest[1], [word for word in plain if word not in rest[:2]]
        else:
            file, plain = (plain[0], plain[1:]) if plain and name in ("zip", "7z") else (_value(rest, "-f"), plain)
        if name == "tar" and ("x" in how or "--extract" in rest):
            yield from self.each("write", [_value(rest, "-C") or "."])
        elif name == "tar" and ("t" in how or "--list" in rest):
            yield from self.each("read", [file] if file else [])
        else:
            yield from self.each("write", [file] if file and file != "-" else [])
            yield from self.whole(plain)
        if "--remove-files" in rest:
            yield from self.each("delete", plain)

    def push(self, rest: list[str], names: list[str]) -> Uses:
        if "--tags" in rest and len(names) < 2:
            return
        branches = [one.rpartition(":")[2].lstrip("+").removeprefix("refs/heads/") for one in names[1:]] or ["HEAD"]
        everything = {"--all", "--mirror", "--branches"} & set(rest)
        forced = any(re.match(r"--force|-\w*f", word) for word in rest) or "--mirror" in rest or any(one.startswith("+") for one in names)
        for branch in branches:
            branch = "" if everything or "$" in branch or "*" in branch else self.branch() if branch in ("HEAD", "@") else branch
            yield "push", branch
            if forced:
                yield "force-push", branch

    def branch(self) -> str:
        """The branch that is checked out, or "" if that can't be known."""
        if self.on:
            return self.on.replace("?", "")
        return checked_out(self.folder)


_QUOTED = re.compile(r"""(?:^|(?<=[\s;]))\#[^\n]*|\\.|'[^']*'|"(?:[^"\\]|\\.)*\"""", re.DOTALL | re.MULTILINE)
_HIDE = {ord(sign): 0xE000 + ord(sign) for sign in ";&|()<>\n"}
_SHOW = {hidden: sign for sign, hidden in _HIDE.items()}


def _mask(command: str) -> str:
    """Hide the signs in quoted text, so that '>' isn't taken for a redirect. $(...) still runs in double quotes.

    Also drops comments, and sums such as (( a > b )).
    """

    def hide(found: re.Match[str]) -> str:
        text = found[0]
        if text[0] == "#":
            return ""
        if text[0] == "'":
            return text.translate(_HIDE | {ord("$"): 0xE000 + ord("$"), ord("`"): 0xE000 + ord("`")})
        if text[0] == "\\":
            return text if text[1] == "\n" else text.translate(_HIDE)
        return re.sub(r"\$\([^()]*\)|[;&|<>\n]", lambda one: one[0] if one[0][0] == "$" else one[0].translate(_HIDE), text)

    return re.sub(r"\$?\(\([^()]*\)\)", " 0 ", _QUOTED.sub(hide, command))


def _unmask(text: str) -> str:
    return text.translate(_SHOW | {0xE000 + ord("$"): "$", 0xE000 + ord("`"): "`"})


def _value(words: list[str], option: str) -> str:
    """The word after an option, or ""."""
    return next((words[spot + 1] for spot, word in enumerate(words[:-1]) if word == option), "")


def _last(address: str) -> str:
    """The name that a download gets."""
    return re.sub(r"[?#].*", "", address.partition("://")[2] or address).rstrip("/").rpartition("/")[2]


def _heredocs(command: str) -> tuple[str, list[tuple[str, str]]]:
    """Take out the text of heredocs. It's only a command if a shell or Python reads it."""
    out: list[str] = []
    bodies: list[tuple[str, str]] = []
    end, reader, body = "", "", []  # type: ignore[var-annotated]
    for line in command.split("\n"):
        if end:
            if line.strip() != end:
                body.append(line)
                continue
            if reader:
                bodies.append((reader, "\n".join(body)))
            end = ""
            continue
        out.append(line)
        found = re.search(r"(?<!<)<<-?[ \t]*['\"]?(\w+)", line)
        if found:
            end, body = found[1], []
            before = re.findall(r"[\w./-]+", line[: found.start()])
            after = re.findall(r"\|\s*([\w./-]+)", line[found.end() :])
            reader = next((name for word in [*before, *after] if (name := os.path.basename(word)) in _SHELLS | _PYTHONS | _DATABASES), "")
    if end and reader:
        bodies.append((reader, "\n".join(body)))
    return "\n".join(out), bodies


def _substitutions(command: str) -> tuple[str, list[str]]:
    """Take out $(...) and `...`, which run first. What they give back can't be known."""
    inside: list[str] = []

    def out(found: re.Match[str]) -> str:
        if re.match(r"\s*mktemp\b", found[1]):
            return TEMPORARY
        inside.append(found[1])
        return "/dev/null" if found[0][0] in "<>" else "$unknown"

    for _ in range(20):
        smaller = re.sub(r"[$<>]\(([^()]*)\)", out, command)
        if smaller == command:
            break
        command = smaller
    command = re.sub(r"`([^`]*)`", out, command)
    return command.replace("$(", " ; ").replace("`", " ; "), inside


def _tokens(command: str) -> list[str]:
    text = re.sub(r"\\\r?\n", " ", command).replace("\r", "\n").replace("\n", " ; ")
    if os.name == "nt":
        text = text.replace("\\", "/")  # del data\\a.csv
    reader = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>")
    reader.whitespace_split, reader.commenters = True, ""
    try:
        return list(reader)
    except ValueError:  # a quote that never ends
        return re.findall(r"[;&|()<>]+|[^\s;&|()<>\"']+", text)


def _found(rest: list[str]) -> list[str]:
    """What find FOLDER -name NAME comes up with, as FOLDER/**/NAME. Without one clear name, it's the whole folder."""
    first = next((spot for spot, word in enumerate(rest) if word.startswith("-") or word in ("(", "!")), len(rest))
    folders = rest[:first] or ["."]
    named = [rest[spot + 1] for spot, word in enumerate(rest[:-1]) if word in ("-name", "-iname")]
    if len(named) == 1 and not {"-o", "-or", "-not", "!"} & set(rest):
        return [os.path.join(folder, "**", named[0]) for folder in folders]
    return folders


def _names_from(words: list[str]) -> list[str]:
    """What a program such as echo, ls or find hands to the next one, if that can be known."""
    if not words or os.path.basename(words[0]) not in ("echo", "printf", "ls", "find", "fd"):
        return []
    if os.path.basename(words[0]) in ("find", "fd"):
        return _found(words[1:])
    plain = _plain(words[1:], ())
    return plain or ([] if words[0] in ("echo", "printf") else ["."])


def _plain(words: list[str], with_value: tuple[str, ...]) -> list[str]:
    """The words that aren't options, or the value of one."""
    end = words.index("--") if "--" in words else len(words)
    return [word for spot, word in enumerate(words[:end]) if not word.startswith("-") and not (spot and words[spot - 1] in with_value)] + words[end + 1 :]


def _braces(path: str) -> list[str]:
    """data/{a,b} stands for data/a and data/b."""
    found = re.search(r"\{([^{}]*,[^{}]*)\}", path)
    if not found or path.count(",") > 50:
        return ["" if found else path]  # too many to look at
    return [one for choice in found[1].split(",") for one in _braces(path[: found.start()] + choice + path[found.end() :])][:200]
