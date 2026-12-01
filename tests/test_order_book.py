"""Tests for OrderBookSnapshot frozen model (ported from hb-strategy-framework)."""

from decimal import Decimal

import pytest

import data_type_primitives
from data_type_primitives.order_book import OrderBookEntry, OrderBookSnapshot


class TestOrderBookEntry:
    """OrderBookEntry is a price/quantity pair."""

    def test_create(self) -> None:
        entry = OrderBookEntry(price=Decimal("100.5"), quantity=Decimal("10.0"))
        assert entry.price == Decimal("100.5")
        assert entry.quantity == Decimal("10.0")

    def test_frozen(self) -> None:
        entry = OrderBookEntry(price=Decimal("100"), quantity=Decimal("10"))
        with pytest.raises((AttributeError, ValueError)):
            entry.price = Decimal("999")  # type: ignore[misc]

    def test_coerces_strings(self) -> None:
        entry = OrderBookEntry(price="100.5", quantity="10.0")
        assert isinstance(entry.price, Decimal)


class TestOrderBookSnapshot:
    """OrderBookSnapshot captures bids/asks at a point in time."""

    def test_create(self) -> None:
        snap = OrderBookSnapshot(
            timestamp=1700000000000,
            bids=[OrderBookEntry(price=Decimal("99"), quantity=Decimal("10"))],
            asks=[OrderBookEntry(price=Decimal("101"), quantity=Decimal("5"))],
        )
        assert snap.timestamp == 1700000000000
        assert len(snap.bids) == 1
        assert len(snap.asks) == 1
        assert snap.bids[0].price == Decimal("99")
        assert snap.asks[0].price == Decimal("101")

    def test_frozen(self) -> None:
        snap = OrderBookSnapshot(timestamp=0, bids=[], asks=[])
        with pytest.raises((AttributeError, ValueError)):
            snap.timestamp = 999  # type: ignore[misc]

    def test_empty_book(self) -> None:
        snap = OrderBookSnapshot(timestamp=0, bids=[], asks=[])
        assert snap.bids == ()
        assert snap.asks == ()

    def test_levels_are_immutable_tuples(self) -> None:
        entry = OrderBookEntry(price=Decimal("99"), quantity=Decimal("10"))
        snap = OrderBookSnapshot(timestamp=0, bids=[entry], asks=[entry])
        assert isinstance(snap.bids, tuple)
        assert isinstance(snap.asks, tuple)
        with pytest.raises(AttributeError):
            snap.bids.append(entry)  # type: ignore[attr-defined]
        with pytest.raises(TypeError):
            snap.asks[0] = entry  # type: ignore[index]

    def test_levels_serialize_as_json_array_and_round_trip(self) -> None:
        entry = OrderBookEntry(price=Decimal("99"), quantity=Decimal("10"))
        snap = OrderBookSnapshot(timestamp=1, bids=[entry], asks=[])
        dumped = snap.model_dump(mode="json")
        assert dumped["bids"] == [{"price": "99", "quantity": "10"}]
        assert dumped["asks"] == []
        assert '"bids":[{' in snap.model_dump_json()
        assert OrderBookSnapshot.model_validate_json(snap.model_dump_json()) == snap

    def test_best_bid_ask(self) -> None:
        snap = OrderBookSnapshot(
            timestamp=0,
            bids=[
                OrderBookEntry(price=Decimal("99"), quantity=Decimal("10")),
                OrderBookEntry(price=Decimal("98"), quantity=Decimal("20")),
            ],
            asks=[
                OrderBookEntry(price=Decimal("101"), quantity=Decimal("5")),
                OrderBookEntry(price=Decimal("102"), quantity=Decimal("15")),
            ],
        )
        assert snap.best_bid == Decimal("99")
        assert snap.best_ask == Decimal("101")
        assert snap.spread == Decimal("2")

    def test_best_bid_ask_empty_raises(self) -> None:
        snap = OrderBookSnapshot(timestamp=0, bids=[], asks=[])
        with pytest.raises(ValueError, match="empty"):
            _ = snap.best_bid
        with pytest.raises(ValueError, match="empty"):
            _ = snap.best_ask

    def test_exported_from_package_root(self) -> None:
        assert data_type_primitives.OrderBookEntry is OrderBookEntry
        assert data_type_primitives.OrderBookSnapshot is OrderBookSnapshot
        assert {"OrderBookEntry", "OrderBookSnapshot"} <= set(data_type_primitives.__all__)
