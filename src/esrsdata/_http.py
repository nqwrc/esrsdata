"""Shared HTTP concerns."""

from __future__ import annotations

import os

import esrsdata

__all__ = [
    "DEFAULT_API_TIMEOUT",
    "DEFAULT_DOWNLOAD_TIMEOUT",
    "MAX_RETRIES",
    "MAX_RETRY_WAIT",
    "RETRY_STATUS",
    "user_agent",
]

#: Transient HTTP status codes worth retrying.
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})

#: Maximum total attempts (initial + retries) for HTTP operations.
MAX_RETRIES = int(os.environ.get("ESRSDATA_MAX_RETRIES", "4"))

#: Maximum time in seconds to wait between HTTP retries, bounding exponential backoff.
MAX_RETRY_WAIT = float(os.environ.get("ESRSDATA_MAX_RETRY_WAIT", "60.0"))

#: Default timeout in seconds for API index queries.
DEFAULT_API_TIMEOUT = float(os.environ.get("ESRSDATA_API_TIMEOUT", "60.0"))

#: Default timeout in seconds for downloading potentially large files.
DEFAULT_DOWNLOAD_TIMEOUT = float(os.environ.get("ESRSDATA_DOWNLOAD_TIMEOUT", "300.0"))


def user_agent() -> str:
    """Identify the client, letting the operator add contact details.

    Bulk-harvesting a registry that publishes no rate limit is a matter of
    manners: set ``ESRSDATA_USER_AGENT`` to something carrying a contact address
    so the registry can reach a human before it decides to block the traffic.
    """
    if custom := os.environ.get("ESRSDATA_USER_AGENT"):
        return custom
    return f"esrsdata/{esrsdata.__version__}"
