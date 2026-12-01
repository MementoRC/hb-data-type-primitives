"""Tests for TapeWriter / open_tape and header handling in TapeReader."""

from __future__ import annotations

import gzip
import json
from typing import TYPE_CHECKING

import pytest

from data_type_primitives.tape import (
    TapeFormatError,
    TapeHeader,
    TapeReader,
    TapeWriter,
    open_tape,
)
from tests._tape_factories import delta, quote, snapshot, trade

if TYPE_CHECKING:
    from pathlib import Path


def _records() -> list[object]:
    return [snapshot(1, 10, venue_seq=1), delta(1, 11, venue_seq=2), quote(1, 12), trade(1, 13)]


@pytest.mark.parametrize("name", ["tape.jsonl", "tape.jsonl.gz"])
def test_write_read_round_trip(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    records = _records()
    header = TapeHeader(created_ts_ns=42, recorder="test")
    with TapeWriter(path, header) as writer:
        for rec in records:
            writer.write(rec)  # type: ignore[arg-type]
    reader = TapeReader(path)
    assert reader.header == header
    assert list(reader) == records


def test_gzip_suffix_selects_gzip(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl.gz"
    with TapeWriter(path) as writer:
        writer.write(quote(1, 1))
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        assert json.loads(fh.readline())["kind"] == "header"


def test_plain_is_plain_text(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    with TapeWriter(path) as writer:
        writer.write(quote(1, 1))
    lines = path.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0])["format"] == "hb-tape"
    assert json.loads(lines[1])["kind"] == "quote"


def test_writer_default_header(tmp_path: Path) -> None:
    with TapeWriter(tmp_path / "t.jsonl") as writer:
        pass
    assert TapeReader(tmp_path / "t.jsonl").header == writer.header


def test_writer_rejects_non_increasing_seq(tmp_path: Path) -> None:
    with TapeWriter(tmp_path / "t.jsonl") as writer:
        writer.write(quote(2, 1))
        with pytest.raises(ValueError, match="non-increasing seq"):
            writer.write(quote(2, 2))
        writer.write(trade(1, 3))  # different stream, independent counter


def test_writer_seq_check_can_be_disabled(tmp_path: Path) -> None:
    with TapeWriter(tmp_path / "t.jsonl", check_seq=False) as writer:
        writer.write(quote(2, 1))
        writer.write(quote(2, 2))


def test_writer_requires_context(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not open"):
        TapeWriter(tmp_path / "t.jsonl").write(quote(1, 1))


def test_open_tape_text_stream(tmp_path: Path) -> None:
    path = tmp_path / "x.gz"
    with open_tape(path, "wt") as fh:
        fh.write("hello\n")
    with open_tape(path) as fh:
        assert fh.read() == "hello\n"


class TestHeaderValidation:
    def test_missing_header(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        path.write_text(json.dumps({"kind": "quote"}) + "\n", encoding="utf-8")
        with pytest.raises(TapeFormatError, match="not a tape header"):
            TapeReader(path)

    def test_empty_file(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        path.write_text("", encoding="utf-8")
        with pytest.raises(TapeFormatError, match="missing"):
            TapeReader(path)

    def test_version_mismatch(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        header = json.loads(TapeHeader(created_ts_ns=1).model_dump_json())
        header["version"] = 2
        path.write_text(json.dumps(header) + "\n", encoding="utf-8")
        with pytest.raises(TapeFormatError, match="version"):
            TapeReader(path)

    def test_wrong_format(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        header = json.loads(TapeHeader(created_ts_ns=1).model_dump_json())
        header["format"] = "other"
        path.write_text(json.dumps(header) + "\n", encoding="utf-8")
        with pytest.raises(TapeFormatError, match="format"):
            TapeReader(path)

    def test_newer_minor_with_unknown_fields_is_read(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        header = json.loads(TapeHeader(created_ts_ns=1).model_dump_json())
        header["minor"] = 5
        header["new_header_field"] = True
        rec = json.loads(quote(1, 1).model_dump_json())
        rec["new_field"] = [1, 2]
        path.write_text(json.dumps(header) + "\n" + json.dumps(rec) + "\n", encoding="utf-8")
        reader = TapeReader(path)
        assert reader.header.minor == 5
        assert list(reader) == [quote(1, 1)]

    def test_garbage_data_line_reports_line_number(self, tmp_path: Path) -> None:
        path = tmp_path / "t.jsonl"
        with TapeWriter(path) as writer:
            writer.write(quote(1, 1))
        with path.open("a", encoding="utf-8") as fh:
            fh.write("{not json\n")
        with pytest.raises(TapeFormatError, match=r":3:"):
            list(TapeReader(path))
