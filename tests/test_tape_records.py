"""Tests for tape record models and codec line functions."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from pydantic import ValidationError

from data_type_primitives.common import TradeType
from data_type_primitives.order_book import OrderBookSnapshot
from data_type_primitives.tape import (
    BookSnapshotRecord,
    QuoteRecord,
    TapeHeader,
    decode_line,
    encode_record,
    ms_to_ns,
    ns_to_ms,
    ns_to_seconds,
    seconds_to_ns,
)
from tests._tape_factories import PAIR, VENUE, delta, entry, quote, snapshot, trade


class TestRoundTrip:
    @pytest.mark.parametrize(
        "record",
        [
            snapshot(1, 10, venue_seq=7, exch=9),
            delta(2, 11, venue_seq=8),
            quote(3, 12),
            trade(4, 13, TradeType.SELL),
            TapeHeader(
                created_ts_ns=5, recorder="r", venue=VENUE, trading_pair=PAIR, extra={"a": "b"}
            ),
        ],
    )
    def test_encode_decode_equal(self, record: object) -> None:
        line = encode_record(record)  # type: ignore[arg-type]
        assert "\n" not in line
        assert decode_line(line) == record


class TestSerialization:
    def test_decimal_is_json_string(self) -> None:
        obj = json.loads(encode_record(quote(1, 1)))
        assert obj["bid_size"] == "1.10"
        assert isinstance(obj["bid_price"], str)

    def test_book_entries_use_strings(self) -> None:
        obj = json.loads(encode_record(snapshot(1, 1)))
        assert obj["bids"][0] == {"price": "100.5", "quantity": "1.25"}

    def test_side_serialized_by_name(self) -> None:
        obj = json.loads(encode_record(trade(1, 1, TradeType.SELL)))
        assert obj["side"] == "SELL"
        assert decode_line(json.dumps(obj)).side is TradeType.SELL  # type: ignore[union-attr]

    def test_compact_separators(self) -> None:
        assert ", " not in encode_record(quote(1, 1))
        assert '": ' not in encode_record(quote(1, 1))


class TestValidation:
    def test_range_side_rejected(self) -> None:
        with pytest.raises(ValidationError):
            trade(1, 1, TradeType.RANGE)

    def test_range_side_rejected_by_name(self) -> None:
        obj = json.loads(encode_record(trade(1, 1)))
        obj["side"] = "RANGE"
        with pytest.raises(ValidationError):
            decode_line(json.dumps(obj))

    def test_unknown_side_rejected(self) -> None:
        obj = json.loads(encode_record(trade(1, 1)))
        obj["side"] = "SIDEWAYS"
        with pytest.raises(ValidationError):
            decode_line(json.dumps(obj))

    def test_unknown_fields_ignored(self) -> None:
        obj = json.loads(encode_record(quote(1, 1)))
        obj["future_field"] = 123
        assert decode_line(json.dumps(obj)) == quote(1, 1)

    def test_unknown_header_fields_ignored(self) -> None:
        obj = json.loads(encode_record(TapeHeader(created_ts_ns=1)))
        obj["minor"] = 9
        obj["future"] = "x"
        header = decode_line(json.dumps(obj))
        assert isinstance(header, TapeHeader)
        assert header.minor == 9

    def test_unknown_kind_rejected(self) -> None:
        with pytest.raises(ValidationError):
            decode_line('{"kind": "mystery"}')

    def test_frozen(self) -> None:
        with pytest.raises(ValidationError):
            quote(1, 1).seq = 2  # type: ignore[misc]


class TestModelConstruct:
    def test_model_construct_skips_validation(self) -> None:
        fake = QuoteRecord.model_construct(bid_price=1, ask_price="not-a-decimal")
        assert fake.bid_price == 1
        assert fake.ask_price == "not-a-decimal"


class TestStreamKey:
    def test_stream_key(self) -> None:
        assert trade(1, 1).stream_key == (VENUE, PAIR, "trade")
        assert snapshot(1, 1).stream_key == (VENUE, PAIR, "book_snapshot")


class TestAdapters:
    def test_to_snapshot_prefers_exchange_ts(self) -> None:
        snap = snapshot(1, recv=5_000_000_000, exch=2_000_000_000).to_order_book_snapshot()
        assert snap.timestamp == 2000
        assert snap.bids[0].price == Decimal("100.5")

    def test_to_snapshot_falls_back_to_recv_ts(self) -> None:
        assert snapshot(1, recv=5_000_999_999).to_order_book_snapshot().timestamp == 5000

    def test_from_snapshot_and_back(self) -> None:
        snap = OrderBookSnapshot(timestamp=1234, bids=[entry("10", "1")], asks=[entry("11", "2")])
        rec = BookSnapshotRecord.from_order_book_snapshot(
            snap, venue=VENUE, trading_pair=PAIR, seq=3, recv_ts_ns=ms_to_ns(1300), venue_seq=9
        )
        assert rec.exch_ts_ns == 1_234_000_000
        assert rec.venue_seq == 9
        assert rec.to_order_book_snapshot() == snap


class TestTimeHelpers:
    def test_conversions(self) -> None:
        assert ns_to_ms(1_999_999) == 1
        assert ms_to_ns(3) == 3_000_000
        assert ns_to_seconds(1_500_000_000) == 1.5
        assert seconds_to_ns(1.5) == 1_500_000_000
