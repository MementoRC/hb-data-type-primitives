"""Tests for tape validation and robustness fixes from the PR #82 review."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from data_type_primitives.tape import (
    BookDeltaRecord,
    BookSnapshotRecord,
    GapReport,
    QuoteRecord,
    TapeFormatError,
    TapeHeader,
    TapeReader,
    TapeWriter,
    TradeRecord,
    merge_tapes,
)
from data_type_primitives.tape.reader import _GapDetector
from tests._tape_factories import PAIR, VENUE, delta, entry, quote, snapshot, trade

if TYPE_CHECKING:
    from pathlib import Path


def _write(path: Path, records: list) -> Path:  # type: ignore[type-arg]
    with TapeWriter(path, check_seq=False) as writer:
        for rec in records:
            writer.write(rec)
    return path


class TestFloatRejection:
    def test_quote_float_rejected(self) -> None:
        with pytest.raises(ValidationError):
            QuoteRecord(
                venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1,
                bid_price=100.1, bid_size=Decimal(1), ask_price=Decimal(101), ask_size=Decimal(1),
            )  # fmt: skip

    def test_trade_float_rejected(self) -> None:
        with pytest.raises(ValidationError):
            TradeRecord(
                venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1,
                price=Decimal(1), size=0.1, side="BUY",
            )  # fmt: skip

    def test_level_float_rejected(self) -> None:
        with pytest.raises(ValidationError):
            BookDeltaRecord(
                venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1,
                bids=[{"price": 1.5, "quantity": "1"}],
            )  # fmt: skip

    def test_str_and_int_accepted(self) -> None:
        rec = TradeRecord(
            venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1,
            price="100.10", size=2, side="SELL",
        )  # fmt: skip
        assert rec.price == Decimal("100.10")
        assert rec.size == Decimal(2)


class TestHeaderVersion:
    def test_unsupported_major_rejected(self) -> None:
        with pytest.raises(ValidationError):
            TapeHeader(created_ts_ns=1, version=2)

    def test_writer_rejects_constructed_unsupported_header(self, tmp_path: Path) -> None:
        header = TapeHeader.model_construct(created_ts_ns=1, version=2)
        with pytest.raises(TapeFormatError):
            TapeWriter(tmp_path / "t.jsonl", header)
        assert not (tmp_path / "t.jsonl").exists()


class TestWriter:
    def test_failed_write_does_not_advance_seq_and_fails_writer(self, tmp_path: Path) -> None:
        with TapeWriter(tmp_path / "t.jsonl") as writer:
            writer.write(quote(1, 10))

            class Boom:
                def write(self, _: str) -> int:
                    msg = "disk full"
                    raise OSError(msg)

                def close(self) -> None:
                    pass

            writer._fh = Boom()  # type: ignore[assignment]
            with pytest.raises(OSError, match="disk full"):
                writer.write(quote(2, 11))
            assert writer._last_seq[quote(2, 11).stream_key] == 1
            with pytest.raises(ValueError, match="failed"):
                writer.write(quote(2, 11))  # a retry is refused after a failed write

    def test_handle_closed_when_header_write_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import io

        from data_type_primitives.tape import codec

        handle = io.StringIO()

        def _broken_write(_: str) -> int:
            msg = "header write failed"
            raise OSError(msg)

        handle.write = _broken_write  # type: ignore[method-assign]
        monkeypatch.setattr(codec, "open_tape", lambda *_a, **_k: handle)
        with pytest.raises(OSError, match="header write failed"):
            TapeWriter(tmp_path / "t.jsonl").__enter__()
        assert handle.closed

    def test_reopen_truncates(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        writer = TapeWriter(path, overwrite=True)
        for _ in range(2):
            with writer:
                writer.write(quote(1, 10))  # same seq again: fresh file, fresh state
        assert len(list(TapeReader(path))) == 1


class TestVenueSeqBaseline:
    def test_snapshot_without_venue_seq_clears_baseline(self) -> None:
        det = _GapDetector()
        assert not det.check(snapshot(1, 1, venue_seq=10))
        assert not det.check(snapshot(2, 2))  # no venue_seq: baseline cleared
        assert not [g for g in det.check(delta(1, 3, venue_seq=500)) if g.gap_kind == "venue_seq"]


class TestMergeDisorder:
    def test_unsorted_input_flagged(self, tmp_path: Path) -> None:
        a = _write(tmp_path / "a.jsonl", [quote(1, 10), quote(2, 30), quote(3, 20)])
        b = _write(tmp_path / "b.jsonl", [trade(1, 15)])
        items = list(merge_tapes(a, b, emit_gaps=True))
        report = GapReport.from_stream(items)
        assert sum(report.out_of_order_count.values()) == 1
        assert report.out_of_order_count[(VENUE, PAIR, "quote")] == 1
        assert report.out_of_order_examples[(VENUE, PAIR, "quote")] == [(30, 20)]
        assert sum(report.counts.values()) == 4


class TestGapReportBounded:
    def test_examples_bounded_counts_exact(self) -> None:
        report = GapReport()
        recs = [quote(i * 2, i) for i in range(1, 40)]
        report = GapReport.from_stream(_stream(recs))
        key = (VENUE, PAIR, "quote")
        assert report.seq_gap_count[key] == 38
        assert len(report.seq_gaps[key]) == 5


def _stream(recs: list) -> list:  # type: ignore[type-arg]
    from data_type_primitives.tape.reader import _with_gaps

    return list(_with_gaps(recs))


class TestBookValidation:
    def test_negative_level_quantity_rejected(self) -> None:
        with pytest.raises(ValidationError):
            BookDeltaRecord(
                venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1, bids=(entry("1", "-1"),)
            )

    def test_zero_delta_allowed_zero_snapshot_rejected(self) -> None:
        BookDeltaRecord(
            venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1, bids=(entry("1", "0"),)
        )
        with pytest.raises(ValidationError):
            BookSnapshotRecord(
                venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1,
                bids=(entry("1", "0"),), asks=(),
            )  # fmt: skip

    def test_negative_quote_and_trade_size_rejected(self) -> None:
        with pytest.raises(ValidationError):
            QuoteRecord(
                venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1,
                bid_price=Decimal(1), bid_size=Decimal(-1),
                ask_price=Decimal(2), ask_size=Decimal(1),
            )  # fmt: skip
        with pytest.raises(ValidationError):
            TradeRecord(
                venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1,
                price=Decimal(1), size=Decimal(-1), side="BUY",
            )  # fmt: skip

    @pytest.mark.parametrize(
        ("bids", "asks"),
        [
            (("100", "101"), ("102", "103")),  # bids ascending
            (("101", "100"), ("103", "102")),  # asks descending
            (("101", "101"), ("102",)),  # duplicate bid price
        ],
    )
    def test_unsorted_snapshot_rejected(self, bids: tuple[str, ...], asks: tuple[str, ...]) -> None:
        with pytest.raises(ValidationError):
            BookSnapshotRecord(
                venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1,
                bids=tuple(entry(p, "1") for p in bids),
                asks=tuple(entry(p, "1") for p in asks),
            )  # fmt: skip
