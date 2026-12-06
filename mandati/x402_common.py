"""Settings for x402 micro-payments on Solana DEVNET only (test tokens without value)."""
import json
import os
from pathlib import Path

import httpx

from . import common as c

NETWORK = "solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1"      # CAIP-2 id of devnet = start of its genesis hash
DECIMALS = 6
SYMBOL = "NEBA-TEST"                                        # our own test token, not USDC
PRICE = 50_000                                              # 0.05 token per safety check
MAX_PER_CALL = 50_000                                       # the wallet never signs more than this at once
CONFIG_FIELDS = ("mint", "buyer", "pay_to", "fee_payer")


def rpc_url() -> str:
    return os.environ.get("X402_RPC_URL") or "https://api.devnet.solana.com"


def folder() -> Path:
    return c.data_dir() / "solana"


def units(n: int) -> str:
    return f"{n / 10**DECIMALS:.2f} {SYMBOL}"


def config() -> dict | None:
    """Public addresses written by solana_setup.py. None until setup has run (or if the file is damaged)."""
    f = folder() / "x402.json"
    try:
        cfg = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return cfg if isinstance(cfg, dict) and all(isinstance(cfg.get(k), str) for k in CONFIG_FIELDS) else None


def load_key(name: str):
    """The wallet loads only "buyer", the checker only "facilitator". (Same OS user: a demo, not a vault.)"""
    from solders.keypair import Keypair
    return Keypair.from_bytes(bytes(json.loads((folder() / f"{name}.key").read_text(encoding="utf-8"))))


def require_devnet(url: str) -> None:
    """Sandbox guard: ask the node itself which chain it is. Mainnet is refused."""
    r = httpx.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "getGenesisHash"}, timeout=20)
    r.raise_for_status()
    try:
        genesis = str(r.json().get("result", ""))
    except (ValueError, AttributeError):
        genesis = ""
    if not genesis.startswith(NETWORK.split(":")[1]):
        raise ValueError("RPC node is not Solana devnet; refusing to sign")
