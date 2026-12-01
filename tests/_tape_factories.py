"""Record factories shared by the tape tests."""

from __future__ import annotations

from decimal import Decimal

from data_type_primitives.common import TradeType
from data_type_primitives.order_book import OrderBookEntry
from data_type_primitives.tape import (
    BookDeltaRecord,
    BookSnapshotRecord,
    QuoteRecord,
    TradeRecord,
)

VENUE = "binance"
PAIR = "BTC-USDT"


def entry(price: str, qty: str) -> OrderBookEntry:
    return OrderBookEntry(price=Decimal(price), quantity=Decimal(qty))


def snapshot(
    seq: int, recv: int, venue_seq: int | None = None, exch: int | None = None
) -> BookSnapshotRecord:
    return BookSnapshotRecord(
        venue=VENUE,
        trading_pair=PAIR,
        recv_ts_ns=recv,
        exch_ts_ns=exch,
        seq=seq,
        venue_seq=venue_seq,
        bids=(entry("100.5", "1.25"), entry("100.4", "2")),
        asks=(entry("100.6", "0.5"),),
    )


def delta(seq: int, recv: int, venue_seq: int | None = None) -> BookDeltaRecord:
    return BookDeltaRecord(
        venue=VENUE,
        trading_pair=PAIR,
        recv_ts_ns=recv,
        seq=seq,
        venue_seq=venue_seq,
        bids=(entry("100.5", "0"),),
        asks=(entry("100.7", "3.5"),),
    )


def quote(seq: int, recv: int) -> QuoteRecord:
    return QuoteRecord(
        venue=VENUE,
        trading_pair=PAIR,
        recv_ts_ns=recv,
        seq=seq,
        bid_price=Decimal("100.5"),
        bid_size=Decimal("1.10"),
        ask_price=Decimal("100.6"),
        ask_size=Decimal("0.5"),
    )


def trade(seq: int, recv: int, side: TradeType = TradeType.BUY) -> TradeRecord:
    return TradeRecord(
        venue=VENUE,
        trading_pair=PAIR,
        recv_ts_ns=recv,
        exch_ts_ns=recv - 5,
        seq=seq,
        price=Decimal("100.55"),
        size=Decimal("0.001"),
        side=side,
        trade_id="t-1",
    )
