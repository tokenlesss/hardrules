# hardrules, for coding agents

Use it when someone builds an AI agent in Python and wants rules the agent can't break: "never delete X", "ask me before Y", "at most N", "only in this folder", "A before B".

```python
from hardrules import Rules

rules = Rules.load("RULES.md")  # or Rules("- Never delete files in data/")
tools = rules.guard([delete_file, deploy])  # also takes a dict, one function, or works as @rules.guard. Use what it returns
system_prompt += "\n\n" + rules.prompt()
```

Then run `python -m hardrules RULES.md agent.py` (it reads the files and never runs them) and act on it:

- `checked`: read the line under it and confirm that it's what the person meant.
- `NOT checked`: tell the person. Reword the rule, or put the tool's name in backticks. Never tell them that such a rule is enforced.
- `not covered` and `Careful`: tell the person about these too.

Wordings that work: `Never ACTION [in PLACE]`, `Only ACTION in PLACE`, `ACTION at most N`, `Never ACTION more than $N`, `ACTION at most N per hour` (or minute, or day), `Ask me before ACTION` (also `Ask me before ACTION more than N times`), `X is read-only`, `X needs my approval`, `A before B`, `Never ACTION on Fridays`, `Never ACTION after 6pm`, `Only ACTION between 9:00 and 17:00`, `Tests must pass before ACTION`, `Never commit FILE`, `Never call `tool_name``, ``Never run `command` ``, `Never ACTION outside the project folder`, `Never overwrite existing files`, `Never push to main`, `Never delete anything in the database`, `Only run SELECT queries`. One rule per line. A heading or a line such as `Never:`, `Ask me before:` or `Before deploying:` counts for each line of the list under it. A place can have an exception, with its whole path: `Never ACTION in data/ except in data/tmp/`. No other "unless", "except" or "if". `data/` means every folder with that name, and `./data/` only the one in the project folder.

- For "tests must pass", the test tool has to return the output of the test command, its exit code, or `True` or `False`.
- With a toolkit, guard the function first and make it a tool after: `@function_tool` above `@rules.guard`. Don't pass finished tool objects to `guard`.
- For one dispatcher function, use `rules.guard_runner(run_tool, TOOLS)`.
- A blocked call returns `Blocked`, a string to pass back to the model as the tool result. Use `Rules(..., on_block="raise")` to get `RuleBroken` instead, or pass an exception of the toolkit: `on_block=ToolError` for MCP tools that return something other than text.
- Inputs may come in a dict, a dataclass, a Pydantic model or `**inputs`. Name what is inside plainly: `path`, `to`, `amount`, `url`, `command`. Without such a name, the call is blocked or the rule is NOT checked.
- "At most 3 files" counts each item when one call takes a list. "At most 3 times" counts calls.
- Call `rules.check_answer(text)` before showing a final answer. Rules about answers do nothing without it.
- Call `rules.reset()` for each new conversation, or use `with rules.new_run():` when several run at once.
- Rules about files, git pushes and databases also cover common commands in a shell tool (an input named `command` or `cmd`), code in a Python tool, and queries in an SQL tool. Unusual commands get through, so prefer separate tools over a shell where you can.
- `hardrules usage on` is for the person to run, not you.
- In a test: `assert rules.unchecked == []`, and `assert rules.check_call("delete_file", "data/a.csv")` for a call that must be stopped. `check_call` runs nothing and returns `None` if the call is fine.
- `ask` must return exactly `True` to allow a call. For async tools it may be async.
