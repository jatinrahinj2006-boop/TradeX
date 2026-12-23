import groq

from .base import ChatProvider


class GroqProvider(ChatProvider):
    # The Groq SDK includes this prefix in its chat completion route.
    sdk_path = "/openai/v1"
    sdk = groq.AsyncGroq
    http_client = groq.DefaultAsyncHttpxClient
