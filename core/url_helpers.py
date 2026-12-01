"""
Browser-safe opaque URL helpers and cryptographic 128-bit UUID resource token codec.

- Encodes (resource_type, object_id) into a deterministic, non-enumerable 128-bit UUID
  using a 4-round balanced Feistel cipher + HMAC-SHA256 integrity tag keyed by SECRET_KEY.
- Eliminates sequential integer ID guessing, internal storage paths, private IPs,
  backend ports, and original private filenames from browser-facing API responses,
  while requiring zero extra SQL queries and zero schema migrations.
"""

import hashlib
import hmac
import ipaddress
import os
import struct
import uuid
from urllib.parse import urlparse

from django.conf import settings

RESOURCE_USER_AVATAR = 1
RESOURCE_HOTEL_DOCUMENT = 2
RESOURCE_TICKET_ATTACHMENT = 3
RESOURCE_TICKET_MESSAGE_ATTACHMENT = 4
RESOURCE_HOTEL_IMAGE = 5
RESOURCE_ROOM_IMAGE = 6
RESOURCE_BOOKING_INVOICE = 7

_MAGIC = b"GS1"  # 3 bytes


def _derive_key(purpose: bytes) -> bytes:
    secret = str(getattr(settings, 'SECRET_KEY', 'fallback')).encode('utf-8')
    return hmac.new(secret, b"goonstay_resource_codec:" + purpose, hashlib.sha256).digest()


def _feistel_f(round_idx: int, half: bytes, key: bytes) -> bytes:
    return hmac.new(key, struct.pack("B", round_idx) + half, hashlib.sha256).digest()[:8]


def _xor8(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


def encode_opaque_resource_id(resource_type: int, object_id: int) -> str:
    """Encodes a resource type and integer PK into an opaque UUID string."""
    if object_id is None or int(object_id) < 0:
        raise ValueError("Invalid object_id for opaque resource encoding.")

    body = struct.pack(">3sBQ", _MAGIC, int(resource_type) & 0xFF, int(object_id))
    mac_key = _derive_key(b"mac")
    tag = hmac.new(mac_key, body, hashlib.sha256).digest()[:4]
    block = body + tag  # 16 bytes

    enc_key = _derive_key(b"enc")
    left, right = block[:8], block[8:]
    for r in range(4):
        left, right = right, _xor8(left, _feistel_f(r, right, enc_key))
    ciphertext = left + right
    return str(uuid.UUID(bytes=ciphertext))


def decode_opaque_resource_id(resource_uuid: str):
    """
    Decodes an opaque UUID string back into (resource_type, object_id).
    Returns None if the UUID is malformed or fails integrity verification.
    """
    try:
        ciphertext = uuid.UUID(str(resource_uuid).strip()).bytes
    except (ValueError, TypeError, AttributeError):
        return None

    enc_key = _derive_key(b"enc")
    left, right = ciphertext[:8], ciphertext[8:]
    for r in range(3, -1, -1):
        left, right = _xor8(right, _feistel_f(r, left, enc_key)), left
    block = left + right

    body, tag = block[:12], block[12:]
    mac_key = _derive_key(b"mac")
    expected_tag = hmac.new(mac_key, body, hashlib.sha256).digest()[:4]
    if not hmac.compare_digest(tag, expected_tag):
        return None

    magic, resource_type, object_id = struct.unpack(">3sBQ", body)
    if magic != _MAGIC:
        return None
    return resource_type, object_id


def get_public_app_domain() -> str:
    """
    Returns explicitly configured public domain (e.g. 'https://goonstay.com') or ''
    for same-origin relative paths. Never falls back to private IPs or backend ports.
    """
    domain = (
        getattr(settings, 'PUBLIC_APP_DOMAIN', '') or
        os.getenv('PUBLIC_APP_DOMAIN', '')
    ).strip().rstrip('/')
    if not domain:
        return ''
    if not is_safe_public_url(domain):
        return ''
    return domain


def build_resource_url(resource_type: int, object_id: int) -> str:
    """Builds a browser-safe opaque resource URL (same-origin relative by default)."""
    opaque_id = encode_opaque_resource_id(resource_type, object_id)
    base = get_public_app_domain()
    return f"{base}/api/resources/{opaque_id}/"


def is_safe_public_url(url: str) -> bool:
    """
    Checks that an external URL does not point to localhost, private IPs, internal hostnames,
    or development/backend ports.
    """
    if not url or not isinstance(url, str):
        return False
    val = url.strip()
    if val.startswith('/api/resources/'):
        return True
    if not val.lower().startswith(('http://', 'https://')):
        return False

    parsed = urlparse(val)
    host = (parsed.hostname or '').strip().lower()
    if not host or host in ('localhost', '127.0.0.1', '0.0.0.0', 'web', 'backend', 'postgres', 'redis'):
        return False
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_reserved or ip_obj.is_link_local:
            return False
    except ValueError:
        pass
    if parsed.port in (8000, 8001, 5173, 5174, 3000, 5432, 6379):
        return False
    return True


def to_browser_safe_url(value, resource_type: int = None, object_id: int = None) -> str:
    """
    Converts a model FileField/ImageField/URL string into a browser-safe URL:
    - Valid external CDN/HTTPS URLs (e.g., Cloudinary) are returned without backend host leaks.
    - Local uploaded files are mapped to opaque `/api/resources/<uuid>/` URLs.
    - Internal IPs, backend ports, and raw `/media/...` storage paths are never returned directly.
    """
    if not value:
        return ''
    val_str = str(value).strip()
    if not val_str:
        return ''

    if val_str.startswith('/api/resources/'):
        return val_str

    if val_str.lower().startswith(('http://', 'https://')):
        if is_safe_public_url(val_str):
            return val_str
        # Strip unsafe internal origin if it wraps a /media/ path, then map to opaque resource URL
        parsed = urlparse(val_str)
        if parsed.path.startswith('/media/') and resource_type is not None and object_id is not None:
            return build_resource_url(resource_type, object_id)
        return ''

    if resource_type is not None and object_id is not None:
        return build_resource_url(resource_type, object_id)
    return ''
