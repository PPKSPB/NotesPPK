# -*- coding: utf-8 -*-
"""Криптография E2E-шифрования заметок NotesPPK (шаг 4.1).

Формат блока «NPPK1» (Encrypt-then-MAC, только стандартная библиотека):

    NPPK1 (5) | salt (16) | nonce (16) | ciphertext | tag (32)

Ключи выводятся из мастер-пароля через PBKDF2-HMAC-SHA256 (64 байта:
первые 32 — ключ шифрования keystream-XOR на HMAC-SHA256, вторые 32 —
ключ MAC). Тег HMAC считается по «магия+salt+nonce+ciphertext», поэтому
любая подмена байта или неверный пароль детектируются расшифровкой.

Уровень L1: импортирует только стандартную библиотеку (hashlib, hmac, os,
struct, typing) и config.py. Мастер-пароль хранит storage.py (DPAPI).
"""

import hashlib
import hmac
import os
import struct
from typing import Tuple

from config import E2E_MAGIC, E2E_PBKDF2_ITERS

SALT_LEN = 16
NONCE_LEN = 16
MAC_LEN = 32
HEADER_LEN = len(E2E_MAGIC) + SALT_LEN + NONCE_LEN  # 37 байт


def _derive_keys(password: str, salt: bytes,
                 iterations: int = E2E_PBKDF2_ITERS) -> Tuple[bytes, bytes]:
    """Выводит пару ключей (шифрования, MAC) из пароля и соли:
    PBKDF2-HMAC-SHA256, 64 байта → (enc_key 32, mac_key 32)."""
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt,
                             iterations, dklen=64)
    return dk[:32], dk[32:]


def _xor_keystream(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Симметричный keystream-XOR: блок i = HMAC-SHA256(enc_key, nonce||i),
    где i — 8 байт big-endian; побайтовый XOR с данными. Считается через
    int.from_bytes/to_bytes на целые блоки — быстро на чистом Python."""
    out = bytearray()
    i = 0
    while len(out) < len(data):
        block = hmac.new(enc_key, nonce + struct.pack(">Q", i),
                         hashlib.sha256).digest()
        i += 1
        take = min(32, len(data) - len(out))
        chunk = data[len(out):len(out) + take]
        # чанк выравнивается по ПРАВОМУ краю 32-байтного блока: у неполного
        # последнего блока старшие байты потока сохраняются, а не теряются
        chunk_int = int.from_bytes(chunk, "big") << (8 * (32 - take))
        stream = int.from_bytes(block, "big") ^ chunk_int
        out += stream.to_bytes(32, "big")[:take]
    return bytes(out)


def is_encrypted_blob(raw: bytes) -> bool:
    """Похоже ли сырое содержимое файла на зашифрованный блок NPPK1."""
    return (len(raw) >= HEADER_LEN + MAC_LEN
            and raw.startswith(E2E_MAGIC))


def encrypt_bytes(plaintext: bytes, password: str) -> bytes:
    """Шифрует байты мастер-паролем (Encrypt-then-MAC). При пустом пароле —
    ValueError. Возвращает полный блок NPPK1."""
    if not password:
        raise ValueError("Password must not be empty")
    salt = os.urandom(SALT_LEN)
    nonce = os.urandom(NONCE_LEN)
    enc_key, mac_key = _derive_keys(password, salt)
    ciphertext = _xor_keystream(enc_key, nonce, plaintext)
    tag = hmac.new(mac_key, E2E_MAGIC + salt + nonce + ciphertext,
                   hashlib.sha256).digest()
    return E2E_MAGIC + salt + nonce + ciphertext + tag


def decrypt_bytes(blob: bytes, password: str) -> bytes:
    """Расшифровывает блок NPPK1 мастер-паролем. Невалидный заголовок —
    ValueError('Invalid NPPK1 header'); неверный пароль или подмена байта —
    ValueError('Invalid password or corrupted data') (сравнение тега
    константное по времени, hmac.compare_digest)."""
    if not is_encrypted_blob(blob):
        raise ValueError("Invalid NPPK1 header")
    salt = blob[len(E2E_MAGIC):len(E2E_MAGIC) + SALT_LEN]
    nonce = blob[len(E2E_MAGIC) + SALT_LEN:HEADER_LEN]
    ciphertext = blob[HEADER_LEN:-MAC_LEN]
    tag = blob[-MAC_LEN:]
    enc_key, mac_key = _derive_keys(password, salt)
    expected_tag = hmac.new(mac_key, E2E_MAGIC + salt + nonce + ciphertext,
                            hashlib.sha256).digest()
    if not hmac.compare_digest(expected_tag, tag):
        raise ValueError("Invalid password or corrupted data")
    return _xor_keystream(enc_key, nonce, ciphertext)