"""Benchmark tape reading: validated vs trusted. Not collected by pytest.

Usage: python scripts/bench_tape.py
"""

from __future__ import annotations

import tempfile
import timeit
from decimal import Decimal
from pathlib import Path
from typing import Any

from data_type_primitives.common import TradeType
from data_type_primitives.order_book import OrderBookEntry
from data_type_primitives.tape import (
    BookDeltaRecord,
    BookSnapshotRecord,
    QuoteRecord,
    TapeReader,
    TapeRecord,
    TapeWriter,
    TradeRecord,
)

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


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bench.jsonl"
        seqs: dict[str, int] = {}
        with TapeWriter(path) as writer:
            for i in range(N):
                writer.write(_make(i, seqs))
        for trusted in (False, True):
            reader = TapeReader(path, trusted=trusted)
            elapsed = timeit.timeit(lambda r=reader: sum(1 for _ in r), number=1)
            label = "trusted-read" if trusted else "validated-read"
            rate = N / elapsed
            print(f"{label}: {N} records, {rate:,.0f} records/s")  # noqa: T201


if __name__ == "__main__":
    main()
