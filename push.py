"""Sends a message to one browser through the push service that the browser chose, so that only that browser can read it.

Web Push is RFC 8030, its encryption RFC 8291, and how the board says who it is RFC 8292.
The encryption itself is done by the cryptography package.
"""
import base64
import hmac
import json
import re
import secrets
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import auth
import net
import webcal

# Chrome and most others, Firefox, Safari, and Edge. An address from a browser may only lead there, so it can't make the board call anyone else.
SERVICES = r"fcm\.googleapis\.com|([\w-]+\.)*push\.services\.mozilla\.com|([\w-]+\.)*push\.apple\.com|([\w-]+\.)*notify\.windows\.com"
ABOUT = "https://github.com/austincnunn/wallminder"  # push services want a way to reach the sender, and this says nothing about the board's owner


class Gone(Exception):
    """The browser doesn't want these messages any more."""


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def unb64(text):
    if not isinstance(text, str) or not re.fullmatch(r"[\w-]{1,200}=*", text, re.ASCII):
        raise ValueError("That isn't a subscription")
    return base64.urlsafe_b64decode(text.rstrip("=") + "=" * (-len(text.rstrip("=")) % 4))


# The curve is always P-256. The board keeps its own key as the bare number, 32 bytes.

CURVE = ec.SECP256R1()


def private(key):
    return ec.derive_private_key(int.from_bytes(key), CURVE)


def public(key):
    """Raises a ValueError when it isn't a point on the curve."""
    if len(key) != 65:
        raise ValueError("That isn't a key")
    return ec.EllipticCurvePublicKey.from_encoded_point(CURVE, key)


def new_key():
    return ec.generate_private_key(CURVE).private_numbers().private_value.to_bytes(32)


def public_of(key):
    return private(key).public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def shared(mine, theirs):
    return private(mine).exchange(ec.ECDH(), public(theirs))


def sign(key, data):
    """ES256: the two numbers of the signature, 32 bytes each."""
    return b"".join(n.to_bytes(32) for n in decode_dss_signature(private(key).sign(data, ec.ECDSA(SHA256()))))


def encrypt(message, theirs, secret, mine=None, salt=None):
    """The body of a push message. The last two are only given by the tests."""
    mine, salt = mine or new_key(), salt or secrets.token_bytes(16)
    ours = public_of(mine)

    def derive(salt, start, info, size):
        return hmac.digest(hmac.digest(salt, start, "sha256"), info + b"\x01", "sha256")[:size]

    start = derive(secret, shared(mine, theirs), b"WebPush: info\0" + theirs + ours, 32)
    key, nonce = derive(salt, start, b"Content-Encoding: aes128gcm\0", 16), derive(salt, start, b"Content-Encoding: nonce\0", 12)
    return salt + (4096).to_bytes(4) + bytes([65]) + ours + AESGCM(key).encrypt(nonce, message + b"\x02", None)


def good(subscription):
    """The parts of a browser's subscription that the board needs, or a ValueError."""
    keys = subscription.get("keys") if isinstance(subscription, dict) else None
    url = subscription.get("endpoint") if keys else None
    if not isinstance(keys, dict) or not isinstance(url, str) or len(url) > 1500 or not re.fullmatch(rf"https://({SERVICES})/[!-~]+", url, re.ASCII):
        raise ValueError("The board doesn't know this browser's push service")
    theirs, secret = unb64(keys.get("p256dh")), unb64(keys.get("auth"))
    if len(secret) != 16:
        raise ValueError("That isn't a subscription")
    public(theirs)  # raises when it isn't a point on the curve
    return {"endpoint": url, "p256dh": b64(theirs), "auth": b64(secret)}


def send(key, subscription, message):
    """Hands one message to the push service, which keeps it for an hour when the device is off. The service can read that
    hour and the urgency, so they are the same for every message and give nothing away."""
    url = subscription["endpoint"]
    claims = {"aud": "https://" + urlsplit(url).netloc, "exp": int(time.time()) + 3600 * 12, "sub": ABOUT}
    text = ".".join(b64(json.dumps(part).encode()) for part in ({"typ": "JWT", "alg": "ES256"}, claims))
    req = urllib.request.Request(url, encrypt(json.dumps(message, ensure_ascii=False).encode(), unb64(subscription["p256dh"]), unb64(subscription["auth"])), {
        "Authorization": f"vapid t={text}.{b64(sign(key, text.encode()))}, k={b64(public_of(key))}", "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream", "TTL": "3600", "Urgency": "high", "User-Agent": "wallminder/1.0"})
    try:
        net.within(15, urlsplit(url).netloc, post, req, webcal.SecureHandler)
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            raise Gone
        raise


def post(req, *handlers):
    """Never follows a redirect. The answer isn't used, so nobody can use the board to read something."""
    handlers += net.local_handlers(req.type)
    with urllib.request.build_opener(auth.NoRedirects, *handlers).open(req, timeout=10):
        pass
