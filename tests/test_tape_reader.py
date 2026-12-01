"""Tests for TapeReader, merge_tapes and gap detection."""

from __future__ import annotations

from typing import TYPE_CHECKING

from data_type_primitives.tape import (
    GapReport,
    TapeGap,
    TapeReader,
    TapeWriter,
    merge_tapes,
    scan_gaps,
)
from tests._tape_factories import PAIR, VENUE, delta, quote, snapshot, trade

if TYPE_CHECKING:
    from pathlib import Path

    from data_type_primitives.tape import TapeRecord


def _write(path: Path, records: list[TapeRecord]) -> Path:
    with TapeWriter(path, check_seq=False) as writer:
        for rec in records:
            writer.write(rec)
    return path


def _full_tape() -> list[TapeRecord]:
    return [
        snapshot(1, 10, venue_seq=100, exch=9),
        delta(1, 11, venue_seq=101),
        quote(1, 12),
        trade(1, 13),
        delta(2, 14, venue_seq=102),
        quote(2, 15),
    ]


class TestReading:
    def test_blank_lines_tolerated(self, tmp_path: Path) -> None:
        path = _write(tmp_path / "t.jsonl", _full_tape())
        text = path.read_text(encoding="utf-8").replace("\n", "\n\n")
        path.write_text(text, encoding="utf-8")
        assert list(TapeReader(path)) == _full_tape()

    def test_trusted_equals_validated(self, tmp_path: Path) -> None:
        path = _write(tmp_path / "t.jsonl", _full_tape())
        validated = list(TapeReader(path))
        trusted = list(TapeReader(path, trusted=True))
        assert validated == trusted == _full_tape()
        assert [type(r) for r in trusted] == [type(r) for r in validated]

    def test_trusted_gzip(self, tmp_path: Path) -> None:
        path = _write(tmp_path / "t.jsonl.gz", _full_tape())
        assert list(TapeReader(path, trusted=True)) == _full_tape()


class TestMerge:
    def test_merge_orders_by_recv_ts(self, tmp_path: Path) -> None:
        a = _write(tmp_path / "a.jsonl", [quote(1, 10), quote(2, 30), quote(3, 50)])
        b = _write(tmp_path / "b.jsonl", [trade(1, 20), trade(2, 40), trade(3, 60)])
        merged = list(merge_tapes(a, TapeReader(b)))
        assert [r.recv_ts_ns for r in merged] == [10, 20, 30, 40, 50, 60]

    def test_ties_break_by_file_then_line(self, tmp_path: Path) -> None:
        a = _write(tmp_path / "a.jsonl", [quote(1, 10), quote(2, 10)])
        b = _write(tmp_path / "b.jsonl", [trade(1, 10)])
        merged = list(merge_tapes(a, b))
        assert [(r.kind, r.seq) for r in merged] == [("quote", 1), ("quote", 2), ("trade", 1)]

    def test_merge_with_gap_markers(self, tmp_path: Path) -> None:
        a = _write(tmp_path / "a.jsonl", [quote(1, 10), quote(3, 30)])
        b = _write(tmp_path / "b.jsonl", [trade(1, 20), trade(2, 40)])
        out = list(merge_tapes(a, b, emit_gaps=True))
        kinds = [x.gap_kind if isinstance(x, TapeGap) else x.kind for x in out]
        assert kinds == ["quote", "trade", "seq", "quote", "trade"]
        gap = out[2]
        assert isinstance(gap, TapeGap)
        assert (gap.expected, gap.got, gap.recv_ts_ns) == (2, 3, 30)
        assert out[3] is not gap
        assert out[3].seq == 3  # type: ignore[union-attr]

    def test_merge_without_gaps_has_no_markers(self, tmp_path: Path) -> None:
        a = _write(tmp_path / "a.jsonl", [quote(1, 10), quote(3, 30)])
        assert not any(isinstance(x, TapeGap) for x in merge_tapes(a))


class TestGapMarkers:
    def test_marker_precedes_revealing_record(self, tmp_path: Path) -> None:
        path = _write(tmp_path / "t.jsonl", [quote(1, 10), quote(5, 20), quote(6, 30)])
        out = list(TapeReader(path).read(emit_gaps=True))
        assert isinstance(out[1], TapeGap)
        assert out[1].gap_kind == "seq"
        assert (out[1].venue, out[1].trading_pair, out[1].record_kind) == (VENUE, PAIR, "quote")
        assert (out[1].expected, out[1].got) == (2, 5)
        assert out[2].seq == 5  # type: ignore[union-attr]
        assert len(out) == 4

    def test_no_markers_by_default(self, tmp_path: Path) -> None:
        path = _write(tmp_path / "t.jsonl", [quote(1, 10), quote(5, 20)])
        assert all(not isinstance(x, TapeGap) for x in TapeReader(path).read())

    def test_out_of_order_marker(self, tmp_path: Path) -> None:
        path = _write(tmp_path / "t.jsonl", [quote(1, 30), quote(2, 20)])
        out = list(TapeReader(path).read(emit_gaps=True))
        gap = out[1]
        assert isinstance(gap, TapeGap)
        assert gap.gap_kind == "out_of_order"
        assert (gap.expected, gap.got) == (30, 20)


class TestGapReport:
    def test_clean_tape(self, tmp_path: Path) -> None:
        report = scan_gaps(_write(tmp_path / "t.jsonl", _full_tape()))
        assert not report.has_gaps
        assert report.counts[(VENUE, PAIR, "quote")] == 2
        assert report.counts[(VENUE, PAIR, "book_delta")] == 2
        assert report.counts[(VENUE, PAIR, "trade")] == 1

    def test_seq_gap(self, tmp_path: Path) -> None:
        path = _write(tmp_path / "t.jsonl", [quote(1, 10), quote(2, 11), quote(5, 12)])
        report = scan_gaps(path)
        assert report.has_gaps
        assert report.seq_gaps == {(VENUE, PAIR, "quote"): [(3, 5)]}
        assert not report.venue_seq_gaps

    def test_venue_seq_gap_on_deltas(self, tmp_path: Path) -> None:
        records: list[TapeRecord] = [
            snapshot(1, 10, venue_seq=100),
            delta(1, 11, venue_seq=101),
            delta(2, 12, venue_seq=105),
            delta(3, 13, venue_seq=106),
        ]
        report = scan_gaps(_write(tmp_path / "t.jsonl", records))
        assert report.venue_seq_gaps == {(VENUE, PAIR, "book_delta"): [(102, 105)]}
        assert not report.seq_gaps

    def test_venue_seq_reset_after_snapshot(self, tmp_path: Path) -> None:
        records: list[TapeRecord] = [
            snapshot(1, 10, venue_seq=100),
            delta(1, 11, venue_seq=101),
            snapshot(2, 12, venue_seq=500),
            delta(2, 13, venue_seq=501),
        ]
        assert not scan_gaps(_write(tmp_path / "t.jsonl", records)).has_gaps

    def test_missing_venue_seq_not_checked(self, tmp_path: Path) -> None:
        records: list[TapeRecord] = [delta(1, 10), delta(2, 11)]
        assert not scan_gaps(_write(tmp_path / "t.jsonl", records)).has_gaps

    def test_out_of_order_recv(self, tmp_path: Path) -> None:
        records: list[TapeRecord] = [quote(i + 1, ts) for i, ts in enumerate([10, 50, 20, 30, 60])]
        report = scan_gaps(_write(tmp_path / "t.jsonl", records))
        key = (VENUE, PAIR, "quote")
        assert report.out_of_order_count == {key: 2}
        assert report.out_of_order_examples == {key: [(50, 20), (50, 30)]}
        assert report.has_gaps

    def test_report_matches_markers(self, tmp_path: Path) -> None:
        records: list[TapeRecord] = [
            snapshot(1, 10, venue_seq=1),
            delta(1, 11, venue_seq=2),
            delta(3, 5, venue_seq=9),
            quote(1, 12),
        ]
        path = _write(tmp_path / "t.jsonl", records)
        stream = list(TapeReader(path).read(emit_gaps=True))
        markers = [x for x in stream if isinstance(x, TapeGap)]
        report = scan_gaps(path)
        assert GapReport.from_stream(stream) == report
        assert len(markers) == 3  # seq, venue_seq, out_of_order on one record
        assert sum(map(len, report.seq_gaps.values())) == 1
        assert sum(map(len, report.venue_seq_gaps.values())) == 1
        assert sum(report.out_of_order_count.values()) == 1
