"""Take a rule file apart: one rule per bullet, also where a heading or a line such as "Never:" says half of it."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from ._words import KNOWN_VERBS, known

_BULLET = re.compile(r"^(\s*)(?:[-*+•]|\d+[.)])\s+(?:\[[ xX]\]\s+)?")
_HEADING = re.compile(r"^\s*(#+)\s*(.*?)\s*#*\s*$")
_WHO = r"(?:(?:you|we|it|they|agents?|(?:the|this|your|an|my) (?:ai |coding )?(?:agent|assistant|model|bot|ai))\s+)?"
_THESE = r"(?: (?:do )?(?:any of )?(?:this|these|the following)(?: things)?)?"
_NOT = rf"{_WHO}(?:must |should )?(?:never(?: ever)?|don'?ts?|do not|must not|mustn't|should not|shouldn't|may not|can(?:no|')t|can not|(?:is|are) not allowed to|under no circumstances)"
_NEVER = rf"{_NOT}(?: do)?{_THESE}|(?:strictly )?(?:not allowed|forbidden|prohibited)|(?:things |what )(?:you |the agent )?(?:must |should |to )?(?:never|not)(?: to)? do"
# What a heading or a line before a list can say. The list then holds the rest of each rule.
_LEADS = (
    ("Never", _NEVER),
    (
        "Ask me before",
        rf"{_NOT}(?: do)?{_THESE} (?:without|unless|before) (?:(?:first )?(?:asking|checking with|confirming with)(?: (?:me|us|the user))?|(?:my|our|explicit) (?:permission|approval|ok(?:ay)?))(?: first)?",
    ),
    (
        "Ask me before",
        r"(?:always )?(?:ask|check with|confirm with)(?: (?:me|us|the user|for (?:my |our )?(?:permission|approval|confirmation)))?(?: first)?(?: before)?(?: doing)?" + _THESE,
    ),
    (
        "Ask me before",
        r"(?:needs?|requires?)(?: (?:my|our|human|explicit|user))? (?:permission|approval|confirmation)(?: first)?|only (?:with|after) (?:my|our|explicit) (?:permission|approval|ok(?:ay)?)",
    ),
    (
        "",
        rf"{_WHO}(?:always|must|should|do'?s?|have to|need to)(?: always)?(?: do)?{_THESE}|(?:the |my |our |general |important )?(?:rules|guidelines|instructions)(?: (?:to follow|for (?:the |this )?(?:agent|ai|project)))?",
    ),
)
_OFF_LIMITS = re.compile(r"(?:strictly )?(?:off[- ]limits|do not touch|don't touch|hands off)", re.IGNORECASE)
# "Do not modify:" and then names of files, commands or tools
_VERB = re.compile(
    rf"{_NOT} (\w+(?: or \w+)?)(?: (?:any of )?(?:these|the following|this))?(?: (?:files?|folders?|paths?|director(?:y|ies)|commands?|tools?))*(?: (?:in|under|inside))?",
    re.IGNORECASE,
)
_STAGE = re.compile(r"(?:always )?((?:before|after) (?:(?:you|every|each|any) )?\w[\w ./~`*-]*)", re.IGNORECASE)
_OWN = re.compile(
    r"\W*(?:never|always|only|do not|don't|dont|must|you (?:must|should|may|can|never|always)|ask (?:(?:me|us|the user|for \w+) )?(?:first|before)|avoid|no|not|please|if|when|unless|except|at most|make sure|ensure|before|after)\b",
    re.IGNORECASE,
)
_RULE = re.compile(r"\W*(?:never|always|only|do not|don't|ask|must)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Lead:
    """ "Never:" goes before each line of its list, and "Before deploying:" goes after it."""

    start: str = ""
    end: str = ""
    names: bool = False  # it already has the action, so the list has things such as data/ or `sudo`


def without_signs(text: str) -> str:
    """The text without a cross, a tick or a warning sign in front."""
    start = 0
    while start < len(text) and (unicodedata.category(text[start]) in ("So", "Sk", "Mn", "Cf") or (start and text[start] == " ")):
        start += 1
    return text[start:]


def _lead(text: str) -> Lead | None:
    """What a heading or an opening line says about the list under it. None if it says nothing that can be used."""
    plain = without_signs(re.sub(r"\*\*|__", "", text.replace("’", "'"))).strip().rstrip(":.!… ").strip()
    plain = re.sub(r"^(?:\d+[.)]\s*)?(?:(?:important|note|critical|warning)\s*[:!-]+\s*)?", "", plain, flags=re.IGNORECASE)
    for start, pattern in _LEADS:
        if re.fullmatch(pattern, plain, re.IGNORECASE):
            return Lead(start)
    if _OFF_LIMITS.fullmatch(plain):
        return Lead("Never touch", names=True)
    verb = _VERB.fullmatch(plain)
    if verb and all(known(word, KNOWN_VERBS | {"use", "run"}) for word in verb[1].split(" or ")):
        return Lead(f"Never {verb[1].lower()}", names=True)
    stage = _STAGE.fullmatch(plain)
    return Lead(end=stage[1][0].lower() + stage[1][1:]) if stage and len(plain.split()) < 7 else None


def _whole(rule: str, lead: Lead | None) -> str:
    """ "Delete files in data/" under "Never:" is "Never delete files in data/"."""
    if lead is None or not rule:
        return rule
    own = _OWN.match(rule)
    if lead.names:
        opening = re.match(r"\w+(?=\s)", rule)
        return rule if own or (opening and known(opening[0].lower(), KNOWN_VERBS)) else f"{lead.start} {rule}"
    if lead.start and not own:
        first, space, rest = rule.partition(" ")
        if first.isalpha() and not first.isupper():
            first = first.lower()
            if lead.start == "Never" and first.endswith("ing"):
                first = known(first, KNOWN_VERBS) or first
        return f"{lead.start} {first}{space}{rest}"
    if lead.end and not re.search(r"\b(?:before|after|until|unless|when|if)\b", rule, re.IGNORECASE) and not re.match(r"\W*(?:never|don't|do not|only|no)\b", rule, re.IGNORECASE):
        return f"{rule.rstrip('.!;, ')} {lead.end}"
    return rule


def split_rules(text: str) -> list[str]:
    """One rule per bullet. In text without bullets, one per line. Headings and code blocks are left out."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    fence = re.compile(r"^(```|~~~)[^\n]*\n(.*?)^\1[^\n]*$", flags=re.MULTILINE | re.DOTALL)
    return _split(fence.sub("", text)) or _split(fence.sub(r"\2", text))  # some files have all their rules in one block


def _split(text: str) -> list[str]:
    lines = [line for line in text.splitlines() if not re.match(r"\s*(?:<!--|---+\s*$|===+\s*$)", line)]
    if any(_BULLET.match(line) for line in lines):
        found = _from_bullets(lines)
    else:
        found = []
        for line in lines:
            cells = _cells(line)
            if cells is not None:
                found += cells
            elif line.strip() and not _HEADING.match(line) and not (line.rstrip().endswith(":") and not _RULE.match(line)):
                found.append(line.strip())
    out: list[str] = []
    for rule in found:
        out += [part.strip() for part in re.split(r"(?<=[.!?])\s+(?=[A-Z`])", rule) if part.strip(" .!?")]
    return list(dict.fromkeys(one.rstrip(".") for one in out))


def _cells(line: str) -> list[str] | None:
    """The rules in one line of a table. None if it isn't one."""
    if not re.match(r"\s*\|.*\|\s*$", line):
        return None
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|")) if _RULE.match(cell.strip())]


def _from_bullets(lines: list[str]) -> list[str]:
    @dataclass
    class Item:
        text: str
        depth: int
        lead: Lead | None

    items: list[Item] = []
    heading: Lead | None = None
    opening: Lead | None = None  # a line such as "Never:" just above the list
    inside = False
    for line in lines:
        title = _HEADING.match(line)
        bullet = _BULLET.match(line)
        if title and not bullet:
            heading, opening, inside = _lead(title[2]), None, False
        elif bullet:
            words, said = line[bullet.end() :].strip(), opening or heading
            opener = re.match(r"([^:`\"]{3,40}):\**\s+(?=\S)", words)  # "Ask first: deploying"
            if opener and _lead(opener[1]) is not None:
                words, said = words[opener.end() :], _lead(opener[1])
            items.append(Item(words, len(bullet[1].expandtabs(4)), said))
            inside = True
        elif not line.strip():
            continue
        elif inside and line[:1].isspace():
            items[-1].text += " " + line.strip()  # a long bullet that goes on in the next line
        else:
            inside = False
            cells = _cells(line)
            if cells is not None:
                items += [Item(cell, 0, None) for cell in cells]
                continue
            opening = _lead(line) if line.rstrip(" *_").endswith(":") else None
            if opening is None and _RULE.match(line.strip()):
                items.append(Item(line.strip(), 0, None))
            elif opening is None and line.rstrip(" *_").endswith(":"):
                opening = Lead()  # it says something about the list that can't be used, so the heading doesn't count either

    found: list[str] = []
    above: list[tuple[int, Lead | None]] = []
    for spot, item in enumerate(items):
        while above and above[-1][0] >= item.depth:
            above.pop()
        lead = above[-1][1] if above else item.lead
        has_list = spot + 1 < len(items) and items[spot + 1].depth > item.depth
        own = _lead(item.text) if has_list else None
        if own is not None:
            above.append((item.depth, own))
            continue
        if has_list:
            # "Never delete files, except:" and its list belong together, but not in a way that can be read.
            above.append((item.depth, None if item.text.rstrip(" *_").endswith(":") else lead))
        found.append(_whole(item.text, lead))
    return found
