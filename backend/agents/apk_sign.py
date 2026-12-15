"""APK Signature Scheme v2, so each Sparrow server signs its own TV app with a
key it keeps (see tv_app.py) and no signing key is built into the image.

Only what Android 7 and later check: one signer, RSA PKCS#1 v1.5 with SHA-256
(algorithm 0x0103), the whole file digested in 1 MB chunks. The unsigned APK
must already be zip-aligned; signing inserts the signing block between the
entries and the central directory and changes nothing else but the
directory's offset.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import struct

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID

V2_BLOCK = 0x7109871A
RSA_PKCS1_SHA256 = 0x0103
CHUNK = 1 << 20
MAGIC = b"APK Sig Block 42"
EOCD_SIZE = 22


def _lp(data: bytes) -> bytes:
    """Length-prefixed, as every field of a v2 block is."""
    return struct.pack("<I", len(data)) + data


def _end_of_directory(apk: bytes) -> int:
    lowest = max(-1, len(apk) - EOCD_SIZE - 0xFFFF - 1)
    for at in range(len(apk) - EOCD_SIZE, lowest, -1):
        if apk[at : at + 4] == b"PK\x05\x06":
            comment = struct.unpack_from("<H", apk, at + 20)[0]
            if at + EOCD_SIZE + comment == len(apk):
                return at
    raise ValueError("This isn't an APK (no ZIP directory).")


def sections(apk: bytes) -> tuple[bytes, bytes, bytes]:
    """The entries, the central directory and its end record."""
    end = _end_of_directory(apk)
    size, offset = struct.unpack_from("<II", apk, end + 12)
    if offset + size != end:
        raise ValueError("The APK has data between its directory and its end.")
    if apk[max(0, offset - 16) : offset] == MAGIC:
        raise ValueError("The APK is already signed.")
    return apk[:offset], apk[offset:end], apk[end:]


def content_digest(parts: list[bytes]) -> bytes:
    chunks = []
    for part in parts:
        for at in range(0, len(part), CHUNK):
            piece = part[at : at + CHUNK]
            chunks.append(hashlib.sha256(b"\xa5" + struct.pack("<I", len(piece)) + piece).digest())
    return hashlib.sha256(b"\x5a" + struct.pack("<I", len(chunks)) + b"".join(chunks)).digest()


def new_key() -> tuple[bytes, bytes]:
    """A signing key and its self-signed certificate (PEM, DER)."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Sparrow TV")])
    now = dt.datetime.now(dt.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=365 * 40))
        .sign(key, hashes.SHA256())
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return pem, certificate.public_bytes(serialization.Encoding.DER)


def sign(apk: bytes, key_pem: bytes, certificate_der: bytes) -> bytes:
    """The APK with a v2 signing block by this key."""
    key = serialization.load_pem_private_key(key_pem, password=None)
    entries, directory, end = sections(apk)
    # The end record's directory offset reads as the signing block's start,
    # which is where the directory starts now.
    digest = content_digest([entries, directory, end])
    signed_data = (
        _lp(_lp(struct.pack("<I", RSA_PKCS1_SHA256) + _lp(digest)))
        + _lp(_lp(certificate_der))
        + _lp(b"")
    )
    signature = key.sign(signed_data, padding.PKCS1v15(), hashes.SHA256())
    public = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    signer = (
        _lp(signed_data)
        + _lp(_lp(struct.pack("<I", RSA_PKCS1_SHA256) + _lp(signature)))
        + _lp(public)
    )
    value = _lp(_lp(signer))
    pair = struct.pack("<QI", 4 + len(value), V2_BLOCK) + value
    size = len(pair) + 8 + len(MAGIC)
    block = struct.pack("<Q", size) + pair + struct.pack("<Q", size) + MAGIC
    record = bytearray(end)
    struct.pack_into("<I", record, 16, len(entries) + len(block))
    return entries + block + directory + bytes(record)
