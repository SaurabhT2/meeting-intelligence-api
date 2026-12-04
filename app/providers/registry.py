from app.providers.base import InferenceProvider, ProviderCapabilities


class ProviderRegistry:
    """In-process provider registry; concrete providers are added in later milestones."""

    def __init__(self) -> None:
        self._providers: dict[str, InferenceProvider] = {}

    def register(self, provider: InferenceProvider) -> None:
        provider_id = provider.capabilities.provider_id
        if provider_id in self._providers:
            raise ValueError(f"Provider already registered: {provider_id}")
        self._providers[provider_id] = provider

    def get(self, provider_id: str) -> InferenceProvider | None:
        return self._providers.get(provider_id)

    def capabilities(self) -> list[ProviderCapabilities]:
        return [provider.capabilities for provider in self._providers.values()]
