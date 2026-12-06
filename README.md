# Neba (ნება, "permission"): safe agentic payments for Georgian online shops

**The agent proposes. Rules and the human decide.**
A Georgian-speaking AI agent searches several shops, compares offers, justifies its choice and pays. Every payment goes through
a wallet and firewall that run apart from the agent. It can pay through a local test bank, the TBC sandbox or **Solana devnet
(a test token pegged to the lari, held in escrow until delivery)**.

Sandbox and test networks only. There is no real money and there are no real cards. The bank calls go to test environments or
local mocks, and Solana runs on **devnet** with test tokens that we minted ourselves. All shops and products are fictional.

![UI](docs/ui.png)

## Contents
[Problem](#problem-and-target-users) · [Solana integration](#solana-integration-devnet) · [On-chain proof](#on-chain-verification-devnet)
· [Setup](#setup-and-run) · [System design](#system-design) · [AI](#ai-models-and-how-it-solves-the-task) · [Protocols](#protocols)
· [Error scenarios](#error-scenarios) · [Real vs mock](#real-vs-mock) · [Trade-offs](#trade-offs) · [Scaling](#scaling)
· [Requirements checklist](#requirements-checklist) · [Team](#team)

## Problem and target users
Agents can already search and fill a cart, but they stop at payment. Nobody can say what the agent is allowed to buy, whether
it was manipulated, or what happens when delivery goes wrong. Global agentic-commerce protocols (AP2, UCP, ACP) are mostly
shown on international card networks, while Georgian shops use local bank infrastructure.

* **Shopper:** delegates purchases such as coffee, pet food or a laptop. They sign limits once: budget, categories, shops,
  an autonomous limit and an expiry time. Above the autonomous limit the agent stops and asks.
* **Georgian online shop:** becomes agent-ready with one MCP endpoint and a UCP-style profile, without changing its bank.
  With the Solana rail it is paid in a lari-denominated stablecoin and checks each payment on-chain itself.
* **Georgian bank or PSP:** gets verifiable evidence of who authorised each payment. On Solana that evidence is a public
  memo bound to the signed mandate.

**What is different:**
* The mandate layer does not depend on the payment rail, so the same mandate covers the mock bank, TBC and Solana.
* The firewall runs outside the agent.
* The injection patterns cover Georgian.
* Shoppers get **escrow with automatic on-chain refunds**.
* Disputes come with signed evidence.

## Solana integration (devnet)
Solana is not a payment button here: it is part of the agent's workflow in three places.

| # | What | Who signs | Verified by |
|---|---|---|---|
| 1 | **Basket checkout in tGEL**: the agent's purchase is paid into an **escrow** account; the memo is the on-chain authorisation record | wallet (buyer key) | wallet, **shop** and escrow agent, each reading the transaction back from the chain |
| 2 | **Escrow release / refund**: released to the shop after delivery and a dispute window; refunded on-chain for a lost parcel, wrong item, kill switch or a failed order | escrow agent (separate service) | wallet checks the agent's signed receipt and links the transaction |
| 3 | **x402 pay-per-use**: the agent buys a second opinion on a product before paying (agent-to-service payment) | wallet (buyer key) | the service's x402 facilitator settles on devnet |

**Why Solana.**
* Settlement in seconds for a fraction of a tetri, so pay-per-request and per-order escrow are practical.
* Stablecoins let a lari-denominated shop be paid without card networks.
* A public ledger gives the shop, the shopper and a dispute reviewer the same verifiable record. Nobody has to trust the
  others' database.

**tGEL** is a test token we minted on devnet: 1 tGEL = 1 GEL, 2 decimals, so 1 base unit = 1 tetri. In production it would be
a regulated GEL stablecoin, or USDC with a TBC exchange-rate conversion (the agent already has a TBC rates tool).

### Flow of one purchase
```mermaid
sequenceDiagram
  participant U as User
  participant A as Agent (LLM, no keys)
  participant W as Wallet + firewall
  participant S as Shop (MCP)
  participant C as Solana devnet
  participant E as Escrow agent
  U->>W: sign mandate (budget, categories, shops, expiry)
  U->>A: "buy dog food under 60 lari"
  A->>S: search_products, create_checkout (MCP)
  S-->>A: shop-signed cart
  A->>W: check_product_safety (optional)
  W->>C: x402 payment, 0.05 NEBA-TEST
  A->>W: request_payment(cart, justification)
  W->>W: firewall: signatures, limits, category, shop, address, injection
  W->>C: transferChecked tGEL -> escrow + memo neba:pay:payment:cart:mandate:auto
  W->>C: confirm, then read it back (amount, mint, recipient, memo)
  W->>S: POST /orders {solana_tx, cart}
  S->>C: getTransaction: is this my cart's total, in escrow, memo bound to my cart?
  S-->>W: order id
  Note over W,E: after delivery and the dispute window
  W->>E: wallet-signed release (or refund)
  E->>C: read the deposit back, then escrow -> shop (or -> buyer)
```

**The memo** `neba:pay:<payment id>:<cart hash>:<mandate hash>:<auto|user>` puts on-chain which shop-signed cart was paid,
under which user-signed mandate, and whether the firewall paid autonomously or a human approved.

**Security and authorisation on the Solana rail:**
* **The agent holds no key.** The wallet signs only after the firewall allows the payment, or after the user approves it with
  the PIN.
* **Devnet only.** Before any key is used, the wallet and the escrow agent ask the node for its genesis hash and refuse
  mainnet.
* **Recorded before sent.** The wallet stores the signature and `lastValidBlockHeight` before sending, so a lost answer is
  reconciled and never paid twice. A transaction that can no longer land (expired blockhash) counts as *not charged*.
* **Preflight refusal is a decline.** If preflight refuses the transaction (for example, not enough tGEL), it was never
  executed. The payment is `declined` and the budget is released.
* **The shop verifies independently.** It accepts only one `transferChecked` of exactly the cart total, in tGEL, into the
  escrow account, with a memo bound to *its* signed cart. A payment for another cart is refused.
* **The escrow agent is a separate process.** It is the only one with the escrow key. It moves money only on a wallet-signed
  instruction, after reading the deposit back from the chain, and once per payment. A ledger written *before* sending makes
  it safe across restarts.
* **No refund after release.** Once the shop has been paid, a later dispute goes to a human.

### On-chain verification (devnet)
All of these were produced by the agent in one run (`LLM_PROVIDER=demo`) on the public devnet, and checked again with
`getTransaction` afterwards:

| Step | Transaction | Memo |
|---|---|---|
| x402 safety check before buying (0.05 NEBA-TEST) | [4VPTA3…ERUQid](https://explorer.solana.com/tx/4VPTA3WcCBtxw7Ty7g1ZKEyzDLsgRgLeLoUEMeauY4ZgreF9KZUvQeGpwsgYKPXMrLH4utT4ptSXTV1LKjERUQid?cluster=devnet) | `neba:ezomarket:EZ-PET-1:…` |
| Dog food 45.00 tGEL, buyer → escrow | [5H9is7…XAR553](https://explorer.solana.com/tx/5H9is7XBUvaYZ1GLhoJxpu3BHMfzmr7Si5J4aoFnVa79fHb1mJfbxFMyFRfPFgqhmwKghDpV9PQSKhhSdbXAR553?cluster=devnet) | `neba:pay:pm_0f32713ec64f:5f71acd01b0f31f2:f76a4568b8a2546f:auto` |
| Delivered, so escrow → shop | [5GKo4k…YsKMS](https://explorer.solana.com/tx/5GKo4kCX6yDFioVZx4pGSLcjaXk5tMc4j4ejBmmqpUzNmJkg6KJAKAZErGbJdjGcVKf9mCgarfHZZo1ME2gYsKMS?cluster=devnet) | `neba:release:pm_0f32713ec64f` |
| Coffee 39.00 tGEL, buyer → escrow | [5fwZLf…pLCG](https://explorer.solana.com/tx/5fwZLfn7wt7NGWcqL7je7PQbZ1fAkX9vYnQmL7sTrw9NUsShUoPRzFxaQwmhnNSf1ZWqLWgbNMiLUHqGrGNpLCG?cluster=devnet) | `neba:pay:pm_11aeec26c450:…:auto` |
| **Failure:** parcel lost, so the agent claims and escrow → buyer | [wX5hns…gWyiZ](https://explorer.solana.com/tx/wX5hns2HYVwaCCQey5HQFd6CizfAcfNF2EkvDZ4p3zFhPyGxzmEuxwaAZXED81ghqpk8LL29CNHHRAGCKfgWyiZ?cluster=devnet) | `neba:refund:pm_11aeec26c450` |
| **Failure:** two laptops, 5,598 tGEL, more than the wallet holds | none: preflight refused it, so the payment is `declined` and nothing moved | |

Accounts: [tGEL mint](https://explorer.solana.com/address/DHbBtqNT18cKNKMF6WtZCjoSszEh1qmuWc3xap3KEd5k?cluster=devnet) ·
[buyer wallet](https://explorer.solana.com/address/GzT4cFiFiWSzk7vS2WzS9wN4ZNuwS37YBmVc18DyUvZK?cluster=devnet) ·
[escrow](https://explorer.solana.com/address/ELMpwfjES4Qha4hcpT8t3ehDayGQ3Zp6pVexB96pZy5Z?cluster=devnet) ·
[NEBA-TEST mint (x402)](https://explorer.solana.com/address/3SWjtNfXYbP36RYCYh6huC5WS36XpdjHFdKq4TpNL3Nb?cluster=devnet).
These are the addresses of our setup. If you run `solana_setup.py` yourself you get your own.

### x402 micro-payments (agent-to-service)
The agent can buy a **second opinion** on a product from a separate service for 0.05 test tokens. It uses
[x402](https://www.x402.org) v2 (`exact` scheme, official `x402` Python SDK).

**The flow:**
1. The wallet requests the report and gets `402` with a `PAYMENT-REQUIRED` header.
2. The wallet checks the terms and signs an SPL token transfer.
3. It retries with `PAYMENT-SIGNATURE`.
4. The service's own SDK facilitator verifies the payment, pays the network fee and settles.
5. The report comes back with `PAYMENT-RESPONSE`.

The wallet signs only if all of these hold:
* the kill switch is off;
* the mandate is valid and the shop is allowed;
* the node is devnet;
* the token, recipient and fee payer are ours;
* the memo is bound to that product;
* the price is at most 0.05 per request;
* it fits the mandate's data budget;
* there are no extra terms such as split payments.

A signed payment counts against the budget even if its outcome is unknown, and it is not retried. The report itself is
simple: the firewall's injection patterns plus a price comparison. It demonstrates paying for data within limits; it is not
a commercial safety product.

## TBC Bank integration (developers.tbcbank.ge)
| TBC item | How it is used | Needs | Status |
|---|---|---|---|
| AI skills ([TBCBank/ai](https://github.com/TBCBank/ai)) | Vendored in `.agents/skills`, `.claude/skills`; rules in `AGENTS.md`; the API clients follow them | nothing | included |
| Exchange Rates | USD/EUR rates in the UI; agent tool `get_exchange_rates` | app key | stand-in tested only |
| Online Installment | **User-only** choice on a payment awaiting approval; order created only at status 8 | app key/secret, test merchantKey | stand-in tested only |
| Checkout (TPay) | Selectable payment rail: create, customer pays on TBC's page, verify status and amount, cancel for refund | sandbox URL and merchant credentials | stand-in tested only |
| Business Integration Services | Not used: it manages a company's own accounts and transfers, not shopper checkout | - | skill included |

* Production hosts (`api.tbcbank.ge`, `openbanking.tbcbank.ge`) are refused in code. Checkout has **no default URL**: use it
  only with a sandbox address that TBC gives you.
* The **shops** hold the merchant credentials. The wallet sends them signed requests, and the agent has no route to them.
* On TBC rails the customer completes the payment on TBC's page, so those purchases are not autonomous. Autonomous payment
  is shown on the mock bank and on Solana.

## Setup and run
You need Python 3.11+. **On Windows:** double-click `run.bat`. The first run creates `.env`; add your key and run it again.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # set LLM_PROVIDER / LLM_API_KEY / LLM_MODEL
python solana_setup.py      # once: devnet keys, tGEL + NEBA-TEST tokens, escrow and shop accounts (test SOL only)
python run.py               # prints the URL and PIN
```
**In the UI:**
1. Open ☰ **Mandate** and sign a mandate. A data budget above 0 enables the paid safety checks.
2. Open ☰ **TBC** and set the payment rail to **Solana devnet · tGEL escrow**.
3. Chat in Georgian, for example «მიყიდე ძაღლის საკვები 60 ლარამდე».

Each payment card shows its escrow state and Solana Explorer links. Use **"მივიღე — გადაუხადე მაღაზიას"** to release
early, or the delivery simulation to trigger a refund.

**Setup notes:**
* If the devnet faucet refuses, `solana_setup.py` prints an address to fund at faucet.solana.com.
* `ESCROW_HOLD_SECONDS` sets the dispute window after delivery (default 120).

**Tests:** run `pip install pytest && python -m pytest -q tests`.
* There are 73 tests.
* The Solana tests run real signed transactions on an in-memory Solana runtime (LiteSVM) behind a local RPC stand-in. The
  public devnet was exercised separately (see the table above).

**Demo mode (no AI): fallback only.** Without `LLM_API_KEY`, or with `LLM_PROVIDER=demo`, a **scripted shopper that is not
AI** answers (`mandati/demo_agent.py`). It uses the same tools and limits, and the UI labels it "დემო რეჟიმი". The GAIA rules
exclude scripted chatbots, so **the submission and the live demo must run with a real tool-calling LLM.**

## System design
```mermaid
flowchart LR
  U((User)) -- "PIN: mandate, approve, kill, release" --> W[Wallet + firewall :8700<br/>buyer keys, audit log]
  U -- chat --> W --> A[LLM agent :8701<br/>no keys]
  A -- "MCP: search, checkout, orders" --> M[3 Georgian shops :8703-8705<br/>MCP + UCP-style profile]
  A -- "propose cart / claim / paid check" --> W
  W -- "re-read product (MCP)" --> M
  W -- "signed mandate chain" --> B[Mock bank :8702<br/>+ Solana escrow agent]
  W -- "tGEL into escrow + memo" --> SOL[(Solana devnet)]
  M -- "verify payment on-chain" --> SOL
  B -- "release / refund" --> SOL
  W -- "x402 pay per report" --> C[Safety-check service :8706<br/>x402 facilitator] --> SOL
  W -- "proof -> order" --> M
```
| Component | File | Holds | Trust |
|---|---|---|---|
| Agent | `mandati/agent.py` | nothing | Untrusted. Can only propose |
| Demo shopper (no AI) | `mandati/demo_agent.py` | nothing | Fallback; same tools and limits |
| Shop | `mandati/merchant.py`, `catalog.py` | its signing key, TBC merchant credentials | Its text is untrusted; its carts are signed; it verifies payments itself |
| Firewall (pure rules) | `mandati/policy.py` | - | Deterministic |
| Wallet, approvals, refunds, audit | `mandati/wallet.py`, `store.py` | user and wallet keys, Solana buyer key | Trusted |
| Solana rail | `mandati/solana_pay.py` | - | Shared code: build, send, confirm, read back |
| Mock bank + escrow agent | `mandati/bank.py` | bank key, Solana escrow key | Verifies every signature and every deposit itself |
| x402 service | `mandati/checker.py`, `x402_wallet.py` | facilitator key | The wallet checks its terms before signing |
| Launcher | `run.py` | - | Gives each process only its own secrets |

## AI: models and how it solves the task
* **Agent:** any tool-calling LLM: Anthropic (`claude-sonnet-5-5` by default) or any OpenAI-compatible endpoint, for
  example Gemini through its OpenAI-compatible API.
  * It plans its own steps with 11 tools, searches all shops and compares at least two offers.
  * It writes a justification that names the alternatives, and recovers from tool errors (at most 14 steps).
  * On the Solana rail it checks its tGEL balance first and reports the Explorer link as proof.
* **Vision:** inspects delivery photos. A second, separate call by the wallet must confirm damage before any automatic refund.
* **Injection classifier:** a second layer in the wallet. It can only make a decision stricter.
* **Not AI, on purpose:** limits, signatures, approvals, payments and escrow. The model's output never moves money by itself.

## Protocols
* **MCP** (official Python SDK, streamable HTTP): every shop exposes `search_products`, `get_product`, `create_checkout`,
  `get_order` and `contact_merchant`.
* **AP2 imitation:** a chain of Ed25519 signatures. `IntentMandate` (the user's constraints) → `CartMandate` (shop-signed
  checkout) → `PaymentMandate` (wallet-signed). On Solana, the payment memo binds the hashes of the cart and the mandate. The
  names follow early AP2; this does not implement AP2's verifiable credentials.
* **UCP imitation:** a `/.well-known/ucp` discovery profile per shop, including `payment_handlers` (mock bank and Solana tGEL
  escrow). It is not a certified implementation.
* **x402 v2** on Solana devnet, using the official SDK.

## Firewall decisions
| Check | Fails to |
|---|---|
| kill switch, mandate and cart signatures/expiry, arithmetic | block |
| shop allowed, category allowed, delivery address, catalog and price match, injection, **not enough money left in the mandate** | block |
| quantity, autonomous limit, velocity, duplicate | ask the human |

## Error scenarios
| Scenario | Behaviour |
|---|---|
| Not enough money left in the mandate | `blocked` before any payment; a human approval cannot override it; raise the budget by signing a new mandate |
| Card declined / insufficient funds | `declined`, budget released, no retry |
| **Solana: not enough tGEL** | preflight refuses it, nothing is executed; `declined`, budget released |
| Bank timeout or lost callback | wallet asks the bank by idempotency key; never assumes "not charged" |
| **Solana: answer lost after sending** | signature was stored first; wallet reconciles from the chain; paid once, order created |
| **Solana: blockhash expired before landing** | `failed`, *not charged* (it can never land) |
| Agent retries | same cart returns the same payment |
| Kill switch while a payment is in flight | captured payment is refunded (on Solana: from escrow), no order |
| Paid but shop cannot create the order | automatic refund (on Solana: from escrow) |
| **Shop shown a transaction for another cart** | refused: memo not bound to its cart |
| **Forged or mismatched escrow instruction** | escrow agent refuses: not wallet-signed, or deposit/memo/cart do not match |
| Lost parcel / wrong item | checked against tracking by code, auto refund (on Solana: on-chain) |
| Damaged parcel | auto refund only under the user's limit, with high confidence and a second model check; otherwise a human decides |
| Dispute after escrow was released | goes to a human (no automatic clawback) |
| Paid check: dishonest price, recipient or split terms | wallet refuses to sign |
| Shop unreachable | agent continues with the others; firewall blocks carts it cannot verify |
| LLM API down | agent stops with an error; classifier failure sends the payment to a human |
| Forged callback, forged cart, edited audit log | rejected / detected |
| Wrong or reused SMS code, or a code from another payment | approval refused; 3 wrong tries burn the code; a code works once, for one payment and amount, for 2 minutes |

## Real vs mock
| Real (implemented and tested) | Mock / simulated |
|---|---|
| MCP servers and clients | Local bank, payment tokens (`tok_test_*`) |
| Ed25519 mandate chain, firewall, approvals, kill switch | Shops, products, prices, couriers, tracking, delivery photos |
| **Solana devnet transactions**: tGEL payments, escrow release/refund, x402 settlement, on-chain verification | **tGEL and NEBA-TEST have no value** (our own devnet tokens) |
| Callbacks, idempotency, reconciliation, refunds | Identity: a PIN plus a **simulated SMS code** (shown on screen, no SMS is sent) stand in for passkeys / bank SCA |
| Hash-chained audit log with a signed head | Merchant "support" replies |
| LLM tool calling (needs your key) | AP2 and UCP are imitations; escrow is a key-holding service, not an on-chain program |

The automated tests use a **test double** instead of the model, and local stand-ins for the LLM API, TBC's APIs and a Solana
RPC node (LiteSVM executes the real SPL Token and Memo programs). They do not measure model quality.

## Trade-offs
* **Rules over model judgement for money:** less flexible, but predictable and testable.
* **Escrow agent instead of an on-chain escrow program.** It is quick to build, easy to audit, and every movement is still
  on-chain and verifiable. The cost is trust in the escrow agent's key. The next step is an Anchor program: a PDA vault with
  a release timeout and refund authority, removing that trust.
* **Our own tGEL instead of devnet USDC:** a devnet USDC faucet is rate-limited, and a lari-denominated token matches
  Georgian prices. A production version would use a regulated stablecoin.
* **Buyer pays its own fees** (0.000005 SOL per transaction): simpler than a fee-payer service; the x402 rail shows the
  fee-payer pattern.
* **Local mock bank beside TBC and Solana:** works offline, allows autonomous payment and can inject failures.
* **Local processes instead of containers:** quick to run; the boundary is the process and its secrets, not a hardened
  sandbox.

## Known limits
* All processes run as one OS user, so malicious *code* (not just a manipulated model) could read key files, including the
  Solana keys in `data/solana/`. Production: separate hosts, HSM / KMS.
* Pattern-based injection detection can be bypassed. The real protection is that category, shop, price, address and amount
  are enforced whatever the text says.
* Several small purchases can stay under the autonomous limit; the total budget and velocity limits bound this.
* "Lost" and "wrong item" rely on the shop's tracking data being honest.
* Only full refunds come from escrow. One user, one active mandate, localhost without TLS.

## Scaling
* Move SQLite to PostgreSQL, with row locks for budget reservation.
* Move in-process callbacks to a queue with retries.
* Run stateless agent workers per user, and keep per-merchant keys in a registry.
* On Solana:
  * one escrow PDA per order (on-chain program);
  * a priority fee and a durable nonce for congested slots;
  * a websocket subscription instead of polling;
  * a dedicated RPC provider.
* Use passkeys for approval and OpenTelemetry on the audit events.

## Requirements checklist
**GAIA main track:**
* LLM with tool calling (`mandati/llm.py`, `agent.py`), an agentic workflow and MCP.
* AP2/UCP imitation.
* Sandbox-only payments (mock bank, TBC sandbox, Solana devnet).
* Human in the loop (PIN plus a simulated SMS code for approvals, kill switch), an audit log, declined payments, callbacks and refunds.
* A control component separate from the agent (wallet and firewall).
* README with architecture, trade-offs, error scenarios, scaling and real vs mock.
* A video script in `docs/demo-script.md`.

**Solana Track:**

| Direction | Where |
|---|---|
| 1 Autonomous agentic payments | the agent pays baskets in a stablecoin within the mandate; confirmed and read back on-chain |
| 2 Programmable payments & human control | mandate: budget, categories, shops, expiry, autonomous limit; human approval; kill switch; approval type recorded in the memo |
| 3 Agent-ready commerce | MCP shops with a UCP profile advertising Solana checkout; the shop verifies and reconciles payments on-chain |
| 4 Security & on-chain verification | independent firewall; on-chain authorisation memo; amount, mint, recipient and memo verified by three parties |
| 5 Escrow, refunds & disputes | escrow with conditional release after delivery; automatic on-chain refunds; dispute dossier |
| 6 Agent-to-service payments | x402 pay-per-use safety check on Solana |

**Still to do by the team:**
* Run the final demo with a real LLM key.
* Record the 2-minute video, including a failure case.
* Publish the repository publicly.
* Fill in the team section below.

## Team
| Barbare Beshkenadze | Team leader IT |
| Irakli Abramashvili| Team member IT |

