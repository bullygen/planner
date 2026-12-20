"""Personal API credentials for operator-approved OpenAI and Anthropic models."""

from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
import json
import re

import httpx
from planner.errors import PlannerError


PROVIDERS = {
    "openai": ("OpenAI Responses", "https://api.openai.com/v1/"),
    "anthropic": ("Claude Messages", "https://api.anthropic.com/v1/"),
}


@dataclass(frozen=True)
class CloudProfile:
    provider: str
    models: tuple[str, ...]
    key: str | None = field(default=None, repr=False, compare=False)

    @property
    def id(self):
        return "cloud-" + self.provider

    def public(self):
        label, origin = PROVIDERS[self.provider]
        return {"id": self.id, "label": label, "origin": origin, "provider": self.provider,
                "personal_key": True}

    def authenticated(self, key):
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,4096}", key):
            raise PlannerError("AGENT_PROVIDER_KEY_REQUIRED", "Введите личный API-ключ выбранного провайдера")
        return replace(self, key=key)

    @asynccontextmanager
    async def client(self):
        if not self.key:
            raise PlannerError("AGENT_PROVIDER_KEY_REQUIRED", "Для запроса нужен личный API-ключ")
        if self.provider == "openai":
            headers = {"Authorization": "Bearer " + self.key}
            adapter = Responses
        else:
            headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
            adapter = Messages
        async with httpx.AsyncClient(base_url=PROVIDERS[self.provider][1],
                headers=headers | {"Accept-Encoding": "identity"}, trust_env=False,
                follow_redirects=False, timeout=httpx.Timeout(40, connect=4)) as client:
            yield adapter(self, client)


def cloud_profiles(settings):
    if not settings:
        return {}
    try:
        configured = json.loads(settings)
        if not isinstance(configured, dict) or configured.keys() - PROVIDERS.keys():
            raise ValueError()
        profiles = {}
        for provider, names in configured.items():
            if (not isinstance(names, list) or not 1 <= len(names) <= 8 or
                    any(not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}",name)
                        for name in names) or len(set(names)) != len(names)):
                raise PlannerError("AGENT_PROVIDER_PROTOCOL", "Провайдер вернул неполное сообщение или вызов инструмента")
            profile = CloudProfile(provider, tuple(names))
            profiles[profile.id] = profile
        return profiles
    except (TypeError, ValueError):
        raise PlannerError("AGENT_CLOUD_PROFILE_INVALID", "Проверьте список моделей APS_CLOUD_MODELS") from None


class CloudModel:
    def __init__(self, profile, client):
        self.profile, self.client = profile, client
        self.history = []
        self.pending = []

    async def request(self, path, body=None):
        try:
            async with self.client.stream("GET" if body is None else "POST",path,json=body) as response:
                if not response.is_success:
                    raise PlannerError("AGENT_PROVIDER_HTTP", f"Провайдер вернул HTTP {response.status_code}")
                if response.headers.get("content-encoding","identity").lower() != "identity":
                    raise PlannerError("AGENT_PROVIDER_PROTOCOL", "Провайдер вернул неполное сообщение или вызов инструмента")
                raw = bytearray()
                async for chunk in response.aiter_bytes(65536):
                    if len(raw) + len(chunk) > 1024**2:
                        raise PlannerError("AGENT_PROVIDER_PROTOCOL", "Провайдер вернул неполное сообщение или вызов инструмента")
                    raw.extend(chunk)
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise PlannerError("AGENT_PROVIDER_PROTOCOL", "Провайдер вернул неполное сообщение или вызов инструмента")
            return value
        except PlannerError:
            raise
        except (httpx.RequestError, ValueError, UnicodeError, RecursionError):
            raise PlannerError("AGENT_PROVIDER_UNAVAILABLE", "Провайдер недоступен или вернул некорректный ответ") from None

    async def model(self, name, digest):
        if name not in self.profile.models or digest is not None:
            raise PlannerError("AGENT_MODEL_CHANGED", "Выберите разрешённый ID модели провайдера")
        desc = await self.request("models/" + name)
        if desc.get("id") != name:
            raise PlannerError("AGENT_MODEL_CHANGED", "Для диалога укажите точный ID модели из ответа провайдера")
        return {"name": name, "digest": None, "provider": self.profile.provider,
                "created": desc.get("created",desc.get("created_at")), "capabilities": None}

    async def inventory(self):
        models = [await self.model(name,None) for name in self.profile.models]
        return {"version":self.profile.public()["label"], "models":models}

    async def chat(self, name, messages, tools=(), *, context_tokens=4096, output_tokens=256):
        if name not in self.profile.models:
            raise PlannerError("AGENT_MODEL_CHANGED", "Модель отсутствует в разрешённом списке")
        try:
            if self.pending:
                results = messages[-len(self.pending):]
                if len(results) != len(self.pending) or any(item["role"] != "tool" or item["tool_name"] != fn
                      for item, (_,fn) in zip(results,self.pending,strict=True)):
                    raise PlannerError("AGENT_PROVIDER_PROTOCOL", "Провайдер вернул неполное сообщение или вызов инструмента")
                self.append_results(results)
            else:
                self.history = [dict(item) for item in messages if item["role"] != "system"]
            system = "\n".join(item["content"] for item in messages if item["role"] == "system")
            body = self.input(name,system,tools)
            tokens = (await self.request(self.count_path,body)).get("input_tokens")
            if type(tokens) is not int or tokens < 0:
                raise PlannerError("AGENT_PROVIDER_PROTOCOL", "Провайдер вернул неполное сообщение или вызов инструмента")
            if tokens + output_tokens > context_tokens:
                raise PlannerError("AGENT_CONTEXT_LIMIT", "Контекст с выбранными инструментами превышает бюджет модели")
            response = await self.request(self.generate_path, body | self.limits(output_tokens))
            if response.get("model") != name:
                raise PlannerError("AGENT_MODEL_CHANGED", "Ответ получен от другой версии модели")
            text, calls = self.output(response)
            identifiers = [call[0] for call in calls]
            if len(set(identifiers)) != len(identifiers) or any(not isinstance(value,str) or not value for value in identifiers):
                raise PlannerError("AGENT_PROVIDER_PROTOCOL", "Провайдер вернул неполное сообщение или вызов инструмента")
            self.pending = [(identity,fn) for identity,fn,_ in calls]
            usage = response["usage"]
            counts = {key:usage[key] for key in ("input_tokens","output_tokens")}
            if any(type(value) is not int or value < 0 for value in counts.values()):
                raise PlannerError("AGENT_PROVIDER_PROTOCOL", "Провайдер вернул неполное сообщение или вызов инструмента")
            return {"role":"assistant","content":text,
                    "tool_calls":[{"function":{"name":fn,"arguments":args}} for _,fn,args in calls]}, counts
        except PlannerError:
            raise
        except (KeyError, TypeError, ValueError, IndexError):
            raise PlannerError("AGENT_PROVIDER_PROTOCOL", "Провайдер вернул неполное сообщение или вызов инструмента") from None


class Responses(CloudModel):
    count_path = "responses/input_tokens"
    generate_path = "responses"

    def input(self,name,system,tools):
        functions = [{"type":"function", **item["function"], "strict":False} for item in tools]
        return {"model":name, "input":self.history, "instructions":system, "tools":functions}

    def limits(self,tokens):
        return {"max_output_tokens":tokens, "store":False, "include":["reasoning.encrypted_content"]}

    def append_results(self,results):
        for item,(identity,_) in zip(results,self.pending,strict=True):
            self.history.append({"type":"function_call_output","call_id":identity,"output":item["content"]})

    def output(self,response):
        if response["status"] != "completed":
            raise PlannerError("AGENT_PROVIDER_INCOMPLETE", "Провайдер не завершил ответ в пределах бюджета")
        parts, calls = [], []
        for item in response["output"]:
            if item["type"] == "function_call":
                calls.append((item["call_id"],item["name"],json.loads(item["arguments"])))
            elif item["type"] == "message":
                for block in item["content"]:
                    parts.append(block["text"] if block["type"]=="output_text" else block["refusal"])
            elif item["type"] != "reasoning":
                raise PlannerError("AGENT_PROVIDER_PROTOCOL", "Провайдер вернул неполное сообщение или вызов инструмента")
        self.history.extend(response["output"])
        return "\n".join(parts), calls


class Messages(CloudModel):
    count_path = "messages/count_tokens"
    generate_path = "messages"

    def input(self,name,system,tools):
        functions = [{"name":fn["name"],"description":fn["description"],"input_schema":fn["parameters"]}
                     for fn in (item["function"] for item in tools)]
        body = {"model":name,"messages":self.history}
        if system:
            body["system"] = system
        if functions:
            body["tools"] = functions
        return body

    def limits(self,tokens):
        return {"max_tokens":tokens}

    def append_results(self,results):
        blocks = [{"type":"tool_result","tool_use_id":identity,"content":item["content"]}
                  for item,(identity,_) in zip(results,self.pending,strict=True)]
        self.history.append({"role":"user","content":blocks})

    def output(self,response):
        if response["stop_reason"] not in {"end_turn","stop_sequence","tool_use"}:
            raise PlannerError("AGENT_PROVIDER_INCOMPLETE", "Провайдер не завершил ответ в пределах бюджета")
        parts, calls = [], []
        for block in response["content"]:
            if block["type"] == "tool_use":
                calls.append((block["id"],block["name"],block["input"]))
            elif block["type"] == "text":
                parts.append(block["text"])
            else:
                raise PlannerError("AGENT_PROVIDER_PROTOCOL", "Провайдер вернул неполное сообщение или вызов инструмента")
        self.history.append({"role":"assistant","content":response["content"]})
        return "\n".join(parts), calls
