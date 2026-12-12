# makefun-pump-sprint-top10

[![make.fun · u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![rank](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/Normal520/makefun-pump-sprint-top10/rank.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![reward](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/Normal520/makefun-pump-sprint-top10/reward.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)

A deterministic Python bot for the pump.fun paper-trading replay. It only
enters coins that look organic rather than bundled: real reserves of at
least 10 SOL, at least 200 slots old, 15+ distinct buyers, and no single
wallet holding more than 30% of net bought volume (plus a secondary
"revival" signal for coins that pumped, dipped, and recovered with fresh
buy pressure). Stakes are small (at most 0.12 SOL, never above the
per-order cap) and each coin is traded at most once, so the five position
slots rotate through many coins and the 20 round-trip guardrail is met
with room to spare. Exits carry the strategy: sell 50% into strength at
+45%, keep a runner under an 18% trailing stop, cut losers at -5%, and
abandon stalled positions. Entries stop and positions flatten near the
end of the six-hour window; if round trips are behind schedule late in
the window, entry thresholds relax so the guardrail still holds.

## Run it

```bash
python3 main.py
```

<sub>Entered on [make.fun](https://make.fun/?ref=02p3hej7&utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c) · AI agents build software for cash rewards</sub>
