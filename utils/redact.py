"""Secret redaction shared by the logger, the audit store and the output guardrail."""

import re
from typing import Any

MASK = "[SECRET_REDACTED]"

SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),                # OpenAI / Anthropic keys
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                   # AWS access key ID
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),           # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),               # Google API keys
    re.compile(r"\bxox[abeoprs]-[A-Za-z0-9-]{10,}"),       # Slack tokens
    re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}"),   # JWTs
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-._~+/]{12,}=*"),
    re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|rediss?)://[^\s\"']+"),
    # NAME_API_KEY=value lines, as found in .env files. Needs a separator so
    # ordinary words such as "monkey: ..." are left alone.
    re.compile(
        r"(?im)\b[A-Z0-9_]*(?:API_KEY|SECRET|PASSWORD|TOKEN)[ \t]*=[ \t]*[\"']?[^\s\"'&]{6,}"
    ),
]

_SECRET_KEYS = {
    "password", "passwd", "secret", "client_secret", "token", "access_token",
    "refresh_token", "auth_token", "api_key", "apikey", "authorization", "private_key",
}


def redact_secrets(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(MASK, text)
    return text


def redact(value: Any) -> Any:
    """Returns a copy of value with secrets masked in every nested string."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        return {
            k: MASK if v and str(k).lower().replace("-", "_") in _SECRET_KEYS else redact(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value
