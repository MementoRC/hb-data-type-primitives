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
from pathlib import Path
from typing import TYPE_CHECKING, Literal, overload

from data_type_primitives.tape.codec import TapeFormatError, decode_data_line, open_tape_bytes
from data_type_primitives.tape.records import FORMAT_NAME, SUPPORTED_VERSION, TapeHeader

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from typing import BinaryIO

    from data_type_primitives.tape.records import StreamKey, TapeRecord

_MAX_EXAMPLES = 5

MAX_LINE_BYTES = 16 * 1024 * 1024
"""Default maximum length of one tape line; override with ``TapeReader(max_line_bytes=...)``."""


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


def _read_line(fh: BinaryIO, path: Path, lineno: int, max_line_bytes: int) -> str:
    """Read one line of at most ``max_line_bytes`` bytes and decode it; ``""`` means EOF.

    Raises:
        TapeFormatError: the line is longer than the limit or is not valid UTF-8.
    """
    raw = fh.readline(max_line_bytes + 1)
    if len(raw) > max_line_bytes:
        msg = f"{path}:{lineno}: line exceeds maximum length of {max_line_bytes} bytes"
        raise TapeFormatError(msg)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        msg = f"{path}:{lineno}: invalid UTF-8: {exc}"
        raise TapeFormatError(msg) from exc


def _read_header(path: Path, max_line_bytes: int = MAX_LINE_BYTES) -> TapeHeader:
    with open_tape_bytes(path) as fh:
        line = _read_line(fh, path, 1, max_line_bytes)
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


class TapeReader:
    """Reads a tape file. The header is validated on construction.

    Every data record is fully validated.

    The path is resolved once at construction and kept read-only, so iteration reads the file
    whose header was validated even if the original path is later replaced (e.g. a swapped symlink).

    Args:
        path: Tape path; gzip is detected by content (magic bytes), not by suffix.
        max_line_bytes: Maximum length in bytes of one line (header or record), newline
            included; must be positive. Defaults to ``MAX_LINE_BYTES``.

    Raises:
        TapeFormatError: header missing, wrong ``format``, or major ``version`` != 1; a line
            longer than ``max_line_bytes``; or invalid UTF-8.
    """

    def __init__(self, path: str | Path, *, max_line_bytes: int = MAX_LINE_BYTES) -> None:
        if max_line_bytes < 1:
            msg = f"max_line_bytes must be positive, got {max_line_bytes}"
            raise ValueError(msg)
        self._path = Path(path).resolve()
        self._max_line_bytes = max_line_bytes
        self.header = _read_header(self._path, max_line_bytes)

    @property
    def path(self) -> Path:
        """Resolved tape path, fixed at construction."""
        return self._path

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
        with open_tape_bytes(self._path) as fh:
            _read_line(fh, self._path, 1, self._max_line_bytes)
            lineno = 1
            while line := _read_line(fh, self._path, lineno + 1, self._max_line_bytes):
                lineno += 1
                text = line.strip()
                if not text:
                    continue
                try:
                    yield decode_data_line(text)
                except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                    msg = f"{self.path}:{lineno}: {exc}"
                    raise TapeFormatError(msg) from exc


def scan_gaps(path: str | Path) -> GapReport:
    """Read a tape and return its ``GapReport``."""
    return GapReport.from_stream(TapeReader(path).read(emit_gaps=True))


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
