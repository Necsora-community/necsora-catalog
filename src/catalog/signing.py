"""The keys the catalog signs component tokens with, and the tokens themselves.

Components verify these tokens with the catalog's public keys (``/.well-known/jwks.json``),
found through OIDC discovery, exactly as they would for any other issuer. Keys are EC P-256
(ES256). To rotate: generate a new key, point ``NECSORA_CATALOG_SIGNING_KEY_FILE`` at it and
the old one at ``NECSORA_CATALOG_SIGNING_KEY_PREVIOUS_FILE``; remove the old one after
``NECSORA_CATALOG_ACCESS_TOKEN_SECONDS``.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

ALGORITHM = "ES256"


class SigningKeyError(Exception):
    pass


def _b64(value: int, size: int = 32) -> str:
    return base64.urlsafe_b64encode(value.to_bytes(size, "big")).rstrip(b"=").decode()


def _public_jwk(public: ec.EllipticCurvePublicKey) -> dict[str, str]:
    numbers = public.public_numbers()
    jwk = {"kty": "EC", "crv": "P-256", "x": _b64(numbers.x), "y": _b64(numbers.y)}
    # RFC 7638 thumbprint: stable, derived from the public key alone
    canonical = json.dumps(
        {k: jwk[k] for k in ("crv", "kty", "x", "y")}, separators=(",", ":"), sort_keys=True
    )
    kid = base64.urlsafe_b64encode(hashlib.sha256(canonical.encode()).digest()).rstrip(b"=")
    return {**jwk, "kid": kid.decode()[:16], "use": "sig", "alg": ALGORITHM}


def _load(path: str) -> ec.EllipticCurvePrivateKey:
    try:
        key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    except (OSError, ValueError) as exc:
        raise SigningKeyError(f"Cannot read the signing key {path}: {exc}") from exc
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise SigningKeyError(f"The signing key {path} must be an EC P-256 private key")
    return key


def generate_pem() -> bytes:
    """A new private key in PEM, for ``python -m catalog.signing > signing-key.pem``."""
    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


@dataclass(frozen=True)
class SigningKeys:
    current: ec.EllipticCurvePrivateKey
    previous: ec.EllipticCurvePrivateKey | None = None

    @classmethod
    def from_files(cls, current: str, previous: str | None = None) -> SigningKeys:
        return cls(_load(current), _load(previous) if previous else None)

    @property
    def kid(self) -> str:
        return _public_jwk(self.current.public_key())["kid"]

    def jwks(self) -> dict[str, Any]:
        keys = [self.current, *([self.previous] if self.previous else [])]
        return {"keys": [_public_jwk(k.public_key()) for k in keys]}

    def sign(self, claims: dict[str, Any]) -> str:
        return jwt.encode(
            claims, self.current, algorithm=ALGORITHM, headers={"kid": self.kid, "typ": "at+jwt"}
        )


if __name__ == "__main__":  # pragma: no cover
    import sys

    sys.stdout.buffer.write(generate_pem())
