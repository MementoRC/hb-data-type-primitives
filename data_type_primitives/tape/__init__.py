"""hb-tape: market-data recording format (hb-data-type-primitives#81).

Stable public import path: ``from data_type_primitives.tape import ...``.
"""

from data_type_primitives.tape.codec import (
    TapeFormatError,
    TapeWriter,
    decode_line,
    encode_record,
    open_tape,
)
from data_type_primitives.tape.reader import (
    GapReport,
    TapeGap,
    TapeReader,
    merge_tapes,
    scan_gaps,
)
from data_type_primitives.tape.records import (
    BookDeltaRecord,
    BookSnapshotRecord,
    QuoteRecord,
    StreamKey,
    TapeHeader,
    TapeRecord,
    TradeRecord,
    ms_to_ns,
    ns_to_ms,
    ns_to_seconds,
    seconds_to_ns,
)

__all__ = [
    "BookDeltaRecord",
    "BookSnapshotRecord",
    "GapReport",
    "QuoteRecord",
    "StreamKey",
    "TapeFormatError",
    "TapeGap",
    "TapeHeader",
    "TapeReader",
    "TapeRecord",
    "TapeWriter",
    "TradeRecord",
    "decode_line",
    "encode_record",
    "merge_tapes",
    "ms_to_ns",
    "ns_to_ms",
    "ns_to_seconds",
    "open_tape",
    "scan_gaps",
    "seconds_to_ns",
]
