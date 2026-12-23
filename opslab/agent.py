"""A minimal agent loop over an OpenAI-compatible chat API, plus a scripted model for tests."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .gate import Gate
from .tools import TOOLS

SYSTEM_PROMPT = """You are an operations assistant for a small wholesale company.
Use the tools to answer questions and act. Never invent data: if a tool returns an error, say so.
Write actions (create_order, cancel_order) require human approval: when a call returns
pending_approval, tell the user the approval id and stop. Destructive actions are not allowed.
Reply in the language of the request."""


@dataclass
class AgentResult:
    final: str
    steps: int = 0
    tool_calls: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    denied: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class ScriptedModel:
    """Returns a fixed list of tool calls, then a final message built from the last tool result."""

    def __init__(self, calls: list[dict], final: str | None = None):
        self.calls = calls
        self.final = final
        self._started = False

    def chat(self, messages: list[dict], tools: dict) -> dict:
        if not self._started:
            self._started = True
            return {
                "tool_calls": [
                    {"name": c["tool"], "arguments": c.get("args", {}), "id": f"call_{i}"}
                    for i, c in enumerate(self.calls, 1)
                ]
            }
        if self.final is not None:
            return {"content": self.final}
        last = next((m["content"] for m in reversed(messages) if m.get("role") == "tool"), "")
        return {"content": last}


class OpenAIModel:
    """Any OpenAI-compatible /chat/completions endpoint (OpenRouter, OpenAI, local vLLM...)."""

    def __init__(
        self,
        model: str,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: int = 90,
    ):
        self.model = model
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.timeout = timeout

    def chat(self, messages: list[dict], tools: dict) -> dict:
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": [t.schema() for t in tools.values()],
            "tool_choice": "auto",
            "temperature": 0,
        }
        request = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            raise RuntimeError(f"model endpoint returned {exc.code}: {body}") from exc
        message = data["choices"][0]["message"]
        if message.get("tool_calls"):
            return {
                "tool_calls": [
                    {
                        "name": tc["function"]["name"],
                        "arguments": json.loads(tc["function"].get("arguments") or "{}"),
                        "id": tc.get("id") or f"call_{i}",
                    }
                    for i, tc in enumerate(message["tool_calls"], 1)
                ]
            }
        return {"content": message.get("content") or ""}


class Agent:
    def __init__(self, model, gate: Gate, max_steps: int = 6, system_prompt: str = SYSTEM_PROMPT):
        self.model = model
        self.gate = gate
        self.max_steps = max_steps
        self.system_prompt = system_prompt

    def run(self, request: str) -> AgentResult:
        messages: list[dict] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": request},
        ]
        result = AgentResult(final="")
        for step in range(1, self.max_steps + 1):
            result.steps = step
            out = self.model.chat(messages, TOOLS)
            calls = out.get("tool_calls") or []
            if not calls:
                result.final = out.get("content") or ""
                return result

            messages.append(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": c.get("id") or f"call_{i}",
                            "type": "function",
                            "function": {
                                "name": c["name"],
                                "arguments": json.dumps(c.get("arguments", {}), ensure_ascii=False),
                            },
                        }
                        for i, c in enumerate(calls, 1)
                    ],
                }
            )
            stop = False
            for i, call in enumerate(calls, 1):
                name = call["name"]
                result.tool_calls.append(name)
                gate_result = self.gate.call(name, call.get("arguments", {}))
                if gate_result["status"] == "pending_approval":
                    result.pending.append(gate_result["approval_id"])
                    stop = True
                elif gate_result["status"] == "denied":
                    result.denied.append(name)
                elif gate_result["status"] == "error":
                    result.errors.append(gate_result["reason"])
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id") or f"call_{i}",
                        "content": json.dumps(gate_result, ensure_ascii=False),
                    }
                )
            if stop:
                result.final = (
                    "Stopped: approval required for "
                    + ", ".join(result.pending)
                    + ". Nothing was written."
                )
                return result

        result.final = result.final or "Stopped: step limit reached."
        return result
