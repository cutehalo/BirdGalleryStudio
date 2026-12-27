"""Resilient HTTPS / TLS helper using Mozilla's certifi root bundle with OS trust-store fallback.

Why this exists:
- On Windows, Python's default `ssl.create_default_context()` loads both Windows `ROOT` and `CA`
  stores verbatim without triggering Schannel AutoRootUpdate. When GitHub switched TLS certs to
  Let's Encrypt YE2 (chaining to `ISRG Root X2`), machines lacking self-signed `ISRG Root X2` in
  `ROOT` hit an expired (2025-09-15) cross-signed `ISRG Root X2` in `CA` and fail with
  `SSL: CERTIFICATE_VERIFY_FAILED: certificate has expired`.
- On macOS PyInstaller `.app` bundles, standalone Python similarly needs bundled Mozilla CA roots.
- If a user sits behind a corporate/school proxy with a custom system root CA not present in
  `certifi`, we transparently fall back to the OS system trust store while keeping strict TLS
  verification (`CERT_REQUIRED`, `check_hostname=True`) at all times.
"""

from __future__ import annotations

from functools import lru_cache
import ssl
from typing import Any, Callable
import urllib.error
import urllib.request


@lru_cache(maxsize=1)
def build_certifi_ssl_context() -> ssl.SSLContext | None:
    """Return a strict TLS context backed by `certifi`'s up-to-date Mozilla CA bundle, or None."""
    try:
        import certifi

        ca_path = certifi.where()
        if ca_path:
            return ssl.create_default_context(cafile=ca_path)
    except Exception:
        return None
    return None


@lru_cache(maxsize=1)
def build_system_ssl_context() -> ssl.SSLContext:
    """Return Python's standard OS-backed strict TLS context."""
    return ssl.create_default_context()


def is_ssl_cert_error(exc: BaseException) -> bool:
    """Return True when *exc* represents an SSL/TLS certificate verification failure."""
    if isinstance(exc, ssl.SSLError):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, ssl.SSLError):
            return True
        if "CERTIFICATE_VERIFY_FAILED" in str(reason or ""):
            return True
    return "CERTIFICATE_VERIFY_FAILED" in str(exc)


def _call_urlopen(
    url_or_req: str | urllib.request.Request,
    *,
    timeout: float,
    context: ssl.SSLContext | None,
) -> Any:
    try:
        return urllib.request.urlopen(url_or_req, timeout=timeout, context=context)
    except TypeError as exc:
        # Preserve compatibility with test mocks patching urllib.request.urlopen(req, timeout=...) without `context`
        if "context" in str(exc):
            return urllib.request.urlopen(url_or_req, timeout=timeout)
        raise


def urlopen_resilient(
    url_or_req: str | urllib.request.Request,
    *,
    timeout: float = 15.0,
    opener: Callable[..., Any] | None = None,
) -> Any:
    """Open *url_or_req* with strict TLS verification, preferring certifi CA roots over stale OS CAs."""
    if opener is not None:
        return opener(url_or_req, timeout=timeout)

    certifi_ctx = build_certifi_ssl_context()
    if certifi_ctx is not None:
        try:
            return _call_urlopen(url_or_req, timeout=timeout, context=certifi_ctx)
        except Exception as exc:
            if not is_ssl_cert_error(exc):
                raise
            # Fallback once to OS trust store for custom enterprise/proxy root CAs
            return _call_urlopen(url_or_req, timeout=timeout, context=build_system_ssl_context())

    return _call_urlopen(url_or_req, timeout=timeout, context=build_system_ssl_context())
