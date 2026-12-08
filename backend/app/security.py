import base64
import hashlib
import hmac
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def token():
    return secrets.token_urlsafe(32)


def pkce(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def equal(left, right):
    return isinstance(left, str) and isinstance(right, str) and hmac.compare_digest(
        left.encode(), right.encode()
    )


class CredentialVault:
    def __init__(self, key):
        raw = base64.b64decode(key, validate=True)
        if len(raw) != 32:
            raise ValueError("A 256-bit credential key is required")
        self.cipher = AESGCM(raw)

    def seal(self, user_id, credential):
        nonce = secrets.token_bytes(12)
        return b"\x01" + nonce + self.cipher.encrypt(nonce, credential.encode(), user_id.bytes)

    def open(self, user_id, envelope):
        if envelope[0] != 1:
            raise ValueError("Unknown credential format")
        return self.cipher.decrypt(envelope[1:13], envelope[13:], user_id.bytes).decode()
