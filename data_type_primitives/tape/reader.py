"""Tape reader, k-way merge and gap detection (hb-data-type-primitives#81).

Gap rules (one detector, shared by in-band ``TapeGap`` markers and ``GapReport``):

* ``seq``: per ``(venue, trading_pair, kind)`` stream every record must have ``seq`` equal to the
  previous one plus 1. The first record of a stream is the baseline. ``expected`` is previous + 1.
* ``venue_seq``: only for ``book_snapshot`` / ``book_delta`` records that carry a ``venue_seq``,
  tracked per ``(venue, trading_pair)`` across both kinds. A ``book_delta`` must have
  ``venue_seq`` equal to the previous book record's plus 1, UNLESS a snapshot intervened: a
  snapshot never counts as a gap and re-baselines the sequence to its own ``venue_seq``. A delta
  with no baseline yet (no preceding book record) is not checked. A book record WITHOUT
  ``venue_seq`` clears the baseline, so no stale value can cause a false gap.
* ``out_of_order``: a record whose ``recv_ts_ns`` is lower than the highest ``recv_ts_ns`` seen so
  far in its stream. ``expected`` is that highest value.

After reporting a gap the detector re-baselines on the offending record, so one jump yields one gap.
"""

from __future__ import annotations

import heapq
import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, overload

from data_type_primitives.common import TradeType
from data_type_primitives.order_book import OrderBookEntry
from data_type_primitives.tape.codec import TapeFormatError, decode_line, open_tape
from data_type_primitives.tape.records import (
    FORMAT_NAME,
    SUPPORTED_VERSION,
    BookDeltaRecord,
    BookSnapshotRecord,
    QuoteRecord,
    TapeHeader,
    TradeRecord,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from data_type_primitives.tape.records import StreamKey, TapeRecord

JsonObj = dict[str, Any]

_MAX_EXAMPLES = 5


@dataclass(frozen=True)
class TapeGap:
    """In-band gap marker. Never written to a tape; only yielded by readers with ``emit_gaps``.

    It is yielded immediately BEFORE the record that revealed the gap.
    """

    venue: str
    trading_pair: str
    record_kind: str
    gap_kind: Literal["seq", "venue_seq", "out_of_order"]
    expected: int | None
    got: int
    recv_ts_ns: int

    @property
    def stream_key(self) -> StreamKey:
        """Stream the gap belongs to."""
        return (self.venue, self.trading_pair, self.record_kind)


class _GapDetector:
    """Stateful gap detection over a record sequence (see module docstring for the rules)."""

    def __init__(self) -> None:
        self._last_seq: dict[StreamKey, int] = {}
        self._max_recv: dict[StreamKey, int] = {}
        self._last_book_vseq: dict[tuple[str, str], int] = {}

    def check(self, rec: TapeRecord, *, check_recv: bool = True) -> list[TapeGap]:
        key = rec.stream_key
        gaps = [
            gap
            for gap in (
                self._check_seq(rec, key),
                self._check_venue_seq(rec),
                self._check_recv(rec, key) if check_recv else None,
            )
            if gap is not None
        ]
        return gaps

    @staticmethod
    def _gap(
        rec: TapeRecord,
        gap_kind: Literal["seq", "venue_seq", "out_of_order"],
        expected: int,
        got: int,
    ) -> TapeGap:
        return TapeGap(
            venue=rec.venue,
            trading_pair=rec.trading_pair,
            record_kind=rec.kind,
            gap_kind=gap_kind,
            expected=expected,
            got=got,
            recv_ts_ns=rec.recv_ts_ns,
        )

    def _check_seq(self, rec: TapeRecord, key: StreamKey) -> TapeGap | None:
        last = self._last_seq.get(key)
        self._last_seq[key] = rec.seq
        if last is not None and rec.seq != last + 1:
            return self._gap(rec, "seq", last + 1, rec.seq)
        return None

    def _check_venue_seq(self, rec: TapeRecord) -> TapeGap | None:
        if rec.kind not in ("book_snapshot", "book_delta"):
            return None
        book = (rec.venue, rec.trading_pair)
        if rec.venue_seq is None:
            # A book record without venue_seq makes the baseline unknown: drop it so the next
            # delta is not compared against a stale value.
            self._last_book_vseq.pop(book, None)
            return None
        last = self._last_book_vseq.get(book)
        self._last_book_vseq[book] = rec.venue_seq
        if rec.kind == "book_delta" and last is not None and rec.venue_seq != last + 1:
            return self._gap(rec, "venue_seq", last + 1, rec.venue_seq)
        return None

    def _check_recv(self, rec: TapeRecord, key: StreamKey) -> TapeGap | None:
        highest = self._max_recv.get(key)
        if highest is not None and rec.recv_ts_ns < highest:
            return self._gap(rec, "out_of_order", highest, rec.recv_ts_ns)
        self._max_recv[key] = rec.recv_ts_ns
        return None


def _with_gaps(records: Iterable[TapeRecord]) -> Iterator[TapeRecord | TapeGap]:
    detector = _GapDetector()
    for rec in records:
        yield from detector.check(rec)
        yield rec


@dataclass
class GapReport:
    """Summary of gaps found in one or more tapes. Built from the same detector as ``TapeGap``."""

    counts: dict[StreamKey, int] = field(default_factory=dict)
    """Number of records per stream."""
    seq_gaps: dict[StreamKey, list[tuple[int | None, int]]] = field(default_factory=dict)
    """First few ``(expected, got)`` examples per stream (bounded); see ``seq_gap_count``."""
    seq_gap_count: dict[StreamKey, int] = field(default_factory=dict)
    """Total number of ``seq`` gaps per stream."""
    venue_seq_gaps: dict[StreamKey, list[tuple[int | None, int]]] = field(default_factory=dict)
    """First few ``venue_seq`` ``(expected, got)`` examples (bounded), keyed by stream."""
    venue_seq_gap_count: dict[StreamKey, int] = field(default_factory=dict)
    """Total number of ``venue_seq`` gaps per stream."""
    out_of_order_count: dict[StreamKey, int] = field(default_factory=dict)
    out_of_order_examples: dict[StreamKey, list[tuple[int | None, int]]] = field(
        default_factory=dict
    )
    """First few ``(highest_previous_recv_ts_ns, got)`` examples per stream."""

    @property
    def has_gaps(self) -> bool:
        """True when any gap or out-of-order record was found."""
        return bool(self.seq_gap_count or self.venue_seq_gap_count or self.out_of_order_count)

    def add_record(self, rec: TapeRecord) -> None:
        """Count one record."""
        key = rec.stream_key
        self.counts[key] = self.counts.get(key, 0) + 1

    def add_gap(self, gap: TapeGap) -> None:
        """Record one gap marker."""
        key = gap.stream_key
        pair = (gap.expected, gap.got)
        if gap.gap_kind == "seq":
            self.seq_gap_count[key] = self.seq_gap_count.get(key, 0) + 1
            seq_examples = self.seq_gaps.setdefault(key, [])
            if len(seq_examples) < _MAX_EXAMPLES:
                seq_examples.append(pair)
        elif gap.gap_kind == "venue_seq":
            self.venue_seq_gap_count[key] = self.venue_seq_gap_count.get(key, 0) + 1
            vseq_examples = self.venue_seq_gaps.setdefault(key, [])
            if len(vseq_examples) < _MAX_EXAMPLES:
                vseq_examples.append(pair)
        else:
            self.out_of_order_count[key] = self.out_of_order_count.get(key, 0) + 1
            examples = self.out_of_order_examples.setdefault(key, [])
            if len(examples) < _MAX_EXAMPLES:
                examples.append(pair)

    @classmethod
    def from_stream(cls, stream: Iterable[TapeRecord | TapeGap]) -> GapReport:
        """Build a report from a stream produced with ``emit_gaps=True``."""
        report = cls()
        for item in stream:
            if isinstance(item, TapeGap):
                report.add_gap(item)
            else:
                report.add_record(item)
        return report


def _read_header(path: Path) -> TapeHeader:
    with open_tape(path) as fh:
        line = fh.readline()
    if not line.strip():
        msg = f"{path}: missing tape header"
        raise TapeFormatError(msg)
    try:
        obj = json.loads(line)
    except ValueError as exc:
        msg = f"{path}: header is not valid JSON: {exc}"
        raise TapeFormatError(msg) from exc
    if not isinstance(obj, dict) or obj.get("kind") != "header":
        msg = f"{path}: first line is not a tape header"
        raise TapeFormatError(msg)
    if obj.get("format") != FORMAT_NAME:
        msg = f"{path}: unsupported format {obj.get('format')!r}"
        raise TapeFormatError(msg)
    if obj.get("version") != SUPPORTED_VERSION:
        msg = f"{path}: unsupported tape version {obj.get('version')!r}"
        raise TapeFormatError(msg)
    try:
        return TapeHeader.model_validate(obj)
    except ValueError as exc:
        msg = f"{path}: invalid header: {exc}"
        raise TapeFormatError(msg) from exc


def _entries(raw: list[JsonObj]) -> tuple[OrderBookEntry, ...]:
    return tuple(
        OrderBookEntry.model_construct(price=Decimal(e["price"]), quantity=Decimal(e["quantity"]))
        for e in raw
    )


def _construct(obj: JsonObj) -> TapeRecord:
    """Build a record without pydantic validation (trusted input only)."""
    base: JsonObj = {
        "venue": obj["venue"],
        "trading_pair": obj["trading_pair"],
        "recv_ts_ns": obj["recv_ts_ns"],
        "exch_ts_ns": obj.get("exch_ts_ns"),
        "seq": obj["seq"],
        "venue_seq": obj.get("venue_seq"),
    }
    kind = obj["kind"]
    if kind == "trade":
        return TradeRecord.model_construct(
            **base,
            kind="trade",
            price=Decimal(obj["price"]),
            size=Decimal(obj["size"]),
            side=TradeType[obj["side"]],
            trade_id=obj.get("trade_id"),
        )
    if kind == "quote":
        return QuoteRecord.model_construct(
            **base,
            kind="quote",
            bid_price=Decimal(obj["bid_price"]),
            bid_size=Decimal(obj["bid_size"]),
            ask_price=Decimal(obj["ask_price"]),
            ask_size=Decimal(obj["ask_size"]),
        )
    if kind == "book_delta":
        return BookDeltaRecord.model_construct(
            **base,
            kind="book_delta",
            bids=_entries(obj.get("bids", [])),
            asks=_entries(obj.get("asks", [])),
        )
    if kind == "book_snapshot":
        return BookSnapshotRecord.model_construct(
            **base, kind="book_snapshot", bids=_entries(obj["bids"]), asks=_entries(obj["asks"])
        )
    msg = f"unknown record kind {kind!r}"
    raise ValueError(msg)


def _decode_data(text: str, *, trusted: bool) -> TapeRecord:
    if trusted:
        return _construct(json.loads(text))
    decoded = decode_line(text)
    if isinstance(decoded, TapeHeader):
        msg = "unexpected header line inside tape"
        raise TypeError(msg)
    return decoded


class TapeReader:
    """Reads a tape file. The header is validated on construction.

    Args:
        path: Tape path; ``.gz`` suffix selects gzip.
        trusted: Skip pydantic validation of data records (records are built with
            ``model_construct``). Valid input yields objects equal to the validated path.

    Raises:
        TapeFormatError: header missing, wrong ``format``, or major ``version`` != 1.
    """

    def __init__(self, path: str | Path, *, trusted: bool = False) -> None:
        self.path = Path(path)
        self.trusted = trusted
        self.header = _read_header(self.path)

    def __iter__(self) -> Iterator[TapeRecord]:
        return self._records()

    @overload
    def read(self, *, emit_gaps: Literal[False] = False) -> Iterator[TapeRecord]: ...
    @overload
    def read(self, *, emit_gaps: Literal[True]) -> Iterator[TapeRecord | TapeGap]: ...
    @overload
    def read(self, *, emit_gaps: bool) -> Iterator[TapeRecord | TapeGap]: ...
    def read(self, *, emit_gaps: bool = False) -> Iterator[TapeRecord | TapeGap]:
        """Iterate records in file order; with ``emit_gaps`` a ``TapeGap`` precedes each gap."""
        records = self._records()
        return _with_gaps(records) if emit_gaps else records

    def _records(self) -> Iterator[TapeRecord]:
        with open_tape(self.path) as fh:
            fh.readline()
            for lineno, line in enumerate(fh, start=2):
                text = line.strip()
                if not text:
                    continue
                try:
                    yield _decode_data(text, trusted=self.trusted)
                except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                    msg = f"{self.path}:{lineno}: {exc}"
                    raise TapeFormatError(msg) from exc


def scan_gaps(path: str | Path, *, trusted: bool = False) -> GapReport:
    """Read a tape and return its ``GapReport``."""
    return GapReport.from_stream(TapeReader(path, trusted=trusted).read(emit_gaps=True))


_Keyed = tuple[int, int, int, "TapeRecord", "int | None"]


def _keyed(reader: TapeReader, index: int) -> Iterator[_Keyed]:
    """Yield merge-keyed records of one input, flagging out-of-order ``recv_ts_ns``.

    ``heapq.merge`` assumes sorted inputs, so a record older than the highest ``recv_ts_ns`` seen
    in this input is keyed with that highest value (keeping the input non-decreasing) and carries
    the highest value as its fifth element; in-order records carry ``None``.
    """
    highest: int | None = None
    for line_order, rec in enumerate(reader):
        ts = rec.recv_ts_ns
        if highest is not None and ts < highest:
            yield (highest, index, line_order, rec, highest)
        else:
            highest = ts
            yield (ts, index, line_order, rec, None)


def _merged_with_gaps(merged: Iterable[_Keyed]) -> Iterator[TapeRecord | TapeGap]:
    detector = _GapDetector()
    for _, _, _, rec, late_expected in merged:
        if late_expected is not None:
            gaps = detector.check(rec, check_recv=False)
            gaps.append(_GapDetector._gap(rec, "out_of_order", late_expected, rec.recv_ts_ns))  # noqa: SLF001
            yield from gaps
        else:
            yield from detector.check(rec)
        yield rec


@overload
def merge_tapes(
    *sources: TapeReader | str | Path, emit_gaps: Literal[False] = False
) -> Iterator[TapeRecord]: ...
@overload
def merge_tapes(
    *sources: TapeReader | str | Path, emit_gaps: Literal[True]
) -> Iterator[TapeRecord | TapeGap]: ...
@overload
def merge_tapes(
    *sources: TapeReader | str | Path, emit_gaps: bool
) -> Iterator[TapeRecord | TapeGap]: ...
def merge_tapes(
    *sources: TapeReader | str | Path, emit_gaps: bool = False
) -> Iterator[TapeRecord | TapeGap]:
    """Merge tapes by ``recv_ts_ns``; ties break by source order, then line order.

    Each input should itself be ordered by ``recv_ts_ns``. A record older than the highest
    ``recv_ts_ns`` already seen in its input is merged at that highest value and, with
    ``emit_gaps``, surfaces as an ``out_of_order`` ``TapeGap``. With ``emit_gaps`` gap detection
    runs on the merged stream, so a ``TapeGap`` precedes the record that revealed it.
    """
    readers = [s if isinstance(s, TapeReader) else TapeReader(s) for s in sources]
    merged = heapq.merge(*(_keyed(r, i) for i, r in enumerate(readers)), key=lambda t: t[:3])
    if emit_gaps:
        return _merged_with_gaps(merged)
    return (item[3] for item in merged)
