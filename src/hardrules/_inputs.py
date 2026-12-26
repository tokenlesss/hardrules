"""What a call gives a tool, also when it comes packed: delete_file({"path": "a.txt"}), send(Mail(to="a@b.c")), f(**inputs)."""

from __future__ import annotations

import collections.abc
import importlib
import inspect
import json
import re
import sys
import types
import typing
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from ._tools import UNKNOWN, Tool
from ._words import singular, split_name

# A dict with one of these names holds inputs. One called "data" or "content" is what a tool works on, and a key "path"
# in there means nothing.
_PACKS = frozenset(
    "args arguments kwargs params parameters input inputs options opts request req payload call batch entry item message mail email file payment transfer order refund charge purchase invoice ticket issue event task post action step".split()
)
_NO_PACKS = frozenset(
    "self cls ctx context state runtime session store deps callback callbacks config wrapper data content contents body text json metadata meta headers header record row schema variables env result".split()
)
_BARE = frozenset("args arguments kwargs params parameters options payload request req".split())  # sure to be a dict, also without a type
_LISTS = frozenset("item path file filename id entry batch list name url message email mail recipient request input amount to".split())


class Inputs(dict[str, Any]):
    """The inputs by name, and how many things the call is about: 5 for delete_files([five paths])."""

    many: int = 1


def _word(param: str) -> str:
    words = split_name(param)
    return singular(words[-1]) if words else ""


def _is_pack(param: str) -> bool:
    words = split_name(param)
    return bool(words) and bool({words[-1], singular(words[-1])} & _PACKS) and not _NO_PACKS & set(words)


def _fields_of(kind: Any) -> tuple[str, ...]:
    """The names in a dataclass, a Pydantic model, a TypedDict, a NamedTuple or an attrs class."""
    for one in (kind, *typing.get_args(kind)):  # also in list[Mail], Mail | None and Annotated[Mail, "..."]
        if typing.get_origin(one) is not None and one is not kind:
            found = _fields_of(one)
            if found:
                return found
        if not inspect.isclass(one) or one in (str, dict, list) or re.search(r"Context|Runtime|Config|State|Session|Deps", one.__name__):
            continue  # RunContext and the like come from the toolkit, not from the model
        for name in ("model_fields", "__dataclass_fields__", "_fields"):
            names = getattr(one, name, None)
            if names and isinstance(names, (Mapping, tuple)):
                return tuple(names)
        if typing.is_typeddict(one):
            return tuple(one.__annotations__)
        if hasattr(one, "__attrs_attrs__"):
            return tuple(field.name for field in one.__attrs_attrs__)
    return ()


def _is_dict(kind: Any) -> bool:
    if isinstance(kind, str):
        return kind.replace("typing.", "").lower().startswith(("dict", "mapping", "list[dict", "list[mapping"))
    if kind in (list, tuple):
        return True  # a list of what? It may well be dicts
    origin = typing.get_origin(kind) or kind
    if origin in (dict, collections.abc.Mapping, collections.abc.MutableMapping):
        return True
    return origin in (list, tuple, typing.Union, types.UnionType, collections.abc.Sequence, collections.abc.Iterable) and any(_is_dict(one) for one in typing.get_args(kind))


def signature_of(function: Callable[..., Any]) -> inspect.Signature:
    if sys.version_info < (3, 14):
        return inspect.signature(function)
    # From 3.14 on, a type that is only imported for the type checker would fail right here.
    return inspect.signature(function, annotation_format=importlib.import_module("annotationlib").Format.FORWARDREF)


def tool_from(name: str, function: Callable[..., Any], signature: inspect.Signature) -> Tool:
    """What can be known about the inputs before the first call."""
    try:
        hints = typing.get_type_hints(function)
    except (NameError, TypeError, AttributeError, SyntaxError, ValueError, ImportError):  # a type that exists only for the type checker
        hints = {}
    params: list[str] = []
    packs: list[str] = []
    defaults: dict[str, object] = {}
    is_open = False
    for param, about in signature.parameters.items():
        if about.kind is about.VAR_KEYWORD:
            is_open = True
            continue
        kind = hints.get(param, about.annotation)
        fields = () if _NO_PACKS & set(split_name(param)) else _fields_of(kind)
        params += fields or (param,)
        packs += (param,) if fields else ()
        if not fields and takes_dict(param, kind, about.annotation is about.empty):
            is_open = True
        if about.default is not about.empty:
            defaults[param] = about.default
    return Tool(name, tuple(dict.fromkeys(params)), defaults, open=is_open, packs=tuple(packs))


def takes_dict(param: str, kind: Any, untyped: bool) -> bool:
    return (untyped and param.lower() in _BARE) or (_is_pack(param) and _is_dict(kind))


def tool_from_schema(name: str, schema: Mapping[str, Any]) -> Tool:
    """The same for the description that goes to the model."""
    named = schema.get("$defs") or schema.get("definitions") or {}

    def look_up(one: Any) -> Mapping[str, Any]:
        for _ in range(5):
            if not isinstance(one, Mapping):
                return {}
            other = one.get("$ref")
            if isinstance(other, str):
                one = named.get(other.rpartition("/")[2])
            elif one.get("type") == "array" and "items" in one:
                one = one["items"]
            else:
                options = [option for option in (*(one.get("anyOf") or ()), *(one.get("oneOf") or ()), *(one.get("allOf") or ())) if option != {"type": "null"}]
                if len(options) != 1:
                    return one
                one = options[0]
        return {}

    params: list[str] = []
    packs: list[str] = []
    is_open = False
    inputs = schema.get("properties") or {}
    for param, about in inputs.items():
        inner = look_up(about)
        fields = inner.get("properties") or {}
        if _NO_PACKS & set(split_name(param)):
            fields = {}
        params += tuple(fields) or (param,)
        packs += (param,) if fields else ()
        is_open = is_open or (not fields and inner.get("type") == "object" and _is_pack(param))
    defaults = {param: about["default"] for param, about in inputs.items() if isinstance(about, Mapping) and "default" in about}
    return Tool(name, tuple(dict.fromkeys(params)), defaults, open=is_open, packs=tuple(packs))


def _opened(value: Any, *, text: bool) -> Mapping[Any, Any] | None:
    """A dict, or anything that holds named values, as a dict."""
    if isinstance(value, Mapping):
        return value
    if isinstance(value, str):
        if text and value.lstrip()[:1] == "{":
            try:
                found = json.loads(value)
            except (ValueError, RecursionError):
                return None
            return found if isinstance(found, dict) else None
        return None
    if inspect.isclass(value):
        return None
    fields = _fields_of(type(value))
    if not fields:
        return None
    return {**{name: getattr(value, name, None) for name in fields}, **(getattr(value, "model_extra", None) or {})}


def unpack(tool: Tool, inputs: Mapping[str, Any]) -> Inputs:
    """The inputs with every pack opened, so that a rule sees the path in {"path": "a.txt"}."""
    out = Inputs(inputs)
    out.many = _how_many(tool, inputs)
    for _ in range(3):  # a pack in a pack
        packs: dict[str, list[Mapping[Any, Any]]] = {}
        for param, value in out.items():
            if _NO_PACKS & set(split_name(param)):
                continue
            pieces = list(value) if isinstance(value, (list, tuple)) and not hasattr(value, "_fields") else [value]
            known = param in tool.packs or _is_pack(param)
            opened = [_opened(piece, text=known) for piece in pieces]
            found = [one for one in opened if one]
            if found and len(found) == len(pieces) and (known or not all(isinstance(piece, (Mapping, str)) for piece in pieces)):
                packs[param] = found
        if not packs:
            break
        for param, found in packs.items():
            if Tool("", (param,)).inputs("path") and not all(isinstance(key, str) and key.isidentifier() for one in found for key in one):
                out[param] = [key for one in found for key in one]  # write_files({"a.txt": "text", "b.txt": "text"})
                continue
            del out[param]
            for one in found:
                for key, value in one.items():
                    _add(out, str(key), value, several=len(found) > 1)
        out.many = max(out.many, _how_many(tool, out))
    if tool.open:
        _name_the_rest(tool, out)
    return out


def _name_the_rest(tool: Tool, out: Inputs) -> None:
    """delete_file(args="a.txt") didn't get a dict after all. Then the text is what the tool is about."""
    for kind, name in (("path", "path"), ("command", "command"), ("url", "url"), ("email", "to")):
        if UNKNOWN in Tool(tool.name, tuple(out), open=True).inputs(kind):
            texts = [
                param
                for param, value in out.items()
                if _is_pack(param) and (isinstance(value, str) or (isinstance(value, (list, tuple)) and value and all(isinstance(one, str) for one in value)))
            ]
            if len(texts) == 1 and (kind != "email" or "@" in str(out[texts[0]])):
                out[name] = out.pop(texts[0])
                return


def _add(out: Inputs, key: str, value: Any, *, several: bool) -> None:
    if key in out:
        before = out[key]
        out[key] = [*(before if isinstance(before, (list, tuple)) else [before]), *(value if isinstance(value, (list, tuple)) else [value])]
    else:
        out[key] = [value] if several else value


def _how_many(tool: Tool, inputs: Mapping[str, Any]) -> int:
    """delete_files takes several files at once, so one call can go over "at most 3 files"."""
    about = {singular(word) for word in tool.words}
    takes_many = any(singular(word) != word for word in tool.words)
    sizes = [
        len(value)
        for param, value in inputs.items()
        if isinstance(value, (list, tuple, set, frozenset, Mapping))
        and ((takes_many and _word(param) in _LISTS | about) or (_word(param) in ("path", "file", "filename") and ("file" in about or about <= tool.verbs)))
        and (not isinstance(value, Mapping) or not all(isinstance(key, str) and key.isidentifier() for key in value))
    ]
    return max(sizes, default=1) or 1


def without_self(function: Callable[..., Any], params: Iterable[str]) -> str | None:
    """The name of the first input of a method, which is the object it belongs to."""
    first = next(iter(params), None)
    return first if first in ("self", "cls") and "." in getattr(function, "__qualname__", "") else None
