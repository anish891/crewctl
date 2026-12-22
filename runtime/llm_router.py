from crewai import LLM
from security.secrets import get_first_secret, get_secret
from utils.logger import get_logger

logger = get_logger("runtime.llm_router")

# ---------------------------------------------------------------------------
# Provider routing table
# ---------------------------------------------------------------------------
# Supported model string formats:
#   azure/gpt-4o               → Azure OpenAI (standard cognitiveservices endpoint)
#   openai/gpt-4o              → OpenAI direct
#   anthropic/claude-3-5-sonnet-20241022 → Anthropic
#   google/gemini-1.5-pro      → Google Gemini
#   gemini/gemini-1.5-pro      → Google Gemini (alias)
#   ollama/llama3              → Local Ollama
#   groq/llama3-70b-8192       → Groq
#   mistral/mistral-large      → Mistral AI
#   cohere/command-r-plus      → Cohere
#   huggingface/<model>        → HuggingFace Inference API
#   bedrock/anthropic.claude…  → AWS Bedrock
# ---------------------------------------------------------------------------


def _build_azure_llm(model_string: str) -> LLM:
    """
    Builds a CrewAI LLM for a standard Azure OpenAI endpoint
    (cognitiveservices.azure.com).

    Uses the 'openai' provider (OpenAICompletion) with api_base pointing at the
    Azure deployment URL. The api-version is passed as a default_query parameter
    inside additional_params so the OpenAI SDK appends it as a query string on
    every request — exactly what Azure OpenAI expects.

    This avoids crewai[azure-ai-inference] entirely (that SDK is only for Azure
    AI Foundry / ai.azure.com endpoints, NOT cognitiveservices.azure.com).

    Required env vars:
        AZURE_OPENAI_API_KEY     – your Azure resource key
        AZURE_OPENAI_ENDPOINT    – e.g. https://your-resource-name.cognitiveservices.azure.com (required)
        AZURE_OPENAI_DEPLOYMENT  – deployment name (e.g. gpt-4o); auto-derived
                                   from the model slug after '/' if not set
        AZURE_OPENAI_API_VERSION – defaults to 2024-08-01-preview

    Usage in agents.yaml:  llm: azure/gpt-4o
    """
    api_key = get_secret("AZURE_OPENAI_API_KEY")
    if not api_key:
        raise ValueError("AZURE_OPENAI_API_KEY is not set.")
    endpoint = get_secret("AZURE_OPENAI_ENDPOINT")
    if not endpoint:
        raise ValueError("AZURE_OPENAI_ENDPOINT is not set.")
    if not endpoint.startswith("https://"):
        raise ValueError("AZURE_OPENAI_ENDPOINT must start with https://")
    api_version = get_secret("AZURE_OPENAI_API_VERSION") or "2024-08-01-preview"

    parts = model_string.split("/", 1)
    model_slug = parts[1] if len(parts) > 1 else "gpt-4o"
    deployment = get_secret("AZURE_OPENAI_DEPLOYMENT") or model_slug

    endpoint = endpoint.rstrip("/")
    azure_base_url = f"{endpoint}/openai/deployments/{deployment}"

    logger.info(
        f"Azure OpenAI → base_url={azure_base_url}  api_version={api_version}"
    )

    # Pass default_query directly as a top-level kwarg.
    # LLM.__new__ forwards all kwargs straight to OpenAICompletion, which has
    # default_query as a proper Pydantic field. The OpenAI SDK client receives
    # it and appends ?api-version=... to every request URL — exactly what
    # Azure OpenAI requires.
    # Do NOT use api_version or additional_params — both end up in
    # Completions.create() which rejects them with "unexpected keyword argument".
    return LLM(
        model=f"openai/{deployment}",
        api_key=api_key,
        api_base=azure_base_url,
        default_query={"api-version": api_version},
    )


# Provider -> names of the secrets that can hold its API key
_API_KEYS = {
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "google": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "groq": ("GROQ_API_KEY",),
    "mistral": ("MISTRAL_API_KEY",),
    "cohere": ("COHERE_API_KEY",),
    "huggingface": ("HUGGINGFACE_API_KEY",),
}


def get_llm(model_string: str) -> LLM:
    """
    Instantiates the CrewAI LLM for a model string such as "azure/gpt-4o".

    Raises ValueError if the provider is unknown or not configured. It never
    switches to another provider, because that would send prompts and company
    data somewhere the operator did not choose.
    """
    logger.info(f"Routing LLM for model string: '{model_string}'")

    provider = model_string.split("/", 1)[0].lower() if "/" in model_string else "openai"

    if provider == "azure":
        return _build_azure_llm(model_string)
    if provider == "ollama":
        base_url = get_secret("OLLAMA_BASE_URL") or "http://localhost:11434"
        return LLM(model=model_string, api_key="ollama", api_base=base_url)
    if provider == "bedrock":
        return LLM(model=model_string, aws_region_name=get_secret("AWS_DEFAULT_REGION") or "us-east-1")
    if provider not in _API_KEYS:
        raise ValueError(f"Unknown LLM provider '{provider}' in '{model_string}'.")

    names = _API_KEYS[provider]
    api_key = get_first_secret(*names)
    if not api_key:
        raise ValueError(f"No API key for '{model_string}'. Set {' or '.join(names)}.")
    return LLM(model=model_string, api_key=api_key)
