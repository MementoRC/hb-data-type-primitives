"""Order book value types shared by L2 packages (hb-data-type-primitives#20).

Part 1: ``OrderBookEntry`` and ``OrderBookSnapshot`` come from hb-strategy-framework.

Part 2: ``OrderBookRow``, ``ClientOrderBookRow``, ``OrderBookQueryResult``,
``ClientOrderBookQueryResult``, ``OrderBookMessageType`` and ``OrderBookMessage`` come from
hb-order-book ``order_book/core/{types,message}.py`` @ 9718f7d (hb-data-type-primitives#20).

``OrderBookEntry`` here is the pydantic price/quantity value, unrelated to hb-order-book's
engine ``OrderBookEntry``, which stays in hb-order-book. The Part 2 types are different
classes, so there is no symbol clash.

``OrderBookMessage`` deliberately diverges from hummingbot core (strict ``__lt__``/``__eq__``,
tuple ``__hash__``); see docs/divergences.md.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence  # noqa: TC003
from dataclasses import dataclass
from decimal import Decimal  # noqa: TC003
from enum import Enum
from functools import total_ordering
from typing import Any, NamedTuple

from pydantic import BaseModel, ConfigDict, field_validator


class OrderBookEntry(BaseModel):
    """Single price/quantity level in an order book.

    ``price`` and ``quantity`` must be finite (NaN, sNaN and +/-Infinity are rejected) and binary
    ``float`` input is rejected; use ``Decimal``, ``str`` or ``int``.
    """

    model_config = ConfigDict(frozen=True)

    price: Decimal
    quantity: Decimal

    @field_validator("price", "quantity", mode="before")
    @classmethod
    def _reject_float(cls, value: object) -> object:
        if isinstance(value, float):
            msg = "float input rejected; use Decimal, str or int"
            raise ValueError(msg)  # noqa: TRY004
        return value

    @field_validator("price", "quantity")
    @classmethod
    def _finite(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            msg = f"value must be finite, got {value}"
            raise ValueError(msg)
        return value


class OrderBookSnapshot(BaseModel):
    """Immutable snapshot of an order book at a point in time.

    Bids and asks are ordered best-first (highest bid first, lowest ask first).

    ``bids`` and ``asks`` are stored as tuples so the frozen snapshot is deeply immutable:
    lists (or any iterable of entries) passed in are coerced to tuples, and
    ``snap.bids.append(...)`` raises. The fields are annotated ``Sequence`` so type checkers
    accept ``bids=[...]`` as before; the runtime value is always a tuple. Code that compared
    ``snap.bids == []`` must compare against ``()`` (or use ``not snap.bids``).

    ``model_dump()`` (python mode) returns tuples for ``bids``/``asks``; ``model_dump(mode="json")``
    and ``model_dump_json()`` still produce arrays. Snapshots pickled by older versions (lists)
    are normalized to tuples on unpickling.
    """

    model_config = ConfigDict(frozen=True)

    timestamp: int
    """Unix timestamp in milliseconds."""
    bids: Sequence[OrderBookEntry]
    asks: Sequence[OrderBookEntry]

    @field_validator("bids", "asks", mode="before")
    @classmethod
    def _revalidate_levels(cls, value: object) -> object:
        """Rebuild existing entries so ``model_construct`` instances cannot skip validation."""
        if isinstance(value, (str, bytes, dict)) or not isinstance(value, Iterable):
            return value
        return tuple(
            OrderBookEntry(price=item.price, quantity=item.quantity)
            if isinstance(item, OrderBookEntry)
            else item
            for item in value
        )

    @field_validator("bids", "asks", mode="after")
    @classmethod
    def _as_tuple(cls, value: Sequence[OrderBookEntry]) -> tuple[OrderBookEntry, ...]:
        return tuple(value)

    def __setstate__(self, state: dict[str, Any]) -> None:
        super().__setstate__(state)
        values = self.__dict__
        for name in ("bids", "asks"):
            if name in values and not isinstance(values[name], tuple):
                values[name] = tuple(values[name])

    @property
    def best_bid(self) -> Decimal:
        """Highest bid price. Raises ValueError if bids are empty."""
        if not self.bids:
            msg = "bids are empty"
            raise ValueError(msg)
        return self.bids[0].price

    @property
    def best_ask(self) -> Decimal:
        """Lowest ask price. Raises ValueError if asks are empty."""
        if not self.asks:
            msg = "asks are empty"
            raise ValueError(msg)
        return self.asks[0].price

    @property
    def spread(self) -> Decimal:
        """Spread between best ask and best bid."""
        return self.best_ask - self.best_bid


class OrderBookRow(NamedTuple):
    """Change applied to an OrderBook. Uses float internally for performance."""

    price: float
    amount: float
    update_id: int


class ClientOrderBookRow(NamedTuple):
    """Row used in market classes where OrderBook values are converted to Decimal."""

    price: Decimal
    amount: Decimal
    update_id: int


@dataclass(slots=True)
class OrderBookQueryResult:
    """Result of an OrderBook volume/price query (float values)."""

    query_price: float
    query_volume: float
    result_price: float
    result_volume: float


@dataclass(slots=True)
class ClientOrderBookQueryResult:
    """Result of an OrderBook volume/price query (Decimal values)."""

    query_price: Decimal
    query_volume: Decimal
    result_price: Decimal
    result_volume: Decimal


class OrderBookMessageType(Enum):
    SNAPSHOT = 1
    DIFF = 2
    TRADE = 3


class _OrderBookMessageBase(NamedTuple):
    type: OrderBookMessageType
    content: dict[str, Any]
    timestamp: float | None


@total_ordering
class OrderBookMessage(_OrderBookMessageBase):
    __slots__ = ()

    def __new__(
        cls,
        message_type: OrderBookMessageType,
        content: dict[str, Any],
        timestamp: float | None = None,
    ) -> OrderBookMessage:
        return super().__new__(cls, message_type, content, timestamp)

    @property
    def update_id(self) -> int:
        if self.type in (OrderBookMessageType.DIFF, OrderBookMessageType.SNAPSHOT):
            return self.content["update_id"]  # type: ignore[no-any-return]
        return -1

    @property
    def first_update_id(self) -> int:
        if self.type is OrderBookMessageType.DIFF:
            return self.content.get("first_update_id", self.update_id)  # type: ignore[no-any-return]
        return -1

    @property
    def trade_id(self) -> int:
        if self.type is OrderBookMessageType.TRADE:
            return self.content["trade_id"]  # type: ignore[no-any-return]
        return -1

    @property
    def trading_pair(self) -> str:
        return self.content["trading_pair"]  # type: ignore[no-any-return]

    @property
    def asks(self) -> list[OrderBookRow]:
        return [
            OrderBookRow(float(price), float(amount), self.update_id)
            for price, amount, *_ in self.content["asks"]
        ]

    @property
    def bids(self) -> list[OrderBookRow]:
        return [
            OrderBookRow(float(price), float(amount), self.update_id)
            for price, amount, *_ in self.content["bids"]
        ]

    @property
    def has_update_id(self) -> bool:
        return self.type in {OrderBookMessageType.DIFF, OrderBookMessageType.SNAPSHOT}

    @property
    def has_trade_id(self) -> bool:
        return self.type == OrderBookMessageType.TRADE

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, OrderBookMessage):
            return NotImplemented
        if self.type != other.type:
            return False
        if self.has_update_id:
            return bool(self.update_id == other.update_id)
        return bool(self.trade_id == other.trade_id)

    def __ne__(self, other: object) -> bool:
        # tuple defines its own __ne__, which would bypass __eq__ above.
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __hash__(self) -> int:
        # Hash only what __eq__ compares: equal messages must hash equal.
        return hash((self.type, self.update_id if self.has_update_id else self.trade_id))

    @property
    def _order_key(self) -> tuple[int, Any]:
        """One sort key per message: book messages by update_id, then trades by trade_id."""
        if self.has_update_id:
            return (0, self.update_id)
        return (1, self.trade_id)

    @property
    def timestamp_sort_key(self) -> tuple[bool, float, tuple[int, Any]]:
        """Explicit key for sorting by time (``sorted(msgs, key=lambda m: m.timestamp_sort_key)``).

        A None timestamp sorts first; ties fall back to ``<``'s order.
        """
        ts = self.timestamp
        return (ts is not None, ts if ts is not None else 0.0, self._order_key)

    def __lt__(self, other: OrderBookMessage) -> bool:  # type: ignore[override]
        # A single key makes this a strict weak order (transitive for every mix of kinds and
        # None/float timestamps). Timestamps do not take part; see docs/divergences.md.
        return bool(self._order_key < other._order_key)
