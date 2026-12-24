import openai

from .base import ChatProvider


class NvidiaProvider(ChatProvider):
    sdk = openai.AsyncOpenAI
    http_client = openai.DefaultAsyncHttpxClient
