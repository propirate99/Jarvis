"""Field-level encryption at rest for sensitive user fields (e.g. recovery logs).

Values written with encrypt_field() are prefixed with 'enc:v1:' so legacy
plaintext rows remain readable until updated, without crashing existing DBs.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger("jarvis.crypto")

PREFIX = "enc:v1:"
_cached_fernet: Fernet | None = None
_cached_key_source: str | None = None


def _resolve_key(data_dir: Path) -> bytes:
    env_key = os.environ.get("JARVIS_ENCRYPTION_KEY", "").strip()
    if env_key:
        return env_key.encode("utf-8")

    env_mode = os.environ.get("JARVIS_ENV", "development").strip().lower()
    if env_mode == "production":
        raise RuntimeError(
            "JARVIS_ENCRYPTION_KEY must be set in production. "
            "Generate one with: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
        )

    # Local dev only: persist a gitignored 0600 key under data_dir so local restarts can decrypt rows.
    data_dir.mkdir(parents=True, exist_ok=True)
    key_file = data_dir / ".dev_encryption_key"
    if key_file.exists():
        return key_file.read_bytes().strip()

    key = Fernet.generate_key()
    key_file.write_bytes(key)
    try:
        os.chmod(key_file, 0o600)
    except OSError:
        pass
    logger.warning("Generated local dev encryption key at %s (set JARVIS_ENCRYPTION_KEY for production).", key_file.name)
    return key


def get_fernet(data_dir: Path | None = None) -> Fernet:
    global _cached_fernet, _cached_key_source
    target_dir = data_dir or (Path(__file__).resolve().parents[2] / "data")
    env_key = os.environ.get("JARVIS_ENCRYPTION_KEY", "").strip()
    source_id = env_key or str(target_dir.resolve())
    if _cached_fernet is None or _cached_key_source != source_id:
        raw_key = _resolve_key(target_dir)
        _cached_fernet = Fernet(raw_key)
        _cached_key_source = source_id
    return _cached_fernet


def encrypt_field(value: str | None, data_dir: Path | None = None) -> str | None:
    if value is None or value == "":
        return value
    if value.startswith(PREFIX):
        return value
    token = get_fernet(data_dir).encrypt(value.encode("utf-8")).decode("ascii")
    return f"{PREFIX}{token}"


def decrypt_field(value: str | None, data_dir: Path | None = None) -> str | None:
    if value is None or not value.startswith(PREFIX):
        return value
    raw = value[len(PREFIX):].encode("ascii")
    try:
        return get_fernet(data_dir).decrypt(raw).decode("utf-8")
    except InvalidToken:
        logger.error("Failed to decrypt field with configured key.")
        return "[unable to decrypt]"
