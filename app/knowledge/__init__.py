from app import config


def create_provider(store):
    if config.KNOWLEDGE_PROVIDER == "gemini_enterprise":
        from app.knowledge.gemini_enterprise import GeminiEnterpriseKnowledge

        return GeminiEnterpriseKnowledge(store)
    if config.KNOWLEDGE_PROVIDER == "local":
        from app.knowledge.local import LocalKnowledge

        return LocalKnowledge(store)
    raise ValueError(f"Unknown KNOWLEDGE_PROVIDER: {config.KNOWLEDGE_PROVIDER}")
