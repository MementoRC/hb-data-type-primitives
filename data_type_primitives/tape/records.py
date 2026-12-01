"""Record models for the hb-tape market-data recording format (hb-data-type-primitives#81).

A tape is a JSON-lines file: line 1 is a ``TapeHeader``, every further line is one data record
(``BookSnapshotRecord``, ``BookDeltaRecord``, ``QuoteRecord`` or ``TradeRecord``) discriminated by
the ``kind`` field. Decimals are serialized as JSON strings (never floats), ``TradeType`` by name
(``"BUY"``/``"SELL"``), timestamps as integers.

All models ignore unknown keys (``extra="ignore"``) so a reader can consume tapes written by a
newer minor version of the format.
"""

from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from data_type_primitives.common import TradeType
from data_type_primitives.order_book import OrderBookEntry, OrderBookSnapshot

FORMAT_NAME = "hb-tape"
SUPPORTED_VERSION = 1
SUPPORTED_MINOR = 0

StreamKey = tuple[str, str, str]
"""``(venue, trading_pair, kind)``: identifies one recorded stream."""

_NS_PER_MS = 1_000_000
_NS_PER_S = 1_000_000_000


def ns_to_ms(ns: int) -> int:
    """Nanoseconds to whole milliseconds (floor)."""
    return ns // _NS_PER_MS


def ms_to_ns(ms: int) -> int:
    """Milliseconds to nanoseconds."""
    return ms * _NS_PER_MS


def ns_to_seconds(ns: int) -> float:
    """Nanoseconds to float seconds."""
    return ns / _NS_PER_S


def seconds_to_ns(seconds: float) -> int:
    """Float seconds to nanoseconds (rounded)."""
    return round(seconds * _NS_PER_S)


class TapeHeader(BaseModel):
    """First line of every tape. Describes the format version and optional metadata."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    kind: Literal["header"] = "header"
    format: Literal["hb-tape"] = "hb-tape"
    version: int = SUPPORTED_VERSION
    """Major version. Readers reject any other major."""
    minor: int = SUPPORTED_MINOR
    """Minor version. Newer minors only add fields, which older readers ignore."""
    created_ts_ns: int
    recorder: str | None = None
    venue: str | None = None
    trading_pair: str | None = None
    delta_semantics: Literal["absolute"] = "absolute"
    """Book deltas carry the absolute size at a price level (0 deletes the level)."""
    extra: dict[str, str] = Field(default_factory=dict)

    @field_validator("version")
    @classmethod
    def _check_version(cls, value: int) -> int:
        if value != SUPPORTED_VERSION:
            msg = f"unsupported tape major version {value!r} (supported: {SUPPORTED_VERSION})"
            raise ValueError(msg)
        return value


def _reject_float(value: object) -> object:
    """Refuse binary floats: only ``Decimal``, ``str`` and ``int`` carry exact values."""
    if isinstance(value, float):
        msg = "float input rejected; use Decimal, str or int"
        raise ValueError(msg)  # noqa: TRY004
    return value


def _require_finite(value: Decimal) -> Decimal:
    """Refuse NaN, sNaN and +/-Infinity."""
    if not value.is_finite():
        msg = f"value must be finite, got {value}"
        raise ValueError(msg)
    return value


def _reject_float_levels(value: object) -> object:
    """Refuse float or non-finite ``price``/``quantity`` in dict or ``OrderBookEntry`` levels.

    ``OrderBookEntry`` validates on construction, but instances built with ``model_construct``
    skip validation, so existing instances are re-checked here.
    """
    if isinstance(value, (list, tuple)):
        for item in value:
            parts: tuple[object, ...]
            if isinstance(item, dict):
                parts = (item.get("price"), item.get("quantity"))
            elif isinstance(item, OrderBookEntry):
                parts = (item.price, item.quantity)
            else:
                continue
            for part in parts:
                _reject_float(part)
                if isinstance(part, Decimal):
                    _require_finite(part)
    return value


def _check_levels(levels: tuple[OrderBookEntry, ...], *, allow_zero: bool) -> None:
    for level in levels:
        if level.quantity < 0 or (level.quantity == 0 and not allow_zero):
            msg = f"invalid level quantity {level.quantity} at price {level.price}"
            raise ValueError(msg)


class _TapeData(BaseModel):
    """Fields common to every data record."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    venue: str
    trading_pair: str
    recv_ts_ns: int
    """Local receive time, nanoseconds since the Unix epoch."""
    exch_ts_ns: int | None = None
    """Exchange timestamp, nanoseconds since the Unix epoch, when the venue provides one."""
    seq: int
    """Recorder-assigned, monotonic per ``(venue, trading_pair, kind)`` stream."""
    venue_seq: int | None = None
    """The venue's own update id, when available."""

    @property
    def stream_key(self) -> StreamKey:
        """``(venue, trading_pair, kind)`` of this record."""
        return (self.venue, self.trading_pair, self.kind)  # type: ignore[attr-defined]


class BookSnapshotRecord(_TapeData):
    """Full order book image. ``bids``/``asks`` are best-first.

    Validation: bids strictly descending in price, asks strictly ascending, every level quantity
    strictly positive (a snapshot lists only resting levels).
    """

    kind: Literal["book_snapshot"] = "book_snapshot"
    bids: tuple[OrderBookEntry, ...]
    asks: tuple[OrderBookEntry, ...]

    _no_float_levels = field_validator("bids", "asks", mode="before")(_reject_float_levels)

    @model_validator(mode="after")
    def _check_book(self) -> Self:
        for side, descending in ((self.bids, True), (self.asks, False)):
            _check_levels(side, allow_zero=False)
            for prev, cur in zip(side, side[1:], strict=False):
                if (prev.price <= cur.price) if descending else (prev.price >= cur.price):
                    order = "descending" if descending else "ascending"
                    msg = f"snapshot levels must be strictly {order} by price (best-first)"
                    raise ValueError(msg)
        return self

    def to_order_book_snapshot(self) -> OrderBookSnapshot:
        """Convert to ``OrderBookSnapshot``.

        The snapshot timestamp (ms) is ``exch_ts_ns`` when present, else ``recv_ts_ns``.
        """
        ts_ns = self.exch_ts_ns if self.exch_ts_ns is not None else self.recv_ts_ns
        return OrderBookSnapshot(
            timestamp=ns_to_ms(ts_ns), bids=list(self.bids), asks=list(self.asks)
        )

    @classmethod
    def from_order_book_snapshot(
        cls,
        snap: OrderBookSnapshot,
        *,
        venue: str,
        trading_pair: str,
        seq: int,
        recv_ts_ns: int,
        venue_seq: int | None = None,
    ) -> Self:
        """Build from an ``OrderBookSnapshot``; ``exch_ts_ns`` is the snapshot timestamp in ns."""
        return cls(
            venue=venue,
            trading_pair=trading_pair,
            recv_ts_ns=recv_ts_ns,
            exch_ts_ns=ms_to_ns(snap.timestamp),
            seq=seq,
            venue_seq=venue_seq,
            bids=tuple(snap.bids),
            asks=tuple(snap.asks),
        )


class BookDeltaRecord(_TapeData):
    """Incremental book update.

    ``quantity`` is the ABSOLUTE size now resting at ``price`` (not a difference);
    ``quantity == 0`` deletes the level.
    """

    kind: Literal["book_delta"] = "book_delta"
    bids: tuple[OrderBookEntry, ...] = ()
    asks: tuple[OrderBookEntry, ...] = ()

    _no_float_levels = field_validator("bids", "asks", mode="before")(_reject_float_levels)

    @model_validator(mode="after")
    def _check_quantities(self) -> Self:
        _check_levels(self.bids, allow_zero=True)
        _check_levels(self.asks, allow_zero=True)
        return self


class QuoteRecord(_TapeData):
    """Top-of-book quote. Sizes must be >= 0 (0 means an empty side)."""

    kind: Literal["quote"] = "quote"
    bid_price: Decimal
    bid_size: Decimal
    ask_price: Decimal
    ask_size: Decimal

    _no_float = field_validator("bid_price", "bid_size", "ask_price", "ask_size", mode="before")(
        _reject_float
    )
    _finite = field_validator("bid_price", "bid_size", "ask_price", "ask_size")(_require_finite)

    @field_validator("bid_size", "ask_size")
    @classmethod
    def _non_negative(cls, value: Decimal) -> Decimal:
        if value < 0:
            msg = "size must not be negative"
            raise ValueError(msg)
        return value


class TradeRecord(_TapeData):
    """Executed trade. ``side`` is the taker side, BUY or SELL only."""

    kind: Literal["trade"] = "trade"
    price: Decimal
    size: Decimal
    side: TradeType
    trade_id: str | None = None

    _no_float = field_validator("price", "size", mode="before")(_reject_float)
    _finite = field_validator("price", "size")(_require_finite)

    @field_validator("size")
    @classmethod
    def _non_negative(cls, value: Decimal) -> Decimal:
        if value < 0:
            msg = "size must not be negative"
            raise ValueError(msg)
        return value

    @field_validator("side", mode="before")
    @classmethod
    def _parse_side(cls, value: object) -> TradeType:
        if isinstance(value, TradeType):
            side = value
        elif isinstance(value, str) and value in TradeType.__members__:
            side = TradeType[value]
        else:
            msg = f"invalid trade side: {value!r}"
            raise ValueError(msg)
        if side is TradeType.RANGE:
            msg = "trade side must be BUY or SELL, not RANGE"
            raise ValueError(msg)
        return side

    @field_serializer("side")
    def _serialize_side(self, value: TradeType) -> str:
        return value.name


TapeRecord = Annotated[
    BookSnapshotRecord | BookDeltaRecord | QuoteRecord | TradeRecord,
    Field(discriminator="kind"),
]
"""Discriminated union of all data records."""
