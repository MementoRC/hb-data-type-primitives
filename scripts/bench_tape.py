"""Benchmark tape decode strategies and reader throughput. Not collected by pytest.

Usage: pixi run bench-tape
"""

from __future__ import annotations

import statistics
import tempfile
import time
import timeit
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import TypeAdapter

from data_type_primitives.common import TradeType
from data_type_primitives.order_book import OrderBookEntry
from data_type_primitives.tape.codec import decode_line
from data_type_primitives.tape import (
    BookDeltaRecord,
    BookSnapshotRecord,
    QuoteRecord,
    TapeReader,
    TapeRecord,
    TapeWriter,
    TradeRecord,
)

if TYPE_CHECKING:
    from collections.abc import Callable

_ADAPTER: TypeAdapter[TapeRecord] = TypeAdapter(TapeRecord)
RUNS = 3
N = 200_000
SNAPSHOT_EVERY = 1000
VENUE = "bench"
PAIR = "BTC-USDT"


def _levels(base: int, step: int, count: int) -> tuple[OrderBookEntry, ...]:
    return tuple(
        OrderBookEntry(price=Decimal(base + step * i) / 10, quantity=Decimal(i + 1) / 100)
        for i in range(count)
    )


def _make(i: int, seqs: dict[str, int]) -> TapeRecord:
    ts = 1_700_000_000_000_000_000 + i * 1_000_000
    if i % SNAPSHOT_EVERY == 0:
        kind = "book_snapshot"
    else:
        kind = ("book_delta", "quote", "trade", "book_delta")[i % 4]
    seqs[kind] = seqs.get(kind, 0) + 1
    common: dict[str, Any] = {"venue": VENUE, "trading_pair": PAIR, "recv_ts_ns": ts, "seq": seqs[kind]}
    if kind == "book_snapshot":
        return BookSnapshotRecord(
            **common, venue_seq=i, bids=_levels(500_000, -1, 20), asks=_levels(500_001, 1, 20)
        )
    if kind == "book_delta":
        return BookDeltaRecord(
            **common, venue_seq=i, bids=_levels(499_990, -1, 2), asks=_levels(500_005, 1, 2)
        )
    if kind == "quote":
        return QuoteRecord(
            **common,
            bid_price=Decimal("50000.0"),
            bid_size=Decimal("1.5"),
            ask_price=Decimal("50000.1"),
            ask_size=Decimal("2.25"),
        )
    return TradeRecord(
        **common,
        price=Decimal("50000.05"),
        size=Decimal("0.01"),
        side=TradeType.BUY,
        trade_id=str(i),
    )


def _time_decode(decode: Callable[[str], object], lines: list[str]) -> float:
    start = time.perf_counter()
    for line in lines:
        decode(line)
    return time.perf_counter() - start


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bench.jsonl"
        seqs: dict[str, int] = {}
        with TapeWriter(path) as writer:
            for i in range(N):
                writer.write(_make(i, seqs))
        lines = path.read_text(encoding="utf-8").splitlines()[1:]
        strategies: dict[str, Callable[[str], object]] = {
            "json.loads+validate_python": decode_line,
            "validate_json": _ADAPTER.validate_json,
        }
        rates: dict[str, list[float]] = {name: [] for name in strategies}
        for run in range(RUNS):
            order = list(strategies) if run % 2 == 0 else list(reversed(strategies))
            for name in order:
                rates[name].append(N / _time_decode(strategies[name], lines))
                print(f"{name} run {run + 1}: {rates[name][-1]:,.0f} records/s")  # noqa: T201
        for name, values in rates.items():
            print(f"{name} median: {statistics.median(values):,.0f} records/s")  # noqa: T201
        reader = TapeReader(path)
        rate = N / timeit.timeit(lambda: sum(1 for _ in reader), number=1)
        print(f"TapeReader end-to-end: {rate:,.0f} records/s")  # noqa: T201


if __name__ == "__main__":
    main()
