"""PII redaction utilities. Every log line goes through these."""

REDACTED_KEYS = frozenset({
    "email", "display_name", "password", "token",
    "password_hash", "key_hash", "authorization",
})


def redact_for_logging(data: dict) -> dict:
    """Strip restricted fields before logging."""
    return {
        k: "***REDACTED***" if k in REDACTED_KEYS else v
        for k, v in data.items()
    }


def mask_email(email: str) -> str:
    """j***@gmail.com — for user-facing display where full email isn't needed."""
    local, domain = email.split("@")
    return f"{local[0]}***@{domain}"
