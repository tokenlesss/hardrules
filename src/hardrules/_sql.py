"""What an SQL query changes. It looks for the words that change something, outside of comments and quoted text.

Databases disagree on what counts as a comment or a quote. Where they do, the reading that shows more is used.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from ._tools import Tool

REMOVES = frozenset({"delete", "drop", "truncate"})
ADDS = frozenset({"insert", "create", "merge", "copy", "load", "replace"})
CHANGES = REMOVES | ADDS | {"update", "alter", "rename", "grant", "revoke"}
PROGRAMS = frozenset({"psql", "mysql", "mariadb", "sqlite3", "duckdb", "sqlcmd"})

_DATABASES = frozenset({"sql", "sqlite", "sqlite3", "postgres", "postgresql", "psql", "mysql", "mariadb", "duckdb", "bigquery", "snowflake", "database", "db"})
_QUERY = frozenset({"sql", "query", "queries", "statement", "statements", "command", "code"})
_WORD = re.compile(
    r"""(?<![\w"`.])(?:
      (?<!\bon\s)(?P<delete>delete)
    | (?:(?P<drop>drop) | (?P<truncate>truncate) | (?P<insert>insert) | (?<!\bfor\s)(?<!\bon\s)(?P<update>update) | (?P<alter>alter) | (?P<create>create)
        | (?P<merge>merge)(?!\s+join) | (?P<rename>rename) | (?P<grant>grant) | (?P<revoke>revoke))(?!\s*(?:from\b|\(|$))
    | (?P<replace>replace)(?=\s+into)
    | (?P<copy>copy)\s+[\w."]+\s*(?:\([^)]*\)\s*)?from\b | (?P<load>load)\s+data
    )(?!["`\w]|\s*(?:[,=)<>]|is\b|as\b))""",
    re.IGNORECASE | re.VERBOSE,
)


def query_inputs(tool: Tool) -> tuple[str, ...]:
    """The inputs that hold SQL, going by the names."""
    if any(param.lower() == "sql" for param in tool.params):
        return ("sql",) if "sql" in tool.params else tuple(param for param in tool.params if param.lower() == "sql")
    if not set(tool.words) & _DATABASES or set(tool.words) & {"search", "find", "lookup"}:
        return ()
    return tuple(param for param in tool.params if param.lower() in _QUERY)


def sql_uses(text: str) -> Iterator[tuple[str, str]]:
    """("sql delete", the statement) for each thing that a query changes. ("sql", ...) if that can't be known."""
    text = re.sub(r"/\*(?!!).*?\*/|--(?=\s)[^\n]*", " ", text, flags=re.DOTALL)
    for quoted in (r"'(?:[^']|'')*'", r"'(?:[^'\\]|\\.|'')*'"):
        for statement in _without(re.compile(quoted, re.DOTALL), text).split(";"):
            plain = re.sub(r'"[^"]*"|`[^`]*`', lambda found: re.sub(r"\s", "_", found[0]), statement)
            plain = re.sub(r"\s+", " ", plain).strip()
            for found in _WORD.finditer(plain):
                yield f"sql {found.lastgroup}", plain
                clause = re.search(r"\b(do|then|key) $", plain[: found.start()], re.IGNORECASE)  # "on conflict do update" is about one row
                if found.lastgroup in ("delete", "update") and not clause and not re.search(r"\bwhere\b", plain[found.end() :], re.IGNORECASE):
                    yield f"sql bare {found.lastgroup}", plain
            if re.match(r"(call|exec|execute|do)\b", plain, re.IGNORECASE):
                yield "sql", plain  # it runs something that is stored in the database
            selects = re.search(r"\bselect\b", plain, re.IGNORECASE)
            if selects and re.search(r"\binto\b(?!\s*[@:])", plain[selects.end() :], re.IGNORECASE) and not re.search(r"\b(insert|merge|replace)\b", plain, re.IGNORECASE):
                yield "sql create", plain


def _without(quoted: re.Pattern[str], text: str) -> str:
    """Take out quoted text. What comes after a quote that never ends stays in."""
    out, start = [], 0
    while (quote := text.find("'", start)) >= 0 and (found := quoted.match(text, quote)):
        out += [text[start:quote], " ' "]
        start = found.end()
    return "".join(out) + text[start:]


def names_table(statement: str, table: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(table.rpartition('.')[2])}(?!\w)", statement, re.IGNORECASE))
