"""Line codec and writer for hb-tape files (hb-data-type-primitives#81)."""

from __future__ import annotations

import contextlib
import gzip
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, Literal, TextIO, cast

from pydantic import TypeAdapter

from data_type_primitives.tape.records import SUPPORTED_VERSION, TapeHeader, TapeRecord

if TYPE_CHECKING:
    from types import TracebackType
    from typing import Self

    from data_type_primitives.tape.records import StreamKey

_RECORD_ADAPTER: TypeAdapter[TapeRecord] = TypeAdapter(TapeRecord)
_GZIP_MAGIC = b"\x1f\x8b"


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


def open_tape(path: str | Path, mode: Literal["rt", "wt", "xt"] = "rt") -> TextIO:
    """Open a tape as a UTF-8 text stream; gzip when the path ends with ``.gz``."""
    target = Path(path)
    if target.suffix == ".gz":
        return gzip.open(target, mode, encoding="utf-8", newline="\n")
    return target.open(mode, encoding="utf-8", newline="\n")


def open_tape_bytes(path: str | Path) -> BinaryIO:
    """Open a tape for binary reading; gzip is detected by its 0x1f 0x8b magic, not the suffix."""
    target = Path(path)
    raw = target.open("rb")
    try:
        magic = raw.read(2)
        raw.seek(0)
    except BaseException:
        raw.close()
        raise
    if magic == _GZIP_MAGIC:
        raw.close()
        return cast("BinaryIO", gzip.open(target, "rb"))
    return raw


class TapeWriter:
    """Context manager that writes a tape: header first, then one line per record.

    Every ``__enter__`` creates the file and writes a NEW tape; it never appends. The per-stream
    ``seq`` state is therefore reset on every ``__enter__`` and never carried over. An existing
    file is never destroyed by default: ``__enter__`` raises ``FileExistsError`` unless
    ``overwrite=True``. A writer is NOT thread-safe: use one writer per thread or task.

    Failure semantics: if writing a record raises (for example a partial write on a full disk),
    the file may end with a torn line. The writer is then marked failed and closed, and every
    further ``write`` raises ``ValueError``; a retry is never appended after a torn line. Start a
    new writer (with ``overwrite=True`` to replace the file) to recover.

    Raises:
        TapeFormatError: (from ``__init__``) the header's major version is not supported, so the
            writer can never produce a tape the reader rejects.

    Args:
        path: Output path; ``.gz`` suffix selects gzip.
        header: Header to write; defaults to ``TapeHeader(created_ts_ns=time.time_ns())``.
        check_seq: Raise ``ValueError`` when a record's ``seq`` is not greater than the previous
            one of the same ``(venue, trading_pair, kind)`` stream.
        overwrite: Truncate and replace an existing file instead of raising ``FileExistsError``.
    """

    def __init__(
        self,
        path: str | Path,
        header: TapeHeader | None = None,
        *,
        check_seq: bool = True,
        overwrite: bool = False,
    ) -> None:
        self._path = Path(path)
        self._overwrite = overwrite
        self._failed = False
        self.header = header if header is not None else TapeHeader(created_ts_ns=time.time_ns())
        if self.header.version != SUPPORTED_VERSION:
            msg = f"cannot write unsupported tape version {self.header.version!r}"
            raise TapeFormatError(msg)
        self._check_seq = check_seq
        self._last_seq: dict[StreamKey, int] = {}
        self._fh: TextIO | None = None

    def __enter__(self) -> Self:
        fh = open_tape(self._path, "wt" if self._overwrite else "xt")
        try:
            fh.write(encode_record(self.header) + "\n")
            fh.flush()  # surface buffered write errors here, inside the cleanup scope
        except BaseException:
            try:
                with contextlib.suppress(OSError):  # the original error is the one that matters
                    fh.close()
            finally:
                if not self._overwrite:
                    # open_tape("xt") just created it; leave nothing torn behind
                    with contextlib.suppress(OSError):
                        self._path.unlink(missing_ok=True)
            raise
        self._fh = fh
        self._failed = False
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
        if self._failed:
            msg = "TapeWriter failed after an earlier write error; the tape may be torn"
            raise ValueError(msg)
        if self._fh is None:
            msg = "TapeWriter is not open; use it as a context manager"
            raise ValueError(msg)
        key = record.stream_key
        if self._check_seq:
            last = self._last_seq.get(key)
            if last is not None and record.seq <= last:
                msg = f"non-increasing seq {record.seq} after {last} for stream {key}"
                raise ValueError(msg)
        line = encode_record(record) + "\n"
        try:
            self._fh.write(line)
        except BaseException:
            self._fail()
            raise
        if self._check_seq:
            # Only after a successful write, so a failed write leaves the state untouched.
            self._last_seq[key] = record.seq

    def _fail(self) -> None:
        """Mark the writer failed and release the file; a torn line may remain at its end."""
        self._failed = True
        fh, self._fh = self._fh, None
        if fh is not None:
            with contextlib.suppress(OSError):  # the original error is the one that matters
                fh.close()

    def close(self) -> None:
        """Close the underlying file (idempotent). A close failure marks the writer failed."""
        fh, self._fh = self._fh, None
        if fh is not None:
            try:
                fh.close()
            except BaseException:
                self._failed = True  # buffered data may not have reached the file
                raise
