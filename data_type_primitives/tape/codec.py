"""Line codec and writer for hb-tape files (hb-data-type-primitives#81)."""

from __future__ import annotations

import gzip
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TextIO

from pydantic import TypeAdapter

from data_type_primitives.tape.records import SUPPORTED_VERSION, TapeHeader, TapeRecord

if TYPE_CHECKING:
    from types import TracebackType
    from typing import Self

    from data_type_primitives.tape.records import StreamKey

_RECORD_ADAPTER: TypeAdapter[TapeRecord] = TypeAdapter(TapeRecord)


class TapeFormatError(ValueError):
    """The tape is malformed or has an unsupported format or version."""


def encode_record(record: TapeHeader | TapeRecord) -> str:
    """Encode a header or record as one compact JSON line (no trailing newline)."""
    return record.model_dump_json()


def decode_obj(obj: object) -> TapeHeader | TapeRecord:
    """Validate an already-parsed JSON object into a header or record."""
    if isinstance(obj, dict) and obj.get("kind") == "header":
        return TapeHeader.model_validate(obj)
    return _RECORD_ADAPTER.validate_python(obj)


def decode_line(line: str) -> TapeHeader | TapeRecord:
    """Decode one JSON line into a header or a data record (fully validated)."""
    return decode_obj(json.loads(line))


def decode_data_line(line: str) -> TapeRecord:
    """Decode one JSON data line into a fully validated record (header lines are rejected)."""
    return _RECORD_ADAPTER.validate_json(line)


def open_tape(path: str | Path, mode: Literal["rt", "wt"] = "rt") -> TextIO:
    """Open a tape as a UTF-8 text stream; gzip when the path ends with ``.gz``."""
    target = Path(path)
    if target.suffix == ".gz":
        return gzip.open(target, mode, encoding="utf-8", newline="\n")
    return target.open(mode, encoding="utf-8", newline="\n")


class TapeWriter:
    """Context manager that writes a tape: header first, then one line per record.

    Every ``__enter__`` creates (truncates) the file and writes a NEW tape; it never appends. The
    per-stream ``seq`` state is therefore reset on every ``__enter__`` and never carried over.
    A writer is NOT thread-safe: use one writer per thread or task.

    Raises:
        TapeFormatError: (from ``__init__``) the header's major version is not supported, so the
            writer can never produce a tape the reader rejects.

    Args:
        path: Output path; ``.gz`` suffix selects gzip.
        header: Header to write; defaults to ``TapeHeader(created_ts_ns=time.time_ns())``.
        check_seq: Raise ``ValueError`` when a record's ``seq`` is not greater than the previous
            one of the same ``(venue, trading_pair, kind)`` stream.
    """

    def __init__(
        self, path: str | Path, header: TapeHeader | None = None, *, check_seq: bool = True
    ) -> None:
        self._path = Path(path)
        self.header = header if header is not None else TapeHeader(created_ts_ns=time.time_ns())
        if self.header.version != SUPPORTED_VERSION:
            msg = f"cannot write unsupported tape version {self.header.version!r}"
            raise TapeFormatError(msg)
        self._check_seq = check_seq
        self._last_seq: dict[StreamKey, int] = {}
        self._fh: TextIO | None = None

    def __enter__(self) -> Self:
        fh = open_tape(self._path, "wt")
        try:
            fh.write(encode_record(self.header) + "\n")
        except BaseException:
            fh.close()
            raise
        self._fh = fh
        self._last_seq = {}  # new file, fresh per-stream seq state
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def write(self, record: TapeRecord) -> None:
        """Append one record."""
        if self._fh is None:
            msg = "TapeWriter is not open; use it as a context manager"
            raise ValueError(msg)
        key = record.stream_key
        if self._check_seq:
            last = self._last_seq.get(key)
            if last is not None and record.seq <= last:
                msg = f"non-increasing seq {record.seq} after {last} for stream {key}"
                raise ValueError(msg)
        self._fh.write(encode_record(record) + "\n")
        if self._check_seq:
            # Only after a successful write, so a failed write leaves the state untouched.
            self._last_seq[key] = record.seq

    def close(self) -> None:
        """Close the underlying file (idempotent)."""
        if self._fh is not None:
            self._fh.close()
            self._fh = None
