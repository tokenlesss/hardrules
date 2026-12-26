"""The guard with the real agent toolkits. Each test is skipped if that toolkit isn't installed. No model is called."""

import asyncio
import json
from dataclasses import dataclass

import pytest

from hardrules import Rules

RULES = "Never delete files in data/\nRun the tests before deploying"


def delete_file(path: str) -> str:
    """Delete a file.

    Args:
        path: the file to delete
    """
    return f"deleted {path}"


def test_openai_agents():
    agents = pytest.importorskip("agents")
    from agents.tool_context import ToolContext

    rules = Rules(RULES)
    tool = agents.function_tool(rules.guard(delete_file))
    assert tool.name == "delete_file"
    assert list(tool.params_json_schema["properties"]) == ["path"]

    def call(path):
        arguments = json.dumps({"path": path})
        return asyncio.run(tool.on_invoke_tool(ToolContext(context=None, tool_name="delete_file", tool_call_id="1", tool_arguments=arguments), arguments))

    assert call("data/a").startswith("Blocked by a rule")
    assert call("b") == "deleted b"


def test_langchain():
    tools = pytest.importorskip("langchain_core.tools")
    rules = Rules(RULES)

    @tools.tool
    @rules.guard
    def delete_file(path: str) -> str:
        """Delete a file."""
        return f"deleted {path}"

    message = delete_file.invoke({"type": "tool_call", "id": "1", "name": "delete_file", "args": {"path": "data/a"}})
    assert message.content.startswith("Blocked by a rule")
    assert delete_file.invoke({"path": "b"}) == "deleted b"


def test_langgraph_node():
    prebuilt = pytest.importorskip("langgraph.prebuilt")
    graph = pytest.importorskip("langgraph.graph")
    messages = pytest.importorskip("langchain_core.messages")
    rules = Rules(RULES)
    builder = graph.StateGraph(graph.MessagesState)
    builder.add_node("tools", prebuilt.ToolNode([rules.guard(delete_file)]))
    builder.add_edge(graph.START, "tools")
    asked = messages.AIMessage("", tool_calls=[{"id": "1", "name": "delete_file", "args": {"path": "data/a"}}])
    result = builder.compile().invoke({"messages": [asked]})
    assert result["messages"][-1].content.startswith("Blocked by a rule")


def test_anthropic():
    anthropic = pytest.importorskip("anthropic")
    tool = anthropic.beta_tool(Rules(RULES).guard(delete_file))
    assert tool.name == "delete_file"
    assert tool.call({"path": "data/a"}).startswith("Blocked by a rule")
    assert tool.call({"path": "b"}) == "deleted b"


def test_mcp():
    server = pytest.importorskip("mcp.server")
    make = getattr(server, "MCPServer", None) or pytest.importorskip("mcp.server.fastmcp").FastMCP
    app = make("files")
    app.tool()(Rules(RULES).guard(delete_file))
    result = asyncio.run(app.call_tool("delete_file", {"path": "data/a"}))
    assert "Blocked by a rule" in str(result)
    assert "deleted b" in str(asyncio.run(app.call_tool("delete_file", {"path": "b"})))


def test_mcp_with_a_tool_that_returns_a_dict():
    exceptions = pytest.importorskip("mcp.server.mcpserver.exceptions")
    from mcp import Client
    from mcp.server import MCPServer

    def delete_file(path: str) -> dict[str, str]:
        return {"deleted": path}

    app = MCPServer("files")
    app.tool()(Rules(RULES, on_block=exceptions.ToolError).guard(delete_file))

    async def call(path):
        async with Client(app) as client:
            return await client.call_tool("delete_file", {"path": path})

    blocked = asyncio.run(call("data/a"))
    assert blocked.is_error and "Never delete files in data/" in blocked.content[0].text
    assert asyncio.run(call("b")).structured_content == {"deleted": "b"}


def test_pydantic_ai():
    ai = pytest.importorskip("pydantic_ai")
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    seen = []

    def model(messages, _):
        if len(messages) == 1:
            return ModelResponse(parts=[ToolCallPart("delete_file", {"path": "data/a"})])
        seen.append(messages[-1].parts[0].content)
        return ModelResponse(parts=[TextPart("done")])

    agent = ai.Agent(FunctionModel(model), tools=[Rules(RULES).guard(delete_file)])
    agent.run_sync("Clean up")
    assert seen[0].startswith("Blocked by a rule")


def test_inputs_in_a_pydantic_model():
    pydantic = pytest.importorskip("pydantic")
    agents = pytest.importorskip("agents")
    from agents.tool_context import ToolContext

    class Request(pydantic.BaseModel):
        path: str
        force: bool = False

    @dataclass
    class Shop:
        path: str = "data/shop.db"  # what the program itself works with, not an input from the model

    rules = Rules(RULES)

    @agents.function_tool
    @rules.guard
    def delete_file(context: agents.RunContextWrapper[Shop], request: Request) -> str:
        return f"deleted {request.path}"

    @agents.function_tool
    @rules.guard
    def delete_files(requests: list[Request]) -> str:
        return f"deleted {len(requests)}"

    assert rules.unchecked == ["Run the tests before deploying"]

    def call(tool, inputs):
        arguments = json.dumps(inputs)
        return asyncio.run(tool.on_invoke_tool(ToolContext(context=Shop(), tool_name=tool.name, tool_call_id="1", tool_arguments=arguments), arguments))

    assert call(delete_file, {"request": {"path": "data/a"}}).startswith("Blocked by a rule")
    assert call(delete_file, {"request": {"path": "b"}}) == "deleted b"
    assert call(delete_files, {"requests": [{"path": "b"}, {"path": "data/a"}]}).startswith("Blocked by a rule")
    assert call(delete_files, {"requests": [{"path": "b"}, {"path": "c"}]}) == "deleted 2"
