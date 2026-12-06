"""Shared primitives: configuration, ids, money, canonical JSON and Ed25519 signatures.

No business logic lives here.
"""
import base64
import hashlib
import json
import os
import time
import uuid
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

STORES = {"mtasport": "მთა სპორტი", "gadgetebi": "გაჯეტების ეზო", "ezomarket": "ეზო მარკეტი"}
CATEGORIES = {
    "shoes": "ფეხსაცმელი",
    "headphones": "ყურსასმენი",
    "coffee": "ყავა",
    "backpack": "ზურგჩანთა",
    "giftcard": "სასაჩუქრე ბარათი",
    "laptop": "ლეპტოპი",
    "petfood": "ცხოველის საკვები",
}
SERVICES = ["wallet", "agent", "bank", *STORES, "checker"]     # port order: base, base+1, ...
KEY_OWNERS = ["user", "wallet", "bank", *STORES]


# ---------------------------------------------------------------- configuration
def data_dir() -> Path:
    path = Path(os.environ.get("MANDATI_DATA") or Path(__file__).resolve().parent.parent / "data")
    path.mkdir(parents=True, exist_ok=True)
    return path


def port(name: str) -> int:
    if name not in SERVICES:
        raise ValueError(f"unknown service {name!r}")
    return int(os.environ.get("MANDATI_BASE_PORT", "8700")) + SERVICES.index(name)


def url(name: str) -> str:
    return f"http://127.0.0.1:{port(name)}"


# ---------------------------------------------------------------- small helpers
def now() -> float:
    return time.time()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def gel(tetri: int) -> str:
    return f"{tetri / 100:.2f} ₾"


def canonical(obj) -> bytes:
    """Deterministic JSON bytes: what gets signed and hashed."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(obj) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


# ---------------------------------------------------------------- keys
def _key_path(owner: str, ext: str) -> Path:
    folder = data_dir() / "keys"
    folder.mkdir(exist_ok=True)
    return folder / f"{owner}.{ext}"


def _write_atomic(path: Path, data: bytes, mode: int | None = None) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def ensure_keys(owner: str) -> None:
    """Create the owner's key pair once. A missing public key is rebuilt from the private key."""
    private_path, public_path = _key_path(owner, "key"), _key_path(owner, "pub")
    if private_path.exists():
        if public_path.exists():
            return
        key = Ed25519PrivateKey.from_private_bytes(private_path.read_bytes())
    else:
        key = Ed25519PrivateKey.generate()
        raw = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
        _write_atomic(private_path, raw, 0o600)
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    _write_atomic(public_path, public)


def ensure_all_keys() -> None:
    for owner in KEY_OWNERS:
        ensure_keys(owner)


def _unsigned(obj: dict) -> dict:
    return {k: v for k, v in obj.items() if k != "sig"}


def sign(obj: dict, owner: str) -> dict:
    """Return a copy of obj with an Ed25519 signature over everything except 'sig'."""
    body = _unsigned(obj)
    key = Ed25519PrivateKey.from_private_bytes(_key_path(owner, "key").read_bytes())
    return {**body, "sig": base64.b64encode(key.sign(canonical(body))).decode()}


def verify(obj, owner: str) -> bool:
    """True only for a dict correctly signed by owner. Never raises."""
    try:
        public = Ed25519PublicKey.from_public_bytes(_key_path(owner, "pub").read_bytes())
        public.verify(base64.b64decode(obj["sig"], validate=True), canonical(_unsigned(obj)))
        return True
    except (InvalidSignature, KeyError, ValueError, TypeError, AttributeError, OSError):
        return False
