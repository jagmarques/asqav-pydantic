"""The hooks keep the tool call intact for odd values and API answers."""

from __future__ import annotations

import asyncio

import pytest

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
