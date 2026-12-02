"""Malformed decimal input must surface as pydantic.ValidationError, never InvalidOperation."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from data_type_primitives.candle import CandleData
from data_type_primitives.common import OrderType, TradeType, to_decimal
from data_type_primitives.linked_order_spec import (
    CancelOutcome,
    LegRole,
    LegSpec,
    LinkedCancelOutcome,
)
from data_type_primitives.tape import TapeWriter
from data_type_primitives.trailing_stop import TrailingStop
from data_type_primitives.trigger_spec import TrailSpec, TriggerKind, TriggerSpec
from data_type_primitives.triple_barrier import TripleBarrierConfig

BAD = ["bad", "", "NaN", "Infinity", "-Infinity"]


@pytest.mark.parametrize("bad", BAD)
def test_to_decimal_rejects_malformed_as_value_error(bad: str) -> None:
    with pytest.raises(ValueError, match="decimal"):
        to_decimal(bad)


def test_to_decimal_accepts_valid() -> None:
    assert to_decimal("1.5") == Decimal("1.5")
    assert to_decimal(2) == Decimal(2)


class _FormattedDecimal(Decimal):
    def __str__(self) -> str:
        return f"${super().__str__()} USD"


def test_to_decimal_converts_decimal_subclass_without_parsing_its_str() -> None:
    result = to_decimal(_FormattedDecimal("1.5"))
    assert result == Decimal("1.5")
    assert type(result) is Decimal


def test_to_decimal_plain_decimal_returned_as_is() -> None:
    value = Decimal("1.50")
    assert to_decimal(value) is value


def test_to_decimal_huge_int_beyond_str_digit_limit() -> None:
    huge = 10**5000
    assert to_decimal(huge) == Decimal(huge)


def test_to_decimal_still_rejects_bool_and_non_finite_decimal() -> None:
    with pytest.raises(ValueError, match="decimal"):
        to_decimal(True)  # noqa: FBT003
    with pytest.raises(ValueError, match="decimal"):
        to_decimal(_FormattedDecimal("NaN"))
    with pytest.raises(ValueError, match="decimal"):
        to_decimal(Decimal("Infinity"))


@pytest.mark.parametrize("bad", BAD)
@pytest.mark.parametrize("field", ["open", "high", "low", "close", "volume"])
def test_candle_malformed_raises_validation_error(field: str, bad: str) -> None:
    data = {"timestamp": 1, "open": "1", "high": "2", "low": "1", "close": "1", "volume": "3"}
    data[field] = bad
    with pytest.raises(ValidationError):
        CandleData(**data)  # type: ignore[arg-type]


def test_candle_valid_still_works() -> None:
    c = CandleData(timestamp=1, open="1", high="2", low="1", close="1.5", volume=3)
    assert c.close == Decimal("1.5")


@pytest.mark.parametrize("bad", BAD)
@pytest.mark.parametrize("field", ["amount", "price", "limit_offset"])
def test_leg_spec_malformed_raises_validation_error(field: str, bad: str) -> None:
    kwargs: dict[str, object] = {
        "role": LegRole.OCO_LEG,
        "order_type": OrderType.LIMIT,
        "trade_type": TradeType.BUY,
        "amount": "1",
        "price": "10",
    }
    kwargs[field] = bad
    with pytest.raises(ValidationError):
        LegSpec(**kwargs)  # type: ignore[arg-type]


def test_leg_spec_valid_still_works() -> None:
    leg = LegSpec(
        role=LegRole.OCO_LEG,
        order_type=OrderType.LIMIT,
        trade_type=TradeType.BUY,
        amount="1",
        price="10",
    )
    assert leg.price == Decimal(10)


@pytest.mark.parametrize("bad", BAD)
def test_linked_cancel_outcome_residual_malformed_raises_validation_error(bad: str) -> None:
    with pytest.raises(ValidationError):
        LinkedCancelOutcome(
            group_id="g",
            all_legs_terminal=True,
            residual_filled=bad,
            leg_outcomes=(CancelOutcome.CANCELED,),
        )


@pytest.mark.parametrize("bad", BAD)
@pytest.mark.parametrize("field", ["activation_price_pct", "trailing_delta_pct"])
def test_trailing_stop_malformed_raises_validation_error(field: str, bad: str) -> None:
    kwargs = {"activation_price_pct": "0.01", "trailing_delta_pct": "0.005"}
    kwargs[field] = bad
    with pytest.raises(ValidationError):
        TrailingStop(**kwargs)


@pytest.mark.parametrize("s", ["bad,0.1", "0.1,bad", "NaN,0.1", ",0.1"])
def test_trailing_stop_from_string_malformed_raises_value_error(s: str) -> None:
    with pytest.raises(ValueError, match="decimal|Expected|non-negative|Input"):
        TrailingStop.from_string(s)


def test_trailing_stop_valid_still_works() -> None:
    assert TrailingStop.from_string("0.015,0.005").to_string() == "0.015,0.005"


@pytest.mark.parametrize("bad", BAD)
def test_trigger_spec_value_malformed_raises_validation_error(bad: str) -> None:
    with pytest.raises(ValidationError):
        TriggerSpec(kind=TriggerKind.ABSOLUTE, value=bad)


@pytest.mark.parametrize("bad", BAD)
def test_trail_spec_distance_malformed_raises_validation_error(bad: str) -> None:
    with pytest.raises(ValidationError):
        TrailSpec(kind=TriggerKind.PERCENT, distance=bad)


def test_trigger_spec_valid_still_works() -> None:
    assert TriggerSpec(kind=TriggerKind.ABSOLUTE, value="100").value == Decimal(100)


@pytest.mark.parametrize("bad", BAD)
@pytest.mark.parametrize("field", ["stop_loss", "take_profit"])
def test_triple_barrier_malformed_raises_validation_error(field: str, bad: str) -> None:
    with pytest.raises(ValidationError):
        TripleBarrierConfig(**{field: bad})


def test_triple_barrier_valid_still_works() -> None:
    assert TripleBarrierConfig(stop_loss="0.03").stop_loss == Decimal("0.03")


def test_tape_overwrite_long_filename_keeps_temp_name_bounded(tmp_path) -> None:
    path = tmp_path / ("a" * 234 + ".jsonl")  # 240-byte basename
    assert len(path.name.encode()) == 240
    path.write_text("old\n")
    with TapeWriter(path, overwrite=True):
        pass
    assert path.read_text() != "old\n"
    assert [p.name for p in tmp_path.iterdir()] == [path.name]
