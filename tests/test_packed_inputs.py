"""Tools that get their inputs in a dict, a model or a list, and calls about many things at once."""

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, NamedTuple, TypedDict

import pytest

from hardrules import Blocked, Rules
from hardrules._inputs import tool_from_schema

NEVER = "Never delete files in data/"


@dataclass
class Request:
    path: str
    force: bool = False


class Named(NamedTuple):
    path: str


class Typed(TypedDict):
    path: str


class Model:
    """Has the parts of a Pydantic model that matter here."""

    model_fields = {"path": None}  # noqa: RUF012

    def __init__(self, path):
        self.path = path


def by_keywords():
    def delete_file(**inputs): ...

    return delete_file, lambda path: ((), {"path": path})


def by_plain_dict():
    def delete_file(args): ...

    return delete_file, lambda path: (({"path": path},), {})


def by_typed_dict():
    def delete_file(options: dict[str, Any]): ...

    return delete_file, lambda path: (({"file_path": path},), {})


def by_mapping_or_none():
    def delete_file(request: Mapping[str, str] | None = None): ...

    return delete_file, lambda path: (({"path": path},), {})


def by_dataclass():
    def delete_file(request: Request): ...

    return delete_file, lambda path: ((Request(path),), {})


def by_dataclass_given_as_dict():
    def delete_file(what: Request): ...

    return delete_file, lambda path: (({"path": path},), {})


def by_model():
    def delete_file(what: Model): ...

    return delete_file, lambda path: ((Model(path),), {})


def by_named_tuple():
    def delete_file(what: Named): ...

    return delete_file, lambda path: ((Named(path),), {})


def by_typeddict():
    def delete_file(what: Typed): ...

    return delete_file, lambda path: (({"path": path},), {})


def by_many():
    def delete_files(*paths): ...

    return delete_files, lambda path: (("fine.txt", path), {})


def by_list_of_dicts():
    def delete_files(items: list[dict]): ...

    return delete_files, lambda path: (([{"path": "fine.txt"}, {"path": path}],), {})


def by_plain_list():
    def delete_files(items: list): ...

    return delete_files, lambda path: ((["fine.txt", path],), {})


def by_text_with_json():
    def delete_file(args): ...

    return delete_file, lambda path: ((json.dumps({"path": path}),), {})


def by_text():
    def delete_file(args): ...

    return delete_file, lambda path: ((path,), {})


def by_dict_in_dict():
    def delete_file(args: dict): ...

    return delete_file, lambda path: (({"request": {"path": path}},), {})


WAYS = [value for name, value in list(globals().items()) if name.startswith("by_")]


@pytest.mark.parametrize("way", WAYS, ids=lambda way: way.__name__)
def test_a_path_is_seen_however_it_comes(way):
    function, given = way()
    rules = Rules(NEVER)
    [tool] = rules.guard([function])
    assert not rules.unchecked, rules.report()
    args, inputs = given("data/a.csv")
    blocked = tool(*args, **inputs)
    assert isinstance(blocked, Blocked) and "data/a.csv" in blocked
    assert isinstance(rules.check_call(function.__name__, *args, **inputs), Blocked)
    args, inputs = given("notes/a.csv")
    assert tool(*args, **inputs) is None and rules.check_call(function.__name__, *args, **inputs) is None


def test_a_call_without_a_path_is_not_waved_through():
    def delete_file(**inputs): ...

    [tool] = Rules(NEVER).guard([delete_file])
    assert "I can't find a path in this call. Give it by name, such as path=." in tool(where="data/a.csv")


def test_other_packed_inputs():
    sent = []

    def send_email(message: dict):
        sent.append(message)

    def run_shell(**inputs): ...
    def refund(payment: dict): ...
    def open_page(options: dict): ...

    rules = Rules("""
    - Only email people at example.com
    - Never delete files in data/
    - Never refund more than $100
    - Only open pages on example.com
    """)
    email, shell, pay, page = rules.guard(send_email, run_shell, refund, open_page)
    assert not rules.unchecked, rules.report()
    assert isinstance(email({"to": "a@evil.com"}), Blocked) and email({"to": "a@example.com"}) is None and len(sent) == 1
    assert isinstance(email({"to": "a@example.com", "bcc": ["b@evil.com"]}), Blocked)
    assert isinstance(shell(command="rm -rf data"), Blocked) and shell(command="ls") is None
    assert "could not be read" in shell(line="rm -rf data")  # nobody knows that "line" is the command
    assert isinstance(pay({"amount": 101}), Blocked) and pay({"amount": 100}) is None
    assert isinstance(page({"url": "https://evil.com"}), Blocked) and page({"url": "https://example.com/a"}) is None


def test_what_a_tool_works_on_is_not_an_input():
    def write_file(path, content): ...
    def save_json(path, data: dict): ...
    def delete_file(ctx, path): ...

    write, save, delete = Rules("Never write files in data/\nNever delete files in data/").guard(write_file, save_json, delete_file)
    assert write("a.txt", {"path": "data/a.csv"}) is None
    assert save("a.json", {"path": "data/a.csv", "file": "data/b.csv"}) is None
    assert delete(Request("data/a.csv"), "a.txt") is None


def test_files_by_name_in_a_dict(tmp_path):
    def write_files(files: dict[str, str]): ...

    [write] = Rules("Only write files in output/", root=tmp_path).guard([write_files])
    assert write({"output/a.txt": "one", "output/b.txt": "two"}) is None
    assert "src/a.py" in write({"output/a.txt": "one", "src/a.py": "two"})


def test_a_method_can_be_guarded_in_its_class():
    rules = Rules(NEVER)

    class Files:
        @rules.guard
        def delete_file(self, path):
            return f"deleted {path}"

    assert isinstance(Files().delete_file("data/a.csv"), Blocked) and Files().delete_file("a.txt") == "deleted a.txt"
    assert isinstance(rules.check_call("delete_file", "data/a.csv"), Blocked) and rules.check_call("delete_file", "a.txt") is None


# One function for every tool -----------------------------------------------------------------------------------------


def test_nested_inputs_in_a_tool_description():
    schema = {
        "type": "object",
        "properties": {"request": {"$ref": "#/$defs/Request"}, "note": {"type": "string"}},
        "$defs": {"Request": {"type": "object", "properties": {"path": {"type": "string"}}}},
    }
    assert tool_from_schema("delete_file", schema).params == ("path", "note")
    several = {"properties": {"items": {"anyOf": [{"type": "array", "items": {"type": "object", "properties": {"path": {}}}}, {"type": "null"}]}}}
    assert tool_from_schema("delete_files", several).params == ("path",)
    assert tool_from_schema("delete_file", {"properties": {"options": {"type": "object"}}}).open
    assert not tool_from_schema("save_json", {"properties": {"path": {}, "data": {"type": "object"}}}).open

    rules = Rules(NEVER)
    run = rules.guard_runner(lambda name, inputs: "ok", [{"name": "delete_file", "inputSchema": schema}])
    assert not rules.unchecked
    assert isinstance(run("delete_file", {"request": {"path": "data/a.csv"}}), Blocked)
    assert run("delete_file", '{"request": {"path": "a.txt"}}') == "ok"


# Many things at once -------------------------------------------------------------------------------------------------


def test_a_list_counts_as_many():
    def delete_files(paths): ...

    rules = Rules("Delete at most 3 files")
    [delete] = rules.guard([delete_files])
    assert "each one in a list counts" in rules.report()
    assert "This call is about 4 at once, and only 3 are left." in delete(["a", "b", "c", "d"])
    assert delete(["a", "b"]) is None
    assert "only 1 is left" in delete(["c", "d"])
    assert delete(["c"]) is None
    assert "already run 3 times" in delete(["d"])


def test_many_in_an_hour():
    def send_emails(messages: list[dict]): ...

    [send] = Rules("Send at most 3 emails per hour").guard([send_emails])
    mail = {"to": "a@example.com"}
    assert send([mail] * 2) is None
    assert "Take 1 or fewer" in send([mail] * 2)


def test_one_email_to_a_team_is_one_email():
    def send_email(to, tags=()): ...

    rules = Rules("Send at most 2 emails")
    [send] = rules.guard([send_email])
    assert send(["a@example.com", "b@example.com", "c@example.com"], tags=["x", "y", "z"]) is None
    assert send("a@example.com") is None
    assert isinstance(send("a@example.com"), Blocked)


def test_calls_and_steps_are_counted_as_calls():
    def delete_files(paths): ...

    [delete] = Rules("Call `delete_files` at most 2 times\nStop after 5 steps").guard([delete_files])
    assert delete(["a", "b", "c", "d", "e", "f"]) is None


def test_amounts_in_a_list_add_up():
    def refund(amounts): ...

    [total] = Rules("Refund at most $200 in total").guard([refund])
    assert "That would make 300 in this run." in total([100, 100, 100])
    assert total([100, 50]) is None and isinstance(total([51]), Blocked)
    [each] = Rules("Never refund more than $100").guard([refund])
    assert "amounts adds up to 120" in each([60, 60]) and each([60, 40]) is None


# Tools that hand back their result piece by piece --------------------------------------------------------------------


def test_a_blocked_stream_gives_the_reason_once():
    def read_file(path):
        yield "a"
        yield "b"

    [read] = Rules("Never read files in data/").guard([read_file])
    assert list(read("notes.txt")) == ["a", "b"]
    [blocked] = read("data/a.csv")
    assert isinstance(blocked, Blocked)


def test_a_blocked_async_stream_gives_the_reason_once():
    async def read_file(path):
        yield "a"
        yield "b"

    async def run_tests():
        yield "1 failed, "
        yield "2 passed in 0.1s"

    def deploy():
        return "live"

    read, tests, go = Rules("Never read files in data/\nTests must pass before deploying").guard(read_file, run_tests, deploy)

    async def all_of(stream):
        return [part async for part in stream]

    assert asyncio.run(all_of(read("notes.txt"))) == ["a", "b"]
    [blocked] = asyncio.run(all_of(read("data/a.csv")))
    assert isinstance(blocked, Blocked)
    asyncio.run(all_of(tests()))
    assert "The tests failed" in go()
