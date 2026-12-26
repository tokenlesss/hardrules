"""Rules your AI agent can't skip. Write them in plain English, and code checks them before a tool runs."""

from ._rules import Blocked, RuleBroken, Rules, RuleStatus

__all__ = ["Blocked", "RuleBroken", "RuleStatus", "Rules"]
__version__ = "0.1.0"
