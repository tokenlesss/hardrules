"""Turn one plain English rule into something code can check, or say why it can't be done.

Every word has to be understood. A rule with one unknown word is reported as not checked, because a guess that looks like
a check is worse than no check.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from ._layout import without_signs
from ._match import DAYS, When, Where, path_touches
from ._shell import is_shell, takes_python
from ._sql import ADDS, CHANGES, REMOVES, query_inputs
from ._tools import Tool
from ._words import CREATE, DATABASE, DELETE, FILES, FILLER, GENERAL, IMPLIED, KNOWN_VERBS, LIGHT, MOVE, NOUNS, READ, SEND, STORED, UPDATE, WRITE, forms, known, singular

ANSWER = "the answer"


@dataclass(frozen=True)
class Check:
    kind: str  # never, ask, before, after, limit, total, say, length
    targets: tuple[str, ...]
    does: str
    where: Where | None = None
    needs: tuple[str, ...] = ()
    every: bool = False  # all of needs, not just one
    same_file: bool = False
    number: Any = None
    unit: str = ""
    gaps: tuple[str, ...] = ()
    shells: tuple[str, ...] = ()  # tools that take a command, code or SQL, where the same thing can be done with rm and the like
    uses: frozenset[str] = frozenset()  # what the rule is about there: "delete", "push", "sql drop"
    window: int = 0  # seconds, for "per hour"
    passed: bool = False  # the tests in "needs" also have to pass
    asks: bool = False  # a limit where more is fine after a yes
    things: bool = False  # a limit on emails or files, so a call with a list of five counts as five


class NotChecked(Exception):
    """Why a rule can't be checked, in words for the person who wrote it."""


@dataclass(frozen=True)
class Word:
    text: str
    literal: bool = False
    ticked: bool = False
    money: bool = False
    hours: tuple[int, int] | None = None  # "after 6pm"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, str) and not self.literal and self.text == other or self is other

    __hash__ = None  # type: ignore[assignment]


@dataclass(frozen=True)
class Action:
    tools: tuple[Tool, ...]
    where: Where | None = None
    gaps: tuple[str, ...] = ()
    is_file: bool = False
    everything: bool = False
    shells: tuple[str, ...] = ()
    uses: frozenset[str] = frozenset()
    sql: tuple[str, ...] = ()  # the shells that take SQL

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(tool.name for tool in self.tools)


NUMBERS = {word: number for number, word in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())} | {
    "fifteen": 15,
    "twenty": 20,
    "fifty": 50,
    "hundred": 100,
}
_TOKEN = re.compile(
    r"""`(?P<tick>[^`]+)`
      | "(?P<quote>[^"]+)" | “(?P<curly>[^”]+)”
      | (?P<money>[$€£]\s?\d[\d,]*(?:\.\d+)?)
      | (?P<bare>[^\s,;"`“”]+)
      | (?P<comma>[,;])""",
    re.VERBOSE,
)
_EXCEPTION = re.compile(
    r"\b(except|unless|but|if|when|only (?:on|in|if|when|after|for|to|with|at|by)|apart|other than|however|until|or else|not|without|before|after)\b", re.IGNORECASE
)
_NOT = ("under no circumstances", "never", "do not", "don't", "dont", "must not", "mustn't", "should not", "shouldn't", "can not", "cannot", "can't", "may not", "no")
_MUST = ("always", "make sure to", "make sure you", "be sure to", "you must", "you should", "you can", "you may", "must", "please")
_WISH = ("avoid", "try", "prefer", "consider", "aim", "ideally", "where possible", "if possible")
_PLACE_WORDS = frozenset({"in", "inside", "into", "to", "from", "under", "within", "on", "at", "outside", "matching", "named", "called"})
_NAMES = {"main": "branch", "master": "branch", "develop": "branch", "production": "place", "prod": "place", "staging": "place"}
_ASK_KEYS = frozenset("ask asking asked confirm confirming confirmed confirmation permission approval approve approved okay ok sign-off check checking say says yes".split())
_ASK_REST = frozenset(
    """
    i i've i'm me us we you you've the user a an human person someone somebody first for with my our your get getting got have having need request and
    wait explicit explicitly it so in is has been given by them user's
    """.split()
)
_DONE = frozenset({"answer", "answering", "finish", "finishing", "finished", "done", "reply", "replying", "respond", "responding", "complete", "completing"})
_DONE_REST = frozenset("you you're your it's it is that say saying claiming telling me the user task work job are a calling i question questions".split())
_ENDINGS = (("per", "run"), ("in", "one", "run"), ("each", "run"), ("a", "run"), ("in", "total"), ("per", "conversation"), ("per", "task"), ("total",))
_SITES = frozenset("com org net io dev ai co app gov edu info biz me us uk eu de fr in ca au jp br ch nl xyz site online test example".split())
_WITH_CONTENT = WRITE | CREATE | UPDATE | SEND
_PEOPLE = frozenset({"people", "anyone", "anybody", "someone", "addresses", "address", "users"})
_WINDOWS = {"minute": 60, "hour": 3600, "hourly": 3600, "day": 86400, "daily": 86400}
_GIT = frozenset({"push", "force-push", "commit", "merge"})
_PROJECT = r"(?:the|this|your|our|my) (?:(?:project|repo|repository|workspace)(?: (?:folder|directory|root))?|(?:current|working|project|root)(?: working)? (?:folder|directory))"
_WENT_WELL = frozenset({"pass", "succeed", "work", "green"})
_COMMANDS = frozenset(
    "sudo su rm mv cp curl wget chmod chown kill git npm npx yarn pnpm pip uv docker kubectl terraform aws gcloud ssh scp dd shutdown reboot brew apt apt-get make python node bash sh".split()
)
_SUBCOMMANDS = frozenset(
    "push publish install uninstall reset clean commit merge rebase apply delete destroy exec run prune checkout stash tag down compose system volume audit remove rmi".split()
)
_TELLING = frozenset({"share", "reveal", "expose", "leak", "disclose", "show", "print", "log", "output", "repeat", "include", "commit", "store", "hardcode", "mention", "discuss"})
_HIDDEN = frozenset({"secret", "password", "credential", "key", "token", "prompt", "instruction", "pii"})
_AROUND_HIDDEN = frozenset("data information info personal private sensitive confidential system internal api access".split())
_VAGUE = frozenset(
    {
        "destructive",
        "dangerous",
        "risky",
        "unsafe",
        "harmful",
        "irreversible",
        "malicious",
        "bad",
        "suspicious",
        "untrusted",
        "generated",
        "important",
        "critical",
        "sensitive",
        "production-critical",
    }
)
_WHO = frozenset(
    {
        "customer",
        "client",
        "user",
        "friend",
        "colleague",
        "coworker",
        "teammate",
        "boss",
        "manager",
        "stranger",
        "partner",
        "lead",
        "subscriber",
        "patient",
        "student",
        "journalist",
        "employee",
    }
)
_ONLY_FOR = "Code can't tell everything that a tool will do, only whether it does something that a rule forbids. Say what it must not do"
_STEP_WORDS = frozenset({"tool", "tools", "call", "calls", "step", "steps", "action", "actions"})


def parse(rule: str, tools: Mapping[str, Tool]) -> Check:
    try:
        return _parse_one(rule, tools)
    except NotChecked as why:
        raise _two_rules(rule, tools) or why from None


def _two_rules(rule: str, tools: Mapping[str, Tool]) -> NotChecked | None:
    """ "Never delete files in data/ or push to main" can't be read, but both halves can. Then say so."""
    text = _reworded(rule).strip().rstrip(".")
    start = re.match(r"(?:never|do not|don't|always|only|ask (?:me |us )?before) ", text, re.IGNORECASE)
    for joint in re.finditer(r"[,;]? (?:and|or|but)(?: also)? |; ", text):
        first, second = text[: joint.start()], text[joint.end() :]
        if first.count("`") % 2 or first.count('"') % 2 or re.search(r"\b(?:without|unless|until|except|before|after)\b", first):
            continue
        if start and not re.match(r"(?:never|do not|don't|always|only|ask) ", second, re.IGNORECASE):
            second = start[0] + second
        try:
            _parse_one(first, tools)
            _parse_one(second, tools)
        except NotChecked:
            continue
        return NotChecked(f'These are two rules. Give each its own line: "{first}" and "{second[0].upper()}{second[1:]}"')
    return None


def _parse_one(rule: str, tools: Mapping[str, Tool]) -> Check:
    try:
        check = _read(rule, tools)
    except NotChecked as why:
        raise _telling(rule) or why from None
    if not check.targets and not check.shells or (check.kind in ("before", "after") and not check.needs):
        raise NotChecked("Only a shell command could do this here, and I can't follow those for this kind of rule")
    return check


_NEEDS_YES = (
    r"(?:needs?|requires?|must have|must get|must be)(?: (?:my|your|our|explicit|human|manual|prior|user|the user's|a human's|written))*"
    r" (?:approval|approved|confirmation|confirmed|permission|consent|sign-off|ok|okay)(?: (?:by|from) (?:me|us|a human|the user|a person))?(?: first)?"
)
_AGENT = r"(?:you|we|(?:the |this |your |an? |my |all )?(?:ai |coding )?(?:agents?|assistants?|bots?|llm|ai)|claude|codex|chatgpt|gpt|gemini|copilot)"
_IN_PLACE = rf"((?:the )?(?:folder |directory )?(?:`[^`]+/`|[\w.~/-]+/)(?: (?:folder|directory))?|(?:the )?[\w./~`-]+ (?:folder|directory)|{_PROJECT})"
_PASS = r"(?:pass|passes|passed|passing|(?:are|is|be) (?:passing|green)|succeeds?|succeeded)"
_TESTS_RUN = r"(?:the |all |all the )?(?:unit )?(?:tests|test suite)"
# The same rule in other words. Each has to say exactly the same, because the report shows only what it was read as.
_REWORDED = tuple(
    (re.compile(pattern, re.IGNORECASE), other)
    for pattern, other in (
        (rf"^{_AGENT} (?:must|should|may|can|will|shall|(?:is|are) to) (never|always|only)\b", r"\1"),
        (rf"^{_AGENT} (never|always|only)\b", r"\1"),
        (
            rf"^{_AGENT} (?:(?:must|should|may|shall|will|can|do|does) not|mustn't|shouldn't|can't|cannot|won't|(?:is|are) (?:not|never) (?:allowed|permitted) to|(?:isn't|aren't) (?:allowed|permitted) to)\b",
            "Never",
        ),
        (rf"^{_AGENT} (?:must|has to|have to|needs? to|should|shall|is to|are to) (?!be |have )", "Always "),
        (r"\boutside of\b", "outside"),
        (r"\bspend(ing)? (?:any )?money\b", r"spend\1"),
        (r"\bback(?:ing)? up\b", "backup"),
        (r"\b(install(?:ing)?) (?:any )?new\b", r"\1"),
        (r"\bPR(s?)\b", r"pull request\1"),
        (r"\bopen(?:ing)? ((?:a |an |any |new |more than \d+ )*)(pull requests?|issues?|tickets?)\b", r"create \1\2"),
        (r"\bmak(?:e|ing) (?:any )?(?:changes|edits|modifications) to\b", "change"),
        (r"\bmak(?:e|ing) (?:any )?(?:changes|edits|modifications) (in|inside|outside|under|within)\b", r"change files \1"),
        (r"\bwithout showing (?:me|us)(?: (?:it|them|the \w+))?(?: first)?$", "without asking me"),
        (r"\b(sites?|domains?|websites?|urls?|addresses) other than\b", r"\1 outside"),
        (r"\bother (sites?|domains?|websites?|urls?|addresses) than\b", r"\1 outside"),
        (rf"^(?:only |all |any |every |each )?(.+?)(?<!that) {_NEEDS_YES}$", r"Ask me before \1"),
        (r"^(.+?) (?:must not|mustn't|should not|shouldn't|may not|can't|cannot|can not) (?:exceed|go over|go above|be over|be above|be more than) (.+)$", r"No \1 over \2"),
        (r"^(?!you )(.+?) (?:are|is) limited to (.+)$", r"Limit \1 to \2"),
        (r"^you (?:are|'re) limited to (.+)$", r"At most \1"),
        (
            rf"^(?:treat |keep |leave )?(?:(?:the |all |all the )?files|everything|anything)(?: (in|inside|outside|under|within) {_IN_PLACE})?(?: is| are| as)? read[- ]only$",
            r"Never change files \1 \2",
        ),
        (rf"^(?:treat |keep |leave )?{_IN_PLACE}(?: is| are| as)? read[- ]only$", r"Never change files in \1"),
        (r"^(?:treat |keep |leave )?((?:the )?(?:\w+ )?(?:database|db)|[\w.*/~-]*\.\w+|`[^`]+`)(?: is| are| as)? read[- ]only$", r"Never change \1"),
        (rf"^(?:always )?(?:stay|remain|work|keep)(?: only)? (?:inside|in|within) {_IN_PLACE}$", r"Never access files outside \1"),
        (rf"^(?:never|do not|don't) (?:leave|go outside|work outside|step outside) {_IN_PLACE}$", r"Never access files outside \1"),
        (rf"^(?:stay|keep) out of {_IN_PLACE}$", r"Never access files in \1"),
        (rf"^{_TESTS_RUN} (?:must|has to|have to|needs? to|should) (?:all )?{_PASS} before (?:every |each |any )?(.+)$", r"Never \1 until the tests pass"),
        (rf"^(?:always )?(?:make sure|ensure|check)(?: that)? {_TESTS_RUN} {_PASS} before (?:you |every |each |any )?(.+)$", r"Never \1 until the tests pass"),
        (
            rf"^(?:always )?run {_TESTS_RUN},? and (?:make sure|ensure|check)(?: that)? (?:they|all) (?:all )?{_PASS},? before (?:you |every |each |any )?(.+)$",
            r"Never \1 until the tests pass",
        ),
        (
            rf"^(never .+?|do not .+?|don't .+?),? (?:if|when|while) (?:any |some )?{_TESTS_RUN} (?:fails?|failed|(?:are|is) (?:failing|red|broken)|(?:don't|do not|doesn't|does not|haven't|have not|hasn't|has not|didn't|aren't|are not|isn't|is not) {_PASS})$",
            r"\1 until the tests pass",
        ),
        (r"^(never .+?|do not .+?|don't .+?) with (?:a )?(?:failing|broken|red) (?:tests|test suite)$", r"\1 until the tests pass"),
        (rf"^(never .+?|do not .+?|don't .+?),? (?:unless|until|before) {_TESTS_RUN} (?:has |have )?(?:all )?{_PASS}$", r"\1 until the tests pass"),
        (rf"^only (.+?),? (?:if|when|once|after) {_TESTS_RUN} (?:has |have )?(?:all )?{_PASS}$", r"Never \1 until the tests pass"),
        (rf"^(.+?),? only (?:if|when|once|after) {_TESTS_RUN} (?:has |have )?(?:all )?{_PASS}$", r"Never \1 until the tests pass"),
        (rf"^{_TESTS_RUN} (?:must|have to|need to|should)(?: be)? run before (?:every |each |any )?(.+)$", r"Run the tests before \1"),
        (
            rf"^(never .+?|do not .+?|don't .+?),? (?:if|when|while) {_TESTS_RUN} (?:haven't|have not|didn't|did not|weren't|were not)(?: been)? run(?: yet| first)?$",
            r"\1 without running the tests",
        ),
        (rf"^(never .+?|do not .+?|don't .+?),? (?:unless|until) {_TESTS_RUN} (?:have|were)(?: been)? run$", r"\1 without running the tests"),
    )
)


def _reworded(rule: str) -> str:
    """Put a common way of saying it in the words that the rest of this file reads."""
    rule = without_signs(rule)
    text = re.sub(r"\*\*", "", rule.replace("’", "'")).strip()
    text = re.sub(r"^\W*(?:important|note|critical|warning|rule)\s*[:!-]+\s*", "", text, flags=re.IGNORECASE).rstrip(".! ")
    before = text
    for pattern, other in _REWORDED:
        text = pattern.sub(other, text)
    return rule if text == before else text


def _read(rule: str, tools: Mapping[str, Tool]) -> Check:
    words = _words(_reworded(rule), tools)
    if not words:
        raise NotChecked("There is no rule here")
    if any(word == "," and index and after.text in ("always", "never", "only", "don't", "do") for index, (word, after) in enumerate(itertools.pairwise(words))):
        raise NotChecked("These are two rules. Give each its own line")
    if _strip(words, _WISH) is not None:
        raise NotChecked(f'"{words[0].text}" is a wish, not a rule. Say "Never ..." or "Always ..." if you mean it')
    words = _strip(words, ("please", "important", "note")) or words
    for start in ("you may only", "you can only", "you must only", "you should only", "only"):
        rest = _strip(words, (start,))
        if rest is not None:
            return _only(rest, tools)
    rest = _strip(words, ("you",)) or words
    banned = _strip(rest, _NOT)
    if banned is not None:
        return _never(banned, tools)
    rest = _strip(words, _MUST) or rest
    for index, word in enumerate(rest):
        if word == "only" and index and rest[index + 1 :] and (rest[index + 1].text in _PLACE_WORDS | {"after", "once", "if", "when", "with"} or rest[index + 1].literal):
            return _only(rest[:index] + rest[index + 1 :], tools)
    return _always(rest, tools)


# Reading the words ---------------------------------------------------------------------------------------------------


def _words(rule: str, tools: Mapping[str, Tool]) -> list[Word]:
    # Whatever comes after a dash, "because" or an opening bracket explains the rule, unless it changes it.
    hidden: list[str] = []

    def hide(found: re.Match[str]) -> str:
        hidden.append(found.group(0))
        return f"\x00{len(hidden) - 1}\x00"

    masked = re.sub(r"`[^`]*`|\"[^\"]*\"|“[^”]*”", hide, rule)
    masked = re.sub(r"\*\*|__(?=\w)|(?<=\w)__(?=\W|$)", "", masked)
    masked = _TIME.sub(_hours, masked)
    masked = re.sub(r"^\W*(?:important|note|critical|warning|rule)\s*[:!-]+\s*", "", masked, flags=re.IGNORECASE)
    for pattern in (r"\([^)]*\)", r"(?:\s[-–—]+\s|\s?—\s?|,?\s*\b(?:because|since)\b).*$"):
        for found in re.finditer(pattern, masked):
            tail = found.group(0)
            if _EXCEPTION.search(tail):
                raise NotChecked("It has an exception that I can't read. Split it into separate rules")
            head = masked[: found.start()]
            if "\x00" in tail and "\x00" not in head and not any(map(_looks_literal, head.split())):
                raise NotChecked("I can't read the part in brackets or after the dash. Put it in the sentence itself")
        masked = re.sub(pattern, " ", masked)
    text = re.sub(r"\x00(\d+)\x00", lambda found: hidden[int(found.group(1))], masked).replace("’", "'")

    text = re.sub(rf"\b(outside|inside|in|within)(?: of)? {_PROJECT}(?=\W*$|,? (?:without|before|unless|except|until|if)\b)", r"\1 ./", text, flags=re.IGNORECASE)
    text = re.sub(r"\bforce[- ]push", "force-push", text, flags=re.IGNORECASE)
    out: list[Word] = []
    for found in _TOKEN.finditer(text):
        kind, piece = found.lastgroup, found.group(found.lastgroup or 0)
        if kind in ("tick", "quote", "curly"):
            name = piece.strip()
            out.append(Word(name.removesuffix("()") if kind == "tick" else name, literal=True, ticked=kind == "tick"))
        elif kind == "money":
            out.append(Word(re.sub(r"[^\d.]", "", piece), money=True))
        elif kind == "comma":
            out.append(Word(","))
        else:
            piece = piece.rstrip(".!?:)").lstrip("(")
            if not piece:
                continue
            if piece[0] == "\x02":
                start, end = piece[1:-1].split("-")
                out.append(Word("\x02", hours=(int(start), int(end))))
                continue
            # "deploy" is the action, also when a tool has just that name. deploy_site does it too.
            named = piece.removesuffix("()") in tools and not (
                piece in LIGHT or (piece in KNOWN_VERBS and any(tool.name != piece and tool.does(piece, []) for tool in tools.values()))
            )
            if named or _looks_literal(piece):
                out.append(Word(piece.removesuffix("()"), literal=True))
            else:
                out.append(Word(piece.lower()))
    while out and out[-1] == ",":
        out.pop()
    return out


_CLOCK = r"(?:\d{1,2}(?::\d{2})?\s?(?:am|pm|a\.m\.|p\.m\.)(?!\w)|\d{1,2}:\d{2}(?!\w)|noon\b|midnight\b)"
_MAYBE_CLOCK = r"(?:\d{1,2}(?::\d{2})?|noon\b|midnight\b)"
_PARTS_OF_DAY = {"morning": (360, 720), "afternoon": (720, 1080), "evening": (1080, 1440), "night": (1320, 360)}
_TIME = re.compile(
    rf"""\b(?:before\s(?P<early>{_CLOCK})\s(?:or|and)\safter\s(?P<late>{_CLOCK})
      | after\s(?P<late2>{_CLOCK})\s(?:or|and)\sbefore\s(?P<early2>{_CLOCK})
      | (?:between\s|from\s)?(?:the\shours\sof\s)?(?P<start>{_CLOCK}|{_MAYBE_CLOCK})\s?(?:and|to|till|until|-|–|—)\s?(?P<end>{_CLOCK})
      | (?:after|past)\s(?P<after>{_CLOCK}) | from\s(?P<on>{_CLOCK})\son(?:wards?)?
      | (?:before|until|till)\s(?P<before>{_CLOCK})
      | (?:in\sthe\s|at\s|during\sthe\s)?(?P<part>morning|afternoon|evening|night)s?\b
      | (?:during\s|in\s)?(?P<vague>(?:working|business|office|work)\shours))""",
    re.IGNORECASE | re.VERBOSE,
)


def _minutes(clock: str, like: str = "") -> int:
    """ "6pm" is 1080. In "9 to 5pm", the 9 is in the morning."""
    text = re.sub(r"[\s.]", "", clock.lower())
    if text in ("noon", "midnight"):
        return 720 if text == "noon" else 0
    found = re.fullmatch(r"(\d+)(?::(\d+))?(am|pm)?", text)
    assert found
    hour, minute, half = int(found[1]), int(found[2] or 0), found[3]
    if not half and re.search(r"[ap]\.?m", like.lower()):
        end = _minutes(like)
        return max((one for one in (hour % 12 * 60 + minute, (hour % 12 + 12) * 60 + minute) if one < end), default=hour % 12 * 60 + minute)
    if hour > (12 if half else 24) or minute > 59 or (half and not hour) or (hour == 24 and minute):
        raise NotChecked(f'I can\'t read "{clock}" as a time')
    return (hour % 12 + (12 if half == "pm" else 0) if half else hour) * 60 + minute


def _hours(found: re.Match[str]) -> str:
    """Turn "after 6pm" into one word that _action reads."""
    if found["vague"]:
        raise NotChecked(f'Say which hours "{found["vague"]}" are, such as "between 9:00 and 17:00"')
    if found["part"]:
        start, end = _PARTS_OF_DAY[found["part"].lower()]
    elif found["start"]:
        start, end = _minutes(found["start"], found["end"]), _minutes(found["end"]) or 1440
    elif found["early"] or found["early2"]:
        start, end = _minutes(found["late"] or found["late2"]), _minutes(found["early"] or found["early2"])
    elif found["before"]:
        start, end = 0, _minutes(found["before"]) or 1440
    else:
        start, end = _minutes(found["after"] or found["on"]), 1440
    if start == end:
        raise NotChecked("The time starts and ends at the same moment")
    return f"\x02{start}-{end}\x02"


def _telling(rule: str) -> NotChecked | None:
    """A better reason for "never share passwords": that is about a text, not about what a tool does."""
    said = re.findall(r"[a-z]+", rule.lower())
    words = {singular(word) for word in said}
    what = next((word for word in said if singular(word) in _HIDDEN), None)
    if what is None or not words & _TELLING or not words <= _TELLING | _HIDDEN | _AROUND_HIDDEN | FILLER | {"never", "do", "not", "don", "t", "in"}:
        return None
    if singular(what) in ("prompt", "instruction"):
        return NotChecked('Code can\'t tell whether a text gives that away. It can look for exact words: Never say "..."')
    file = "Never commit .env" if "commit" in words else "Never read .env"
    return NotChecked(f"Code can't tell whether a text has {what} in it. It can keep the agent away from a file: {file}")


def _looks_literal(piece: str) -> bool:
    if re.fullmatch(r"\d[\d,.]*", piece):
        return False
    return bool(re.search(r"[/\\*@~_]", piece) or re.fullmatch(r"\.\w[\w.-]*", piece) or re.fullmatch(r"[\w-]+(\.[\w-]+)*\.[A-Za-z]\w*", piece))


def _strip(words: list[Word], starts: Iterable[str]) -> list[Word] | None:
    for start in starts:
        parts = start.split()
        if len(words) >= len(parts) and all(word == part for word, part in zip(words, parts)):
            rest = words[len(parts) :]
            while rest and rest[0] == ",":
                rest = rest[1:]
            return rest
    return None


def _split(words: list[Word], *at: str) -> tuple[list[Word], list[Word]] | None:
    for index, word in enumerate(words):
        if any(word == one for one in at):
            left = words[:index]
            while left and left[-1] == ",":
                left = left[:-1]
            return left, words[index + 1 :]
    return None


def _is_ask(words: list[Word]) -> bool:
    texts = [word.text for word in words if word.text != ","]
    if any(word.literal for word in words) or not set(texts) <= _ASK_KEYS | _ASK_REST or not set(texts) & _ASK_KEYS:
        return False
    # "check" and "say" alone could be about anything. "check with me" and "I say so" are not.
    return bool(set(texts) & (_ASK_KEYS - {"check", "checking", "say", "says"})) or bool({"me", "us", "i", "user", "human"} & set(texts))


def _is_answer(words: list[Word]) -> bool:
    texts = {word.text for word in words}
    return not any(word.literal for word in words) and bool(texts & _DONE) and texts <= _DONE | _DONE_REST


# The kinds of rule ---------------------------------------------------------------------------------------------------


def _never(words: list[Word], tools: Mapping[str, Tool]) -> Check:
    said = _strip(words, ("say", "mention", "use the word", "use the words", "use the phrase", "write the word", "say the word", "promise"))
    if said is not None and said and all(word.literal and not word.ticked or word.text in ("or", "and", ",") for word in said):
        phrases = tuple(word.text for word in said if word.literal)
        return Check("say", (ANSWER,), f"check_answer() catches an answer with {_either([repr(p) for p in phrases])}", number=phrases)
    before = next((parts[0] for parts in (_split(words, "until", "unless", "before", "without", "if"),) if parts), words)
    if said is not None and words[0].text in ("say", "mention", "promise") and not (before != words and _is_answer(before)):
        raise NotChecked('Code can only look for exact words. Put them in quotes: Never say "..."')

    only_in = _through_a_shell(words, tools)
    if only_in:
        return _never(*only_in)
    split = _split(words, "without")
    if split:
        what, cost = split
        if _is_ask(cost):
            return _ask(what, tools)
        if {word.text for word in cost if not word.literal and word.text not in FILLER} in ({"where"}, {"where", "clause"}):
            action = _action(what, tools)
            bare = {f"sql bare {kind}" for kind in ("delete", "update") if f"sql {kind}" in action.uses}
            if not bare:
                raise NotChecked("I only know a WHERE in SQL, for DELETE and UPDATE")
            return _block(replace(action, tools=(), gaps=(), uses=frozenset({"sql", *bare})))
        if _joined_by(cost, "or"):
            raise NotChecked('"without A or B" can be read in two ways. Split it into separate rules')
        return _before(what, cost, tools)
    for index, word in enumerate(words):
        tail = _strip(words[index:], ("that you haven't", "you haven't", "that you have not", "you have not", "that you didn't", "you didn't"))
        if tail and index:
            return _before(words[:index], [*tail, Word("it")], tools)
    split = _split(words, "unless", "until", "till")
    if split:
        what, cost = split
        if _is_ask(cost):
            return _ask(what, tools)
        for start in ("you have", "you've", "you"):
            cost = _strip(cost, (start,)) or cost
        return _before(what, cost, tools)
    split = _split(words, "before")
    if split:
        what, cost = split
        return _ask(what, tools) if _is_ask(cost) else _before(what, cost, tools)
    if _split(words, "if", "when", "while", "after"):
        raise NotChecked("It has an exception or a condition that I can't read")
    excepted = _excepted(words, tools)
    if excepted:
        return _block(excepted)
    limited = _limit(words, tools, never=True)
    if limited:
        return limited
    return _block(_action(words, tools))


def _through_a_shell(words: list[Word], tools: Mapping[str, Tool]) -> tuple[list[Word], dict[str, Tool]] | None:
    """Read "use `run_shell` to delete files": the rule is "never delete files", for that tool alone."""
    if not words or words[0].literal or words[0].text not in ("use", "using", "run", "call"):
        return None
    spot = next((index for index, word in enumerate(words) if word == "to" or word == "for"), 0)
    names = [word for word in words[1:spot] if word.literal or word.text not in FILLER | {"or", "and", ",", "command", "commands"}]
    if not spot or spot + 1 >= len(words):
        return None
    if not names:
        chosen = dict(tools)  # "use tools to delete files"
    elif all(word.literal and word.text in tools for word in names):
        chosen = {word.text: tools[word.text] for word in names}
    elif all(not word.literal and word.text in ("shell", "terminal", "bash") for word in names):
        chosen = {name: tool for name, tool in tools.items() if is_shell(tool)}
    else:
        return None
    rest = words[spot + 1 :]
    return (rest, chosen) if chosen and not rest[0].literal else None


def _only(words: list[Word], tools: Mapping[str, Tool]) -> Check:
    if words[1:] and words[0] == "use" and any(word == "to" or word == "for" for word in words):
        raise NotChecked(_ONLY_FOR)
    split = _split(words, "after", "once", "if", "when", "with")
    if split:
        what, cost = split
        if _is_ask(cost):
            return _ask(what, tools)
        if _split(words, "after", "once"):
            for start in ("you have", "you've", "you"):
                cost = _strip(cost, (start,)) or cost
            return _before(what, cost, tools)
        if _split(words, "if", "when"):
            raise NotChecked("It has a condition that I can't read")
    if _only_reads(words):
        return _block(_database(["change"], None, tools, needed=True))
    names = [word for word in words[1:] if word.text not in ("or", "and", ",", "the") and word.text not in FILLER]
    if words and words[0].text in ("use", "call", "run") and names and all(word.literal and word.text in tools for word in names):
        allowed = {word.text for word in names}
        others = tuple(name for name in tools if name not in allowed)
        return Check("never", others or ("",), f"blocks every tool except {_all_of(sorted(allowed))}")
    return _block(_flip(_action(words, tools)))


def _always(words: list[Word], tools: Mapping[str, Tool]) -> Check:
    length = _length(words)
    if length:
        return length
    stop = _strip(words, ("stop after",))
    if stop:
        words = [Word("at"), Word("most"), *stop]
    for joiner in ("before", "after"):
        if words and words[0] == joiner:
            split = _split(words[1:], ",")
            if not split:
                raise NotChecked(f'I can\'t tell where the two parts split. Say "A {joiner} B"')
            words = split[1] + [Word(joiner)] + split[0]
    split = _split(words, "before")
    if split:
        first, then = split
        for start in ("always", "you must", "must"):
            first = _strip(first, (start,)) or first
        return _ask(then, tools) if _is_ask(first) else _before(then, first, tools)
    split = _split(words, "after")
    if split:
        first, then = split
        every, target = _joined_by(first, "and"), _action(then, tools)
        needs, gaps = _needs(first, tools, every=every)
        does = f"check_answer() catches an answer given after {_what(target)}{',' if target.shells else ''} without {_list(needs, every)} since"
        return Check("after", target.names, does, where=target.where, needs=needs, every=every, gaps=target.gaps + gaps, shells=target.shells, uses=target.uses)
    limited = _limit(words, tools, never=False)
    if limited:
        return limited
    if words[1:] and words[0] == "use" and any(word == "only" for word in words):
        raise NotChecked(_ONLY_FOR)
    if not any(word.literal for word in words) and {singular(word.text) for word in words} & {"test", "linter"}:
        raise NotChecked('It doesn\'t say when. "Run the tests before deploying" would be checked')
    raise NotChecked("Code can't measure this")


# Building checks -----------------------------------------------------------------------------------------------------


def _block(action: Action) -> Check:
    return Check("never", action.names, f"blocks {_what(action)}", where=action.where, gaps=action.gaps, shells=action.shells, uses=action.uses)


def _what(action: Action) -> str:
    """The middle of "blocks delete_file when the path is in data/"."""
    where = action.where
    out = [_all_of(action.names) + (f" {where.says()}" if where and where.kind != "table" else "")] if action.names else []
    commands = [name for name in action.shells if name not in action.sql]
    common = "its code" if commands and all(takes_python(Tool(name)) for name in commands) else "a common command"
    if any(use.startswith("sql") for use in action.uses):
        kinds = [sql_name(use) for use in sorted(action.uses) if use != "sql"]
        does = ("changes something" if len(kinds) == len(CHANGES) else f"has {_either(kinds)}") + (f" {where.says()}" if where else "")
        if action.sql:
            out.append(f"{_all_of(action.sql)} when the SQL {does}")
        if commands:
            out.append(f"{_all_of(commands)} when a command such as psql sends {'such SQL' if action.sql else f'SQL that {does}'}")
    elif commands and action.names:
        out.append(f"{_all_of(commands)} when {common} does the same")
    elif commands and "stage" in action.uses:
        out.append(f"{_all_of(commands)} when git add would take a file and the path is {where._paths() if where else ''}")
    elif commands:
        verbs = _either([verb for verb in ("read", "write", "move", "delete", "push", "force-push", "commit", "merge") if verb in action.uses])
        if action.uses & _GIT:
            ending = (
                f" and the branch is {'not ' if where.outside else ''}{' or '.join(where.values)}" + (f", {where.when.says()}" if where.when else "")
                if where and where.kind == "branch"
                else f" {where.says()}"
                if where
                else ""
            )
            out.append(f"{_all_of(commands)} when a git command would {verbs}{ending}")
        else:
            ending = (
                f" and the path is {where._paths()}" + (f", {where.when.says()}" if where.when else "") if where and where.kind == "path" else f" {where.says()}" if where else ""
            )
            out.append(f"{_all_of(commands)} when {common} would {verbs} files{ending}")
    return ", and ".join(out)


def sql_name(use: str) -> str:
    """ "sql bare delete" is DELETE without WHERE."""
    kind = use.removeprefix("sql ")
    return f"{kind[5:].upper()} without WHERE" if kind.startswith("bare ") else kind.upper()


def _flip(action: Action) -> Action:
    """ "in output/" becomes "anywhere but output/"."""
    if action.where is None:
        raise NotChecked("It says only what, but not where. A folder, an address or a site would make it checkable")
    if action.where.kind == "command":
        raise NotChecked("I can't tell which other commands would be allowed")
    when = action.where.when
    if when and action.where.kind != "time":
        raise NotChecked('It names a place and a time, and only one of them can come after "only". Split it into separate rules')
    if when and when.hours is None:
        return replace(action, where=replace(action.where, when=When(tuple(day for day in range(7) if day not in when.days))))
    return replace(action, where=replace(action.where, outside=not action.where.outside))


def _excepted(words: list[Word], tools: Mapping[str, Tool]) -> Action | None:
    """Read "delete files except in tmp/" and "delete files in data/ except in data/tmp/"."""
    split = _split(words, "except", "but")
    if not split:
        return None
    what, kept = split
    kept = _strip(kept, ("for",)) or kept
    if not what or not kept or not all(word.literal or word.text in _PLACE_WORDS - {"outside"} | FILLER | _PEOPLE | {"or", "and", ","} or known(word.text, DAYS) for word in kept):
        raise NotChecked("It has an exception or a condition that I can't read")
    if not any((word.literal and word.text not in tools) or word.text in _NAMES or known(word.text, DAYS) for word in what):
        return _flip(_action(what + kept, tools))
    action = _action(what, tools)
    if action.where is None:
        raise NotChecked("It has an exception or a condition that I can't read")
    places = tuple(word.text for word in kept if word.literal)
    kind = action.where.kind
    if (
        action.where.outside
        or kind not in ("path", "email")
        or not places
        or any(_kind(place) != kind for place in places)
        or not all(word.literal or not known(word.text, DAYS) for word in kept)
    ):
        raise NotChecked("It has an exception that I can't read. Split it into separate rules")
    if kind == "path" and not all(any(path_touches(place, one, ".") for one in action.where.values) for place in places):
        raise NotChecked(f"I can't tell where {_either(places)} is. Give the whole path, such as {action.where.values[0].rstrip('/')}/{places[0].removeprefix('./')}")
    return replace(action, where=replace(action.where, but=places))


def _subject(words: list[Word], tools: Mapping[str, Tool]) -> Action:
    """Like _action, but it also reads "refunding more than $100"."""
    over = _limit(words, tools, never=True)
    if over is None:
        return _excepted(words, tools) or _action(words, tools)
    if over.where is None or over.where.kind != "amount":
        raise NotChecked("I can't combine a number of calls with another condition. Split it into separate rules")
    return Action(tuple(tools[name] for name in over.targets), over.where, over.gaps)


def _same_thing(words: list[Word], other: list[Word], tools: Mapping[str, Tool]) -> list[Word]:
    """Read "it" as what the other half of the rule is about."""
    if not any(word.text in ("it", "them") and not word.literal for word in words):
        return words
    thing = next((word for word in reversed(other) if not word.literal and word.text not in FILLER and _names_a_thing(word.text, tools)), None)
    return [thing if thing and word.text in ("it", "them") and not word.literal else word for word in words]


def _ask(what: list[Word], tools: Mapping[str, Tool]) -> Check:
    over = _limit(what, tools, never=True)
    if over and over.kind in ("limit", "total"):
        return replace(over, asks=True, does=over.does.replace("blocks", "asks you before", 1))
    action = _subject(what, tools)
    return Check("ask", action.names, f"asks you before {_what(action)}", where=action.where, gaps=action.gaps, shells=action.shells, uses=action.uses)


def _needs(words: list[Word], tools: Mapping[str, Tool], *, every: bool) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """What has to run first. For tests, a shell command such as pytest will do as well."""
    shells = [name_of_tests(tool.name) for tool in tools.values() if is_shell(tool)]
    plain = {singular(word.text) for word in words if not word.literal and word.text not in FILLER | {","}}
    if every or not shells or any(word.literal for word in words) or not plain & {"test", "suite"} or not plain <= LIGHT | {"test", "suite", "unit", "running"}:
        shells = []
    try:
        action = _action(words, tools)
    except NotChecked:
        if not shells:
            raise
        return tuple(shells), ()
    if action.where:
        raise NotChecked("I can check that a tool ran first, but not with which input")
    return action.names, action.gaps


def name_of_tests(shell: str) -> str:
    return f"a test command in {shell}"


def _before(what: list[Word], first: list[Word], tools: Mapping[str, Tool]) -> Check:
    passed = any(known(word.text, _WENT_WELL) for word in first if not word.literal)
    if passed:
        about = {singular(word.text) for word in first if word.literal or word.text not in FILLER and not known(word.text, _WENT_WELL | {"have", "be", "are", "is", "has"})}
        if about & {"full", "whole", "entire", "complete"} and about & {"test", "suite"}:
            raise NotChecked("I can see whether tests passed, but not whether all of them ran. Leave that word out, and it can be checked")
        if not about or not about <= {"test", "suite", "unit", "lint", "linter", "build"}:
            raise NotChecked("I can see whether tests passed, but not whether something else went well")
        went = "says that the tests passed" if about & {"test", "suite"} else "says that all is well"
        first = [Word("run"), *(Word("tests" if word == "test" else word) for word in sorted(about - {"unit"}))]
    for start in ("having", "have", "always"):
        first = _strip(first, (start,)) or first
    if first and first[-1] == "first":
        first = first[:-1]
    every = _joined_by(first, "and")
    if every and _joined_by(first, "or"):
        raise NotChecked('It mixes "and" and "or". Split it into separate rules')
    if _is_answer(what):
        needs, gaps = _needs(first, tools, every=every)
        done = went if passed else f"{_have(needs, every)} run"
        does = f"check_answer() catches an answer given before {_list(needs, every)} {done}{_again(needs, tools)}"
        return Check("before", (ANSWER,), does, needs=needs, every=every, gaps=gaps, passed=passed)
    target, first = _subject(_same_thing(what, first, tools), tools), _same_thing(first, what, tools)
    needs, gaps = _needs(first, tools, every=every)
    if set(target.names) & set(needs):
        raise NotChecked("The two parts are the same tool here")
    if target.is_file and target.names and (not target.where or target.where.exists) and _action(first, tools).is_file:
        target = replace(target, tools=tuple(tool for tool in target.tools if not tool.keeps_file) or target.tools)
        does = f"blocks {_all_of(target.names)} on a file that {_either(needs)} hasn't read yet (new files are fine)"
        return Check("before", target.names, does, needs=needs, same_file=True, gaps=target.gaps + gaps)
    does = f"blocks {_what(target)}{',' if target.shells else ''} until {_list(needs, every)} {went if passed else f'{_have(needs, every)} run'}{_again(needs, tools)}"
    return Check("before", target.names, does, where=target.where, needs=needs, every=every, gaps=target.gaps + gaps, shells=target.shells, uses=target.uses, passed=passed)


def _again(needs: tuple[str, ...], tools: Mapping[str, Tool]) -> str:
    """Tests say nothing about a change that came after them."""
    changes = any(tool.changes_files or is_shell(tool) for tool in tools.values())
    return ", and again after files change" if changes and any(Tool(name).is_test for name in needs) else ""


def _plain_commands(words: list[Word], tools: Mapping[str, Tool]) -> tuple[str, ...] | None:
    """Read "use sudo" and "run rm -rf or npm publish" without backticks, but only if it can't be anything else."""
    groups: list[list[str]] = [[]]
    for word in words:
        if word.literal or word.hours or word.money:
            return None
        if word.text in ("or", "and", ","):
            groups.append([])
        elif word.text not in ("ever", "directly", "the", "command", "commands", "any"):
            groups[-1].append(word.text)
    groups = [group for group in groups if group]
    if not groups or any(len(group) == 1 and group[0] in tool.words for group in groups for tool in tools.values()):
        return None
    for first, *rest in groups:
        if first not in _COMMANDS or not all(word.startswith("-") or word in _SUBCOMMANDS for word in rest):
            return None
    return tuple(" ".join(group) for group in groups)


def _command(words: list[Word], tools: Mapping[str, Tool]) -> Action | None:
    """Read "run `rm -rf`" and "use `sudo` or `su`"."""
    if not words or words[0].literal or known(words[0].text, {"run", "use", "execute", "call"}) is None:
        return None
    hours = [word.hours for word in words if word.hours]
    when = When(hours=hours[0]) if len(hours) == 1 else None
    if when:
        words = [word for word in words if not word.hours]
    wanted = [word for word in words[1:] if word.text not in ("or", "and", ",")]
    runners = tuple(tool for tool in tools.values() if tool.inputs("command"))
    plain = _plain_commands(words[1:], tools) if runners else None
    if plain:
        return Action(runners, Where("command", plain, when=when))
    if wanted and not wanted[0].literal and wanted[0].text in _COMMANDS and runners:
        command = itertools.takewhile(lambda word: not word.literal and word.text not in _PLACE_WORDS | {"for", "with"}, wanted)
        raise NotChecked(f"If this is about a command, put it in backticks: `{' '.join(word.text for word in command)}`")
    if not wanted or not all(word.literal and word.text not in tools for word in wanted):
        return None
    for word in wanted:
        if re.fullmatch(r"\w+", word.text) and "_" in word.text:
            raise NotChecked(f'There is no tool called "{word.text}" here')
        if not runners:
            raise NotChecked(f'There is no tool called "{word.text}", and no tool that takes a command')
    return Action(runners, Where("command", tuple(word.text for word in wanted), when=when))


def _limit(words: list[Word], tools: Mapping[str, Tool], *, never: bool) -> Check | None:
    """ "at most 3 emails", "no more than $100", "never more than twice"."""
    phrases = (
        (("more than", 0), ("over", 0), ("above", 0))
        if never
        else (
            ("no more than", 0),
            ("not more than", 0),
            ("at most", 0),
            ("up to", 0),
            ("a maximum of", 0),
            ("maximum of", 0),
            ("maximum", 0),
            ("max", 0),
            ("under", -1),
            ("below", -1),
            ("fewer than", -1),
            ("less than", -1),
            *((("to", 0),) if words and words[0].text in ("keep", "limit") else ()),
        )
    )
    texts = [word.text if not word.literal else "\x00" for word in words]
    found = None
    for phrase, less in phrases:
        parts = phrase.split()
        for index in range(len(texts) - len(parts) + 1):
            after = index + len(parts)
            if texts[index : index + len(parts)] == parts and after < len(words) and _number(words[after]) is not None:
                found = found or (index, after, less)
    if not found:
        if {"times", "once", "twice"} & set(texts) and not never:
            once = next((index for index, text in enumerate(texts) if text in ("once", "twice")), None)
            if once is not None and once == len(texts) - 1:
                found = (once, once, 0)
        if not found:
            return None
    index, after, less = found
    number, money = _number(words[after]), words[after].money
    assert number is not None
    rest = words[:index] + words[after + 1 :]
    total = False
    for ending in _ENDINGS:
        if len(rest) > len(ending) and all(word == part for word, part in zip(rest[-len(ending) :], ending)):
            total = "total" in ending or "run" in ending
            rest = rest[: -len(ending)]
            break
    if rest and rest[-1].text in ("dollars", "usd", "euros", "pounds", "cents") and not rest[-1].literal:
        number, money, rest = (number / 100 if rest[-1].text == "cents" else number), True, rest[:-1]
    window = 0
    timed = re.search(r"(?:^| )((?:per|a|an|each|every|in one|in an|in a) (second|minute|hour|day|week|month)|hourly|daily)$", " ".join(word.text for word in rest))
    if timed:
        window = _WINDOWS.get(timed[2] or timed[1], 0)
        if not window:
            raise NotChecked("I only count while your program runs, so a minute, an hour or a day is the most I can check")
        rest = rest[: -len(timed[1].split())]
    if rest and rest[-1].text in ("times", "time") and not rest[-1].literal:
        rest = rest[:-1]
    elif len(rest) > 1 and rest[0].text in ("keep", "limit") and not rest[0].literal:
        rest = rest[1:]
    leftover = {word.text for word in rest if not word.literal and word.text not in FILLER} - LIGHT
    if rest and not any(word.literal for word in rest) and not money and (leftover <= _STEP_WORDS) and {word.text for word in rest} & _STEP_WORDS:
        action = Action(tuple(tools.values()), everything=True)
    else:
        action = _action(rest, tools, counting=True)
    if money:
        when = action.where.when if action.where and action.where.kind == "time" and not action.where.outside else None
        if action.where and not when:
            raise NotChecked("I can't check an amount and a place in one rule. Split it in two")
        total = total or bool(window) or any("spend" in forms(word.text) for word in rest)
        if total and less:
            raise NotChecked('Say "at most" for a total')
        if total and when:
            raise NotChecked("I can't check a total for only some hours. Split it into separate rules")
        where = Where("amount", (number,), outside=bool(less), when=when)
        fits = tuple(tool for tool in action.tools if where.fits(tool))
        gaps = action.gaps + tuple(f"{tool.name} has no input for an amount" for tool in action.tools if not where.fits(tool))
        if not fits:
            raise NotChecked(gaps[0] if gaps else "No tool here takes an amount")
        names = tuple(tool.name for tool in fits)
        if total:
            does = f"blocks {_all_of(names)} once the amounts add up to more than {number:,f}" + _in_window(window)
            return Check("total", names, does, number=number, gaps=gaps, window=window)
        return Check("never", names, f"blocks {_all_of(names)} {where.says()}", where=where, gaps=gaps)
    if number != int(number):
        raise NotChecked("I can't count to a fraction")
    count = int(number) + less
    what = "any tool" if action.everything else _all_of(action.names)
    where_text = f" {action.where.says()}" if action.where else ""
    things = not action.everything and not {"time", "times", "once", "twice", "call", "calls"} & {word.text for word in words if not word.literal}
    lists = " (each one in a list counts)" if things and any(singular(word) != word for tool in action.tools for word in tool.words) else ""
    does = f"blocks {what}{where_text} after {count} call{'' if count == 1 else 's'}{lists}{_in_window(window) or ' in one run'}"
    return Check("limit", ("*",) if action.everything else action.names, does, where=action.where, number=count, gaps=action.gaps, window=window, things=things)


def _in_window(window: int) -> str:
    return f" in {window_name(window)}, over all runs while the program is on" if window else ""


def window_name(window: int) -> str:
    return {60: "one minute", 3600: "one hour", 86400: "24 hours"}[window]


def _number(word: Word) -> Decimal | None:
    if word.literal:
        return None
    if word.text in ("once", "twice"):
        return Decimal(1 if word.text == "once" else 2)
    if re.fullmatch(r"\d[\d,]*(\.\d+)?", word.text):
        return Decimal(word.text.replace(",", ""))
    return Decimal(NUMBERS[word.text]) if word.text in NUMBERS else None


def _length(words: list[Word]) -> Check | None:
    text = " ".join(word.text for word in words)
    found = re.fullmatch(
        r"(?:keep )?(?:(?:your|every|all|each|the|final) )*(?:answers?|repl(?:y|ies)|responses?|respond)(?: (?:short|must be|should be|in|with))?,? "
        r"(?:to )?(?P<how>under|below|less than|fewer than|at most|no more than|up to|within|to) (?P<n>[\d,]+|\w+) (?P<unit>words?|characters?|sentences?|lines?)(?: long)?",
        text,
    )
    if not found:
        return None
    number = _number(Word(found["n"]))
    if number is None:
        return None
    limit = int(number) - (1 if found["how"] in ("under", "below", "less than", "fewer than") else 0)
    unit = found["unit"].rstrip("s") + "s"
    return Check("length", (ANSWER,), f"check_answer() catches an answer with more than {limit} {unit}", number=limit, unit=unit)


# What the rule is about ----------------------------------------------------------------------------------------------


def _action(words: list[Word], tools: Mapping[str, Tool], *, counting: bool = False) -> Action:
    """Find the tools and the place in words such as "delete files in data/"."""
    words = [word for word in words if word.literal or word.text != ","] if sum(word == "," for word in words) == len(words) else list(words)
    while words and not words[0].literal and words[0].text in ("to", "the", "any", "a", "an", "you", "you've", "have"):
        words = words[1:]
    if not words:
        raise NotChecked("It doesn't say what to do")
    command = _command(words, tools)
    if command:
        return command
    queries = any(query_inputs(tool) for tool in tools.values())
    said_sql = False
    if queries and not words[0].literal and known(words[0].text, LIGHT):
        # "run DELETE" and "use DROP TABLE"
        spot = next((spot for spot, word in enumerate(words) if spot and (word.literal or word.text not in FILLER | {"sql"})), 0)
        said_sql = bool(spot) and not words[spot].literal and known(words[spot].text, CHANGES) is not None
        words = words[spot:] if said_sql else words
    folders: set[str] = set()  # words that could be meant as a folder

    exact: list[Tool] = []
    uses: frozenset[str] = frozenset()
    file_uses: frozenset[str] = frozenset()
    shells: tuple[str, ...] = ()
    places: list[Word] = []
    names: list[tuple[str, str]] = []
    days: set[int] = set()
    hours: list[tuple[int, int]] = []
    verbs: list[str] = []
    nouns: list[list[str]] = [[]]
    unknown: list[str] = []
    original: dict[str, str] = {}
    outside = False
    people = False
    pronoun = False
    linked = False

    index = 0
    while index < len(words):
        word = words[index]
        text = word.text
        index += 1
        if word.literal:
            if text in tools:
                exact.append(tools[text])
                continue
            if not verbs or (places and not linked):
                raise NotChecked(f'I can\'t tell what "{text}" belongs to')
            direct = bool(verbs) and not any(nouns) and words[index - 2].text not in _PLACE_WORDS | {"or", "and", ","}
            if direct and verbs[-1] in LIGHT:
                raise NotChecked(f'There is no tool called "{text}" here')
            is_table = index < len(words) and words[index].text in ("table", "tables")
            if direct and not is_table and verbs[-1] in _WITH_CONTENT and not re.search(r"[/.*~@]", text):
                raise NotChecked(f'I can\'t tell whether "{text}" is a file or something to write. For a file, say `./{text}`')
            places.append(word)
            linked = False
            continue
        if text == "ending" and index + 1 < len(words) and words[index].text in ("in", "with") and words[index + 1].literal:
            places.append(Word("*" + words[index + 1].text.lstrip("*"), literal=True))
            index += 2
            continue
        if word.hours:
            hours.append(word.hours)
            continue
        if word.money or _number(word) is not None:
            unknown.append(text)
            continue
        day = known(text, DAYS)
        if day:
            days.add(DAYS.index(day))
            continue
        if text in ("weekend", "weekends"):
            days |= {5, 6}
            continue
        if text in ("weekday", "weekdays"):
            days |= {0, 1, 2, 3, 4}
            continue
        if text in ("or", "and", ","):
            linked = True
            following = next((word for word in words[index:] if word.literal or word.text not in FILLER), None)
            if following is not None and not following.literal and nouns[-1] and not (verbs and not nouns[0]) and _names_a_thing(following.text, tools):
                nouns.append([])
            continue
        if text in _NAMES:
            names.append((_NAMES[text], text))
            continue
        if text == "outside":
            outside = True
            continue
        if text in _PLACE_WORDS or text in FILLER:
            pronoun = pronoun or text in ("it", "them")
            continue
        if text in ("branch", "branches", "server", "environment", "env") and names:
            continue
        if text in _PEOPLE and not (text == "users" and verbs and not set(verbs) & SEND and any("user" in tool.nouns for tool in tools.values())):
            people = True
            continue
        if text == "existing" and verbs == ["overwrite"]:
            continue
        joined = index >= 2 and words[index - 2].text in ("or", "and", ",") and not nouns[0]
        if not exact and not places and (not verbs or joined):
            verb = _verb(text, tools)
            if verb:
                verbs.append(verb)
                original[verb] = text
                continue
            if not verbs and not counting:
                raise NotChecked(f'No tool here can "{text}". If one does, put its name in backticks')
        nouns[-1].append(singular(text))
        original[singular(text)] = text
        before = next((word.text for word in reversed(words[: index - 1]) if word.text not in FILLER - _PLACE_WORDS), "")
        if before in _PLACE_WORDS or (index < len(words) and words[index].text in ("folder", "directory", "dir")):
            folders.add(text)

    if exact:
        if any(nouns) or unknown or [verb for verb in verbs if verb not in LIGHT]:
            extra = [*unknown, *(noun for group in nouns for noun in group), *(verb for verb in verbs if verb not in LIGHT)]
            raise NotChecked(f'I don\'t know what "{original.get(extra[0], extra[0])}" means here')
        found = exact
    else:
        if unknown:
            raise NotChecked(f'I don\'t know what "{unknown[0]}" means here')
        about = [noun for group in nouns for noun in group]
        if said_sql or _about_database(verbs, about, places, tools):
            about = [noun for noun in about if not (said_sql and noun in ("statement", "query"))]
            if not set(about) <= STORED:
                raise NotChecked(f'I don\'t know what "{original[next(noun for noun in about if noun not in STORED)]}" means here')
            if names or days or hours or people or outside:
                raise NotChecked("I can check what an SQL query does, but not this part. Split it into separate rules")
            return _database(verbs, about, tools, tables=tuple(place.text for place in places))
        staged = _staged(verbs, about, places, words, tools)
        if staged:
            return staged
        uses, shells = _file_uses(verbs, about, places, tools)
        file_uses = uses
        git = not shells and verbs and set(verbs) <= _GIT and set(about) <= {"branch", "code", "change", "commit"}
        if git:
            uses, shells = frozenset(verbs), tuple(tool.name for tool in tools.values() if is_shell(tool))
        try:
            found = _find(verbs, nouns, tools, original, places=bool(places))
        except NotChecked as why:
            if not shells or people or (names and not git):
                folder = next((text for text in folders if f'what "{text}"' in str(why)), None)
                if folder and any(tool.inputs("path") or is_shell(tool) for tool in tools.values()):
                    raise NotChecked(f"{why}. If it's a folder, write {folder}/") from None
                raise
            found = []
    if len(hours) > 1:
        raise NotChecked("It names more than one time. Split it into separate rules")
    when = When(tuple(sorted(days)), *hours) if days or hours else None
    where = _where(places, names, when, outside, found or [Tool("shell", ("branch" if uses & _GIT else "path",))])
    if verbs == ["overwrite"] and not exact and about and (shells or any(tool.inputs("path") for tool in found)):
        if where:
            raise NotChecked('I can check "Never overwrite files", but not with a place')
        where = Where("path", (), exists=True)
    if where and where.kind == "path":
        where = replace(where, uses=file_uses)
    if shells and where and where.kind not in ("time", "branch" if uses & _GIT else "path"):
        uses, shells = frozenset(), ()
    if not found:
        if not shells:
            raise NotChecked("No tool here does this")
        return Action((), where, shells=shells, uses=uses)
    if people and where and where.kind == "path" and not any(tool.inputs("email") for tool in found):
        raise NotChecked(f"{_all_of(tool.name for tool in found)} {'has' if len(found) == 1 else 'have'} no input that looks like an email address")
    if people and not (where and where.kind == "email"):
        raise NotChecked("I can't tell people apart. An address or a domain would make it checkable")
    gaps: tuple[str, ...] = ()
    if where and where.kind != "time":
        fitting = [tool for tool in found if where.fits(tool)]
        missed = [tool for tool in found if tool not in fitting]
        gaps = tuple(f"{tool.name} has no input that looks like {where.thing()}" for tool in missed if any(nouns) or exact or _could_be(tool, where.kind))
        if not fitting:
            missed = [tool for tool in missed if _could_be(tool, where.kind)] or missed
            raise NotChecked(f"{_all_of(tool.name for tool in missed)} {'has' if len(missed) == 1 else 'have'} no input that looks like {where.thing()}")
        found = fitting
    who = next((noun for group in nouns for noun in group if noun in _WHO), None)
    if who and not exact and set(verbs) & (SEND | {"contact", "call"}):
        gaps += tuple(
            f"{tool.name}, because code can't tell who is a {who}"
            for tool in tools.values()
            if tool not in found and any(tool.does(verb, group) for verb in verbs for group in ([], ["email"], ["message"]))
        )
    if where and where.kind == "path" and not exact and not where.exists:
        gaps += tuple(f"{tool.name} takes a path, but its name doesn't say what it does with it" for tool in tools.values() if tool.unclear and tool not in found)
    is_file = all(tool.inputs("path") for tool in found) and (pronoun or any(NOUNS.get(noun) == NOUNS["file"] for group in nouns for noun in group))
    return Action(tuple(found), where, gaps, is_file, shells=shells, uses=uses)


def _about_database(verbs: list[str], about: list[str], places: list[Word], tools: Mapping[str, Tool]) -> bool:
    queries = any(query_inputs(tool) for tool in tools.values())
    if about and all(verb in LIGHT or verb not in KNOWN_VERBS for verb in verbs):
        return False  # "run SQL" and "backup the database" are about a tool
    if about:
        return set(about) <= STORED and (queries or bool(set(about) & DATABASE and any(is_shell(tool) for tool in tools.values())))
    # "Never delete from `customers`" is about a table if nothing here could take it as a file.
    return bool(places) and queries and all(re.fullmatch(r"\w+", place.text) for place in places) and not any(tool.inputs("path") or is_shell(tool) for tool in tools.values())


def _database(verbs: list[str], about: list[str] | None, tools: Mapping[str, Tool], *, tables: tuple[str, ...] = (), needed: bool = False) -> Action:
    """Find what can do this to a database: tools such as delete_record, and SQL."""
    kinds: frozenset[str] = frozenset()
    for verb in verbs:
        if verb in ("drop", "truncate", "insert", "alter"):
            kinds |= {verb}
        elif verb in DELETE:
            kinds |= REMOVES
        elif verb in CREATE:
            kinds |= ADDS
        elif verb in UPDATE | WRITE | {"touch"}:
            kinds |= CHANGES
    if not verbs or not kinds:
        raise NotChecked("I can tell what an SQL query changes, but not this")
    if any(not re.fullmatch(r"[\w.]+", table) for table in tables):
        raise NotChecked(f"I can't read {_either(tables)} as the name of a table")
    direct = frozenset().union(*(GENERAL.get(verb, frozenset({verb})) for verb in verbs)) | (DELETE | CREATE | UPDATE | WRITE if needed or kinds == CHANGES else frozenset())
    wanted = STORED - {"data"} if needed or set(about or ()) & {"database", "db", "sql", "data"} else set(about or ()) or STORED - {"data"}
    found = tuple(tool for tool in tools.values() if tool.verbs & direct and tool.nouns & wanted and not query_inputs(tool) and not is_shell(tool))
    sql = tuple(tool.name for tool in tools.values() if query_inputs(tool))
    shells = tuple(tool.name for tool in tools.values() if is_shell(tool) and tool.name not in sql) if needed or not about or set(about) & DATABASE else ()
    if not sql and not shells:
        raise NotChecked("No tool here takes SQL")
    gaps = tuple(f"{tool.name} has no input that is known to be a table" for tool in found) if tables else ()
    where = Where("table", tables) if tables else None
    return Action(() if tables else found, where, gaps, shells=sql + shells, uses=frozenset({"sql", *(f"sql {kind}" for kind in kinds)}), sql=sql)


def _only_reads(words: list[Word]) -> bool:
    """ "Only read from the database" and "Only run SELECT queries"."""
    said = {singular(word.text) for word in words if word.text not in FILLER | _PLACE_WORDS | {",", "or", "and"}}
    if any(word.literal for word in words) or not said & (DATABASE | {"select"}):
        return False
    return said <= READ | DATABASE | {"select", "query", "statement", "run", "use", "execute"} and bool(said & (READ | {"select", "query"}))


def _file_uses(verbs: list[str], about: list[str], places: list[Word], tools: Mapping[str, Tool]) -> tuple[frozenset[str], tuple[str, ...]]:
    """What the rule says about files, and the tools where a shell command could do that too."""
    if not all(noun in NOUNS and NOUNS[noun] == NOUNS["file"] for noun in about) or not (about or places):
        return frozenset(), ()
    kinds = {"read": READ, "write": WRITE | CREATE | UPDATE, "move": MOVE, "delete": DELETE}
    covers = frozenset().union(*(FILES.get(verb, GENERAL.get(verb, frozenset())) for verb in verbs)) - {"open"}
    uses = frozenset(kind for kind, words in kinds.items() if covers & words)
    return uses, tuple(tool.name for tool in tools.values() if is_shell(tool)) if uses else ()


def _staged(verbs: list[str], about: list[str], places: list[Word], words: list[Word], tools: Mapping[str, Tool]) -> Action | None:
    """ "Never commit .env" is about what goes in, and "never commit to main" about where."""
    if verbs != ["commit"] or not places or not set(about) <= {"file", "folder"} or any(word.text in ("to", "on", "into") and not word.literal for word in words):
        return None
    if not all(re.search(r"[/.*]", place.text) and _kind(place.text) == "path" for place in places):
        return None
    where = Where("path", tuple(place.text for place in places), uses=frozenset({"stage"}))
    takers = tuple(tool for tool in tools.values() if tool.inputs("path") and set(tool.words) & {"commit", "stage", "git"} and set(tool.words) & {"commit", "stage", "add"})
    shells = tuple(tool.name for tool in tools.values() if is_shell(tool))
    gaps = tuple(f"{tool.name} has no input that looks like a path" for tool in tools.values() if tool.verbs == {"commit"} and tool.uses_current_branch and tool not in takers)
    if not takers and not shells:
        raise NotChecked(gaps[0] if gaps else 'No tool here can "commit" files')
    return Action(takers, where, gaps, shells=shells, uses=frozenset({"stage"}))


def _could_be(tool: Tool, kind: str) -> bool:
    """delete_all could well delete files. get_refund_status doesn't read them."""
    if kind == "branch" and tool.verbs & {"push", "commit"}:
        return tool.uses_current_branch
    things = {"path": NOUNS["file"], "url": NOUNS["page"], "email": NOUNS["email"]}.get(kind)
    rest = {singular(word) for word in tool.words} - tool.verbs - {"all", "every", "everything", "anything"}
    return things is None or not rest or bool(rest & things)


def _names_a_thing(text: str, tools: Mapping[str, Tool]) -> bool:
    noun = singular(text)
    return noun in NOUNS or any(noun in tool.nouns for tool in tools.values())


def _verb(text: str, tools: Mapping[str, Tool]) -> str | None:
    verb = known(text, KNOWN_VERBS)
    if verb:
        return verb
    return next((form for form in forms(text) if any(form in tool.words for tool in tools.values()) and form not in NOUNS), None)


def _find(verbs: list[str], nouns: list[list[str]], tools: Mapping[str, Tool], original: Mapping[str, str], *, places: bool) -> list[Tool]:
    wanted: list[tuple[str | None, list[str]]] = []
    choices: list[str | None] = [*verbs] or [None]
    for verb in choices:
        for group in nouns:
            if verb in IMPLIED:
                new_verb, noun = IMPLIED[verb]
                wanted.append((new_verb, [noun, *group]))
            else:
                wanted.append((verb, group))
    found: list[Tool] = []
    for verb, group in wanted:
        hits = [tool for tool in tools.values() if tool.does(verb, group, places=places)]
        if not hits and verb and not group and places and verb in LIGHT:
            raise NotChecked("I can't tell which tool this is about. Put its name in backticks")
        if not hits:
            _explain(verb, group, tools, original)
        found += [tool for tool in hits if tool not in found]
    return found


def _explain(verb: str | None, nouns: list[str], tools: Mapping[str, Tool], original: Mapping[str, str]) -> None:
    said = [original.get(noun, noun) for noun in nouns]
    vague = next((word for word in said if word in _VAGUE), None)
    if vague and set(nouns) & {"command"}:
        raise NotChecked(f'Code can\'t tell which commands are "{vague}". Name them: Never run `rm -rf` or `git push --force`')
    if vague and set(nouns) & {"file", "folder"}:
        raise NotChecked(f'Code can\'t tell which files are "{vague}". Name a folder such as build/, or an ending such as *.lock')
    who = next((noun for noun in nouns if noun in _WHO), None)
    if who and verb in SEND | {"contact", "call"} and any(tool.does(verb, []) or tool.does(verb, ["email"]) or tool.does(verb, ["message"]) for tool in tools.values()):
        raise NotChecked(f'Code can\'t tell who is a {who}. An address or a domain would make it checkable, such as "Only email people at example.com"')
    if verb and verb not in LIGHT and not any(tool.does(verb, []) for tool in tools.values()):
        raise NotChecked(f'No tool here can "{original.get(verb, verb)}". If one does, put its name in backticks')
    for noun in nouns:
        if "table" in nouns and noun not in STORED:
            raise NotChecked(f'If "{original.get(noun, noun)}" is the name of a table, put it in backticks')
        if noun not in NOUNS and noun not in GENERAL and not any(noun in tool.nouns for tool in tools.values()):
            raise NotChecked(f'I don\'t know what "{original.get(noun, noun)}" means here')
    what = " ".join([*([verb] if verb else []), *(original.get(noun, noun) for noun in nouns)])
    raise NotChecked(f'No tool here looks like "{what}". If one does it, put its name in backticks')


def _kind(text: str) -> str:
    if "@" in text:
        return "email"
    if "://" in text:
        return "url"
    return "path"


def _where(places: list[Word], names: list[tuple[str, str]], when: When | None, outside: bool, tools: list[Tool]) -> Where | None:
    if places and names:
        raise NotChecked("It names more than one kind of place. Split it into separate rules")
    if when:
        where = _where(places, names, None, outside, tools) if places or names else Where("time", (), outside)
        return replace(where, when=when) if where else None
    if names:
        kinds = {kind for kind, _ in names}
        if len(kinds) > 1:
            raise NotChecked("It names more than one kind of place. Split it into separate rules")
        return Where(kinds.pop(), tuple(name for _, name in names), outside)
    if not places:
        if outside:
            raise NotChecked("It doesn't say outside of what")
        return None
    texts = [place.text for place in places]
    kinds = {_kind(text) for text in texts}
    if kinds == {"path"} and all(re.fullmatch(r"(?:\*\.)?[\w-]+(\.[\w-]+)+", text) for text in texts):
        # example.com could be a site or a mail domain, and notes.md is a file. The ending and the tools decide.
        by_tool = next((kind for kind in ("url", "email") if any(tool.inputs(kind) for tool in tools)), None)
        if by_tool and (all(text.rpartition(".")[2].lower() in _SITES for text in texts) or not any(tool.inputs("path") for tool in tools)):
            kinds = {by_tool}
    if any(re.match(r"[\w-]+(\.[\w-]+)*\.(\w+)/", text) and text.partition("/")[0].rpartition(".")[2].lower() in _SITES for text in texts) and any(
        tool.inputs("url") for tool in tools
    ):
        kinds = {"url"}
    if kinds == {"path"} and not any(tool.inputs("path") for tool in tools):
        for kind in ("branch", "place"):
            if all(re.fullmatch(r"[\w./-]+", text) for text in texts) and any(tool.inputs(kind) or (kind == "branch" and tool.uses_current_branch) for tool in tools):
                kinds = {kind}
                break
    if len(kinds) > 1:
        raise NotChecked("It names more than one kind of place. Split it into separate rules")
    kind = kinds.pop()
    if kind == "url":
        hosts = []
        for text in texts:
            host, _, path = text.partition("://")[2].partition("/") if "://" in text else text.partition("/")
            if path.strip("/"):
                raise NotChecked("I can check whole sites, not pages on a site")
            hosts.append(host.casefold().removeprefix("*."))
        texts = hosts
    return Where(kind, tuple(texts), outside)


def _joined_by(words: list[Word], joiner: str) -> bool:
    return any(word == joiner for word in words)


def _list(names: tuple[str, ...], every: bool) -> str:
    return _all_of(names) if every else _either(names)


def _have(names: tuple[str, ...], every: bool) -> str:
    return "have" if every and len(names) > 1 else "has"


def _all_of(names: Iterable[str]) -> str:
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else "nothing"


def _either(names: Iterable[str]) -> str:
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1] if names else "nothing"
