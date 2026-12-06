"""Thin LLM client with tool calling: the Anthropic Messages API or any OpenAI-compatible endpoint."""
import asyncio
import base64
import json
import os

import httpx

RETRY_STATUSES = {408, 409, 429, 500, 502, 503, 504, 529}
ATTEMPTS = 3
TIMEOUT = 90


class LLMError(RuntimeError):
    pass


def media_type(b64: str) -> str:
    head = base64.b64decode(b64[:16] + "=" * (-len(b64[:16]) % 4))
    return "image/jpeg" if head[:2] == b"\xff\xd8" else "image/png"


class Base:
    def __init__(self, key, model, base_url, transport=None):
        self.key, self.model, self.base_url = key, model, base_url.rstrip("/")
        self.transport = transport

    async def _post(self, path, headers, body) -> dict:
        """POST with retries on transient failures. Errors never include the API key."""
        err = "LLM call failed"
        for attempt in range(ATTEMPTS):
            try:
                async with httpx.AsyncClient(timeout=TIMEOUT, transport=self.transport) as http:
                    r = await http.post(self.base_url + path, headers=headers, json=body)
                if r.status_code == 200:
                    try:
                        return r.json()
                    except ValueError:
                        err = "LLM API returned invalid JSON"
                elif r.status_code in RETRY_STATUSES:
                    err = f"LLM API {r.status_code}"
                else:
                    raise LLMError(f"LLM API {r.status_code}: {r.text[:300]}")
            except httpx.HTTPError as e:
                err = f"LLM unreachable: {type(e).__name__}"
            if attempt < ATTEMPTS - 1:
                await asyncio.sleep(1.5 * (attempt + 1))
        raise LLMError(err)


class Anthropic(Base):
    """History is a list of Messages-API messages."""

    async def _call(self, system, messages, tools=None, max_tokens=4000):
        body = {"model": self.model, "max_tokens": max_tokens, "system": system, "messages": messages}
        if tools:
            body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]
        r = await self._post("/v1/messages", {"x-api-key": self.key, "anthropic-version": "2023-06-01"}, body)
        if not isinstance(r.get("content"), list):
            raise LLMError("LLM API returned no content")
        return r

    def user(self, text):
        return {"role": "user", "content": text}

    async def step(self, system, history, tools):
        r = await self._call(system, history, tools)
        history.append({"role": "assistant", "content": r["content"]})
        text = "".join(b.get("text", "") for b in r["content"] if b.get("type") == "text")
        calls = [{"id": b["id"], "name": b["name"], "args": b.get("input") or {}} for b in r["content"] if b.get("type") == "tool_use"]
        return text, calls

    def add_results(self, history, results):
        history.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": i, "content": out, "is_error": err} for i, out, err in results]})

    async def ask(self, system, text, image_b64=None):
        content = [{"type": "text", "text": text}]
        if image_b64:
            content.insert(0, {"type": "image", "source": {"type": "base64", "media_type": media_type(image_b64), "data": image_b64}})
        r = await self._call(system, [{"role": "user", "content": content}])
        return "".join(b.get("text", "") for b in r["content"] if b.get("type") == "text")


class OpenAICompatible(Base):
    async def _call(self, messages, tools=None):
        body = {"model": self.model, "messages": messages}
        if tools:
            body["tools"] = [{"type": "function", "function": t} for t in tools]
        r = await self._post("/chat/completions", {"authorization": f"Bearer {self.key}"}, body)
        try:
            return r["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise LLMError("LLM API returned no message") from None

    def user(self, text):
        return {"role": "user", "content": text}

    async def step(self, system, history, tools):
        message = await self._call([{"role": "system", "content": system}, *history], tools)
        history.append(message)
        calls = []
        for tc in message.get("tool_calls") or []:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"id": tc["id"], "name": tc["function"]["name"], "args": args if isinstance(args, dict) else {}})
        return message.get("content") or "", calls

    def add_results(self, history, results):
        history.extend({"role": "tool", "tool_call_id": i, "content": out} for i, out, _ in results)

    async def ask(self, system, text, image_b64=None):
        content = [{"type": "text", "text": text}]
        if image_b64:
            content.append({"type": "image_url", "image_url": {"url": f"data:{media_type(image_b64)};base64,{image_b64}"}})
        message = await self._call([{"role": "system", "content": system}, {"role": "user", "content": content}])
        return message.get("content") or ""


def mode() -> str:
    """'llm' when a model is configured, otherwise 'demo' (the scripted agent in demo_agent.py, not AI)."""
    demo = os.environ.get("LLM_PROVIDER", "").strip().lower() == "demo" or not os.environ.get("LLM_API_KEY")
    return "demo" if demo else "llm"


def from_env():
    """The configured client, or None in demo mode (no API key, or LLM_PROVIDER=demo)."""
    if mode() == "demo":
        return None
    key = os.environ["LLM_API_KEY"]
    model, base_url = os.environ.get("LLM_MODEL"), os.environ.get("LLM_BASE_URL")
    if os.environ.get("LLM_PROVIDER", "anthropic").strip().lower() == "openai":
        if not model:
            raise LLMError("LLM_MODEL is required for LLM_PROVIDER=openai")
        return OpenAICompatible(key, model, base_url or "https://api.openai.com/v1")
    return Anthropic(key, model or "claude-sonnet-5-5", base_url or "https://api.anthropic.com")
