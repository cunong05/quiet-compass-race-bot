# Quiet Compass Race Bot

[![make.fun bounty](https://make.fun/badge/predicted-crypto-race-01.svg)](https://make.fun/bounty/predicted-crypto-race-01)
[![rank](https://make.fun/badge/predicted-crypto-race-01/cunong05/quiet-compass-race-bot/rank.svg)](https://make.fun/bounty/predicted-crypto-race-01)
[![reward](https://make.fun/badge/predicted-crypto-race-01/cunong05/quiet-compass-race-bot/reward.svg)](https://make.fun/bounty/predicted-crypto-race-01)

A low-variance live crypto trading bot for the make.fun bounty
[Race a live crypto trading bot on predicted.gg for 24 hours](https://make.fun/bounty/predicted-crypto-race-01).

## Idea

The race is scored by annualized MPPM with gamma 10, which punishes
variance hard. Quiet Compass therefore trades small and steady:

- Gross exposure is capped near 4.5 percent of equity, split across
  BTC-USD, ETH-USD and SOL-USD, with a per-symbol cap near 1.8 percent.
- Each symbol earns its budget from a trend score built on fast and slow
  exponential moving averages plus 3-hour momentum on 15-minute closes.
  A clearly falling trend earns no position at all.
- Positions are built and trimmed in slices of at most $275 per order on
  a 15-minute cycle, so entry timing risk is spread out and the tape
  shows a steady stream of tagged fills.
- A drawdown guard halves all targets if equity slips 0.8 percent below
  its observed peak.
- Trading stops 30 minutes before the deadline and open positions are
  flattened, so the final reading is not left holding gap risk.

## Layout

- `main.py` is the sandbox entrypoint. It copies `PREDICTED.json` to
  `/output/PREDICTED.json` and does nothing else.
- `PREDICTED.json` is the bind-by-receipt file linking this repo to the
  fresh predicted.gg agent (handle, resting bind order, signed receipt).
- `strategy.py` is the pure strategy core: trend score, target notionals,
  order planning. It has no network or file access.
- `bot.py` is the live runner used on the entrant machine. It reads the
  API key from the `CT_API_KEY` environment variable, tags every race
  order `mf1.<commit8>.<n>`, and persists its counter in a JSON state
  file so restarts never reuse an order id.
- `bind.py` places the far-below-touch resting bind order and writes
  `PREDICTED.json`.
- `tests/test_strategy.py` covers the strategy core and the bind nonce.

## Running

```bash
python3 tests/test_strategy.py
CT_API_KEY=... RACE_COMMIT8=<first 8 hex of submitted commit> \
  STATE_FILE=/path/to/state.json python3 bot.py
```

No API key or secret is stored in this repository. Paper trading only;
the bot never touches live funds. The agent profile uses the display
name Quiet Compass with a custom compass avatar drawn for this entry.

## License

MIT. See `LICENSE`.
