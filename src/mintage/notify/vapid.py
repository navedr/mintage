"""VAPID keys for Web Push: P-256, base64url without padding.

`mintage-vapid-keys` prints a new pair as .env lines. Run it once per deployment:
    docker compose run --rm mintage mintage-vapid-keys
"""

from __future__ import annotations

import base64
import binascii
import re

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

_B64URL = re.compile(r"^[A-Za-z0-9_-]+={0,2}$")


class VapidKeyError(ValueError):
    """A VAPID key isn't base64url P-256 of the right length."""


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def b64url_decode(text: str) -> bytes:
    if not isinstance(text, str) or not _B64URL.fullmatch(text):
        raise VapidKeyError("not base64url")
    bare = text.rstrip("=")
    try:
        return base64.urlsafe_b64decode(bare + "=" * (-len(bare) % 4))
    except (binascii.Error, ValueError):
        raise VapidKeyError("not base64url") from None


def _public_bytes(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962,
                                         serialization.PublicFormat.UncompressedPoint)


def generate_keys() -> tuple[str, str]:
    """A new (private, public) pair: raw 32-byte scalar and 65-byte uncompressed point."""
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    return b64url(private), b64url(_public_bytes(key))


def public_from_private(private_b64: str) -> str:
    raw = b64url_decode(private_b64)
    if len(raw) != 32:
        raise VapidKeyError("a VAPID private key is 32 bytes")
    try:
        key = ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())
    except ValueError:
        raise VapidKeyError("not a valid P-256 private key") from None
    return b64url(_public_bytes(key))


def main() -> None:
    private, public = generate_keys()
    print(f"VAPID_PUBLIC_KEY={public}")
    print(f"VAPID_PRIVATE_KEY={private}")
    print("# Also set VAPID_SUBJECT to a mailto: address or your BASE_URL (https://...).")
