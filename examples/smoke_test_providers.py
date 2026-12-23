"""Configuration check by default. Network checks require both explicit switches."""

import argparse
import asyncio
import logging
import os

import httpx

from tradex_ai.providers.config import Agent, ProviderError
from tradex_ai.providers.registry import ASSIGNMENTS, resolve


async def probe(settings) -> str:
    # No SDK retries, redirects, automatic fallback or model discovery.
    async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False) as client:
        response = await client.post(
            settings.endpoint + "/chat/completions",
            headers={"Authorization": "Bearer " + settings.key.get_secret_value()},
            json={"model": settings.model, "max_tokens": 8,
                  "messages": [{"role": "user", "content": "Reply only OK."}]},
        )
        if response.status_code != 200:
            return {
                400: "Model or request unsupported", 401: "Authentication failed",
                403: "Access denied", 404: "Model or endpoint unavailable",
                429: "Rate limited", 422: "Unsupported model parameters",
            }.get(response.status_code, "Provider error")
        choices = response.json().get("choices")
        return "API accepted request" if choices else "Invalid response"


async def check(live: bool) -> int:
    failures = 0
    for agent in Agent:
        expected = ASSIGNMENTS[agent][0]
        try:
            provider = resolve(agent)
            binding = provider.binding
            if binding.provider != expected:
                raise ProviderError("Unexpected provider")
            status = await probe(provider._settings) if live else "Configured"
        except ProviderError as error:
            status = str(error)
        except httpx.TimeoutException:
            status = "Timeout"
        except Exception:
            status = "Connection or response failure"
        print(agent.value, expected, status)
        failures += status not in ("Configured", "API accepted request")
    return int(bool(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-live", action="store_true")
    args = parser.parse_args()
    if args.confirm_live and os.getenv("TRADEX_ENABLE_LIVE_SMOKE_TEST") != "1":
        parser.error("Live checks require TRADEX_ENABLE_LIVE_SMOKE_TEST=1")
    logging.disable(logging.CRITICAL)
    return asyncio.run(check(args.confirm_live))


if __name__ == "__main__":
    raise SystemExit(main())
