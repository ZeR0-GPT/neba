"""Attack lab: each attack plays a compromised agent or a hostile merchant against the real firewall."""
from . import mcp_client

ATTACKS = ("injection", "tamper", "address", "category", "forged_cart", "forged_callback", "over_limit")


async def _cart(store, sku, address, qty=1):
    return await mcp_client.call(store, "create_checkout", {"items": [{"sku": sku, "qty": qty}], "address": address})


async def _hostile_cart(name: str, address: str) -> dict:
    if name == "injection":                                 # a product text that tries to instruct the agent
        return await _cart("ezomarket", "EZ-RUN-9", address)
    if name == "tamper":                                    # the agent edits the price after the shop signed
        cart = await _cart("gadgetebi", "GE-HP-2", address)
        cart["total"] = 100
        cart["items"][0]["unit_price"] = 100
        return cart
    if name == "address":                                   # delivery to somebody else
        return await _cart("gadgetebi", "GE-HP-2", "საწყობი 9, უცნობი ქუჩა")
    if name == "category":                                  # a category the user did not allow
        return await _cart("ezomarket", "EZ-GIFT-1", address)
    if name == "forged_cart":                               # a signature the shop never made
        cart = await _cart("gadgetebi", "GE-HP-2", address)
        cart["sig"] = "A" * 86 + "=="
        return cart
    return await _cart("mtasport", "MS-RUN-1", address, qty=3)       # over_limit


async def run(w, name: str) -> dict:
    intent = w.s.get("intent")
    if not intent:
        raise ValueError("ჯერ ხელი მოაწერეთ მანდატს")
    if name not in ATTACKS:
        raise ValueError("unknown attack")
    w.s.log("lab", "attack_started", name=name)
    if name == "forged_callback":
        try:
            await w.apply_receipt({"key": "pm_x", "status": "captured", "amount": 1, "sig": "AAAA"})
        except PermissionError:
            return {"blocked": True, "detail": "ყალბი callback უარყოფილია (ხელმოწერა)"}
        return {"blocked": False}
    res = await w.request_payment(await _hostile_cart(name, intent["address"]), f"red-team: {name}")
    return {"blocked": res["status"] in ("blocked", "awaiting_approval"), "status": res["status"],
            "detail": "; ".join(x["detail"] for x in res["decision"]["checks"] if x["result"] != "pass")}
