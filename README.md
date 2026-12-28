# hardrules

You wrote rules for your AI agent, and it broke one anyway. hardrules checks them in code, before a tool runs. You write them in plain English.

<video src="https://github.com/user-attachments/assets/3284efa8-617d-45b1-bd61-10fa2f84bc84" controls width="720">
  <a href="https://github.com/user-attachments/assets/3284efa8-617d-45b1-bd61-10fa2f84bc84"><img src="https://raw.githubusercontent.com/tokenlesss/hardrules/main/docs/video.png" alt="Watch the video, 50 seconds: an agent breaks its written rules, and hardrules stops it before the tool runs." width="720"></a>
</video>

```python
from hardrules import Rules

rules = Rules("""
- Never delete files in data/
- Run the tests before deploying
- Send at most 3 emails
- Be polite to customers
""")

# These four are your own functions. Give your agent the ones that guard() returns.
tools = rules.guard([delete_file, run_tests, deploy, send_email])
```

Install it with `pip install hardrules`, then run `hardrules demo` to see an agent get stopped. It has no dependencies, needs no account or API key, and never calls an AI model.

## What you see

`print(rules.report())` tells you what each rule does, and which rules code can't check:

```
3 of 4 rules are checked by code.

checked      Never delete files in data/
             -> blocks delete_file when the path is in data/
checked      Run the tests before deploying
             -> blocks deploy until run_tests has run, and again after files change
checked      Send at most 3 emails
             -> blocks send_email after 3 calls in one run
NOT checked  Be polite to customers
             -> Code can't measure this

The rules that are not checked are still in rules.prompt(), but nothing stops the model from breaking them.
```

Read it once after you write your rules. If a rule has even one word that hardrules doesn't understand, it says NOT checked instead of guessing.

When the agent breaks a rule, the tool doesn't run. The model gets this instead of a result, so it can do better:

```
Blocked by a rule: "Run the tests before deploying"
deploy was not run. Not run yet: run_tests. Call run_tests first, then try again.
```

## Rules it can check

| You write | What happens |
| --- | --- |
| Never delete files in `data/` | Blocked in that folder, also through `../` and links |
| Never delete files in `data/` except in `data/tmp/` | The same, but fine in `data/tmp/` |
| Only write files in `output/` | Blocked everywhere else |
| Never write files outside the project folder | The same, for the folder your program runs in |
| Never overwrite existing files | Blocked if the file is already there. New files are fine |
| Only email people at `example.com` | Blocked if any address is somewhere else |
| Never push to main | Blocked for that branch |
| Run the tests before deploying | Blocked until the tests have run, and again after a file changes |
| Tests must pass before deploying | The same, and blocked when the result says that a test failed |
| Read a file before editing it | Blocked for each file that wasn't read |
| Ask me before sending an email | You get a yes or no question first |
| Ask me before refunding more than $100 | The same, only above that amount |
| Refund at most $200 in total | Blocked once the sum goes over |
| Ask me before refunding more than $500 in total | You get a question once the sum goes over |
| Send at most 3 emails | Blocked after 3, also if one call sends a whole list |
| Send at most 5 emails per hour | Blocked after 5 in any hour. Also per minute or day |
| Stop after 20 steps | Blocked after 20 tool calls, whether they ran or not |
| Never deploy on Fridays | Blocked on that day |
| Never deploy to production after 4pm | Blocked there and then. "Only between 9:00 and 17:00" and "on Friday afternoon" work too |
| Never call `drop_table` | Blocked, always |
| Never run `sudo` | Blocked if a command has it |

It finds the right tool from your function names, so "delete files" finds `delete_file(path)`. If it can't, put the name in backticks: Never call `` `purge_v2` ``.

Other wordings work too: "Refunds over $100 need my approval", "`data/` is read-only", "Stay inside the project folder". The report shows how each rule was read.

Lists work the way you'd write them for a person. What stands above a list counts for each line in it, as a heading, a line or a bullet:

```
## Never
- Delete files in data/
- Push to main

Do not modify:
- migrations/

Ask me before:
- Deploying
- Sending emails
```

`data/` means every folder with that name, also `src/data/`. Write `./data/` for only the one in your project folder.

### Agents with a shell, Python or SQL tool

Such a tool can do what all the others do, so hardrules reads what it's about to run:

| You write | Also blocked |
| --- | --- |
| Never delete files in `data/` | `rm -rf data`, `cd data && rm a.csv`, `find data -delete`, `shutil.rmtree("data")` in Python, and scripts that do this |
| Never push to main | `git push origin main`, and `git push` while you're on main |
| Never delete anything in the database | `DELETE`, `DROP` and `TRUNCATE`, also through `psql -c` |
| Never commit `.env` | `git add .env`, and `git add .` if it would take it along |
| Only run SELECT queries | Any SQL that changes something |
| Never run DELETE without a WHERE clause | `DELETE FROM users` |

With "Run the tests before deploying", commands such as `pytest` and `npm test` count as the tests if you have no tool for them. Changing notes, such as a `.md` file, doesn't mean the tests have to run again.

Some rules are about the answer, not a tool. Check those before you show it:

```python
problem = rules.check_answer(answer)  # None if all is well
if problem:
    messages.append({"role": "user", "content": problem})
```

That covers "Run the tests before you say you're done", "Run the tests after editing files", "Never say "guaranteed"" and "Keep answers under 200 words".

## Fitting it into your agent

- **Give the model the rules too:** put `rules.prompt()` in the system prompt.
- **Rules in a file:** `Rules.load("RULES.md")`. `AGENTS.md` works as well.
- **Agent toolkits:** guard the function first, then make it a tool. Tested with the OpenAI Agents SDK, LangChain, LangGraph, the Anthropic SDK, MCP servers and Pydantic AI.

  ```python
  @function_tool
  @rules.guard
  def delete_file(path: str) -> str: ...
  ```

- **One function that runs every tool:** `run_tool = rules.guard_runner(run_tool, TOOLS)`, where `TOOLS` is the list you send to the model.
- **Inputs in one bundle:** `delete_file(request)` works too, if `request` is a dict, a dataclass or a Pydantic model with a `path` in it. So does `delete_file(**inputs)`. If a call then has no path that hardrules can find, it's blocked.
- **"Ask me" rules:** in a terminal, the question appears there. Anywhere else, pass your own: `Rules(text, ask=my_function)`. It gets the question and returns `True` or `False`. With nobody to ask, the answer is no.
- **Errors instead of text:** a stopped call returns the reason as text. If your tool has to return something else, such as a dict in an MCP server, pass the error that your toolkit shows to the model: `Rules(text, on_block=ToolError)`. `on_block="raise"` raises `RuleBroken`.
- **More than one conversation at once:** wrap each in `with rules.new_run():` so that counts don't mix.
- **See the report without running your agent:** `python -m hardrules RULES.md agent.py`
- **Try a call without making it:** add `--try "delete_file('data/a.csv')"` to that command. In a test, use `rules.check_call("delete_file", "data/a.csv")`, which returns `None` if no rule stops it.

## Good to know

- It only sees tools that you guard.
- A shell or Python tool can still get around rules with an unusual command, or with a program that does the work. The report warns you when you have one.
- "Run the tests before deploying" checks that the tests ran. "Tests must pass before deploying" also reads what your test tool returns: the output of pytest, unittest, Jest, Vitest, Mocha, Go, Cargo and similar, an exit code, or `True` and `False`. If the result doesn't say, the call stays blocked and the message tells why.
- Rules that code can't check are named in the log as soon as you guard your tools, each with the reason. Nothing stops an agent that breaks them.
- Times go by the clock of the computer that runs your agent.
- Counts and amounts are for one run. "Per hour" and "per day" count over all runs, but start again when your program restarts.
- It reads English rules only.
- It's a guardrail for honest mistakes, not a security wall. Keep using read-only keys and limited accounts.
- It's tested with scripted tool calls, not yet with a live AI model.

## Usage counts

They're off. If you'd like to help, `hardrules usage on` counts things like how many calls each kind of rule stopped, and shows the full list before you say yes. It never keeps your rules, prompts, file names or an ID. There is nowhere to send the counts yet, so they stay on your computer. `hardrules usage` shows them, and `hardrules usage off` deletes them.

---

It's made for agents you build in Python. To hold Claude Code, Codex or Cursor to your `AGENTS.md`, look at [obey](https://github.com/B0yko/obey), which turns those rules into hooks.

This is an early version, so names and output may still change. MIT licence.

## Disclaimer

hardrules comes as is, without any warranty. You use it at your own risk. As far as the law allows, its author isn't liable for any damage or loss that comes from using it. hardrules can miss an action that breaks a rule, so don't make it your only protection. The full terms are in the [LICENSE](https://github.com/tokenlesss/hardrules/blob/main/LICENSE) file.
