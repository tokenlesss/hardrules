"""What can be known about a tool from its name and the names of its inputs."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from ._words import (
    ABOUT,
    COPY,
    CREATE,
    DELETE,
    EITHER,
    FILES,
    GENERAL,
    KNOWN_VERBS,
    LANDS,
    LIGHT,
    LOOKED_UP,
    MOVE,
    NOUNS,
    OTHER,
    PARTS,
    READ,
    SEND,
    TOOL_LIGHT,
    UNCLEAR,
    UPDATE,
    WRITE,
    singular,
    split_name,
)

_NOT_A_PLACE = frozenset("content contents text data body id ids type size count format encoding mode limit subject".split())
_KINDS: dict[str, frozenset[str]] = {
    "path": frozenset({"path", "paths", "file", "files", "filename", "filenames", "filepath", "dir", "directory", "folder", "src", "dst"}),
    "email": frozenset({"to", "cc", "bcc", "recipient", "recipients", "email", "emails", "address", "addresses"}),
    "url": frozenset({"url", "urls", "uri", "link", "links", "href", "domain", "host", "site", "website"}),
    "amount": frozenset({"amount", "total", "price", "cost", "sum", "usd", "eur", "gbp", "dollars", "cents", "money"}),
    "branch": frozenset({"branch", "ref", "base"}),
    "place": frozenset({"env", "environment", "stage", "target", "server"}),
    "command": frozenset({"command", "commands", "cmd", "script", "code"}),
}
_FROM_TO = frozenset({"source", "destination", "target", "old", "new"})
_FROM = frozenset({"source", "src", "from", "old", "input", "in"})
_TO = frozenset({"destination", "dest", "dst", "to", "target", "new", "output", "out"})
_LOOKS_AT_NAMES = frozenset({"list", "ls", "exists", "count"})
_ANYTHING_GOES = frozenset({"shell", "bash", "terminal", "exec", "eval", "sql"})
UNKNOWN = "?"  # an input that a tool must have, under a name that nobody knows yet
_SURE = {
    "path": frozenset({"file", "folder", "directory", "dir"}),
    "url": frozenset({"url", "page", "site", "website", "link"}),
    "amount": frozenset({"refund", "pay", "payment", "charge", "transfer", "purchase"}),
    "branch": frozenset({"push", "branch"}),
    "place": frozenset({"deploy", "deployment"}),
    "command": _ANYTHING_GOES | {"command"},
}


@dataclass(frozen=True)
class Tool:
    name: str
    params: tuple[str, ...] = ()
    defaults: Mapping[str, object] = field(default_factory=dict, compare=False)
    open: bool = False  # it takes a dict or **kwargs, so the names of its inputs show only when it's called
    packs: tuple[str, ...] = ()  # inputs that are opened: params has the names inside

    @property
    def words(self) -> list[str]:
        words = split_name(self.name)
        # adelete_file is a common name for the async delete_file
        if words and words[0] not in KNOWN_VERBS and words[0][:1] == "a" and words[0][1:] in KNOWN_VERBS:
            words = [words[0][1:], *words[1:]]
        return words

    @property
    def verbs(self) -> frozenset[str]:
        """The action in the name. get_delete_log gets something, it doesn't delete."""
        words = self.words
        sure = [word for word in words if (word in KNOWN_VERBS or word in OTHER) and word not in EITHER]
        found = sure or [word for word in words if word in KNOWN_VERBS]
        if not {"and", "or"} & set(words):
            found = ["exists"] if words[-1:] == ["exists"] else found[:1]
            if found and found[0] in LOOKED_UP and words[-1] in ABOUT:
                found = ["get"]
        return frozenset(found)

    @property
    def nouns(self) -> frozenset[str]:
        found = {singular(word) for word in self.words}
        if self.inputs("path"):
            found.add("file")
        if self.inputs("url"):
            found.add("page")
        if any(word in param.lower() for param in self.params for word in ("command", "cmd")):
            found.add("command")
        if "pr" in found:
            found |= {"pull", "request"}
        return frozenset(found)

    def inputs(self, kind: str) -> tuple[str, ...]:
        """The inputs that hold a path, an address, an amount and so on, going by their names."""
        out = []
        for param in self.params:
            words = set(split_name(param))
            words |= {singular(word) for word in words}
            if words & _NOT_A_PLACE and kind != "command":
                continue
            if words & _KINDS[kind] or (kind == "path" and words & _FROM_TO and self._moves_files()):
                out.append(param)
        return tuple(out) or ((UNKNOWN,) if self.open and self._should_have(kind) else ())

    def _should_have(self, kind: str) -> bool:
        """delete_file(**inputs) gets a path, whatever that input is called."""
        words = {singular(word) for word in self.words}
        if kind == "email":
            return bool(self.verbs & SEND) and bool(words & NOUNS["message"])
        return bool(words & _SURE[kind])

    def paths_for(self, uses: frozenset[str]) -> tuple[str, ...]:
        """The paths that a rule about reading or writing is about. A copy reads one and writes the other."""
        paths = self.inputs("path")
        copies = self.puts_files and not self.verbs & MOVE
        if len(paths) < 2 or not uses or not (copies or self.verbs & MOVE) or uses & {"move", "delete"} and not copies:
            return paths
        ends = [param for param in paths if set(split_name(param)) & _TO]
        starts = [param for param in paths if set(split_name(param)) & _FROM]
        if not ends and starts:
            ends = [param for param in paths if param not in starts]
        if not ends and not starts and self._moves_files():
            ends = list(paths[-1:])
        if not ends:
            return paths
        if any(set(split_name(param)) & {"dir", "directory", "folder"} for param in ends):  # save(output_dir, filename) writes to both together
            ends += [param for param in paths if param not in ends and set(split_name(param)) <= {"file", "filename", "name"}]
        wanted = [param for param in paths if ("write" in uses and param in ends) or ("read" in uses and param not in ends)]
        return tuple(wanted) or paths

    @property
    def puts_files(self) -> bool:
        """copy_file, download_file and move_file leave a file somewhere, just as write_file does."""
        return bool(self.inputs("path")) and (
            self._moves_files() or bool(set(self.words) & LANDS) or any(set(split_name(param)) & {"output", "out"} for param in self.inputs("path"))
        )

    @property
    def _reads_files(self) -> bool:
        """summarize_file and upload_file have to read the file, and copy_file gives it another name."""
        changes = DELETE | MOVE | WRITE | CREATE | UPDATE | UNCLEAR | _LOOKS_AT_NAMES
        return (
            bool(self.inputs("path"))
            and (bool(self.verbs) or self.puts_files)
            and not self.runs_anything
            and not self.verbs & changes
            and (len(self.inputs("path")) > 1 or not self.puts_files)
        )

    @property
    def keeps_file(self) -> bool:
        """remove_background changes a picture. It doesn't delete it."""
        return bool(self.inputs("path")) and bool(set(self.words) & PARTS) and bool(self.verbs & DELETE)

    def _moves_files(self) -> bool:
        words = set(self.words)
        return bool(words & (MOVE | COPY)) and not words & {"money", "funds", "card", "ticket", "event"}

    @property
    def runs_anything(self) -> bool:
        """A shell, a Python runner or an SQL runner can do what every other tool does."""
        return bool(self.inputs("command")) or bool(set(self.words) & _ANYTHING_GOES)

    @property
    def uses_current_branch(self) -> bool:
        """git_commit(message) goes to the branch you are on. push_notification(text) has nothing to do with it."""
        verbs = self.verbs & {"commit", "push"}
        return (
            bool(verbs)
            and not self.inputs("branch")
            and set(self.words) <= {"git", "code", "change", "changes", "commit", "push", "and", "all", "repo", "files", "to", "remote", "origin", "github"}
        )

    @property
    def unclear(self) -> bool:
        """Its name doesn't say what it does with a file, as in clean_up(path) or generate_tests(path)."""
        return bool(self.inputs("path")) and not self.runs_anything and not self.puts_files and (not self.verbs or bool(self.verbs & UNCLEAR))

    @property
    def changes_files(self) -> bool:
        return bool(self.inputs("path")) and bool(self.verbs & (DELETE | MOVE | WRITE | CREATE | UPDATE))

    @property
    def is_test(self) -> bool:
        """What it found is only true until the next change."""
        return bool(set(self.words) & {"test", "tests", "pytest", "lint", "linter", "ruff", "eslint", "mypy", "typecheck", "build"})

    def does(self, verb: str | None, nouns: Iterable[str], *, places: bool = False) -> bool:
        nouns = list(nouns)
        if self.keeps_file and verb in DELETE and not set(nouns) & {singular(word) for word in self.words}:
            return False
        if verb in SEND and self.verbs & {"reply", "respond", "forward", "schedule"} and NOUNS["message"] & self.nouns and self._noun_match(nouns):
            return True
        if self.puts_files and self._noun_match(nouns):
            moves = bool(self.verbs & MOVE)
            if (verb in WRITE | CREATE and (places or not moves or verb == "overwrite")) or (places and verb in UPDATE | {"touch", "access"}):
                return True
        if places and verb in READ and self._reads_files and self._noun_match(nouns):
            return True
        if verb is None or verb in LIGHT:
            if self._noun_match(nouns, need_one=True) and self.verbs <= TOOL_LIGHT | {"test", "pytest", "lint", "linter", "ruff", "eslint"}:
                return True  # "run the tests" is run_tests, but not delete_tests
            if verb == "call" and self.verbs & GENERAL["call"] and self._noun_match(nouns):
                return True
            # "make a search" is search, and "3 emails" are 3 sent emails.
            return bool(nouns) and nouns[0] in GENERAL and self._acts(nouns[0]) and self._noun_match(nouns[1:]) and self._own_noun(nouns[0])
        return self._acts(verb) and self._noun_match(nouns)

    def _acts(self, verb: str) -> bool:
        covers = GENERAL.get(verb, frozenset({verb}))
        if self.inputs("path"):
            covers = FILES.get(verb, covers)
        if self.verbs & covers or (self.keeps_file and covers & UPDATE):
            return True
        # issue_refund refunds. get_refund_status doesn't.
        return self.verbs <= TOOL_LIGHT and bool(set(self.words) & covers)

    def _own_noun(self, noun: str) -> bool:
        return noun not in ("email", "mail", "message", "text", "sms", "dm") or bool(NOUNS.get(noun, frozenset({noun})) & self.nouns)

    def _noun_match(self, nouns: Iterable[str], *, need_one: bool = False) -> bool:
        nouns = list(nouns)
        if need_one and not nouns:
            return False
        return all(NOUNS.get(noun, frozenset({noun})) & self.nouns for noun in nouns)
