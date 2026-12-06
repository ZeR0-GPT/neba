"""Basket payments on Solana DEVNET in tGEL, a test token pegged 1:1 to the lari that we mint ourselves (no value).

Who holds which key (see solana_setup.py):
  wallet  "buyer"  signs the payment INTO escrow; the memo records which mandate authorised it
  bank    "escrow" the escrow agent: releases to the shop after delivery, or refunds the buyer
  shops   no key   verify the payment on-chain themselves before they create an order

Escrow here is an account whose key a separate service holds, not an on-chain program (see README, trade-offs).
1 tGEL = 100 base units, so token amounts equal tetri.
"""
import asyncio
import base64
import re

import httpx
from x402.mechanisms.svm.constants import MEMO_PROGRAM_ADDRESS, TOKEN_PROGRAM_ADDRESS
from x402.mechanisms.svm.utils import derive_ata

from . import common as c, x402_common as x

SYMBOL = "tGEL"
DECIMALS = 2                                   # 1 base unit = 1 tetri
FIELDS = ("gel_mint", "escrow", "buyer")
ROLE = {"autonomous": "auto", "user_approved": "user"}
PAY_MEMO = re.compile(r"neba:pay:(pm_[0-9a-f]{12}):([0-9a-f]{16}):([0-9a-f]{16}):(auto|user)")
CONFIRM_SECONDS = 40


class ChainError(Exception):
    """The node answered with an error. For sendTransaction this means preflight refused it: nothing was sent."""


def config() -> dict | None:
    cfg = x.config()
    if not cfg or not all(isinstance(cfg.get(k), str) for k in FIELDS):
        return None
    shops = cfg.get("merchants")
    if not isinstance(shops, dict) or any(not isinstance(shops.get(s), str) for s in c.STORES):
        return None
    return cfg


def ata(owner: str, mint: str) -> str:
    return derive_ata(owner, mint, TOKEN_PROGRAM_ADDRESS)


def explorer(signature: str) -> str:
    return f"https://explorer.solana.com/tx/{signature}?cluster=devnet"


def pay_memo(payment_id: str, cart: dict, intent: dict, approval: str) -> str:
    """The on-chain authorisation record: which payment, which signed cart, which signed mandate, who approved."""
    return f"neba:pay:{payment_id}:{c.digest(cart)[:16]}:{c.digest(intent)[:16]}:{ROLE.get(approval, 'user')}"


# ---------------------------------------------------------------- RPC
_devnet_checked: set[str] = set()


async def rpc(http: httpx.AsyncClient, method: str, *params):
    r = await http.post(x.rpc_url(), json={"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)}, timeout=30)
    r.raise_for_status()
    body = r.json()
    if "error" in body:
        raise ChainError(f"{method}: {str((body['error'] or {}).get('message'))[:200]}")
    return body["result"]


async def ensure_devnet(http) -> None:
    """Sandbox guard, asked of the node itself: anything but devnet is refused before a key is used."""
    url = x.rpc_url()
    if url in _devnet_checked:
        return
    genesis = str(await rpc(http, "getGenesisHash"))
    if not genesis.startswith(x.NETWORK.split(":")[1]):
        raise ValueError("RPC node is not Solana devnet; refusing to sign")
    _devnet_checked.add(url)


class Prepared:
    def __init__(self, signature: str, last_valid: int, raw: str):
        self.signature, self.last_valid, self.raw = signature, last_valid, raw


async def prepare(http, signer, mint: str, to_owner: str, amount: int, memo: str) -> Prepared:
    """Sign a tGEL transfer with a memo. Nothing is sent: the caller records the signature first."""
    from solders.hash import Hash
    from solders.instruction import AccountMeta, Instruction
    from solders.message import MessageV0
    from solders.pubkey import Pubkey
    from solders.transaction import VersionedTransaction

    if not isinstance(amount, int) or amount <= 0:
        raise ValueError("bad amount")
    await ensure_devnet(http)
    owner = str(signer.pubkey())
    token, mint_key = Pubkey.from_string(TOKEN_PROGRAM_ADDRESS), Pubkey.from_string(mint)
    metas = [AccountMeta(Pubkey.from_string(ata(owner, mint)), False, True), AccountMeta(mint_key, False, False),
             AccountMeta(Pubkey.from_string(ata(to_owner, mint)), False, True), AccountMeta(signer.pubkey(), True, False)]
    transfer = Instruction(token, bytes([12]) + amount.to_bytes(8, "little") + bytes([DECIMALS]), metas)   # TransferChecked
    note = Instruction(Pubkey.from_string(MEMO_PROGRAM_ADDRESS), memo.encode(), [])
    latest = (await rpc(http, "getLatestBlockhash", {"commitment": "confirmed"}))["value"]
    msg = MessageV0.try_compile(signer.pubkey(), [transfer, note], [], Hash.from_string(latest["blockhash"]))
    tx = VersionedTransaction(msg, [signer])
    return Prepared(str(tx.signatures[0]), int(latest["lastValidBlockHeight"]), base64.b64encode(bytes(tx)).decode())


async def submit(http, prepared: Prepared) -> None:
    """ChainError: refused in preflight, never executed. httpx errors: outcome unknown, reconcile."""
    await rpc(http, "sendTransaction", prepared.raw, {"encoding": "base64", "preflightCommitment": "confirmed"})


async def outcome(http, signature: str, last_valid: int) -> str:
    """confirmed | failed | expired (can never land: not charged) | pending"""
    found = (await rpc(http, "getSignatureStatuses", [signature], {"searchTransactionHistory": True}))["value"][0]
    if found:
        if found.get("err"):
            return "failed"
        return "confirmed" if found.get("confirmationStatus") in ("confirmed", "finalized") else "pending"
    height = await rpc(http, "getBlockHeight", {"commitment": "confirmed"})
    return "expired" if int(height) > int(last_valid) else "pending"


async def wait(http, signature: str, last_valid: int, seconds: float = CONFIRM_SECONDS) -> str:
    deadline = asyncio.get_running_loop().time() + seconds
    while True:
        try:
            state = await outcome(http, signature, last_valid)
        except (httpx.HTTPError, ChainError, ValueError, KeyError, TypeError):
            state = "pending"
        if state != "pending" or asyncio.get_running_loop().time() >= deadline:
            return state
        await asyncio.sleep(1)


async def verify_transfer(http, signature: str, *, mint: str, to_owner: str, amount: int, memo_ok, from_owner: str | None = None) -> str | None:
    """Read the transaction back from the chain. None if it is exactly the expected transfer, else the problem."""
    if not isinstance(signature, str) or not re.fullmatch("[1-9A-HJ-NP-Za-km-z]{64,90}", signature):
        return "not a transaction signature"
    try:
        tx = await rpc(http, "getTransaction", signature,
                       {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0, "commitment": "confirmed"})
    except (httpx.HTTPError, ChainError, ValueError) as e:
        return f"chain unreachable ({type(e).__name__})"
    if not tx:
        return "transaction not found on-chain"
    if (tx.get("meta") or {}).get("err") is not None:
        return "transaction failed on-chain"
    ixs = tx["transaction"]["message"]["instructions"]
    transfers = [i["parsed"]["info"] for i in ixs if i.get("programId") == TOKEN_PROGRAM_ADDRESS
                 and isinstance(i.get("parsed"), dict) and i["parsed"].get("type") == "transferChecked"]
    memos = [i.get("parsed") for i in ixs if i.get("programId") == MEMO_PROGRAM_ADDRESS]
    if len(transfers) != 1 or len(ixs) != 2:
        return "expected exactly one token transfer and one memo"
    t = transfers[0]
    if t.get("mint") != mint:
        return "wrong token"
    if t.get("destination") != ata(to_owner, mint):
        return "wrong recipient"
    if str((t.get("tokenAmount") or {}).get("amount")) != str(amount):
        return "wrong amount"
    if from_owner and t.get("authority") != from_owner:
        return "wrong payer"
    if len(memos) != 1 or not isinstance(memos[0], str) or not memo_ok(memos[0]):
        return "memo does not match"
    return None


async def balance(http, owner: str, mint: str) -> int | None:
    try:
        v = await rpc(http, "getTokenAccountBalance", ata(owner, mint), {"commitment": "confirmed"})
        return int(v["value"]["amount"])
    except (httpx.HTTPError, ChainError, ValueError, KeyError, TypeError):
        return None
