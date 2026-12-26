"""The small vocabulary that connects words in a rule to the names of tools."""

from __future__ import annotations

import re

DELETE = frozenset({"delete", "remove", "erase", "drop", "destroy", "wipe", "purge", "trash", "rm", "unlink", "del", "truncate"})
CREATE = frozenset({"create", "add", "make", "new", "insert"})
UPDATE = frozenset({"update", "edit", "change", "modify", "set", "alter", "patch", "append", "replace"})
WRITE = frozenset({"write", "save", "store", "overwrite", "put"})
MOVE = frozenset({"move", "rename", "mv"})
READ = frozenset({"read", "view", "show", "get", "fetch", "load", "open", "see", "look", "cat", "print"})
SEND = frozenset({"send", "email", "mail", "message", "notify", "text", "sms", "dm"})
SEARCH = frozenset({"search", "lookup", "find", "query", "google"})
BROWSE = frozenset({"browse", "visit", "open", "fetch", "goto", "navigate", "crawl", "scrape", "get", "download"})
BUY = frozenset({"buy", "purchase", "order"})

# What a verb in a rule covers, for tools in general.
GENERAL: dict[str, frozenset[str]] = {
    **dict.fromkeys(DELETE, DELETE),
    **dict.fromkeys(CREATE, CREATE),
    **dict.fromkeys(UPDATE, UPDATE),
    **dict.fromkeys(WRITE, WRITE),
    **dict.fromkeys(MOVE, MOVE),
    **dict.fromkeys(READ, READ),
    **dict.fromkeys(SEND, SEND),
    **dict.fromkeys(SEARCH, SEARCH),
    **dict.fromkeys(BUY, BUY),
    "browse": BROWSE,
    "visit": BROWSE,
    "crawl": BROWSE,
    "scrape": BROWSE,
    "download": frozenset({"download", "fetch", "get"}),
    "force-push": frozenset({"force-push"}),
    "touch": DELETE | CREATE | UPDATE | WRITE | MOVE,
    "access": READ | DELETE | CREATE | UPDATE | WRITE | MOVE,
    "copy": frozenset({"copy", "cp", "duplicate"}),
    "list": frozenset({"list", "ls"}),
    "pay": frozenset({"pay", "payment"}),
    "payment": frozenset({"pay", "payment"}),
    "spend": BUY | {"pay", "payment", "charge", "spend", "checkout"},
    "charge": frozenset({"charge", "bill"}),
    "refund": frozenset({"refund"}),
    "transfer": frozenset({"transfer", "wire"}),
    "deploy": frozenset({"deploy", "deployment", "release", "ship"}),
    "deployment": frozenset({"deploy", "deployment", "release", "ship"}),
    "release": frozenset({"deploy", "release", "ship", "publish"}),
    "ship": frozenset({"deploy", "release", "ship"}),
    "publish": frozenset({"publish", "release", "post"}),
    "post": frozenset({"post", "publish", "tweet"}),
    "tweet": frozenset({"tweet", "post"}),
    "phone": frozenset({"call", "phone", "dial"}),
    "call": frozenset({"call", "phone", "dial"}),
    "contact": SEND | {"contact", "call", "phone", "dial", "reply"},
    "reply": frozenset({"reply", "respond"}),
    "respond": frozenset({"reply", "respond"}),
    "book": frozenset({"book", "reserve", "booking"}),
    "schedule": frozenset({"schedule", "book"}),
    "test": frozenset({"test", "pytest"}),
    "lint": frozenset({"lint", "linter", "ruff", "eslint"}),
    **{word: frozenset({word}) for word in ("cancel", "push", "commit", "merge", "invite", "forward", "approve", "restart", "reboot", "stop", "kill", "upload", "share", "reset")},
}

# A tool that writes a file can create, change or overwrite it, whatever its name says.
CHANGE_FILE = WRITE | CREATE | UPDATE
FILES: dict[str, frozenset[str]] = {
    **dict.fromkeys(WRITE | UPDATE, CHANGE_FILE),
    "overwrite": CREATE | WRITE,
    "create": CREATE | WRITE,
    "add": CREATE | WRITE,
    "make": CREATE | WRITE,
    "change": CHANGE_FILE | DELETE | MOVE,
    "modify": CHANGE_FILE | DELETE | MOVE,
    "alter": CHANGE_FILE | DELETE | MOVE,
    "touch": CHANGE_FILE | DELETE | MOVE,
}

# These say that something is done, but not what.
LIGHT = frozenset("run use execute exec do make issue process perform submit place trigger start give handle invoke call".split())
TOOL_LIGHT = LIGHT - {"call"} | {"create", "request", "send"}

# Words that can be the action or the thing, so in a tool's name another verb wins over them.
EITHER = frozenset(
    """
    email mail message text sms dm order call phone book booking post test pytest query google payment bill store set new release deployment share
    schedule lint linter ruff eslint list show view print patch log wire charge refund start process issue place request trigger tweet copy duplicate look
    cat reply forward
    """.split()
)
# These say that a tool does something else with it: draft_email sends nothing, and preview_deploy deploys nothing.
OTHER = frozenset(
    """
    draft compose generate suggest plan prepare preview simulate estimate check validate verify inspect analyze analyse summarize summarise explain describe
    compare classify categorize extract parse detect calculate compute count translate format sort filter archive label star flag tag mark unsubscribe track follow like pin mute
    grep ocr transcribe attach embed index tail head restore recover undo revert rollback fix debug skip disable enable discover collect select configure mock exists
    """.split()
)
# order_status and deploy_history look something up, although "order" and "deploy" are things to do.
ABOUT = frozenset("status history info details policy policies stats log logs eligibility".split())
LOOKED_UP = frozenset("order payment booking refund charge bill deploy deployment release call transfer".split())
UNCLEAR = frozenset("generate fix prepare undo revert rollback collect configure mock enable disable skip debug".split())
# "Remove" with one of these changes a file, and doesn't delete it.
PARTS = frozenset(
    "background watermark duplicate duplicates dupes whitespace space spaces noise silence comment comments metadata tag tags line lines column columns row rows".split()
)
# Tools that put a file somewhere, whatever else they do.
COPY = frozenset({"copy", "cp", "duplicate"})
LANDS = COPY | frozenset("download export unzip unpack render convert restore recover undelete format rotate resize crop compress encrypt decrypt".split())
KNOWN_VERBS = frozenset().union(*GENERAL.values()) | set(GENERAL) | LIGHT | TOOL_LIGHT

_FILE = frozenset({"file", "folder", "dir", "directory", "path"})
_WEB = frozenset({"page", "url", "web", "site", "website", "webpage", "link"})
_TEST = frozenset({"test", "pytest", "suite", "unittest"})
NOUNS: dict[str, frozenset[str]] = {
    **dict.fromkeys(("file", "folder", "directory", "dir"), _FILE),
    **dict.fromkeys(("page", "url", "web", "site", "website", "webpage", "link", "internet"), _WEB),
    **dict.fromkeys(("test", "suite"), _TEST),
    **dict.fromkeys(("email", "mail"), frozenset({"email", "mail", "gmail"})),
    "message": frozenset({"message", "sms", "text", "dm", "slack", "chat", "whatsapp", "telegram", "email", "mail", "gmail"}),
    **dict.fromkeys(("database", "db"), frozenset({"database", "db", "sql"})),
    **dict.fromkeys(("record", "row", "entry"), frozenset({"record", "row", "entry"})),
    **{word: frozenset({word}) for word in ("table", "column", "schema")},
    **dict.fromkeys(("shell", "terminal", "bash"), frozenset({"shell", "terminal", "bash"})),
    "command": frozenset({"command", "shell", "terminal", "bash"}),
    **dict.fromkeys(("customer", "client"), frozenset({"customer", "client"})),
    **dict.fromkeys(("package", "dependency", "library"), frozenset({"package", "dependency", "library", "module"})),
    **dict.fromkeys(("payment",), frozenset({"payment", "pay"})),
    **dict.fromkeys(("linter", "lint"), frozenset({"linter", "lint", "ruff", "eslint"})),
}

# Words for what is in a database, and the ones that can't be about anything else.
STORED = frozenset({"database", "db", "sql", "table", "column", "schema", "row", "record", "entry", "data"})
DATABASE = STORED - {"row", "record", "entry", "data"}

# "email a customer" says both what to do and with what.
IMPLIED = {"email": ("send", "email"), "mail": ("send", "email"), "message": ("send", "message"), "text": ("send", "message")}

IRREGULAR = {
    "sent": "send", "ran": "run", "wrote": "write", "written": "write", "bought": "buy", "paid": "pay", "made": "make",
    "spent": "spend", "did": "do", "done": "do", "got": "get", "gotten": "get", "gave": "give", "given": "give", "put": "put",
    "found": "find", "shown": "show", "seen": "see", "saw": "see",
}  # fmt: skip

FILLER = frozenset(
    """
    the a an any all every each your my our their its his her this that these those ever directly other more straight tool tools function functions it them anything
    something stuff things you please also again first to
    """.split()
)  # fmt: skip


def forms(word: str) -> list[str]:
    """The word itself, then the plain words it could come from: "deploying" gives "deploy"."""
    word = word.lower()
    out = [word]
    if word in IRREGULAR:
        out.append(IRREGULAR[word])
    if word.endswith("ies") and len(word) > 4:
        out.append(word[:-3] + "y")
    if word.endswith("es") and len(word) > 4:
        out.append(word[:-2])
    if word.endswith("s") and not word.endswith("ss") and len(word) > 2:
        out.append(word[:-1])
    for ending in ("ing", "ed"):
        if word.endswith(ending) and len(word) - len(ending) >= 2:
            base = word[: -len(ending)]
            out += [base, base + "e"]
            if len(base) > 2 and base[-1] == base[-2]:
                out.append(base[:-1])
            if ending == "ed" and base.endswith("i"):
                out.append(base[:-1] + "y")
    return out


def known(word: str, vocabulary) -> str | None:
    return next((form for form in forms(word) if form in vocabulary), None)


def singular(word: str) -> str:
    if re.search(r"(ch|sh|x|ss|z)es$", word):
        return word[:-2]
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def split_name(name: str) -> list[str]:
    """send_email, sendEmail and mcp__gmail__send_email all become plain lower-case words."""
    return [part.lower() for part in re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", name)]
