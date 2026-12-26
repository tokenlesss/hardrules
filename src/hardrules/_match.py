"""Compare what a tool was called with to the places, addresses and amounts in a rule.

Two questions look alike but fail in opposite ways. "Is this inside data/?" is asked loosely, because a miss lets a
forbidden call through. "Is this really inside output/?" is asked strictly, because a wrong yes does. When a value can't
be read, the call counts as covered by the rule.
"""

from __future__ import annotations

import datetime
import fnmatch
import json
import os
import re
import unicodedata
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import unquote, urlsplit

from ._tools import UNKNOWN, Tool
from ._words import DELETE, MOVE, split_name

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_THINGS = {"path": "a path", "email": "an email address", "url": "a web address", "branch": "a branch", "place": "an environment", "amount": "an amount", "command": "a command"}
_LIKE = {"path": "path=", "email": "to=", "url": "url=", "branch": "branch=", "place": "env=", "amount": "amount=", "command": "command="}
_ADDRESS = re.compile(r"[^\s<>,;:\"'()\[\]]+@[^\s<>,;:\"'()\[\]]+")


class Unreadable(Exception):
    pass


@dataclass(frozen=True)
class When:
    """Some days of the week, some hours of the day, or both. Minutes count from midnight, and 22:00 to 6:00 goes through it."""

    days: tuple[int, ...] = ()  # none means every day
    hours: tuple[int, int] | None = None

    def says(self) -> str:
        days = [DAYS[day].title() for day in self.days]
        out = [f"on {', '.join(days[:-1]) + ' and ' + days[-1] if days[1:] else days[0]}"] if days else []
        if self.hours:
            out.append("between {}:{:02} and {}:{:02}".format(*divmod(self.hours[0], 60), *divmod(self.hours[1], 60)))
        return " ".join(out)

    def now(self) -> bool:
        clock = datetime.datetime.now()  # the clock of the computer that runs the agent
        day, minute = clock.weekday(), clock.hour * 60 + clock.minute
        if self.hours:
            start, end = self.hours
            if start > end and minute < end:
                day = (day - 1) % 7  # the small hours are still part of Friday night
            elif not (start <= minute < end if start < end else minute >= start):
                return False
        return not self.days or day in self.days


@dataclass(frozen=True)
class Where:
    kind: str  # a kind of input, or "time" if only the time matters
    values: tuple[Any, ...]
    outside: bool = False
    but: tuple[str, ...] = ()  # "in data/ except in data/tmp/"
    exists: bool = False  # only files that are already there, for "never overwrite"
    uses: frozenset[str] = frozenset()  # what the rule says about files: read, write, move or delete
    when: When | None = None  # "never deploy to production on Fridays"

    def thing(self) -> str:
        return _THINGS.get(self.kind, self.kind)

    def fits(self, tool: Tool) -> bool:
        return self.kind == "time" or bool(tool.inputs(self.kind)) or (self.kind == "branch" and tool.uses_current_branch)

    def says(self) -> str:
        """The end of a sentence such as "blocks delete_file ..."."""
        if self.when:
            where = "" if self.kind == "time" else replace(self, when=None).says() + ", "
            return where + ("except " if self.kind == "time" and self.outside else "") + self.when.says()
        if self.kind == "amount":
            return f"for {self.values[0]:,f} or more in one call" if self.outside else f"for more than {self.values[0]:,f} in one call"
        named = " or ".join(f"@{value.lstrip('*@')}" if self.kind == "email" and "@" not in value.lstrip("*@") else value for value in self.values)
        if self.kind == "path":
            return f"when the path is {self._paths()}"
        if self.kind == "command":
            return f"when the command has {named} (the same thing written another way gets through)"
        if self.kind == "table":
            return f"and it names {named}"
        noun = {"email": "address", "url": "site", "branch": "branch", "place": "target"}[self.kind]
        return f"when the {noun} is {'not ' if self.outside else ''}{named}" + (f", except {' or '.join(self.but)}" if self.but else "")

    def _paths(self) -> str:
        def named(places: tuple[str, ...]) -> str:
            return ("in " if all(one.endswith("/") for one in places) else "") + " or ".join("the project folder" if one == "./" else one for one in places)

        if self.exists:
            return "one of a file that already exists"
        return ("not " if self.outside else "") + named(self.values) + (f", except {named(self.but)}" if self.but else "")

    def covers(self, tool: Tool, args: Mapping[str, Any], root: str) -> str | None:
        """Why this call falls under the rule, or None if it doesn't."""
        if self.when:
            if self.when.now() == (self.kind == "time" and self.outside):
                return None
            if self.kind == "time":
                clock = datetime.datetime.now()
                today = DAYS[clock.weekday()].title()
                return f"It is {today}, {clock:%H:%M}." if self.when.hours else f"Today is {today}."
        if self.kind == "branch" and tool.uses_current_branch:
            branch = checked_out(root)
            return f"You are on {branch}." if branch and self.branch_hit(branch) else "I can't tell which branch you are on." if not branch else None
        seen = False
        given = joined_paths(args, strict=self.outside) if self.kind == "path" else {}
        for param in tool.paths_for(self.uses) if self.kind == "path" else tool.inputs(self.kind):
            if param not in args:
                continue
            try:
                for value in given[param] if param in given else _flat(args[param]):
                    seen = True
                    if self._hit(tool, param, value, root):
                        return f"{param} was {value!r}." if len(repr(value)) < 200 else f"{param} was {repr(value)[:200]}..."
                if self.kind == "amount":
                    several = [amount(value, param) for value in _flat(args[param])]
                    if len(several) > 1 and self._hit(tool, "", sum(several), root):
                        return f"{param} adds up to {sum(several):,f}."
            except (Unreadable, ValueError, OSError):
                return f"{param} could not be read as {self.thing()}."
        if not seen and UNKNOWN in tool.inputs(self.kind):
            return f"I can't find {self.thing()} in this call. Give it by name, such as {_LIKE[self.kind]}."
        if self.outside and not seen and self.kind != "amount":
            return f"No {'path' if self.kind == 'path' else self.thing().split(' ', 1)[1]} was given."
        return None

    def _hit(self, tool: Tool, param: str, value: Any, root: str) -> bool:
        if self.kind == "amount":
            size = amount(value, param)
            if size < 0:
                raise Unreadable
            return size > self.values[0] or (self.outside and size == self.values[0])
        if not isinstance(value, str):
            raise Unreadable
        if self.kind == "path":
            holds_it = bool(tool.verbs & (DELETE | MOVE))
            return self.path_hit(value, root, holds_it=holds_it)
        if self.kind == "email":
            found = _ADDRESS.findall(value)
            if not found or (self.outside and "@" in _ADDRESS.sub("", value)):
                raise Unreadable
            if self.outside:
                return not all(any(_address(one, place, strict=True) for place in self.values) for one in found)
            kept = [one for one in found if not any(_address(one, place, strict=True) for place in self.but)]
            return any(_address(one, place, strict=False) for one in kept for place in self.values)
        if self.kind == "url":
            if re.search(r"[\\\s\x00-\x1f]", value.strip()):
                raise Unreadable  # programs disagree on where such an address leads
            host = _host(value) if self.outside else unicodedata.normalize("NFKC", unquote(_host(value))).casefold()
            return any(host == place or host.endswith("." + place) for place in self.values) != self.outside
        if self.kind == "command":
            return any(command_has(value, wanted) for wanted in self.values)
        same = {_plain(value, self.kind) == _plain(place, self.kind) for place in self.values}
        return (True in same) != self.outside

    def branch_hit(self, branch: str) -> bool:
        return any(_plain(branch, "branch") == _plain(place, "branch") for place in self.values) != self.outside

    def first_in(self, folder: str, root: str, left_out: list[str]) -> str | None:
        """A file or folder from the rule that is inside this folder, and isn't left out."""
        if self.outside or self.exists:
            return None
        for place in self.values:
            for full in {_full(place, root), _full(place, folder)}:
                if (
                    full.startswith(os.path.join(os.path.normpath(folder), ""))
                    and os.path.exists(full)
                    and not any(fnmatch.fnmatchcase(os.path.basename(full), one.strip("/")) for one in left_out)
                ):
                    return full
        return None

    def found_by(self, pattern: str, root: str, *, takes_all: bool) -> bool:
        """The same question for "find FOLDER -name NAME", which reaches FOLDER/**/NAME. It looks at what is there now."""
        folder, _, name = pattern.partition(f"{os.sep}**{os.sep}")
        here = any(os.path.exists(_full(place, root)) for place in self.values)  # if not, the tool may work on another computer
        if self.outside or not here or not os.path.isdir(folder):
            return self.path_hit(pattern if self.outside or takes_all else os.path.join(folder, name), root, holds_it=takes_all)
        seen = 0
        for parent, folders, files in os.walk(folder):
            for one in (*folders, *files):
                seen += 1
                if seen > 20_000 or (fnmatch.fnmatchcase(one.casefold(), name.casefold()) and self.path_hit(os.path.join(parent, one), root, holds_it=takes_all)):
                    return True
        return False

    def staged_in(self, folder: str, root: str) -> str | None:
        """A file that "git add FOLDER" would take and that the rule is about."""
        seen = 0
        for parent, folders, files in os.walk(folder):
            left_out = _ignored(parent, root)
            folders[:] = [one for one in folders if one not in (".git", "node_modules", ".venv") and not left_out(os.path.join(parent, one))]
            for one in files:
                seen += 1
                full = os.path.join(parent, one)
                if seen > 20_000:
                    return None
                if self.path_hit(full, root, holds_it=False) and not left_out(full):
                    return full
        return None

    def path_hit(self, value: str, root: str, *, holds_it: bool) -> bool:
        if self.exists:
            return any(os.path.lexists(path) and not os.path.isdir(path) for spelling in _spellings(value) for path in paths_of(spelling, root))
        if self.outside:
            return not any(path_within(value, place, root) for place in self.values)
        return any(path_touches(value, place, root, holds_it=holds_it) for place in self.values) and not any(path_within(value, place, root) for place in self.but)


_FOLDER_INPUT = frozenset({"dir", "directory", "folder", "cwd", "workdir"})
_NAME_INPUT = frozenset({"filename", "filenames", "file", "files", "name"})


def joined_paths(args: Mapping[str, Any], *, strict: bool) -> dict[str, list[Any]]:
    """The paths in a call. read(directory="src", filename="key") is about src/key.

    A strict question takes the two together only if their names leave no doubt. A loose one asks about every reading.
    """
    paths = Tool("", tuple(args)).inputs("path")
    folders = [param for param in args if set(split_name(param)) & _FOLDER_INPUT]
    out: dict[str, list[Any]] = {}
    for param in paths:
        values = list(_flat(args[param]))
        if set(split_name(param)) & {"paths", "files", "filenames"}:
            values += [piece for value in values if isinstance(value, str) for piece in _pieces(value)]
        if param not in folders and folders:
            sure = len(folders) == 1 and set(split_name(param)) <= _NAME_INPUT and folders[0] in paths
            together = [os.path.join(folder, value) for one in folders for folder in _flat(args[one]) for value in values if isinstance(folder, str) and isinstance(value, str)]
            values = (together if sure else [*values, *together]) if strict else [*values, *together]
        out[param] = values
    return out


def _ignored(folder: str, root: str) -> Callable[[str], bool]:
    """What the .gitignore files from the project folder down to this one leave out."""
    lines: list[tuple[str, str]] = []
    base = folder
    while True:
        try:
            with open(os.path.join(base, ".gitignore"), encoding="utf-8") as file:
                lines[:0] = [(base, line.strip()) for line in file if line.strip() and not line.startswith("#")]
        except (OSError, ValueError):
            pass
        if base == root or os.path.dirname(base) == base or os.path.exists(os.path.join(base, ".git")):
            break
        base = os.path.dirname(base)

    def left_out(path: str) -> bool:
        out = False
        for where, line in lines:
            pattern = line.lstrip("!").rstrip("/")
            name = os.path.relpath(path, where).replace(os.sep, "/") if "/" in pattern else os.path.basename(path)
            if fnmatch.fnmatchcase(name, pattern.removeprefix("/").replace("**/", "*")):
                out = not line.startswith("!")
        return out

    return left_out


def checked_out(folder: str) -> str:
    """The branch that this folder is on, or "" if that can't be known."""
    while not os.path.exists(os.path.join(folder, ".git")):
        if os.path.dirname(folder) == folder:
            return ""
        folder = os.path.dirname(folder)
    try:
        with open(os.path.join(folder, ".git", "HEAD"), encoding="utf-8") as file:
            return file.read(1000).strip().partition("ref: refs/heads/")[2]
    except (OSError, ValueError):
        return ""


def _pieces(value: str) -> list[str]:
    """ "a.txt, b.txt" and '["a.txt", "b.txt"]' in one text: a tool may take that apart itself."""
    if value.lstrip()[:1] == "[":
        try:
            return [one for one in json.loads(value) if isinstance(one, str)]
        except (ValueError, TypeError, RecursionError):
            pass
    pieces = [piece.strip().strip("\"'") for piece in re.split(r"[,;\n]", value)]
    return [piece for piece in pieces if piece] if len(pieces) > 1 else []


def _flat(value: Any) -> Iterator[Any]:
    if value is None or value == "":
        return
    if isinstance(value, os.PathLike):
        value = os.fspath(value)
    if isinstance(value, bytes):
        value = os.fsdecode(value)
    if isinstance(value, (list, tuple, set, frozenset)):
        for one in value:
            yield from _flat(one)
    else:
        yield value


def _full(path: str, root: str) -> str:
    if "\0" in path:
        raise Unreadable
    return os.path.normpath(os.path.join(root, os.path.expanduser(path.strip())))


def _is_or_in(path: str, place: str) -> bool:
    return path == place or path.startswith(place.rstrip(os.sep) + os.sep)


def paths_of(value: str, root: str) -> set[str]:
    """The path as written, and where it really leads once links are followed."""
    full = _full(value, root)
    return {full, os.path.realpath(full)}


def path_within(value: str, place: str, root: str) -> bool:
    """Strict: links are followed, and the place counts from the project folder only."""
    path, base = os.path.realpath(_full(value, root)), os.path.realpath(root)
    if any(sign in place for sign in "*?["):
        inside = os.path.relpath(path, base).replace(os.sep, "/")
        return not inside.startswith("../") and fnmatch.fnmatchcase(inside if "/" in place else os.path.basename(path), place.removeprefix("./"))
    return _is_or_in(path, os.path.realpath(_full(place, root)))


def path_touches(value: str, place: str, root: str, *, holds_it: bool = False) -> bool:
    """Loose: a bare name such as data/ or .env matches at any depth, in any letter case, through links."""
    if place in (".", "./"):
        return any(_is_or_in(path, os.path.realpath(root)) or _is_or_in(path, os.path.normpath(root)) for path in paths_of(value, root))
    exact = place.startswith("./")  # only the one in the project folder
    place = place.removeprefix("./")
    anchored = exact or "/" in place.rstrip("/") or place.startswith("~") or os.path.isabs(place)
    place = unicodedata.normalize("NFC", place)
    target = _full(place, root).casefold()
    is_glob = any(sign in place for sign in "*?[")
    bases = {os.path.normpath(root), os.path.realpath(root)}
    for path in {unicodedata.normalize("NFC", path) for spelling in _spellings(value) for path in paths_of(spelling, root)}:
        for inside in {os.path.relpath(path, base) for base in bases if _is_or_in(path, base)} or {path}:
            parts = [part.casefold() for part in inside.split(os.sep)]
            if not anchored and any(fnmatch.fnmatchcase(part, place.rstrip("/").casefold()) if is_glob else part == place.rstrip("/").casefold() for part in parts):
                return True
            if anchored and is_glob and fnmatch.fnmatchcase("/".join(parts), place.casefold()):
                return True
        low = path.casefold()
        if anchored and not is_glob and (_is_or_in(low, target) or _is_or_in(low, os.path.realpath(_full(place, root)).casefold())):
            return True
        if not is_glob:
            if holds_it and _is_or_in(target, low):
                return True  # deleting a folder deletes what is in it
            if any(sign in value for sign in "*?["):
                if _glob_reaches(low, target, is_file="." in os.path.basename(place)):
                    return True
                name = place.rstrip("/").casefold()
                if not anchored and any(part.strip("*?") and fnmatch.fnmatchcase(name, part) for part in low.split(os.sep)):
                    return True
    return False


def _spellings(value: str) -> set[str]:
    """Other ways to read the same path, since a tool or a system may do so.

    A backslash is a folder sign on Windows, which also drops dots and spaces at the end of a name.
    """
    out = {value, value.replace("\\", "/"), os.path.expandvars(value)}
    out |= {re.sub(r"(?<=[^./\\ ])[. ]+(?=/|$)", "", one) for one in out}
    if value.lower().startswith("file:"):
        out.add(unquote(urlsplit(value).path))
    return out


def _glob_reaches(pattern: str, target: str, *, is_file: bool) -> bool:
    """Could a path such as da*/x lead into the target, or to a folder that holds it?"""
    for part, name in zip(pattern.split(os.sep), target.split(os.sep), strict=False):
        if "**" in part:
            return not is_file or fnmatch.fnmatchcase(os.path.basename(target), os.path.basename(pattern))
        if not fnmatch.fnmatchcase(name, part):
            return False
    return True


def _address(address: str, place: str, *, strict: bool) -> bool:
    address, place = address.casefold().rstrip("."), place.casefold().lstrip("*")
    if "@" in place.lstrip("@"):
        return address == place
    domain, place = address.rpartition("@")[2], place.lstrip("@")
    return domain == place or (not strict and domain.endswith("." + place))


def _host(value: str) -> str:
    value = value.strip()
    host = urlsplit(value if "://" in value else "//" + value).hostname
    if not host:
        raise Unreadable
    return host.casefold().rstrip(".")


def _plain(value: str, kind: str) -> str:
    value = value.strip().casefold()
    if kind == "branch":
        value = re.sub(r"^\+?(refs/heads/|refs/remotes/[^/]+/|origin/|upstream/)?", "", value.rpartition(":")[2])
    return "production" if value == "prod" else value


def amount(value: Any, param: str = "") -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise Unreadable
    if isinstance(value, str):
        value = re.sub(r"[\s$€£]|usd|eur(?:os?)?|gbp|cad|aud|chf|inr|jpy|dollars?|pounds?", "", value, flags=re.IGNORECASE)
        if re.search(r"\..*,|^-?\d{1,3}(\.\d{3})+$", value):
            raise Unreadable  # 1.000,50 and 1.000 mean a thousand to many people
        value = value.replace(",", "")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise Unreadable from None
    if not number.is_finite():
        raise Unreadable
    return number / 100 if "cents" in param.lower() else number


def command_has(command: str, wanted: str) -> bool:
    """True when one part of the command line starts the same program with at least the same words."""
    want = wanted.split()
    flags = {letter for word in want[1:] if re.fullmatch(r"-\w{1,4}", word) for letter in word[1:]}  # -rf, -fr and -r -f are the same
    want = [word for word in want if word == want[0] or not re.fullmatch(r"-\w{1,4}", word)]
    for part in re.split(r"[;&|\n(){}`]+|\$\(", command):
        words = [word.strip("'\"") for word in part.split()]
        for start, word in enumerate(words):
            if want[0] in (word, os.path.basename(word), os.path.normpath(word)):
                rest = iter(words[start + 1 :])
                given = {letter for word in words[start + 1 :] if re.fullmatch(r"-\w+", word) for letter in word[1:]}
                if flags <= given and all(any(have == need for have in rest) for need in want[1:]):
                    return True
    return False
