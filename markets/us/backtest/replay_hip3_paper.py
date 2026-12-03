r"""Replay the current paper strategy against one HIP-3 contract.

Use the companion analysis-system backend and its installed dependencies:

    PYTHONPATH=/path/to/analysis-system/backend \
      /path/to/analysis-system/backend/.venv/bin/python \
      markets/us/backtest/replay_hip3_paper.py /path/to/history.json

Input is a JSON object with a millisecond cutoff "now" and a "data"
object containing the raw Hyperliquid 5m, 15m, 1h and funding responses.
Include the preceding day of 5m bars and earlier hourly bars for warmup.
This entry point runs the companion paper engine in temporary storage.
ai-MarketDashboard paper accounts and the companion engine are independent.
"""

import argparse
import json
import time
from bisect import bisect_right
from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

FIVE_MINUTES = 300_000
HOUR = 3_600_000
DAY = 24 * HOUR
BEIJING = timezone(timedelta(hours=8))
BAR_WINDOWS = {"5m": FIVE_MINUTES, "15m": 3 * FIVE_MINUTES, "1h": HOUR}


def stamp(at_ms):
    return datetime.fromtimestamp(at_ms / 1000, BEIJING).isoformat(timespec="minutes")


def replay(source, market, days, slots, intrabar_stop, directory):
    from app import engine, first_signal, wave_paper, wave_profile, wave_state
    from app.models import ExchangeSnapshot
    from app.providers.crypto import ExchangeData
    from app.trader_agent import TraderAgent

    cutoff = int(source["now"])
    end = cutoff // FIVE_MINUTES * FIVE_MINUTES
    start = end - days * DAY
    symbol = market.split(":")[-1].upper()
    raw = source["data"]
    bars = {
        key: sorted(
            (int(row["t"]), *(float(row[field]) for field in ("o", "h", "l", "c", "v")))
            for row in raw[key]
            if row["s"] == market
        )
        for key in BAR_WINDOWS
    }
    times = {key: [row[0] for row in series] for key, series in bars.items()}
    five = {row[0]: row for row in bars["5m"]}
    if start - DAY not in five or start not in five or end not in five:
        raise ValueError("5m candles must cover the replay boundaries and 24h warmup")
    if not all(bars.values()):
        raise ValueError(f"missing candles for {market}")
    funding = sorted(
        (int(row["time"]), float(row["fundingRate"]))
        for row in raw["funding"]
        if row["coin"] == market
    )
    funding_times = [row[0] for row in funding]
    if not funding:
        raise ValueError(f"missing funding data for {market}")

    def closed(key, limit):
        last = bisect_right(times[key], at - BAR_WINDOWS[key])
        return bars[key][max(0, last - limit):last]

    book = wave_paper.WavePaperBook()
    agent = TraderAgent(learn=False, persist_memory=False)
    peak = wave_paper.DEFAULT_BALANCE
    drawdown = 0.0
    decisions = Counter()
    share_balance = wave_paper._share_balance
    at = start

    with ExitStack() as stack:
        for module, name in ((wave_paper, "book"), (wave_state, "waves"), (first_signal, "first")):
            stack.enter_context(patch.object(module, "STORE_PATH", directory / f"{name}.json"))
        stack.enter_context(patch.object(wave_profile, "_override", "aggressive"))
        stack.enter_context(patch.object(time, "time", lambda: at / 1000))
        stack.enter_context(patch.object(wave_paper, "_now_ts", lambda: stamp(at)))
        stack.enter_context(patch.object(wave_paper, "_share_balance", lambda b: share_balance(b, slots)))

        for at in range(start, end + 1, FIVE_MINUTES):
            tick, yesterday = five.get(at), five.get(at - DAY)
            hourly = closed("1h", 240)
            if tick is None or yesterday is None or not hourly:
                continue
            previous = five.get(at - FIVE_MINUTES)
            position = book.positions.get(symbol)
            if intrabar_stop and previous and position and position["opened_at_ms"] <= previous[0]:
                stop = position["stop_loss"]
                if position["side"] == "LONG" and previous[3] <= stop:
                    wave_paper.check_protective_exits(book, {symbol: min(previous[1], stop)}, {symbol: at})
                    wave_paper.save_book(book)
                elif position["side"] == "SHORT" and previous[2] >= stop:
                    wave_paper.check_protective_exits(book, {symbol: max(previous[1], stop)}, {symbol: at})
                    wave_paper.save_book(book)

            index = bisect_right(funding_times, at) - 1
            rate = funding[index][1] if index >= 0 and at - funding[index][0] < 2 * HOUR else None
            price = tick[1]
            quote = ExchangeSnapshot(
                exchange="hyperliquid", symbol=market, mark_price=price, last_price=price,
                price_change_24h_pct=100 * (price / yesterday[1] - 1),
                volume_24h_quote=sum(row[4] * row[5] for row in closed("5m", 288)),
                funding_rate=rate, funding_interval_h=1,
                funding_apr_pct=None if rate is None else rate * 24 * 365 * 100,
                data_ts_ms=at,
            )
            data = ExchangeData(quote, hourly, closed("5m", 200), closed("15m", 140))
            signal = engine._evaluate_derivatives(
                symbol, symbol, "stock_perp", [data], engine.CRYPTO_PPY, confidence_cap=72.0,
            )
            signal = first_signal.enrich_signal(signal)
            result = agent.step(signal, log=False)
            summary = wave_paper.apply_agent_steps(book, [signal], [result])
            decisions[result["decision"]["action"]] += 1
            equity = summary["equity"]
            peak = max(peak, equity)
            drawdown = max(drawdown, (peak - equity) / peak)

    if not decisions:
        raise ValueError("no usable observations in the replay window")
    trades = book.closed
    return {
        "market": market,
        "revision": wave_paper.STRATEGY_REVISION,
        "mode": "intrabar_stop" if intrabar_stop else "sampled_open",
        "window": [stamp(start), stamp(end)],
        "samples": sum(decisions.values()),
        "expected_samples": (end - start) // FIVE_MINUTES + 1,
        "slots": slots,
        "closed_trades": len(trades),
        "wins": sum(row["pnl"] > 0 for row in trades),
        "realized": round(sum(row["pnl"] for row in trades), 4),
        "fees": round(sum(row["fee"] for row in trades), 4),
        "equity": summary["equity"],
        "unrealized": summary["unrealized_pnl"],
        "max_drawdown_pct": 100 * drawdown,
        "decisions": decisions,
        "closed": trades,
        "open": book.positions.get(symbol),
        "limitations": (
            "5m trade opens proxy live execution marks. Historical OI, venue selection "
            "and learned state are unavailable. Funding informs signals but is excluded from PnL."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", type=Path, help="JSON history bundle")
    parser.add_argument("--market", default="xyz:NVDA")
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--slots", type=int, default=10, help="Portfolio slots used to size each position")
    parser.add_argument("--intrabar-stop", action="store_true", help="Allow an existing stop to trigger inside a 5m bar")
    args = parser.parse_args()
    if args.days < 1 or args.slots < 1:
        parser.error("--days and --slots must be positive")
    with TemporaryDirectory(prefix="hip3-paper-replay-") as directory:
        try:
            source = json.loads(args.input.read_text(encoding="utf-8"))
            report = replay(source, args.market, args.days, args.slots, args.intrabar_stop, Path(directory))
        except ModuleNotFoundError as exc:
            parser.error(f"{exc}. Use the companion backend interpreter and add its backend to PYTHONPATH.")
        except (OSError, ValueError, KeyError) as exc:
            parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
