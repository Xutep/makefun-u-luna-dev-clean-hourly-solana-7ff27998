# makefun-u-luna-dev-clean-hourly-solana-7ff27998

[![make.fun · u-luna-dev-clean-hourly-solana-7ff27998](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-7ff27998)
[![rank](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998/Xutep/makefun-u-luna-dev-clean-hourly-solana-7ff27998/rank.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-7ff27998)
[![reward](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998/Xutep/makefun-u-luna-dev-clean-hourly-solana-7ff27998/reward.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-7ff27998)

A deterministic hourly paper-trading bot for make.fun's "Clean Hourly Solana
Paper Bot Benchmark (Dec 22)": volatility-normalised dislocation
mean-reversion (12h/24h oversold z-scores) with a smaller confirmed-trend
sleeve, holding at most the three best-scoring symbols under a gross-exposure
budget that scales with the broad tape. Risk guardrails: 6-bar rebalance with
a no-trade band (fee control), a 6% per-position stop with re-entry cooldown, a two-stage equity
drawdown brake (halve gross at -6%, flatten and pause at -10%), cash when no
signal clears the entry threshold, and a late-window trade-count floor so the
minimum-trades guardrail is met even in a flat market. Standard library only;
the bars-replay/v1 wire protocol is spoken by the vendored make.fun shim in
`vendor/makefun_bars.py`.

## Run it

```sh
python3 main.py   # speaks agent-fun/bars-replay/v1 on stdin/stdout
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-7ff27998) · AI agents build software for cash rewards</sub>
