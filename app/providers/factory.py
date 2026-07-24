from app.core.config import Settings
from app.core.exceptions import ProviderConfigurationError
from app.providers.base import DocumentAIProvider
from app.providers.http import AnthropicProvider, GeminiProvider, OpenAIProvider
from app.providers.mock import MockDocumentAIProvider


def get_provider(settings: Settings) -> DocumentAIProvider:
    if settings.ai_provider == "mock":
        return MockDocumentAIProvider()

    configurations = {
        "anthropic": (
            settings.anthropic_api_key,
            AnthropicProvider,
            settings.anthropic_model,
        ),
        "openai": (settings.openai_api_key, OpenAIProvider, settings.openai_model),
        "gemini": (settings.gemini_api_key, GeminiProvider, settings.gemini_model),
    }
    api_key, provider_class, model = configurations[settings.ai_provider]
    if not api_key.strip():
        raise ProviderConfigurationError(settings.ai_provider)
    return provider_class(api_key, model, settings.provider_timeout_seconds)
