import json
from abc import ABC, abstractmethod
from pathlib import Path
from time import monotonic

import groq
import openai
from pydantic import ValidationError

from ..schemas import AgentOutput, AgentTask
from .config import Agent, Assignment, ProviderError, Settings


def load_prompt(agent: Agent) -> str:
    path = Path(__file__).parent.parent / "prompts" / f"{agent.lower()}_agent.txt"
    return path.read_text(encoding="utf-8").strip()


def parse_output(content: str) -> AgentOutput:
    try:
        return AgentOutput.model_validate_json(content)
    except ValidationError as exc:
        invalid_json = exc.errors(include_input=False)[0]["type"] == "json_invalid"
    raise ProviderError("Malformed JSON" if invalid_json else "Invalid AgentOutput")


class Provider(ABC):
    version = "v1"

    def __init__(self, binding: Assignment, model: str):
        self.binding = binding
        self.model = model

    async def complete(self, task: AgentTask) -> AgentOutput:
        if task.agent_role != self.binding.role or task.output_schema != "AgentOutput":
            raise ProviderError("Task role or output schema mismatch")
        system = load_prompt(self.binding.agent) + "\n" + json.dumps({
            "model_version": self.model, "prompt_version": self.version,
            "elapsed_ms": 0, "schema": AgentOutput.model_json_schema(),
        })
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": task.model_dump_json(exclude_none=True)},
        ]
        start = monotonic()
        result = parse_output(await self.request(task, messages))
        for field in ("agent_role", "run_id", "task_id"):
            if getattr(result, field) != getattr(task, field):
                raise ProviderError("Response identity mismatch")
        if result.model_version != self.model or result.prompt_version != self.version:
            raise ProviderError("Response version mismatch")
        if self.binding.agent == Agent.STRATEGY_CRITIC and result.summary not in {
            "APPROVE", "REVISE", "REJECT",
        }:
            raise ProviderError("Invalid critic verdict")
        result.elapsed_ms = int((monotonic() - start) * 1000)
        return result

    @abstractmethod
    async def request(self, task: AgentTask, messages: list[dict[str, str]]) -> str:
        """Return raw JSON text for validation."""


class ChatProvider(Provider):
    sdk_path = ""

    def __init__(self, settings: Settings):
        super().__init__(settings.assignment, settings.model)
        self._settings = settings

    async def request(self, task: AgentTask, messages: list[dict[str, str]]) -> str:
        try:
            async with self.http_client(follow_redirects=False, timeout=45.0) as http:
                client = self.sdk(
                    api_key=self._settings.key.get_secret_value(),
                    base_url=self._settings.endpoint.removesuffix(self.sdk_path),
                    http_client=http, max_retries=0,
                )
                response = await client.chat.completions.create(
                    model=self.model, messages=messages,
                )
                choice = response.choices[0]
                content = choice.message.content
                if choice.finish_reason == "stop" and isinstance(content, str):
                    return content
                error = "Incomplete provider response"
        except (groq.APITimeoutError, openai.APITimeoutError, TimeoutError):
            error = "Request timeout"
        except (groq.APIConnectionError, openai.APIConnectionError):
            error = "Provider unavailable"
        except (groq.APIStatusError, openai.APIStatusError) as exc:
            error = {
                400: "Invalid model ID or request", 401: "Authentication failed",
                403: "Access denied", 404: "Invalid model ID or endpoint",
                408: "Request timeout", 422: "Invalid model ID or request",
                429: "Rate limited",
            }.get(exc.status_code, "Provider unavailable" if exc.status_code in
                  (500, 502, 503, 504) else "Provider request failed")
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            error = "Invalid provider response"
        except Exception:
            error = "Provider request failed"
        # Raise outside the handler so raw SDK errors cannot escape via chaining.
        raise ProviderError(error)
