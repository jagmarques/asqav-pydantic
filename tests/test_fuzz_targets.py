"""The hooks keep the tool call intact for odd values and API answers."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import patch

import pytest
from pydantic_ai.capabilities.hooks import Hooks

from asqav_pydantic import AsqavHooks
from tests import fuzz_targets

SPEC = {
    "event": "before",
    "tool": "local_status",
    "args": [],
    "result": "text",
    "error": "plain",
    "signer": "signs",
    "raised": "asqav_error",
    "status": 200,
    "body": len(fuzz_targets.BODIES) - 1,
    "transport_error": False,
}
UNPRINTABLE = ["big_int", "deep_list", "unprintable_value", "unprintable_recursion"]


def broken_rule(**changes):
    return asyncio.run(fuzz_targets.run({**SPEC, **changes}))


def _bad_capability(event: str, handler: Any) -> Any:
    def _capability(self: AsqavHooks) -> Hooks:
        hooks = Hooks()
        if event == "before":

            @hooks.on.before_tool_execute
            def _before(
                ctx: Any, /, *, call: Any, tool_def: Any, args: dict[str, Any]
            ) -> dict[str, Any]:
                return handler(self, call, args)

        elif event == "after":

            @hooks.on.after_tool_execute
            def _after(
                ctx: Any, /, *, call: Any, tool_def: Any, args: dict[str, Any], result: Any
            ) -> Any:
                return handler(self, call, args, result)

        else:

            @hooks.on.tool_execute_error
            def _on_error(
                ctx: Any, /, *, call: Any, tool_def: Any, args: dict[str, Any], error: Exception
            ) -> Any:
                return handler(self, call, args, error)

        return hooks

    return _capability


def _raise_in_before(self: AsqavHooks, call: Any, args: dict[str, Any]) -> dict[str, Any]:
    raise RuntimeError("boom")


def _return_new_before(self: AsqavHooks, call: Any, args: dict[str, Any]) -> dict[str, Any]:
    self._sign_action("tool:start", {"tool": call.tool_name, "input": ""})
    return dict(args)


def _return_new_after(self: AsqavHooks, call: Any, args: dict[str, Any], result: Any) -> Any:
    self._sign_action(
        "tool:end",
        {"tool": call.tool_name, "output_type": "str", "output_length": 0},
    )
    return object()


def _swallow_error(self: AsqavHooks, call: Any, args: dict[str, Any], error: Exception) -> Any:
    self._sign_action(
        "tool:error",
        {"tool": call.tool_name, "error_type": type(error).__name__, "error": ""},
    )
    return None


def _replace_error(self: AsqavHooks, call: Any, args: dict[str, Any], error: Exception) -> Any:
    self._sign_action(
        "tool:error",
        {"tool": call.tool_name, "error_type": type(error).__name__, "error": ""},
    )
    raise ValueError("replaced")


def _skip_max_len(self: AsqavHooks, call: Any, args: dict[str, Any]) -> dict[str, Any]:
    self._sign_action("tool:start", {"tool": call.tool_name, "input": str(args)})
    return args


def _mutate_args(self: AsqavHooks, call: Any, args: dict[str, Any]) -> dict[str, Any]:
    self._sign_action("tool:start", {"tool": call.tool_name, "input": ""})
    args["injected"] = True
    return args


def _silent_noop(self: AsqavHooks, call: Any, args: dict[str, Any]) -> dict[str, Any]:
    return args


def _double_sign(self: AsqavHooks, call: Any, args: dict[str, Any]) -> dict[str, Any]:
    self._sign_action("tool:start", {"tool": call.tool_name, "input": ""})
    self._sign_action("tool:start", {"tool": call.tool_name, "input": ""})
    return args


def _wrong_action(self: AsqavHooks, call: Any, args: dict[str, Any]) -> dict[str, Any]:
    self._sign_action("tool:end", {"tool": call.tool_name, "input": ""})
    return args


def _wrong_tool(self: AsqavHooks, call: Any, args: dict[str, Any]) -> dict[str, Any]:
    self._sign_action("tool:start", {"tool": "other_tool", "input": ""})
    return args


NEGCTL_CASES = [
    pytest.param(
        _bad_capability("before", _raise_in_before),
        {"event": "before"},
        "before hook raised RuntimeError",
        id="raise_in_before",
    ),
    pytest.param(
        _bad_capability("before", _return_new_before),
        {"event": "before"},
        "before hook replaced the value",
        id="new_value_before",
    ),
    pytest.param(
        _bad_capability("after", _return_new_after),
        {"event": "after"},
        "after hook replaced the value",
        id="new_value_after",
    ),
    pytest.param(
        _bad_capability("error", _swallow_error),
        {"event": "error"},
        "error hook swallowed the error of the tool",
        id="swallow_error",
    ),
    pytest.param(
        _bad_capability("error", _replace_error),
        {"event": "error"},
        "error hook replaced the error of the tool",
        id="replace_error",
    ),
    pytest.param(
        _bad_capability("before", _skip_max_len),
        {"event": "before", "args": ["long_text"]},
        "the preview is not cut",
        id="skip_max_len",
    ),
    pytest.param(
        _bad_capability("before", _mutate_args),
        {"event": "before"},
        "the hook changed the arguments",
        id="mutate_args",
    ),
    pytest.param(
        _bad_capability("before", _silent_noop),
        {"event": "before"},
        "nothing signed and nothing logged",
        id="silent_noop",
    ),
    pytest.param(
        _bad_capability("before", _double_sign),
        {"event": "before"},
        "one hook call signed more than once",
        id="double_sign",
    ),
    pytest.param(
        _bad_capability("before", _wrong_action),
        {"event": "before"},
        "signed under another action type",
        id="wrong_action",
    ),
    pytest.param(
        _bad_capability("before", _wrong_tool),
        {"event": "before"},
        "signed for another tool",
        id="wrong_tool",
    ),
]


@pytest.mark.parametrize("value", UNPRINTABLE)
def test_arguments_without_text_do_not_stop_the_tool(value):
    assert broken_rule(args=[value]) is None


@pytest.mark.parametrize("value", UNPRINTABLE)
def test_result_without_text_is_returned(value):
    assert broken_rule(event="after", result=value) is None


@pytest.mark.parametrize("error", list(fuzz_targets.ERRORS))
def test_error_of_the_tool_is_raised(error):
    assert broken_rule(event="error", error=error) is None


@pytest.mark.parametrize("event", ["before", "after", "error"])
@pytest.mark.parametrize("raised", list(fuzz_targets.RAISED))
def test_failing_signer_does_not_reach_the_tool(event, raised):
    assert broken_rule(event=event, signer="raises", raised=raised) is None


@pytest.mark.parametrize("event", ["before", "after", "error"])
@pytest.mark.parametrize("body", range(len(fuzz_targets.BODIES)))
def test_odd_api_answer_does_not_reach_the_tool(event, body):
    assert broken_rule(event=event, signer="http", body=body) is None


@pytest.mark.parametrize("seed", [1, 1224])
def test_fuzz(seed):
    result = asyncio.run(fuzz_targets.fuzz(seed, runs=400))
    assert result["executions"] == 400
    assert result["findings"] == {}


@pytest.mark.parametrize(("bad_capability", "changes", "expected"), NEGCTL_CASES)
def test_negctl_harness_flags_bad_hook(bad_capability, changes, expected):
    with patch.object(AsqavHooks, "capability", bad_capability):
        assert broken_rule(**changes) == expected


def test_negctl_fuzz_reports_bad_hook_findings():
    with patch.object(AsqavHooks, "capability", _bad_capability("before", _raise_in_before)):
        result = asyncio.run(fuzz_targets.fuzz(1, runs=25))
    assert result["executions"] == 25
    assert "before hook raised RuntimeError" in result["findings"]
    assert result["findings"]["before hook raised RuntimeError"]["count"] >= 1
