"""Tests for OrderBookSnapshot frozen model (ported from hb-strategy-framework)."""

import copy
import pickle
import warnings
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

    def test_copy_and_pickle_round_trips_keep_tuples_equality_and_hash(self) -> None:
        entry = OrderBookEntry(price=Decimal("99"), quantity=Decimal("10"))
        snap = OrderBookSnapshot(timestamp=1, bids=[entry], asks=[entry])
        for clone in (
            copy.copy(snap),
            copy.deepcopy(snap),
            pickle.loads(pickle.dumps(snap)),  # noqa: S301
        ):
            assert clone == snap
            assert hash(clone) == hash(snap)
            assert isinstance(clone.bids, tuple)
            assert isinstance(clone.asks, tuple)

    def test_legacy_pickle_state_with_lists_restores_as_tuples(self) -> None:
        entry = OrderBookEntry(price=Decimal("99"), quantity=Decimal("10"))
        fresh = OrderBookSnapshot(timestamp=1, bids=[entry], asks=[entry])
        state = copy.deepcopy(fresh.__getstate__())
        state["__dict__"]["bids"] = [entry]  # older versions stored mutable lists
        state["__dict__"]["asks"] = [entry]
        restored = OrderBookSnapshot.__new__(OrderBookSnapshot)
        restored.__setstate__(state)
        assert isinstance(restored.bids, tuple)
        assert isinstance(restored.asks, tuple)
        assert restored == fresh
        assert hash(restored) == hash(fresh)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            restored.model_dump()
            restored.model_dump_json()

    def test_list_input_stored_as_tuple_and_python_dump_returns_tuples(self) -> None:
        entry = OrderBookEntry(price=Decimal("99"), quantity=Decimal("10"))
        snap = OrderBookSnapshot(timestamp=1, bids=[entry], asks=[entry])
        assert isinstance(snap.bids, tuple)
        dumped = snap.model_dump()
        assert isinstance(dumped["bids"], tuple)
        assert isinstance(snap.model_dump(mode="json")["bids"], list)

    def test_mypy_accepts_list_arguments(self) -> None:
        api = pytest.importorskip("mypy.api")
        code = (
            "from decimal import Decimal\n"
            "from data_type_primitives.order_book import OrderBookEntry, OrderBookSnapshot\n"
            "e = OrderBookEntry(price=Decimal(1), quantity=Decimal(1))\n"
            "s = OrderBookSnapshot(timestamp=1, bids=[e], asks=[e])\n"
            "t = OrderBookSnapshot(timestamp=1, bids=(e,), asks=(e,))\n"
            "print(s.bids[0].price, len(t.asks))\n"
        )
        stdout, stderr, status = api.run(["--strict", "--no-incremental", "-c", code])
        assert status == 0, stdout + stderr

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
