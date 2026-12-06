# Neba: 2-minute video (GAIA + Solana Track)

Before recording, prepare the following:
* A real LLM key in `.env`. The scripted demo mode does not count as an agent.
* Run `solana_setup.py` once.
* Start Neba with `ESCROW_HOLD_SECONDS=20`.
* Sign a mandate with a data budget of 0.5.
* Set the rail to **Solana devnet · tGEL escrow**.

| Time | Show | Say |
|---|---|---|
| 0:00-0:15 | Title "Neba (ნება, permission)", UI | Agents stop at payment: who limits them, who protects them, what if delivery fails? |
| 0:15-0:30 | ☰ Mandate: budget, categories, shops, autonomous limit, expiry; sign with PIN | The user delegates authority once; the agent holds no keys |
| 0:30-1:00 | Type «მიყიდე ძაღლის საკვები 60 ლარამდე»; show the tool steps, the paid x402 check, the justification, the payment card | Agent searches 3 shops over MCP, buys a second opinion over x402, pays 45 tGEL into escrow; the shop verified it on-chain. Click the Explorer link and point at the memo |
| 1:00-1:15 | Ask for a laptop above the autonomous limit; approve on the «ნება?» card | Above the limit it stops; the memo will say `user` instead of `auto` |
| 1:15-1:35 | **Failure:** simulate "lost" on the coffee order; "agent checks" | Verified by tracking, refunded from escrow on-chain; open the refund in Explorer |
| 1:35-1:50 | ☰ Attack lab: hidden instruction; x402 "foreign recipient" | Firewall outside the agent blocks it; a dishonest paid service gets no signature |
| 1:50-2:00 | README diagram + on-chain table | MCP, tool-calling LLM, Ed25519 mandates (AP2/UCP imitation), Solana devnet: tGEL escrow + x402 |

For the live final, also show:
* the pet-food order delivered, then released to the shop (Explorer);
* a payment declined for "not enough tGEL" (two laptops);
* the kill switch;
* the audit log.
