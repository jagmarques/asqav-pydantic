"""Seeded fuzz of the tool hooks. Options: --seconds 600 --seed 1."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import sys
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
from asqav.client import AsqavError

from asqav_pydantic import AsqavHooks


class Unprintable:
    def __init__(self, error: type[Exception]) -> None:
        self.error = error

    def __str__(self) -> str:
        raise self.error("no text")

    __repr__ = __str__


class UnprintableError(Exception):
    def __str__(self) -> str:
        raise ValueError("no text")


def _nested(depth: int) -> list[Any]:
    value: list[Any] = []
    for _ in range(depth):
        value = [value]
    return value


def _own_parent() -> dict[str, Any]:
    value: dict[str, Any] = {}
    value["self"] = value
    return value


VALUES = {
    "none": lambda: None,
    "text": lambda: "ready",
    "empty": lambda: "",
    "long_text": lambda: "x" * 5000,
    "lone_surrogate": lambda: "\ud800",
    "nul": lambda: "\0",
    "nan": lambda: float("nan"),
    "bytes": lambda: b"\xff\xfe",
    "own_parent": _own_parent,
    "big_int": lambda: 10**5000,
    "deep_list": lambda: _nested(100_000),
    "unprintable_value": lambda: Unprintable(ValueError),
    "unprintable_recursion": lambda: Unprintable(RecursionError),
}
ERRORS = {
    "plain": lambda: RuntimeError("failed"),
    "no_text": lambda: RuntimeError(),
    "long_text": lambda: RuntimeError("x" * 5000),
    "big_int": lambda: ValueError(10**5000),
    "lone_surrogate": lambda: OSError("\ud800"),
    "unprintable": UnprintableError,
}
RAISED = {
    "asqav_error": lambda: AsqavError("refused"),
    "type_error": lambda: TypeError("odd answer"),
    "unprintable": UnprintableError,
}
BODIES = [
    b"",
    b"{",
    b"null",
    b"[]",
    b"5",
    b'"x"',
    b"{}",
    b"<html></html>",
    b"\xff\xfe",
    b'{"signature_id": null}',
    b'{"signature_id": [1], "timestamp": {}}',
    b'{"signature": "s", "signature_id": "i", "action_id": "a", "timestamp": 0,'
    b' "verification_url": "u"}',
]
STATUSES = [200, 201, 204, 302, 400, 401, 403, 429, 500, 503]
AGENT = {
    "agent_id": "agent-1",
    "name": "a",
    "public_key": "k",
    "key_id": "k",
    "algorithm": "ml-dsa-65",
    "capabilities": [],
    "created_at": 0,
}


def make(rng: random.Random) -> dict[str, Any]:
    return {
        "event": rng.choice(["before", "after", "error"]),
        "tool": rng.choice(["local_status", "", "\ud800", "x" * 5000]),
        "args": [rng.choice(list(VALUES)) for _ in range(rng.randrange(4))],
        "result": rng.choice(list(VALUES)),
        "error": rng.choice(list(ERRORS)),
        "signer": rng.choice(["signs", "raises", "http"]),
        "raised": rng.choice(list(RAISED)),
        "status": rng.choice(STATUSES),
        "body": rng.randrange(len(BODIES)),
        "transport_error": rng.random() < 0.2,
    }


class Warnings(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.count = 0

    def emit(self, record: logging.LogRecord) -> None:
        self.count += 1


def _no_network(*_args: Any) -> None:
    raise AssertionError("network forbidden")


def _stub_client(spec: dict[str, Any]) -> httpx.Client:
    transport = httpx.MockTransport(lambda request: _answer(spec, request))
    return httpx.Client(base_url="http://stub.invalid", transport=transport)


def _answer(spec: dict[str, Any], request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/agents/create"):
        return httpx.Response(200, json=AGENT, request=request)
    if spec["transport_error"]:
        raise httpx.ConnectError("refused", request=request)
    return httpx.Response(spec["status"], content=BODIES[spec["body"]], request=request)


async def _call(hooks: Any, spec: dict[str, Any], args: Any, result: Any, error: Any) -> Any:
    common = {
        "call": SimpleNamespace(tool_name=spec["tool"]),
        "tool_def": SimpleNamespace(name=spec["tool"]),
        "args": args,
    }
    if spec["event"] == "before":
        return await hooks.before_tool_execute(None, **common)
    if spec["event"] == "after":
        return await hooks.after_tool_execute(None, **common, result=result)
    return await hooks.on_tool_execute_error(None, **common, error=error)


def _wrong_context(spec: dict[str, Any], signed: list[tuple[str, Any]]) -> str | None:
    if len(signed) > 1:
        return "one hook call signed more than once"
    for action, context in signed:
        if (
            action
            != {"before": "tool:start", "after": "tool:end", "error": "tool:error"}[spec["event"]]
        ):
            return "signed under another action type"
        if context["tool"] != spec["tool"]:
            return "signed for another tool"
        if len(json.dumps([context.get("input"), context.get("error")])) > 200 * 12 + 20:
            return "the preview is not cut"
    return None


async def run(spec: dict[str, Any]) -> str | None:
    """Return the broken rule, or None."""
    args = {f"a{i}": VALUES[name]() for i, name in enumerate(spec["args"])}
    before = list(args.items())
    result, error = VALUES[spec["result"]](), ERRORS[spec["error"]]()
    signed: list[tuple[str, Any]] = []
    warnings = Warnings()
    logger = logging.getLogger("asqav")
    with (
        patch("asqav.client._transport._api_key", "sk_test"),
        patch("asqav.client._transport._api_base", "http://stub.invalid"),
        patch("asqav.client._transport._client", _stub_client(spec)),
        patch("socket.socket.connect", _no_network),
        patch("socket.getaddrinfo", _no_network),
        patch("time.sleep", lambda _seconds: None),
        patch.object(logger, "handlers", [warnings]),
        patch.object(logger, "propagate", False),
    ):
        adapter = AsqavHooks(agent_name="a")
        real_sign = adapter._agent.sign

        def sign(action: str, context: Any = None, **kwargs: Any) -> Any:
            signed.append((action, context))
            if spec["signer"] == "raises":
                raise RAISED[spec["raised"]]()
            if spec["signer"] == "http":
                return real_sign(action, context, **kwargs)
            return SimpleNamespace(signature_id="i")

        adapter._agent = SimpleNamespace(sign=sign)
        try:
            got = await _call(adapter.capability(), spec, args, result, error)
        except Exception as exc:
            if spec["event"] != "error":
                return f"{spec['event']} hook raised {type(exc).__name__}"
            if exc is not error:
                return "error hook replaced the error of the tool"
        else:
            if spec["event"] == "error":
                return "error hook swallowed the error of the tool"
            if got is not (args if spec["event"] == "before" else result):
                return f"{spec['event']} hook replaced the value"
    if len(args) != len(before) or any(args[key] is not value for key, value in before):
        return "the hook changed the arguments"
    if not adapter._signatures and not warnings.count:
        return "nothing signed and nothing logged"
    return _wrong_context(spec, signed)


async def fuzz(seed: int, seconds: float = float("inf"), runs: float = float("inf")) -> dict:
    rng = random.Random(seed)
    end = time.monotonic() + seconds
    executions = 0
    findings: dict[str, dict[str, Any]] = {}
    while executions < runs and time.monotonic() < end:
        spec = make(rng)
        broken = await run(spec)
        executions += 1
        if broken:
            known = findings.setdefault(broken, {"count": 0, "input": spec})
            known["count"] += 1
            if len(spec["args"]) < len(known["input"]["args"]):
                known["input"] = spec
    return {"seed": seed, "executions": executions, "findings": findings}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--seed", type=int, default=1224)
    options = parser.parse_args()
    result = asyncio.run(fuzz(options.seed, seconds=options.seconds))
    print(json.dumps(result, indent=1))
    return 1 if result["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
