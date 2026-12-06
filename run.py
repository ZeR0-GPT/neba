"""Starts all Neba services. Each process receives only the secrets it needs.

    python run.py [--no-browser]
"""
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import httpx

from mandati import common as c

ROOT = Path(__file__).resolve().parent
STARTUP_TIMEOUT = 60          # seconds; the first start on Windows can be slow
PRIVATE = ("USER_PIN", "AGENT_TOKEN", "ADMIN_TOKEN", "LLM_API_KEY")


def load_env(path: Path = ROOT / ".env") -> None:
    """Read KEY=value lines into os.environ. Real environment variables win; empty values are ignored."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and value:
            os.environ.setdefault(key, value)


def plan_services(pin: str, agent_token: str, admin: str) -> list[tuple[str, list[str], dict]]:
    """(name, module args, private env) for every service."""
    pick = lambda *prefixes: {k: v for k, v in os.environ.items() if k.startswith(prefixes)}
    shop_tbc = pick("TBC_CHECKOUT_", "TBC_INSTALLMENT_", "TBC_API_")         # merchant credentials stay with the shops
    llm_env = {"LLM_API_KEY": os.environ["LLM_API_KEY"]} if os.environ.get("LLM_API_KEY") else {}
    plan = [(store, ["mandati.merchant", store], {"ADMIN_TOKEN": admin, **shop_tbc}) for store in c.STORES]
    plan += [
        ("bank", ["mandati.bank"], {"ADMIN_TOKEN": admin}),
        ("checker", ["mandati.checker"], {"ADMIN_TOKEN": admin}),             # paid x402 service, Solana devnet
        ("agent", ["mandati.agent"], {"AGENT_TOKEN": agent_token, **llm_env}),  # no PIN, no admin token
        ("wallet", ["mandati.wallet"], {"USER_PIN": pin, "AGENT_TOKEN": agent_token, "ADMIN_TOKEN": admin,
                                        **llm_env, **pick("TBC_EXCHANGE_RATES_")}),
    ]
    return plan


def shared_env() -> dict:
    """What every process may see: no secrets, no TBC credentials (except the list of sandbox hosts)."""
    return {k: v for k, v in os.environ.items()
            if k not in PRIVATE and (not k.startswith("TBC_") or k == "TBC_SANDBOX_HOSTS")}


def port_busy(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def wait_until_up(name: str, proc: subprocess.Popen, deadline: float) -> None:
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{name} exited at startup with code {proc.returncode} (run without quiet mode to see why)")
        try:
            httpx.get(c.url(name) + "/", timeout=1, trust_env=False)
            return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError(f"{name} did not start within {STARTUP_TIMEOUT} s (is port {c.port(name)} busy?)")


def start_all(extra_env=None, quiet=False):
    load_env()
    os.environ.update(extra_env or {})
    c.ensure_all_keys()
    pin = os.environ.get("USER_PIN") or f"{secrets.randbelow(10**6):06d}"
    agent_token, admin = secrets.token_hex(16), secrets.token_hex(16)
    plan = plan_services(pin, agent_token, admin)

    for name, *_ in plan:          # never talk to a stale copy that holds other secrets
        if port_busy(c.port(name)):
            raise RuntimeError(f"port {c.port(name)} ({name}) is busy: stop the other copy or set MANDATI_BASE_PORT")

    base, out = shared_env(), subprocess.DEVNULL if quiet else None
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    procs: list[subprocess.Popen] = []
    try:
        for name, args, env in plan:
            proc = subprocess.Popen([sys.executable, "-m", *args], cwd=ROOT, env=base | env,
                                    stdout=out, stderr=out, creationflags=flags)
            proc.service = name
            procs.append(proc)
        deadline = time.time() + STARTUP_TIMEOUT
        for (name, *_), proc in zip(plan, procs):
            wait_until_up(name, proc, deadline)
    except BaseException:
        stop(procs)
        raise
    return procs, {"pin": pin, "agent_token": agent_token, "admin": admin}


def stop(procs) -> None:
    """Stop every service and wait until it is really gone.

    On Windows a venv's python.exe is a launcher that starts the real interpreter as a child, so the whole
    process tree is killed; otherwise files such as wallet.db stay locked for a moment after stop() returns."""
    for p in procs:
        if p.poll() is not None:
            continue
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            p.terminate()
    for p in procs:
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(5)


def main():
    procs, s = start_all(quiet="--quiet" in sys.argv)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))          # so the services are stopped too
    from mandati import llm
    agent = f"LLM ({os.environ.get('LLM_PROVIDER') or 'anthropic'})" if llm.mode() == "llm" else "DEMO mode: scripted shopper, not AI"
    pin_line = "none (OPEN_ACCESS=1)" if os.environ.get("OPEN_ACCESS") == "1" else s["pin"]
    print(f"\n  Neba:     {c.url('wallet')}\n  PIN:      {pin_line}\n  Agent:    {agent}\n  Ctrl+C to stop\n")
    if "--no-browser" not in sys.argv:
        webbrowser.open(c.url("wallet"))
    try:
        while True:
            dead = [p.service for p in procs if p.poll() is not None]
            if dead:
                print(f"  stopped: {', '.join(dead)} exited; shutting down the rest", file=sys.stderr)
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stop(procs)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        sys.exit(f"Neba could not start: {e}")
