"""Hardening tests for the tape reader, writer and records."""

from __future__ import annotations

import gzip
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import ValidationError

from data_type_primitives.order_book import OrderBookEntry, OrderBookSnapshot
from data_type_primitives.tape import (
    BookDeltaRecord,
    BookSnapshotRecord,
    QuoteRecord,
    TapeFormatError,
    TapeReader,
    TapeWriter,
    TradeRecord,
)
from tests._tape_factories import PAIR, VENUE, delta, quote, snapshot, trade

if TYPE_CHECKING:
    from pathlib import Path

NON_FINITE = ["NaN", "sNaN", "Infinity", "-Infinity"]


def _write(path: Path, *records: object) -> None:
    with TapeWriter(path) as w:
        for rec in records:
            w.write(rec)  # type: ignore[arg-type]


# 1. line length -----------------------------------------------------------------------------


def test_oversized_data_line_rejected(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    _write(path, snapshot(1, 10))
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"kind": "quote", "pad": "' + "x" * 5000 + '"}\n')
    reader = TapeReader(path, max_line_bytes=1000)
    with pytest.raises(TapeFormatError, match=r":3: line exceeds"):
        list(reader)


def test_oversized_header_rejected(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    _write(path, snapshot(1, 10))
    with pytest.raises(TapeFormatError, match=r":1: line exceeds"):
        TapeReader(path, max_line_bytes=10)


def test_line_within_limit_ok(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    _write(path, snapshot(1, 10), quote(1, 11))
    assert len(list(TapeReader(path))) == 2


# 2. invalid UTF-8 ---------------------------------------------------------------------------


def test_invalid_utf8_data_line(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    _write(path, snapshot(1, 10))
    with path.open("ab") as fh:
        fh.write(b'{"kind": "quote", "venue": "\xff\xfe"}\n')
    with pytest.raises(TapeFormatError, match=r":3: invalid UTF-8") as info:
        list(TapeReader(path))
    assert isinstance(info.value.__cause__, UnicodeDecodeError)


def test_invalid_utf8_header(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    path.write_bytes(b'{"kind": "header", "x": "\xff"}\n')
    with pytest.raises(TapeFormatError, match=r":1: invalid UTF-8"):
        TapeReader(path)


def test_invalid_utf8_gzip(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl.gz"
    with gzip.open(path, "wb") as fh:
        fh.write(b"\xff\xff\n")
    with pytest.raises(TapeFormatError, match="invalid UTF-8"):
        TapeReader(path)


# 3. path snapshot ---------------------------------------------------------------------------


def test_reader_path_is_read_only(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    _write(path, snapshot(1, 10))
    reader = TapeReader(path)
    with pytest.raises(AttributeError):
        reader.path = tmp_path / "other.jsonl"  # type: ignore[misc]


def test_reader_follows_resolved_path_after_symlink_swap(tmp_path: Path) -> None:
    good = tmp_path / "good.jsonl"
    other = tmp_path / "other.jsonl"
    _write(good, snapshot(1, 10))
    _write(other, snapshot(1, 10), quote(1, 11))
    link = tmp_path / "link.jsonl"
    link.symlink_to(good)
    reader = TapeReader(link)
    link.unlink()
    link.symlink_to(other)
    assert len(list(reader)) == 1


def test_gzip_detected_by_magic_not_suffix(tmp_path: Path) -> None:
    gz = tmp_path / "t.jsonl.gz"
    _write(gz, snapshot(1, 10), quote(1, 11))
    disguised = tmp_path / "plain_name.jsonl"
    disguised.write_bytes(gz.read_bytes())
    link = tmp_path / "link.jsonl"
    link.symlink_to(gz)
    assert len(list(TapeReader(disguised))) == 2
    assert len(list(TapeReader(link))) == 2
    plain = tmp_path / "plain.jsonl.gz"  # uncompressed content despite the .gz suffix
    plain.write_bytes(gzip.decompress(gz.read_bytes()))
    assert len(list(TapeReader(plain))) == 2


@pytest.mark.parametrize("limit", [0, -1, -5])
def test_non_positive_max_line_bytes_rejected(tmp_path: Path, limit: int) -> None:
    path = tmp_path / "t.jsonl"
    _write(path, snapshot(1, 10))
    with pytest.raises(ValueError, match="max_line_bytes"):
        TapeReader(path, max_line_bytes=limit)


# 4. failed writes ---------------------------------------------------------------------------


class _FhProxy:
    """Writable stand-in for a ``TextIOWrapper`` (whose methods are read-only)."""

    def __init__(
        self,
        real: Any,  # noqa: ANN401
        *,
        torn_write: bool = False,
        fail_flush: bool = False,
        fail_close: bool = False,
    ) -> None:
        self._real = real
        self._torn_write = torn_write
        self._fail_flush = fail_flush
        self._fail_close = fail_close

    def write(self, text: str) -> int:
        if self._torn_write:
            self._real.write(text[: len(text) // 2])
            msg = "disk full"
            raise OSError(msg)
        return self._real.write(text)

    def flush(self) -> None:
        if self._fail_flush:
            msg = "flush failed"
            raise OSError(msg)
        self._real.flush()

    def close(self) -> None:
        self._real.close()
        if self._fail_close:
            msg = "close failed"
            raise OSError(msg)


def test_write_failure_marks_writer_failed(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    with TapeWriter(path) as w:
        w.write(snapshot(1, 10))
        assert w._fh is not None  # noqa: SLF001
        w._fh = _FhProxy(w._fh, torn_write=True)  # type: ignore[assignment]  # noqa: SLF001
        with pytest.raises(OSError, match="disk full"):
            w.write(quote(1, 11))
        with pytest.raises(ValueError, match="failed"):
            w.write(quote(1, 11))
        with pytest.raises(ValueError, match="failed"):
            w.write(quote(2, 12))


def test_close_failure_marks_writer_failed_and_clears_handle(tmp_path: Path) -> None:
    w = TapeWriter(tmp_path / "t.jsonl")
    w.__enter__()
    assert w._fh is not None  # noqa: SLF001
    w._fh = _FhProxy(w._fh, fail_close=True)  # type: ignore[assignment]  # noqa: SLF001
    with pytest.raises(OSError, match="close failed"):
        w.close()
    assert w._fh is None  # noqa: SLF001
    with pytest.raises(ValueError, match="failed"):
        w.write(quote(1, 11))
    w.close()  # idempotent afterwards


def test_header_flush_and_close_failure_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import data_type_primitives.tape.codec as codec

    path = tmp_path / "t.jsonl"
    real_open = codec.open_tape
    monkeypatch.setattr(
        codec,
        "open_tape",
        lambda p, mode="rt": _FhProxy(real_open(p, mode), fail_flush=True, fail_close=True),
    )
    with pytest.raises(OSError, match="flush failed"), TapeWriter(path):
        pass
    assert not path.exists()


# 5. overwrite protection --------------------------------------------------------------------


def test_existing_file_not_overwritten_by_default(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    _write(path, snapshot(1, 10))
    before = path.read_bytes()
    with pytest.raises(FileExistsError), TapeWriter(path):
        pass
    assert path.read_bytes() == before


def test_overwrite_true_replaces(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    _write(path, snapshot(1, 10), quote(1, 11))
    with TapeWriter(path, overwrite=True) as w:
        w.write(quote(1, 5))
    assert len(list(TapeReader(path))) == 1


def test_gzip_exclusive_and_overwrite(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl.gz"
    _write(path, snapshot(1, 10))
    with pytest.raises(FileExistsError), TapeWriter(path):
        pass
    with TapeWriter(path, overwrite=True) as w:
        w.write(quote(1, 5))
    assert len(list(TapeReader(path))) == 1


def test_file_named_exactly_dot_gz_is_gzipped_direct_and_on_overwrite(tmp_path: Path) -> None:
    path = tmp_path / ".gz"  # Path(".gz").suffix is "", so a suffix check would write plain text
    _write(path, snapshot(1, 10))
    assert path.read_bytes()[:2] == b"\x1f\x8b"
    with TapeWriter(path, overwrite=True) as w:
        w.write(quote(1, 5))
    assert path.read_bytes()[:2] == b"\x1f\x8b"
    assert len(list(TapeReader(path))) == 1


def test_failed_overwrite_header_keeps_prior_tape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import data_type_primitives.tape.codec as codec

    path = tmp_path / "t.jsonl"
    _write(path, snapshot(1, 10))
    before = path.read_bytes()

    def boom(_record: object) -> str:
        msg = "boom"
        raise RuntimeError(msg)

    monkeypatch.setattr(codec, "encode_record", boom)
    with pytest.raises(RuntimeError, match="boom"), TapeWriter(path, overwrite=True):
        pass
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["t.jsonl"]


def test_failed_overwrite_write_keeps_prior_tape(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl.gz"
    _write(path, snapshot(1, 10))
    before = path.read_bytes()
    writer = TapeWriter(path, overwrite=True)
    with pytest.raises(AttributeError), writer:
        writer.write(quote(1, 5))
        writer.write(object())  # type: ignore[arg-type]
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["t.jsonl.gz"]


def test_overwrite_not_visible_until_close(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    _write(path, snapshot(1, 10), quote(1, 11))
    before = path.read_bytes()
    with TapeWriter(path, overwrite=True) as w:
        w.write(quote(1, 5))
        assert path.read_bytes() == before
    assert len(list(TapeReader(path))) == 1
    assert [p.name for p in tmp_path.iterdir()] == ["t.jsonl"]


def test_failed_header_write_leaves_no_new_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import data_type_primitives.tape.codec as codec

    path = tmp_path / "t.jsonl"

    def boom(_record: object) -> str:
        msg = "boom"
        raise RuntimeError(msg)

    monkeypatch.setattr(codec, "encode_record", boom)
    with pytest.raises(RuntimeError), TapeWriter(path):
        pass
    assert not path.exists()


# 6. floats in levels ------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["price", "quantity"])
def test_order_book_entry_rejects_float(field: str) -> None:
    kwargs: dict[str, object] = {"price": Decimal(1), "quantity": Decimal(1)}
    kwargs[field] = 1.5
    with pytest.raises(ValidationError, match="float input rejected"):
        OrderBookEntry(**kwargs)  # type: ignore[arg-type]


def test_snapshot_adapter_rejects_float_levels() -> None:
    with pytest.raises(ValidationError, match="float input rejected"):
        OrderBookSnapshot(
            timestamp=1,
            bids=[{"price": 0.1, "quantity": 1}],  # type: ignore[list-item]
            asks=[],
        )


def test_snapshot_rejects_model_construct_levels() -> None:
    bad = OrderBookEntry.model_construct(price=Decimal("NaN"), quantity=Decimal(1))
    with pytest.raises(ValidationError, match="finite"):
        OrderBookSnapshot(timestamp=1, bids=[bad], asks=[])


def test_record_rejects_generator_of_bad_levels() -> None:
    bad = OrderBookEntry.model_construct(price="oops", quantity=Decimal(1))
    with pytest.raises(ValidationError):
        BookSnapshotRecord(
            venue=VENUE,
            trading_pair=PAIR,
            recv_ts_ns=1,
            seq=1,
            bids=(b for b in (bad,)),  # type: ignore[arg-type]
            asks=(),
        )


def test_record_rejects_model_construct_float_level() -> None:
    bad = OrderBookEntry.model_construct(price=0.1, quantity=Decimal(1))
    with pytest.raises(ValidationError, match="float input rejected"):
        BookSnapshotRecord(
            venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1, bids=(bad,), asks=()
        )
    with pytest.raises(ValidationError, match="float input rejected"):
        BookDeltaRecord(venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1, bids=(bad,))


def test_from_order_book_snapshot_still_works() -> None:
    snap = OrderBookSnapshot(
        timestamp=5,
        bids=[OrderBookEntry(price="1", quantity="2")],
        asks=[OrderBookEntry(price="3", quantity="4")],
    )
    rec = BookSnapshotRecord.from_order_book_snapshot(
        snap, venue=VENUE, trading_pair=PAIR, seq=1, recv_ts_ns=9
    )
    assert rec.bids[0].price == Decimal(1)


# 7. non-finite ------------------------------------------------------------------------------


@pytest.mark.parametrize("bad", NON_FINITE)
@pytest.mark.parametrize("field", ["price", "quantity"])
def test_order_book_entry_rejects_non_finite(bad: str, field: str) -> None:
    kwargs = {"price": Decimal(1), "quantity": Decimal(1), field: Decimal(bad)}
    with pytest.raises(ValidationError, match="finite"):
        OrderBookEntry(**kwargs)


@pytest.mark.parametrize("bad", NON_FINITE)
def test_trade_and_quote_reject_non_finite(bad: str) -> None:
    base = {"venue": VENUE, "trading_pair": PAIR, "recv_ts_ns": 1, "seq": 1}
    with pytest.raises(ValidationError):
        TradeRecord(**base, price=Decimal(bad), size=Decimal(1), side="BUY")
    with pytest.raises(ValidationError):
        TradeRecord(**base, price=Decimal(1), size=Decimal(bad), side="BUY")
    for field in ("bid_price", "bid_size", "ask_price", "ask_size"):
        vals = {
            "bid_price": Decimal(1),
            "bid_size": Decimal(1),
            "ask_price": Decimal(2),
            "ask_size": Decimal(1),
        }
        vals[field] = Decimal(bad)
        with pytest.raises(ValidationError):
            QuoteRecord(**base, **vals)


def test_record_rejects_non_finite_model_construct_level() -> None:
    bad = OrderBookEntry.model_construct(price=Decimal("NaN"), quantity=Decimal(1))
    with pytest.raises(ValidationError, match="finite"):
        BookDeltaRecord(venue=VENUE, trading_pair=PAIR, recv_ts_ns=1, seq=1, asks=(bad,))


def test_valid_records_still_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    recs = [snapshot(1, 10), delta(2, 11), quote(1, 12), trade(1, 13)]
    _write(path, *recs)
    assert list(TapeReader(path)) == recs
