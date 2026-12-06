"""Local stand-in for a devnet RPC node, backed by LiteSVM (a real Solana runtime in memory).

Transactions are really signed and really executed by the SPL Token, Memo and Associated Token programs.
Only the network is simulated: nothing here proves behaviour of the public devnet.
"""
import base64, json, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from solders.litesvm import LiteSVM
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import VersionedTransaction
from solders.transaction_metadata import FailedTransactionMetadata

DEVNET_GENESIS = "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG"
TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
MEMO = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"

class LostReply(Exception):
    """The transaction was executed but the answer never reaches the client (HTTP 500)."""

class Node:
    def __init__(self, genesis=DEVNET_GENESIS):
        self.svm, self.genesis, self.sent, self.lock = LiteSVM(), genesis, set(), threading.Lock()
        self.txs, self.lose_next_reply = {}, False
        node = self
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                q = json.loads(self.rfile.read(int(self.headers["content-length"])))
                try:
                    with node.lock: out = {"result": node.handle(q["method"], q.get("params", []))}
                except LostReply:
                    self.send_response(500); self.send_header("content-length", "0"); self.end_headers(); return
                except Exception as e:
                    out = {"error": {"code": -32000, "message": f"{type(e).__name__}: {e}"[:300]}}
                body = json.dumps({"jsonrpc": "2.0", "id": q["id"], **out}).encode()
                self.send_response(200); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(body))); self.end_headers(); self.wfile.write(body)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def account(self, address): return self.svm.get_account(Pubkey.from_string(address))

    def token_balance(self, token_account) -> int:
        a = self.account(token_account)
        return int.from_bytes(bytes(a.data)[64:72], "little") if a else 0

    def handle(self, method, p):
        ctx = lambda v: {"context": {"slot": 1}, "value": v}
        if method == "getGenesisHash": return self.genesis
        if method == "getBalance": a = self.account(p[0]); return ctx(a.lamports if a else 0)
        if method == "getLatestBlockhash": return ctx({"blockhash": str(self.svm.latest_blockhash()), "lastValidBlockHeight": 1000})
        if method == "getMinimumBalanceForRentExemption": return self.svm.minimum_balance_for_rent_exemption(p[0])
        if method == "getAccountInfo":
            a = self.account(p[0])
            return ctx(None if not a or not a.lamports else {"lamports": a.lamports, "owner": str(a.owner), "data": [base64.b64encode(bytes(a.data)).decode(), "base64"], "executable": a.executable, "rentEpoch": 0, "space": len(a.data)})
        if method == "requestAirdrop":
            r = self.svm.airdrop(Pubkey.from_string(p[0]), p[1]); sig = str(r.signature()); self.sent.add(sig); return sig
        if method in ("simulateTransaction", "sendTransaction"):
            tx = VersionedTransaction.from_bytes(base64.b64decode(p[0]))
            if method == "simulateTransaction":
                r = self.svm.simulate_transaction(tx)
                return ctx({"err": "InvalidAccountData" if isinstance(r, FailedTransactionMetadata) else None, "logs": [], "accounts": None, "unitsConsumed": 1000})
            r = self.svm.send_transaction(tx)
            if isinstance(r, FailedTransactionMetadata): raise RuntimeError(f"transaction failed: {r.err()}")
            sig = str(tx.signatures[0]); self.sent.add(sig); self.txs[sig] = tx; self.svm.expire_blockhash()
            if self.lose_next_reply:
                self.lose_next_reply = False; raise LostReply()
            return sig
        if method == "getTransaction": return self.parsed(p[0])
        if method == "getBlockHeight": return 10
        if method == "getTokenAccountBalance":
            if not self.account(p[0]): raise ValueError("could not find account")
            return ctx({"amount": str(self.token_balance(p[0])), "decimals": 2})
        if method == "getSignatureStatuses":
            return ctx([{"slot": 1, "confirmations": None, "err": None, "status": {"Ok": None}, "confirmationStatus": "finalized"} if s in self.sent else None for s in p[0]])
        raise ValueError(f"unsupported method {method}")

    def parsed(self, sig):
        """Like getTransaction with encoding jsonParsed, for the instructions this project uses."""
        tx = self.txs.get(sig)
        if tx is None: return None
        keys, out = [str(k) for k in tx.message.account_keys], []
        for ix in tx.message.instructions:
            prog, acc, data = keys[ix.program_id_index], [keys[i] for i in list(ix.accounts)], bytes(ix.data)
            if prog == TOKEN and data[:1] == bytes([12]):
                info = {"source": acc[0], "mint": acc[1], "destination": acc[2], "authority": acc[3],
                        "tokenAmount": {"amount": str(int.from_bytes(data[1:9], "little")), "decimals": data[9]}}
                out.append({"program": "spl-token", "programId": prog, "parsed": {"type": "transferChecked", "info": info}, "stackHeight": None})
            elif prog == MEMO:
                out.append({"program": "spl-memo", "programId": prog, "parsed": data.decode(), "stackHeight": None})
            else:
                out.append({"programId": prog, "accounts": acc, "data": "", "stackHeight": None})
        return {"slot": 1, "blockTime": None, "meta": {"err": None}, "transaction": {"signatures": [sig], "message": {"instructions": out}}}
