"""Deterministic pre-save secret and PII scrubber.

All source fields (content, title, uri) must pass through this module
BEFORE content hashing or database persistence so secrets never touch disk
and provenance character offsets stay aligned with stored source.content.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

REDACTED = "[REDACTED]"


@dataclass(frozen=True)
class RedactionResult:
    """Result of scrubbing a single text string."""

    text: str
    redaction_count: int


@dataclass(frozen=True)
class ScrubbedSourceFields:
    """Scrubbed source fields ready for hashing and storage."""

    content: str
    title: str
    uri: str
    total_redactions: int


# Ordered from most-specific multi-line / structured secrets to general patterns.
_URL_CREDENTIAL_RE = re.compile(
    r"(\b[a-zA-Z][a-zA-Z0-9+.-]*://[^:/@\s]*:)([^@\s]+)(@)"
)

_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)

_BEARER_RE = re.compile(
    r"(\bBearer\s+)([A-Za-z0-9\-._~+/]+=*)",
    re.IGNORECASE,
)

_KNOWN_TOKEN_RE = re.compile(
    r"\b(?:"
    r"sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{16,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|gh[pousr]_[A-Za-z0-9_]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r")\b"
)

_KV_SECRET_RE = re.compile(
    r"""(\b(?:password|passwd|pwd|secret|api_key|apikey|access_token|auth_token|private_key|client_secret|postgres_password)\b\s*[:=]\s*["']?)([^\s"'`,;]{4,})(["']?)""",
    re.IGNORECASE,
)

_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")


def scrub_text(text: str) -> RedactionResult:
    """Scrub secrets, connection URL passwords, and sensitive IDs from text."""
    if not text:
        return RedactionResult(text=text, redaction_count=0)

    count = 0
    cleaned = text

    def _sub_group2(pattern: re.Pattern[str], value: str) -> tuple[str, int]:
        n = 0

        def _repl(match: re.Match[str]) -> str:
            nonlocal n
            if match.group(2) == REDACTED:
                return match.group(0)
            n += 1
            suffix = match.group(3) if match.lastindex and match.lastindex >= 3 else ""
            return f"{match.group(1)}{REDACTED}{suffix}"

        return pattern.sub(_repl, value), n

    def _sub_whole(pattern: re.Pattern[str], value: str) -> tuple[str, int]:
        n = 0

        def _repl(match: re.Match[str]) -> str:
            nonlocal n
            n += 1
            return REDACTED

        return pattern.sub(_repl, value), n

    cleaned, n = _sub_whole(_PRIVATE_KEY_RE, cleaned)
    count += n

    cleaned, n = _sub_group2(_URL_CREDENTIAL_RE, cleaned)
    count += n

    cleaned, n = _sub_group2(_BEARER_RE, cleaned)
    count += n

    cleaned, n = _sub_whole(_KNOWN_TOKEN_RE, cleaned)
    count += n

    cleaned, n = _sub_group2(_KV_SECRET_RE, cleaned)
    count += n

    cleaned, n = _sub_whole(_SSN_RE, cleaned)
    count += n

    return RedactionResult(text=cleaned, redaction_count=count)


def scrub_source_fields(
    content: str,
    title: str = "",
    uri: str = "",
) -> ScrubbedSourceFields:
    """Scrub content, title, and uri before hashing or storing a source."""
    c_res = scrub_text(content)
    t_res = scrub_text(title)
    u_res = scrub_text(uri)
    return ScrubbedSourceFields(
        content=c_res.text,
        title=t_res.text,
        uri=u_res.text,
        total_redactions=(
            c_res.redaction_count + t_res.redaction_count + u_res.redaction_count
        ),
    )
