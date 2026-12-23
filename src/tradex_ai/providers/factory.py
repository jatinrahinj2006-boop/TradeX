from .base import Provider
from .config import Settings
from .groq_provider import GroqProvider
from .nvidia_provider import NvidiaProvider


def build(settings: Settings) -> Provider:
    providers = {"GROQ": GroqProvider, "NVIDIA": NvidiaProvider}
    return providers[settings.assignment.provider](settings)
