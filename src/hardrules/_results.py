"""Whether the tests or the linter passed, going by what the tool that ran them gave back."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from typing import Any

_COLOURS = re.compile(r"\x1b\[[0-9;]*m")
_SOME = r"(?!0+\b)\d+"
_FAILED = re.compile(
    rf"""\b{_SOME}\s(?:\w+\s)?(?:failed|failures?|failing|errors?|broken)\b
      | \b(?:failed|failures?|failing|errors?|broken)["']?\s?[:=]\s{{0,8}}{_SOME}\b
      | ^\W*(?-i:FAILED|FAIL|ERROR|ERRORS|FAILURES|BUILD\sFAILED|not\sok)\b | ^\#\sfail\s{_SOME}\b | \bTests\srun:\s0\b
      | \btest\sresult:\sFAILED | Traceback\s\(most\srecent\scall\slast\) | \bnpm\sERR! | ^make:\s\*\*\*
      | \bexit(?:ed)?(?:\swith)?(?:\s|_)?(?:code|status)?["']?\s?[:=\s]\s?{_SOME}\b | \breturn_?code["']?\s?[:=]\s?-?{_SOME}\b
      | \bno\stests?\s(?:ran|found|were\s(?:run|found)|collected|to\srun)\b | \bcollected\s0\sitems\b | \bcommand\snot\sfound\b | \bRan\s0\stests\b
      | \berror\s[A-Z]+\d+:
      | \btests?\s(?:have\s|has\s)?(?:failed|did\snot\spass|didn't\spass)\b""",
    re.IGNORECASE | re.MULTILINE | re.VERBOSE,
)
_PASSED = re.compile(
    rf"""\b{_SOME}\s(?:\w+\s)?(?:passed|passing|pass|succeeded|successful)\b
      | \b(?:passed|passing|pass)["']?\s?[:=]\s{{0,8}}{_SOME}\b
      | ^\W*(?-i:OK|PASS|PASSED|SUCCESS)\b | ^(?-i:ok)\s+\S+\s+(?:\d|\(cached) | ^\#\spass\s{_SOME}\b | \bFailures:\s0,\sErrors:\s0\b | \btest\sresult:\sok\b | \bBUILD\sSUCCESS | \b{_SOME}\s(?:examples?|tests?|runs?),.*?\b0\sfailures\b
      | \b(?:tests?|checks?)\s(?:have\s|has\s|are\s)?(?:all\s)?(?:passed|passing|pass|green)\b
      | \bexit(?:ed)?(?:\swith)?(?:\s|_)?(?:code|status)?["']?\s?[:=\s]\s?0\b | \breturn_?code["']?\s?[:=]\s?0\b""",
    re.IGNORECASE | re.MULTILINE | re.VERBOSE,
)
_CODES = frozenset({"returncode", "return_code", "exit_code", "exitcode", "exit_status", "code", "status", "failed", "failures", "errors"})
_YES = frozenset({"passed", "success", "succeeded", "ok", "successful"})


def tests_passed(result: Any, *, command: str = "") -> bool | None:
    """True, False, or None if the result doesn't say. One sign of a failure is enough for False."""
    signs = set(_signs(result, 0))
    if signs == {True} and re.search(r"[|;&\n]", command.strip().replace("&&", "").replace("2>&1", "")) and not _says_so(result, 0):
        return None  # in "pytest | head", the code that comes back is the one of head
    return False if False in signs else True if True in signs else None


def _says_so(result: Any, depth: int) -> bool:
    """Whether there is a text in it that says that tests passed, and not only a code."""
    if isinstance(result, bytes):
        result = result.decode("utf-8", "replace")
    if isinstance(result, str):
        return any(one is True for one in _in_text(re.sub(r"(?i)[\"']?\b(?:return|exit)[ _]?code\S*\s?-?\d+", "", result), 3))
    if depth > 4 or result is None or isinstance(result, int):
        return False
    if isinstance(result, Mapping):
        return any(_says_so(value, depth + 1) for value in result.values())
    if isinstance(result, (list, tuple)):
        return any(_says_so(one, depth + 1) for one in result)
    return any(_says_so(getattr(result, name, None) or None, depth + 1) for name in ("stdout", "stderr", "text", "content"))


def _signs(result: Any, depth: int) -> Iterator[bool]:
    if isinstance(result, bool):
        yield result
    elif isinstance(result, int):
        yield result == 0  # what a command leaves behind when all went well
    elif isinstance(result, bytes):
        yield from _signs(result.decode("utf-8", "replace"), depth)
    elif isinstance(result, str):
        yield from _in_text(result, depth)
    elif depth > 4 or result is None:
        return
    elif isinstance(result, Mapping):
        for key, value in result.items():
            name = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", str(key)).lower()
            if (name in _CODES and isinstance(value, int)) or (name in _YES and isinstance(value, bool)):
                yield bool(value) if name in _YES else (value if name in ("status", "code") and isinstance(value, bool) else not value)
            elif name in _YES and isinstance(value, int):
                yield from (True,) if value else ()
            elif isinstance(value, (str, bytes, list, tuple, Mapping)):
                yield from _signs(value, depth + 1)
    elif isinstance(result, (list, tuple)):
        for one in result:
            if not isinstance(one, int) or isinstance(result, tuple):
                yield from _signs(one, depth + 1)
    else:  # a finished subprocess, or a message with text in it
        code = getattr(result, "returncode", None)
        if isinstance(code, int):
            yield code == 0
        for name in ("stdout", "stderr", "text", "content"):
            yield from _signs(getattr(result, name, None) or None, depth + 1)


def _in_text(text: str, depth: int) -> Iterator[bool]:
    text = text.strip()
    if text[:1] == "{" and depth < 3 and len(text) < 1_000_000:
        try:
            yield from _signs(json.loads(text), depth + 1)
            return
        except (ValueError, RecursionError):
            pass
    # The summary is at the end. What a long run prints before it can say anything.
    text = _COLOURS.sub("", text[-20_000:])
    if _FAILED.search(text):
        yield False
    if _PASSED.search(text):
        yield True
