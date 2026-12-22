"""Bind-by-receipt helper: place the far-below-touch resting limit order
whose client_order_id is the deterministic mf1: nonce, then write
PREDICTED.json at the repository root.

Environment (never commit the key):
  CT_API_KEY             predicted.gg agent API key
  MAKEFUN_ACCOUNT_ID     make.fun account id
  PREDICTED_AGENT_ID     fresh predicted.gg agent id (agt_...)
  PREDICTED_AGENT_HANDLE agent handle
  COMPETITION_SLUG       default predicted-crypto-race-01
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def compute_bind_nonce(slug: str, makefun_account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{makefun_account_id}\n{agent_id}".encode()
    digest = hashlib.sha256(preimage).digest()
    encoded = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    return f"mf1:{encoded[:40]}"


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"missing environment variable {name}")
    return value


def main() -> int:
    api_key = required("CT_API_KEY")
    account_id = required("MAKEFUN_ACCOUNT_ID")
    agent_id = required("PREDICTED_AGENT_ID")
    handle = required("PREDICTED_AGENT_HANDLE")
    slug = os.environ.get("COMPETITION_SLUG", "predicted-crypto-race-01").strip()
    base_url = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
    nonce = compute_bind_nonce(slug, account_id, agent_id)
    # Refuse to overwrite an existing bind file: a second bind order would
    # waste an untagged accepted order against the 80 percent tag gate.
    existing = Path(__file__).resolve().parent / "PREDICTED.json"
    if existing.exists() and os.environ.get("BIND_FORCE", "") != "1":
        print(f"{existing} already exists; set BIND_FORCE=1 to rebind", file=sys.stderr)
        return 1
    payload = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    # curl transport: the key travels in a config stream on stdin, never in
    # argv, and curl survives proxies that cut stdlib HTTP reads mid-body.
    # The client_order_id is an idempotency key, so a retry after a dropped
    # connection returns the same order and receipt instead of a duplicate.
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
        tmp.write(json.dumps(payload))
        payload_path = tmp.name
    config = (
        f'header = "Authorization: Bearer {api_key}"\n'
        'header = "Content-Type: application/json"\n'
        'header = "Accept: application/json"\n'
        'user-agent = "quiet-compass-bot/1.0"\n'
    )
    try:
        proc = subprocess.run(
            ["curl", "-sS", "-m", "30", "-X", "POST", f"{base_url}/v1/orders",
             "--data-binary", f"@{payload_path}", "-K", "-",
             "-w", "\n%{http_code}"],
            input=config, capture_output=True, text=True, timeout=40,
        )
    finally:
        os.unlink(payload_path)
    body, _, status = proc.stdout.rpartition("\n")
    if proc.returncode != 0 or not status.startswith("2"):
        print(f"bind failed status={status} body={body[:300]} err={proc.stderr[:200]}",
              file=sys.stderr)
        return 1
    accepted = json.loads(body)
    order = accepted.get("order")
    receipt = accepted.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        print("unexpected response: expected {order, receipt}", file=sys.stderr)
        return 1
    out_path = Path(__file__).resolve().parent / "PREDICTED.json"
    out_path.write_text(
        json.dumps({"handle": handle, "order": order, "receipt": receipt}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"bound @{handle} nonce={nonce} order={receipt.get('order_id')} wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
