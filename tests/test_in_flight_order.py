"""Smoke + basic tests for in_flight_order module."""

import asyncio
import logging
from decimal import Decimal

import pytest

import data_type_primitives
from data_type_primitives import in_flight_order
from data_type_primitives.common import OrderType, PositionAction, TradeType
from data_type_primitives.in_flight_order import (
    InFlightOrder,
    OrderState,
    OrderUpdate,
    PerpetualDerivativeInFlightOrder,
    TradeUpdate,
)
from data_type_primitives.limit_order import LimitOrder
from data_type_primitives.trade_fee import AddedToCostTradeFee, TokenAmount


@pytest.fixture(autouse=True)
def _reset_limit_order_factory():
    yield
    data_type_primitives.set_limit_order_factory(None)


def _make_order(
    client_order_id: str = "OID-1",
    trading_pair: str = "ETH-USDT",
    amount: Decimal = Decimal("1.0"),
    price: Decimal = Decimal("2000.0"),
) -> InFlightOrder:
    return InFlightOrder(
        client_order_id=client_order_id,
        trading_pair=trading_pair,
        order_type=OrderType.LIMIT,
        trade_type=TradeType.BUY,
        amount=amount,
        creation_timestamp=1_000_000.0,
        price=price,
    )


@pytest.mark.unit
@pytest.mark.divergence  # core uses float math.isclose (rel_tol 1e-9) on Decimal amounts
def test_dust_remainder_is_not_filled_or_done() -> None:
    order = _make_order(amount=Decimal("0.1"))
    order.current_state = OrderState.OPEN
    order.executed_amount_base = Decimal("0.1") - Decimal("1e-12")
    assert order.is_filled is False
    assert order.is_done is False


@pytest.mark.unit
@pytest.mark.divergence
def test_exact_fill_is_filled_and_done() -> None:
    order = _make_order(amount=Decimal("0.1"))
    order.current_state = OrderState.OPEN
    order.executed_amount_base = Decimal("0.1")
    assert order.is_filled is True
    assert order.is_done is True


@pytest.mark.unit
@pytest.mark.divergence
def test_overfill_is_filled_and_done() -> None:
    order = _make_order(amount=Decimal("0.1"))
    order.current_state = OrderState.OPEN
    order.executed_amount_base = Decimal("0.2")
    assert order.is_filled is True
    assert order.is_done is True


@pytest.mark.unit
@pytest.mark.divergence
def test_filled_state_is_filled_even_if_executed_below_amount() -> None:
    order = _make_order(amount=Decimal("0.1"))
    order.current_state = OrderState.FILLED
    order.executed_amount_base = Decimal("0.05")
    assert order.is_filled is True
    assert order.is_done is True


def _make_unknown_order() -> InFlightOrder:
    return InFlightOrder(
        client_order_id="OID-1",
        trading_pair="ETH-USDT",
        order_type=OrderType.LIMIT,
        trade_type=TradeType.BUY,
        amount=Decimal("1.0"),
        creation_timestamp=1_000_000.0,
        price=Decimal("2000.0"),
        initial_state=OrderState.UNKNOWN,
    )


def _order_update(new_state: OrderState) -> OrderUpdate:
    return OrderUpdate(
        trading_pair="ETH-USDT",
        update_timestamp=1_000_001.0,
        new_state=new_state,
        client_order_id="OID-1",
    )


@pytest.mark.unit
@pytest.mark.divergence
def test_unknown_state_value_and_existing_values_unchanged() -> None:
    assert OrderState.UNKNOWN.value == 11
    assert {m.name: m.value for m in OrderState if m is not OrderState.UNKNOWN} == {
        "PENDING_CREATE": 0,
        "OPEN": 1,
        "PENDING_CANCEL": 2,
        "CANCELED": 3,
        "PARTIALLY_FILLED": 4,
        "FILLED": 5,
        "FAILED": 6,
        "PENDING_APPROVAL": 7,
        "APPROVED": 8,
        "CREATED": 9,
        "COMPLETED": 10,
    }


@pytest.mark.unit
@pytest.mark.divergence
def test_unknown_order_is_open_but_not_done_or_terminal() -> None:
    order = _make_unknown_order()
    assert order.current_state == OrderState.UNKNOWN
    assert order.is_open is True
    assert order.is_done is False
    assert order.is_pending_create is False
    assert order.is_failure is False
    assert order.is_cancelled is False


@pytest.mark.unit
@pytest.mark.divergence
def test_unknown_order_is_not_processed_by_exchange() -> None:
    order = _make_unknown_order()
    assert not order.processed_by_exchange_event.is_set()
    order.update_with_order_update(_order_update(OrderState.UNKNOWN))
    assert not order.processed_by_exchange_event.is_set()
    order.update_with_order_update(_order_update(OrderState.OPEN))
    assert order.processed_by_exchange_event.is_set()


@pytest.mark.unit
@pytest.mark.divergence
def test_unknown_order_update_does_not_set_processed_event() -> None:
    order = _make_order()
    order.update_with_order_update(_order_update(OrderState.UNKNOWN))
    assert order.current_state == OrderState.UNKNOWN
    assert not order.processed_by_exchange_event.is_set()
    order.update_with_order_update(_order_update(OrderState.OPEN))
    assert order.processed_by_exchange_event.is_set()


@pytest.mark.unit
@pytest.mark.divergence
def test_unknown_order_json_round_trip() -> None:
    restored = InFlightOrder.from_json(_make_unknown_order().to_json())
    assert restored.current_state == OrderState.UNKNOWN


@pytest.mark.unit
def test_in_flight_order_classes_importable_from_package() -> None:
    """All in_flight_order classes are accessible from the top-level package."""
    assert data_type_primitives.InFlightOrder is InFlightOrder
    assert data_type_primitives.PerpetualDerivativeInFlightOrder is PerpetualDerivativeInFlightOrder
    assert data_type_primitives.OrderUpdate is OrderUpdate
    assert data_type_primitives.TradeUpdate is TradeUpdate
    assert data_type_primitives.OrderState is OrderState


@pytest.mark.unit
def test_in_flight_order_initial_state() -> None:
    order = _make_order()
    assert order.client_order_id == "OID-1"
    assert order.trading_pair == "ETH-USDT"
    assert order.current_state == OrderState.PENDING_CREATE
    assert order.is_pending_create
    assert order.is_open
    assert not order.is_done


@pytest.mark.unit
def test_in_flight_order_base_and_quote_asset() -> None:
    order = _make_order(trading_pair="BTC-USDC")
    assert order.base_asset == "BTC"
    assert order.quote_asset == "USDC"


@pytest.mark.unit
def test_order_update_transitions_state() -> None:
    order = _make_order()
    update = OrderUpdate(
        trading_pair="ETH-USDT",
        update_timestamp=1_000_001.0,
        new_state=OrderState.OPEN,
        client_order_id="OID-1",
        exchange_order_id="EX-42",
    )
    changed = order.update_with_order_update(update)
    assert changed
    assert order.current_state == OrderState.OPEN
    assert order.exchange_order_id == "EX-42"


@pytest.mark.unit
@pytest.mark.divergence  # core matches an unrelated update when both exchange ids are None
def test_order_update_with_other_client_id_and_no_exchange_ids_does_not_match() -> None:
    order = _make_order()
    update = OrderUpdate(
        trading_pair="ETH-USDT",
        update_timestamp=1_000_001.0,
        new_state=OrderState.OPEN,
        client_order_id="OTHER",
    )
    assert order.exchange_order_id is None
    assert order.update_with_order_update(update) is False
    assert order.current_state == OrderState.PENDING_CREATE


def _make_trade_update(**overrides) -> TradeUpdate:
    fields = {
        "trade_id": "T1",
        "client_order_id": "OID-1",
        "exchange_order_id": "EX-42",
        "trading_pair": "ETH-USDT",
        "fill_timestamp": 1_000_002.0,
        "fill_price": Decimal("2000.0"),
        "fill_base_amount": Decimal("1.0"),
        "fill_quote_amount": Decimal("2000.0"),
        "fee": AddedToCostTradeFee(percent=Decimal("0.001")),
    }
    fields.update(overrides)
    return TradeUpdate(**fields)


@pytest.mark.unit
@pytest.mark.divergence  # core serializes price=None as "None" and cannot restore it
def test_market_order_json_round_trip_with_none_price() -> None:
    order = InFlightOrder(
        client_order_id="OID-M",
        trading_pair="ETH-USDT",
        order_type=OrderType.MARKET,
        trade_type=TradeType.BUY,
        amount=Decimal("1.0"),
        creation_timestamp=1_000_000.0,
    )
    data = order.to_json()
    assert data["price"] is None
    assert InFlightOrder.from_json(data).price is None


@pytest.mark.unit
@pytest.mark.divergence
def test_from_json_accepts_legacy_none_string_price() -> None:
    data = _make_order().to_json()
    data["price"] = "None"
    assert InFlightOrder.from_json(data).price is None


@pytest.mark.unit
@pytest.mark.divergence  # core TradeUpdate.from_json drops is_taker
def test_trade_update_json_round_trip_keeps_maker_flag() -> None:
    tu = _make_trade_update(is_taker=False)
    assert TradeUpdate.from_json(tu.to_json()).is_taker is False


@pytest.mark.unit
def test_trade_update_from_json_defaults_is_taker_for_old_payloads() -> None:
    data = _make_trade_update().to_json()
    del data["is_taker"]
    assert TradeUpdate.from_json(data).is_taker is True


@pytest.mark.unit
def test_trade_update_registers_fill() -> None:
    order = _make_order(amount=Decimal("2.0"))
    fee = AddedToCostTradeFee(percent=Decimal("0.001"))
    tu = TradeUpdate(
        trade_id="T1",
        client_order_id="OID-1",
        exchange_order_id="EX-42",
        trading_pair="ETH-USDT",
        fill_timestamp=1_000_002.0,
        fill_price=Decimal("2000.0"),
        fill_base_amount=Decimal("1.0"),
        fill_quote_amount=Decimal("2000.0"),
        fee=fee,
    )
    changed = order.update_with_trade_update(tu)
    assert changed
    assert order.executed_amount_base == Decimal("1.0")
    assert not order.is_filled  # only half filled


@pytest.mark.unit
def test_perpetual_order_build_message_includes_position() -> None:
    order = PerpetualDerivativeInFlightOrder(
        client_order_id="PO-1",
        trading_pair="BTC-USDT",
        order_type=OrderType.LIMIT,
        trade_type=TradeType.BUY,
        amount=Decimal("0.1"),
        creation_timestamp=1_000_000.0,
        price=Decimal("50000.0"),
        position=PositionAction.OPEN,
    )
    msg = order.build_order_created_message()
    assert "OPEN" in msg
    assert "BTC-USDT" in msg


@pytest.mark.unit
def test_cumulative_fee_paid_uses_stdlib_logger_on_error(caplog: pytest.LogCaptureFixture) -> None:
    """Verify that fee calculation errors are logged via stdlib logger (not HummingbotLogger)."""
    order = _make_order()
    # Inject a fee object whose fee_amount_in_token will raise
    broken_fee = AddedToCostTradeFee(
        percent=Decimal("0.001"),
        flat_fees=[TokenAmount("UNKNOWN_TOKEN_XYZ", Decimal("1"))],
    )
    tu = TradeUpdate(
        trade_id="T-err",
        client_order_id="OID-1",
        exchange_order_id=None,  # type: ignore[arg-type]
        trading_pair="ETH-USDT",
        fill_timestamp=1_000_002.0,
        fill_price=Decimal("2000.0"),
        fill_base_amount=Decimal("0.5"),
        fill_quote_amount=Decimal("1000.0"),
        fee=broken_fee,
    )
    order.order_fills["T-err"] = tu

    with caplog.at_level(logging.ERROR, logger="data_type_primitives.in_flight_order"):
        # cumulative_fee_paid triggers fee_amount_in_token which calls _get_exchange_rate
        # which raises ValueError when no default rate source provider is registered
        # (see set_default_rate_source_provider), and cumulative_fee_paid catches and logs it.
        result = order.cumulative_fee_paid("ETH")

    assert result == Decimal("0")
    # Confirm at least one log record was emitted via stdlib (not a crash)
    assert any("Error calculating fee paid" in r.message for r in caplog.records)


@pytest.mark.unit
def test_to_limit_order_default_returns_package_limit_order() -> None:
    order = _make_order()
    result = order.to_limit_order()

    assert isinstance(result, LimitOrder)
    assert result.client_order_id == "OID-1"
    assert result.trading_pair == "ETH-USDT"
    assert result.is_buy is True
    assert result.base_currency == "ETH"
    assert result.quote_currency == "USDT"
    assert result.price == Decimal("2000.0")
    assert result.quantity == Decimal("1.0")
    assert result.filled_quantity == order.executed_amount_base
    assert result.creation_timestamp == int(1_000_000.0 * 1e6)


@pytest.mark.unit
def test_to_limit_order_uses_registered_factory() -> None:
    calls: list[dict] = []
    sentinel = object()

    def stub(**kwargs):
        calls.append(kwargs)
        return sentinel

    data_type_primitives.set_limit_order_factory(stub)
    order = _make_order()

    assert order.to_limit_order() is sentinel
    assert calls == [
        {
            "client_order_id": "OID-1",
            "trading_pair": "ETH-USDT",
            "is_buy": True,
            "base_currency": "ETH",
            "quote_currency": "USDT",
            "price": Decimal("2000.0"),
            "quantity": Decimal("1.0"),
            "filled_quantity": order.executed_amount_base,
            "creation_timestamp": int(1_000_000.0 * 1e6),
        }
    ]


def _trade_update(
    trade_id: str = "T1",
    base: str = "1.0",
    price: str = "2000.0",
    fee: AddedToCostTradeFee | None = None,
    client_order_id: str = "OID-1",
    exchange_order_id: str | None = "EX-42",
) -> TradeUpdate:
    return TradeUpdate(
        trade_id=trade_id,
        client_order_id=client_order_id,
        exchange_order_id=exchange_order_id,  # type: ignore[arg-type]
        trading_pair="ETH-USDT",
        fill_timestamp=1_000_002.0,
        fill_price=Decimal(price),
        fill_base_amount=Decimal(base),
        fill_quote_amount=Decimal(price) * Decimal(base),
        fee=fee or AddedToCostTradeFee(percent=Decimal("0.001")),
    )


@pytest.mark.unit
def test_trade_update_fee_asset_and_json_roundtrip() -> None:
    fee = AddedToCostTradeFee(percent=Decimal("0.001"), percent_token="BNB")
    tu = _trade_update(fee=fee)
    assert tu.fee_asset == "BNB"
    assert tu.is_taker is True

    data = tu.to_json()
    assert data["fill_price"] == "2000.0"
    assert data["fill_base_amount"] == "1.0"
    assert data["fill_quote_amount"] == "2000.00"
    assert data["fee"]["fee_type"] == "AddedToCost"

    restored = TradeUpdate.from_json(data)
    assert restored.trade_id == "T1"
    assert restored.fill_price == Decimal("2000.0")
    assert restored.fill_base_amount == Decimal("1.0")
    assert restored.fill_quote_amount == Decimal("2000.00")
    assert isinstance(restored.fee, AddedToCostTradeFee)
    assert restored.fee.percent_token == "BNB"


@pytest.mark.unit
def test_is_pending_cancel_confirmation_follows_state() -> None:
    order = _make_order()
    assert order.is_pending_cancel_confirmation is False
    order.current_state = OrderState.PENDING_CANCEL
    assert order.is_pending_cancel_confirmation is True
    assert order.is_open is True


@pytest.mark.unit
@pytest.mark.parametrize(
    ("state", "failure", "cancelled", "done"),
    [
        (OrderState.FAILED, True, False, True),
        (OrderState.CANCELED, False, True, True),
        (OrderState.OPEN, False, False, False),
    ],
)
def test_terminal_state_flags(state, failure, cancelled, done) -> None:
    order = _make_order()
    order.current_state = state
    assert order.is_failure is failure
    assert order.is_cancelled is cancelled
    assert order.is_done is done


@pytest.mark.unit
def test_zero_amount_order_is_not_filled_by_executed_amount() -> None:
    order = _make_order(amount=Decimal("0"))
    order.current_state = OrderState.OPEN
    assert order.is_filled is False


@pytest.mark.unit
def test_average_executed_price_none_without_fills() -> None:
    assert _make_order().average_executed_price is None


@pytest.mark.unit
def test_average_executed_price_is_volume_weighted() -> None:
    order = _make_order(amount=Decimal("3"))
    order.update_with_trade_update(_trade_update("T1", base="1", price="2000"))
    order.update_with_trade_update(_trade_update("T2", base="2", price="2300"))
    assert order.average_executed_price == Decimal("6600") / Decimal("3")


@pytest.mark.unit
def test_average_executed_price_none_when_fills_have_zero_value() -> None:
    order = _make_order()
    order.order_fills["T0"] = _trade_update("T0", base="0", price="2000")
    assert order.average_executed_price is None


@pytest.mark.unit
def test_json_round_trip_preserves_order_and_fills() -> None:
    order = _make_order(amount=Decimal("2"))
    order.update_with_order_update(
        OrderUpdate("ETH-USDT", 1_000_001.0, OrderState.OPEN, "OID-1", "EX-42")
    )
    order.update_with_trade_update(_trade_update("T1", base="1", price="2000"))

    data = order.to_json()
    assert data["order_type"] == "LIMIT"
    assert data["trade_type"] == "BUY"
    assert data["last_state"] == str(OrderState.OPEN.value)
    assert data["executed_amount_base"] == "1"
    assert data["cumulative_fee_paid_base"] == 0.0  # no rate source: error is logged, not raised
    assert set(data["order_fills"]) == {"T1"}
    assert data["cumulative_fee_paid_quote"] == pytest.approx(2.0)

    restored = InFlightOrder.from_json(data)
    assert restored == order
    assert restored.exchange_order_id == "EX-42"
    assert restored.last_update_timestamp == order.last_update_timestamp
    assert restored.processed_by_exchange_event.is_set()
    assert not restored.completely_filled_event.is_set()
    assert set(restored.order_fills) == {"T1"}


@pytest.mark.unit
def test_from_json_of_fully_filled_order_sets_completed_event() -> None:
    order = _make_order(amount=Decimal("1"))
    order.update_with_trade_update(_trade_update("T1", base="1"))
    data = order.to_json()
    del data["creation_timestamp"], data["last_update_timestamp"], data["order_fills"]

    restored = InFlightOrder.from_json(data)
    assert restored.creation_timestamp == -1
    assert restored.last_update_timestamp == -1
    assert restored.order_fills == {}
    assert restored.completely_filled_event.is_set()


@pytest.mark.unit
def test_equality_compares_type_and_attributes() -> None:
    assert _make_order() == _make_order()
    assert _make_order() != _make_order(amount=Decimal("2"))
    assert _make_order() != object()
    perp = PerpetualDerivativeInFlightOrder(
        client_order_id="OID-1",
        trading_pair="ETH-USDT",
        order_type=OrderType.LIMIT,
        trade_type=TradeType.BUY,
        amount=Decimal("1.0"),
        creation_timestamp=1_000_000.0,
        price=Decimal("2000.0"),
    )
    assert _make_order() != perp


@pytest.mark.unit
def test_in_flight_order_build_order_created_message() -> None:
    assert _make_order().build_order_created_message() == (
        "Created LIMIT BUY order OID-1 for 1.0 ETH-USDT at 2000.0."
    )


@pytest.mark.unit
def test_exchange_order_id_preset_sets_event_and_is_returned() -> None:
    order = InFlightOrder(
        client_order_id="OID-1",
        trading_pair="ETH-USDT",
        order_type=OrderType.LIMIT,
        trade_type=TradeType.BUY,
        amount=Decimal("1"),
        creation_timestamp=1.0,
        exchange_order_id="EX-1",
    )
    assert order.exchange_order_id_update_event.is_set()


@pytest.mark.unit
async def test_get_exchange_order_id_returns_existing() -> None:
    order = _make_order()
    order.update_exchange_order_id("EX-9")
    assert await order.get_exchange_order_id() == "EX-9"


@pytest.mark.unit
async def test_get_exchange_order_id_waits_for_update() -> None:
    order = _make_order()
    waiter = asyncio.create_task(order.get_exchange_order_id())
    await asyncio.sleep(0)
    assert not waiter.done()
    order.update_exchange_order_id("EX-10")
    assert await waiter == "EX-10"


@pytest.mark.unit
async def test_get_exchange_order_id_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(in_flight_order, "GET_EX_ORDER_ID_TIMEOUT", 0.01)
    with pytest.raises(TimeoutError):
        await _make_order().get_exchange_order_id()


@pytest.mark.unit
def test_cumulative_fee_paid_sums_fills_in_requested_token() -> None:
    order = _make_order(amount=Decimal("3"))
    order.update_with_trade_update(_trade_update("T1", base="1", price="2000"))
    order.update_with_trade_update(_trade_update("T2", base="2", price="2000"))
    assert order.cumulative_fee_paid("USDT") == Decimal("6")


@pytest.mark.unit
def test_order_update_for_other_order_is_ignored() -> None:
    order = _make_order()
    other = OrderUpdate("ETH-USDT", 1.0, OrderState.OPEN, "OTHER", "EX-X")
    assert order.update_with_order_update(other) is False
    assert order.current_state == OrderState.PENDING_CREATE
    assert order.exchange_order_id is None


@pytest.mark.unit
def test_order_update_matched_by_exchange_id_only() -> None:
    order = _make_order()
    order.update_exchange_order_id("EX-42")
    update = OrderUpdate("ETH-USDT", 5.0, OrderState.OPEN, "OTHER", "EX-42")
    assert order.update_with_order_update(update) is True
    assert order.current_state == OrderState.OPEN
    assert order.last_update_timestamp == 5.0


@pytest.mark.unit
def test_order_update_with_same_state_is_not_an_update() -> None:
    order = _make_order()
    update = OrderUpdate("ETH-USDT", 5.0, OrderState.PENDING_CREATE, "OID-1")
    assert order.update_with_order_update(update) is False
    assert order.last_update_timestamp == 1_000_000.0


@pytest.mark.unit
def test_trade_update_rejects_duplicates_and_foreign_trades() -> None:
    order = _make_order(amount=Decimal("2"))
    assert order.update_with_trade_update(_trade_update("T1")) is True
    assert order.update_with_trade_update(_trade_update("T1")) is False
    foreign = _trade_update("T2", client_order_id="OTHER", exchange_order_id="EX-X")
    assert order.update_with_trade_update(foreign) is False
    assert order.executed_amount_base == Decimal("1.0")
    assert set(order.order_fills) == {"T1"}
    assert order.last_update_timestamp == 1_000_002.0


@pytest.mark.unit
async def test_wait_until_completely_filled_resolves_after_full_fill() -> None:
    order = _make_order(amount=Decimal("1"))
    waiter = asyncio.create_task(order.wait_until_completely_filled())
    await asyncio.sleep(0)
    assert not waiter.done()
    order.update_with_trade_update(_trade_update("T1", base="1"))
    await asyncio.wait_for(waiter, timeout=1)


@pytest.mark.unit
async def test_wait_until_processed_by_exchange_resolves_after_open() -> None:
    order = _make_order()
    waiter = asyncio.create_task(order.wait_until_processed_by_exchange())
    await asyncio.sleep(0)
    assert not waiter.done()
    order.update_with_order_update(_order_update(OrderState.OPEN))
    await asyncio.wait_for(waiter, timeout=1)


@pytest.mark.unit
def test_set_limit_order_factory_none_restores_default() -> None:
    data_type_primitives.set_limit_order_factory(lambda **_: object())
    data_type_primitives.set_limit_order_factory(None)

    assert isinstance(_make_order().to_limit_order(), LimitOrder)


@pytest.mark.unit
@pytest.mark.divergence  # core is last-write-wins; terminal states are sticky here
@pytest.mark.parametrize("terminal", [OrderState.FILLED, OrderState.CANCELED, OrderState.FAILED])
@pytest.mark.parametrize(
    "stale", [OrderState.OPEN, OrderState.PARTIALLY_FILLED, OrderState.PENDING_CANCEL]
)
def test_terminal_state_ignores_non_terminal_update(
    terminal: OrderState, stale: OrderState, caplog: pytest.LogCaptureFixture
) -> None:
    order = _make_order()
    assert order.update_with_order_update(_order_update(terminal)) is True
    stamp = order.last_update_timestamp
    late = OrderUpdate("ETH-USDT", 9_999_999.0, stale, "OID-1")
    with caplog.at_level(logging.DEBUG, logger=in_flight_order.__name__):
        assert order.update_with_order_update(late) is False
    assert order.current_state == terminal
    assert order.last_update_timestamp == stamp
    assert any("terminal" in r.getMessage() for r in caplog.records)


@pytest.mark.unit
@pytest.mark.divergence
def test_terminal_to_terminal_update_still_applies() -> None:
    order = _make_order()
    order.update_with_order_update(_order_update(OrderState.CANCELED))
    late = OrderUpdate("ETH-USDT", 1_000_009.0, OrderState.FILLED, "OID-1")
    assert order.update_with_order_update(late) is True
    assert order.current_state == OrderState.FILLED


@pytest.mark.unit
def test_filled_to_completed_transition_is_applied() -> None:
    order = _make_order()
    order.update_with_order_update(_order_update(OrderState.FILLED))
    done = OrderUpdate("ETH-USDT", 1_000_009.0, OrderState.COMPLETED, "OID-1")
    assert order.update_with_order_update(done) is True
    assert order.current_state == OrderState.COMPLETED
    assert order.last_update_timestamp == 1_000_009.0


@pytest.mark.unit
def test_filled_order_still_processes_trade_fills() -> None:
    order = _make_order(amount=Decimal("2"))
    order.update_with_order_update(_order_update(OrderState.FILLED))
    assert order.update_with_trade_update(_trade_update("T1")) is True
    assert order.executed_amount_base == Decimal("1.0")


@pytest.mark.unit
def test_from_json_preserves_subclass_type() -> None:
    order = PerpetualDerivativeInFlightOrder(
        client_order_id="OID-P",
        trading_pair="ETH-USDT",
        order_type=OrderType.LIMIT,
        trade_type=TradeType.BUY,
        amount=Decimal("1"),
        creation_timestamp=1_000_000.0,
        price=Decimal("2000"),
        position=PositionAction.OPEN,
    )
    restored = PerpetualDerivativeInFlightOrder.from_json(order.to_json())
    assert type(restored) is PerpetualDerivativeInFlightOrder
    assert restored == order
    assert type(InFlightOrder.from_json(order.to_json())) is InFlightOrder


@pytest.mark.unit
@pytest.mark.divergence  # core matches a foreign fill when both exchange ids are None
def test_trade_update_with_foreign_client_id_and_no_exchange_ids_does_not_match() -> None:
    order = _make_order(amount=Decimal("1"))
    foreign = _trade_update("T9", client_order_id="OTHER", exchange_order_id=None)
    assert order.exchange_order_id is None
    assert order.update_with_trade_update(foreign) is False
    assert order.order_fills == {}
    assert order.executed_amount_base == Decimal("0")
    assert not order.completely_filled_event.is_set()


@pytest.mark.unit
def test_trade_update_matched_by_exchange_id_only() -> None:
    order = _make_order(amount=Decimal("2"))
    order.update_exchange_order_id("EX-42")
    update = _trade_update("T5", client_order_id="OTHER", exchange_order_id="EX-42")
    assert order.update_with_trade_update(update) is True


@pytest.mark.unit
@pytest.mark.divergence  # COMPLETED is protected against reopening but is not is_done (as core)
def test_completed_is_sticky_but_not_done() -> None:
    order = _make_order(amount=Decimal("2"))
    order.update_with_order_update(_order_update(OrderState.FILLED))
    to_completed = OrderUpdate("ETH-USDT", 1_000_009.0, OrderState.COMPLETED, "OID-1")
    assert order.update_with_order_update(to_completed) is True
    stamp = order.last_update_timestamp
    for stale in (OrderState.OPEN, OrderState.PARTIALLY_FILLED, OrderState.PENDING_CANCEL):
        late = OrderUpdate("ETH-USDT", 2_000_000.0, stale, "OID-1")
        assert order.update_with_order_update(late) is False
        assert order.current_state == OrderState.COMPLETED
        assert order.last_update_timestamp == stamp
    assert order.is_done is False  # upstream parity: amount not reached, COMPLETED not in is_done


@pytest.mark.unit
@pytest.mark.divergence  # core is last-write-wins; the ignored update's exchange id is adopted
async def test_ignored_update_still_adopts_first_exchange_id() -> None:
    order = _make_order()
    assert order.update_with_order_update(_order_update(OrderState.CANCELED)) is True
    stamp = order.last_update_timestamp
    late = OrderUpdate("ETH-USDT", 9_999_999.0, OrderState.OPEN, "OID-1", "EX-LATE")
    order.update_with_order_update(late)
    assert order.exchange_order_id == "EX-LATE"
    assert order.current_state == OrderState.CANCELED
    assert order.last_update_timestamp == stamp
    assert await asyncio.wait_for(order.get_exchange_order_id(), timeout=1) == "EX-LATE"


@pytest.mark.unit
def test_ignored_update_does_not_overwrite_existing_exchange_id() -> None:
    order = _make_order()
    order.update_exchange_order_id("EX-1")
    order.update_with_order_update(_order_update(OrderState.CANCELED))
    late = OrderUpdate("ETH-USDT", 9_999_999.0, OrderState.OPEN, "OID-1", "EX-2")
    order.update_with_order_update(late)
    assert order.exchange_order_id == "EX-1"
