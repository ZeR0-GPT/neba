"""One-time setup on Solana DEVNET: test keys, our two test tokens, token accounts. Safe to run again.

  NEBA-TEST  pays for x402 safety checks (buyer -> seller)
  tGEL       a test token pegged 1:1 to the lari: pays for baskets (buyer -> escrow -> shop, or back to buyer)

No real money is involved. Keys are written to data/solana/ (ignored by git).
"""
import base64, json, sys, time
import httpx
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.system_program import CreateAccountParams, TransferParams, create_account, transfer
from solders.transaction import VersionedTransaction
from x402.mechanisms.svm.constants import ASSOCIATED_TOKEN_PROGRAM_ADDRESS, TOKEN_PROGRAM_ADDRESS
from x402.mechanisms.svm.utils import derive_ata
from run import load_env
from mandati import common as c, solana_pay as sp, x402_common as x

BUYER_TGEL = 5_000          # lari worth of test tokens, minted once
GAS_LAMPORTS = 20_000_000   # 0.02 test SOL for the buyer and the escrow agent, who pay their own fees

TOKEN = Pubkey.from_string(TOKEN_PROGRAM_ADDRESS)
SYSTEM = Pubkey.from_string("11111111111111111111111111111111")

def rpc(method, *params):
    r = httpx.post(x.rpc_url(), json={"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)}, timeout=30)
    r.raise_for_status()
    j = r.json()
    if "error" in j: raise RuntimeError(f"{method}: {j['error'].get('message')}")
    return j["result"]

def key(name) -> Keypair:
    f = x.folder() / f"{name}.key"
    if not f.exists():
        f.write_text(json.dumps(list(bytes(Keypair())))); f.chmod(0o600)
    return x.load_key(name)

def confirm(signature):
    for _ in range(60):
        status = rpc("getSignatureStatuses", [signature])["value"][0]
        if status and status.get("err"): raise RuntimeError(f"transaction failed: {status['err']}")
        if status and status.get("confirmationStatus") in ("confirmed", "finalized"): return
        time.sleep(1)
    raise RuntimeError("transaction not confirmed in time; run the setup again")

def send(instructions, signers):
    blockhash = Hash.from_string(rpc("getLatestBlockhash", {"commitment": "finalized"})["value"]["blockhash"])
    tx = VersionedTransaction(MessageV0.try_compile(signers[0].pubkey(), instructions, [], blockhash), signers)
    confirm(rpc("sendTransaction", base64.b64encode(bytes(tx)).decode(), {"encoding": "base64"}))

def exists(address) -> bool:
    return rpc("getAccountInfo", str(address), {"encoding": "base64", "commitment": "confirmed"})["value"] is not None

def ata_ix(payer, owner, mint):
    ata = Pubkey.from_string(derive_ata(str(owner), str(mint), str(TOKEN)))
    metas = [AccountMeta(payer, True, True), AccountMeta(ata, False, True), AccountMeta(owner, False, False),
             AccountMeta(mint, False, False), AccountMeta(SYSTEM, False, False), AccountMeta(TOKEN, False, False)]
    return ata, Instruction(Pubkey.from_string(ASSOCIATED_TOKEN_PROGRAM_ADDRESS), bytes([1]), metas)      # create if missing

def create_mint(fee, mint, decimals):
    m = mint.pubkey()
    if not exists(m):
        rent = rpc("getMinimumBalanceForRentExemption", 82)
        init = Instruction(TOKEN, bytes([20, decimals]) + bytes(fee.pubkey()) + bytes([0]), [AccountMeta(m, False, True)])
        send([create_account(CreateAccountParams(from_pubkey=fee.pubkey(), to_pubkey=m, lamports=rent, space=82, owner=TOKEN)), init], [fee, mint])
    return m

def mint_to(fee, m, owner, amount, decimals):
    ata = Pubkey.from_string(derive_ata(str(owner), str(m), str(TOKEN)))
    data = bytes([7]) + (amount * 10**decimals).to_bytes(8, "little")
    return Instruction(TOKEN, data, [AccountMeta(m, False, True), AccountMeta(ata, False, True), AccountMeta(fee.pubkey(), True, False)])

def main():
    load_env()
    x.folder().mkdir(parents=True, exist_ok=True)
    x.require_devnet(x.rpc_url())
    buyer, fee, seller, mint = key("buyer"), key("facilitator"), key("seller"), key("mint")
    escrow, gel = key("escrow"), key("gel_mint")
    shops = {s: key("shop_" + s) for s in c.STORES}
    if rpc("getBalance", str(fee.pubkey()))["value"] < 100_000_000:
        try:
            confirm(rpc("requestAirdrop", str(fee.pubkey()), 1_000_000_000))
        except Exception as e:
            sys.exit(f"\nThe automatic faucet refused ({e}).\nOpen https://faucet.solana.com , choose DEVNET, send test SOL to:"
                     f"\n\n    {fee.pubkey()}\n\nthen run this setup again.")

    # x402: NEBA-TEST token, 100 to the buyer once
    m = create_mint(fee, mint, x.DECIMALS)
    buyer_ata, make_buyer = ata_ix(fee.pubkey(), buyer.pubkey(), m)
    _, make_seller = ata_ix(fee.pubkey(), seller.pubkey(), m)
    instructions = [make_buyer, make_seller]
    if not exists(buyer_ata):
        instructions.append(mint_to(fee, m, buyer.pubkey(), 100, x.DECIMALS))
    send(instructions, [fee])

    # baskets: tGEL token, accounts for buyer, escrow and every shop, BUYER_TGEL to the buyer once
    g = create_mint(fee, gel, sp.DECIMALS)
    buyer_gel, make_buyer_gel = ata_ix(fee.pubkey(), buyer.pubkey(), g)
    instructions = [make_buyer_gel] + [ata_ix(fee.pubkey(), o, g)[1] for o in (escrow.pubkey(), *(k.pubkey() for k in shops.values()))]
    if not exists(buyer_gel):
        instructions.append(mint_to(fee, g, buyer.pubkey(), BUYER_TGEL, sp.DECIMALS))
    for who in (buyer, escrow):            # they sign their own transfers, so they need a little SOL for fees
        if rpc("getBalance", str(who.pubkey()))["value"] < GAS_LAMPORTS // 2:
            instructions.append(transfer(TransferParams(from_pubkey=fee.pubkey(), to_pubkey=who.pubkey(), lamports=GAS_LAMPORTS)))
    send(instructions, [fee])

    cfg = {"mint": str(m), "buyer": str(buyer.pubkey()), "pay_to": str(seller.pubkey()), "fee_payer": str(fee.pubkey()),
           "gel_mint": str(g), "escrow": str(escrow.pubkey()), "merchants": {s: str(k.pubkey()) for s, k in shops.items()}}
    (x.folder() / "x402.json").write_text(json.dumps(cfg, indent=2))
    link = lambda a: f"https://explorer.solana.com/address/{a}?cluster=devnet"
    print(f"\nReady on Solana devnet (test tokens only).\n  NEBA-TEST (x402): {link(m)}\n  tGEL (baskets):   {link(g)}"
          f"\n  buyer:            {link(buyer.pubkey())}\n  escrow:           {link(escrow.pubkey())}\nRestart Neba now.")

if __name__ == "__main__":
    main()
