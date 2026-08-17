from __future__ import annotations

import ssl

import truststore


def build_trusted_ssl_context() -> ssl.SSLContext:
    """Return an SSLContext backed by the OS-native certificate trust store.

    Uses `truststore` instead of Python's bundled `certifi` CA list, so
    verification succeeds on machines where a local TLS-inspecting tool
    (e.g. a corporate VPN/security client) injects its own root CA into the
    system trust store but not into `certifi`. Verification itself stays
    fully enabled and strict; only the source of trusted CAs changes.
    """
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
