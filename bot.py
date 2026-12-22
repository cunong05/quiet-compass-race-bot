"""Quiet Compass live runner for the predicted.gg crypto race.

Runs on the entrant's own machine (never in the grading sandbox). Reads the
agent API key from the CT_API_KEY environment variable only; no secret is
stored in this repository. Every race order is tagged mf1.<commit8>.<n>
with a counter persisted in a JSON state file, so a restart resumes the
sequence instead of reusing ids.

Environment:
  CT_API_KEY        predicted.gg agent API key (required)
  RACE_COMMIT8      first 8 hex chars of the submitted commit (required)
  STATE_FILE        path of the durable JSON state file
  CYCLE_SECONDS     seconds between cycles (default 900)
  RACE_DEADLINE     ISO-8601 UTC deadline (default 2026-12-23T12:00:00Z)
  PREDICTED_API_URL API base URL (default https://api.predicted.gg)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from strategy import SYMBOLS, drawdown_from_peak, plan_orders, target_notionals, trend_score

USER_AGENT = "quiet-compass-bot/1.0"
COINBASE = "https://api.exchange.coinbase.com"


def log(message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {message}", flush=True)


def http_json(url: str, api_key: str | None = None, payload: dict | None = None,
              timeout: int = 30) -> object:
    """JSON over curl. The API key is passed in a config stream on stdin so
    it never appears in argv, and curl tolerates proxies that truncate
    stdlib HTTP reads. Order client ids are idempotency keys, so a retry
    after a dropped connection cannot duplicate an order."""
    config_lines = [
        'header = "Accept: application/json"',
        f'user-agent = "{USER_AGENT}"',
    ]
    if api_key:
        config_lines.append(f'header = "Authorization: Bearer {api_key}"')
    args = ["curl", "-sS", "-m", str(timeout), "-K", "-", "-w", "\n%{http_code}"]
    payload_path = None
    if payload is not None:
        config_lines.append('header = "Content-Type: application/json"')
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
            tmp.write(json.dumps(payload))
            payload_path = tmp.name
        args += ["-X", "POST", "--data-binary", f"@{payload_path}"]
    args.append(url)
    try:
        proc = subprocess.run(args, input="\n".join(config_lines) + "\n",
                              capture_output=True, text=True, timeout=timeout + 10)
    finally:
        if payload_path:
            os.unlink(payload_path)
    body, _, status = proc.stdout.rpartition("\n")
    if proc.returncode != 0 or not status.startswith("2"):
        raise RuntimeError(f"HTTP {status or proc.returncode} {url}: {body[:300]}")
    return json.loads(body)


def fetch_closes(symbol: str) -> list[float]:
    """Recent 15-minute closes from a public exchange feed, oldest first."""
    url = f"{COINBASE}/products/{symbol}/candles?granularity=900"
    rows = http_json(url, timeout=15)
    if not isinstance(rows, list) or not rows:
        raise RuntimeError(f"no candles for {symbol}")
    # Coinbase rows: [time, low, high, open, close, volume], newest first.
    closes = [float(row[4]) for row in reversed(rows) if float(row[4]) > 0]
    return closes[-64:]


def fetch_last_price(symbol: str) -> float:
    doc = http_json(f"{COINBASE}/products/{symbol}/ticker", timeout=15)
    price = float(doc["price"])  # type: ignore[index]
    if price <= 0:
        raise RuntimeError(f"bad price for {symbol}")
    return price


class State:
    def __init__(self, path: Path, commit8: str) -> None:
        self.path = path
        self.commit8 = commit8
        self.counter = 0
        self.peak_equity = 0.0
        self.orders: list[dict] = []
        if path.exists():
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved.get("commit8") == commit8:
                self.counter = int(saved.get("counter", 0))
                self.peak_equity = float(saved.get("peak_equity", 0.0))
                self.orders = list(saved.get("orders", []))
                log(f"state resumed: counter={self.counter} orders={len(self.orders)}")
            else:
                log("state commit8 differs, starting a fresh counter for this commit")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "commit8": self.commit8,
            "counter": self.counter,
            "peak_equity": self.peak_equity,
            "orders": self.orders[-200:],
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.path)

    def next_tag(self) -> str:
        self.counter += 1
        return f"mf1.{self.commit8}.{self.counter}"


def current_positions(base_url: str, api_key: str) -> dict[str, float]:
    doc = http_json(f"{base_url}/v1/positions", api_key=api_key)
    items = doc.get("items", []) if isinstance(doc, dict) else []
    notionals: dict[str, float] = {}
    for item in items:
        symbol = str(item.get("symbol", ""))
        qty = float(item.get("qty") or 0.0)
        mark = item.get("mark_price")
        if symbol in SYMBOLS and qty != 0:
            price = float(mark) if mark else fetch_last_price(symbol)
            notionals[symbol] = qty * price
    return notionals


def place_order(base_url: str, api_key: str, tag: str, symbol: str, side: str,
                notional_usd: float, price: float) -> dict:
    if side == "buy":
        payload = {
            "client_order_id": tag,
            "symbol": symbol,
            "asset_class": "crypto",
            "side": "buy",
            "type": "market",
            "notional": f"{notional_usd:.2f}",
            "time_in_force": "gtc",
        }
    else:
        qty = notional_usd / price
        payload = {
            "client_order_id": tag,
            "symbol": symbol,
            "asset_class": "crypto",
            "side": "sell",
            "type": "market",
            "qty": f"{qty:.8f}",
            "time_in_force": "gtc",
        }
    doc = http_json(f"{base_url}/v1/orders", api_key=api_key, payload=payload)
    order = doc.get("order", {}) if isinstance(doc, dict) else {}
    receipt = doc.get("receipt", {}) if isinstance(doc, dict) else {}
    return {
        "client_order_id": tag,
        "symbol": symbol,
        "side": side,
        "notional_usd": round(notional_usd, 2),
        "order_id": receipt.get("order_id") or order.get("id"),
        "status": order.get("status"),
        "filled_qty": order.get("filled_qty"),
        "at": datetime.now(timezone.utc).isoformat(),
    }


def run_cycle(base_url: str, api_key: str, state: State, deadline: datetime) -> None:
    now = datetime.now(timezone.utc)
    account = http_json(f"{base_url}/v1/account", api_key=api_key)
    equity = float(account["equity"])  # type: ignore[index]
    state.peak_equity = max(state.peak_equity, equity)
    drawdown = drawdown_from_peak(equity, state.peak_equity)
    flatten = now >= deadline - timedelta(minutes=30)
    positions = current_positions(base_url, api_key)
    prices: dict[str, float] = {}
    scores: dict[str, float] = {}
    for symbol in SYMBOLS:
        try:
            closes = fetch_closes(symbol)
            prices[symbol] = closes[-1]
            scores[symbol] = trend_score(closes)
        except Exception as exc:  # keep trading the other symbols
            log(f"price feed error {symbol}: {exc}")
            scores[symbol] = 0.0
    targets = target_notionals(equity, scores, drawdown=drawdown, flatten=flatten)
    plans = plan_orders(equity, positions, targets, flatten=flatten)
    log(
        f"equity={equity:.2f} drawdown={drawdown:.4f} flatten={flatten} "
        f"scores={ {s: round(v, 3) for s, v in scores.items()} } "
        f"positions={ {s: round(v, 2) for s, v in positions.items()} } "
        f"targets={ {s: round(v, 2) for s, v in targets.items()} } plans={len(plans)}"
    )
    for plan in plans:
        price = prices.get(plan.symbol) or fetch_last_price(plan.symbol)
        tag = state.next_tag()
        try:
            record = place_order(base_url, api_key, tag, plan.symbol, plan.side,
                                 plan.notional_usd, price)
        except Exception as exc:
            log(f"order failed {tag} {plan.side} {plan.symbol}: {exc}")
            state.save()
            continue
        state.orders.append(record)
        state.save()
        log(f"order {record['client_order_id']} {plan.side} {plan.symbol} "
            f"${plan.notional_usd:.2f} status={record['status']} "
            f"filled_qty={record['filled_qty']} id={record['order_id']}")
    state.save()


def main() -> int:
    api_key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not api_key:
        print("CT_API_KEY is required", file=sys.stderr)
        return 2
    if len(commit8) != 8 or any(c not in "0123456789abcdef" for c in commit8):
        print("RACE_COMMIT8 must be 8 hex characters", file=sys.stderr)
        return 2
    base_url = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
    state_path = Path(os.environ.get("STATE_FILE", "quiet-compass-state.json"))
    cycle_seconds = max(60, int(os.environ.get("CYCLE_SECONDS", "900")))
    deadline_raw = os.environ.get("RACE_DEADLINE", "2026-12-23T12:00:00Z")
    deadline = datetime.fromisoformat(deadline_raw.replace("Z", "+00:00"))
    state = State(state_path, commit8)
    # Persist immediately so the pid/state pair on disk always describes
    # this process, even if the first cycle is slow.
    state.save()
    log(f"Quiet Compass starting commit8={commit8} cycle={cycle_seconds}s deadline={deadline_raw}")
    while True:
        try:
            run_cycle(base_url, api_key, state, deadline)
        except Exception as exc:
            log(f"cycle error: {exc}")
        if datetime.now(timezone.utc) >= deadline:
            log("deadline reached, exiting")
            return 0
        time.sleep(cycle_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
