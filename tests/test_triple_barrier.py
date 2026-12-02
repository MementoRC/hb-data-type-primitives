"""Tests for TripleBarrierConfig."""

from decimal import Decimal

import pytest

from data_type_primitives.triple_barrier import TripleBarrierConfig


class TestTripleBarrierConfig:
    def test_creation(self):
        config = TripleBarrierConfig(
            stop_loss=Decimal("0.03"),
            take_profit=Decimal("0.05"),
            time_limit_s=3600,
        )
        assert config.stop_loss == Decimal("0.03")
        assert config.take_profit == Decimal("0.05")
        assert config.time_limit_s == 3600

    def test_defaults(self):
        config = TripleBarrierConfig()
        assert config.stop_loss == Decimal("0")
        assert config.take_profit == Decimal("0")
        assert config.time_limit_s == 0

    def test_has_stop_loss(self):
        config = TripleBarrierConfig(stop_loss=Decimal("0.03"))
        assert config.has_stop_loss
        assert not TripleBarrierConfig().has_stop_loss

    def test_has_take_profit(self):
        config = TripleBarrierConfig(take_profit=Decimal("0.05"))
        assert config.has_take_profit
        assert not TripleBarrierConfig().has_take_profit

    def test_has_time_limit(self):
        config = TripleBarrierConfig(time_limit_s=3600)
        assert config.has_time_limit
        assert not TripleBarrierConfig().has_time_limit

    def test_scale_by_volatility(self):
        """Barriers can be scaled by a volatility factor."""
        config = TripleBarrierConfig(
            stop_loss=Decimal("0.03"),
            take_profit=Decimal("0.05"),
            time_limit_s=3600,
        )
        scaled = config.scale(Decimal("2.0"))
        assert scaled.stop_loss == Decimal("0.06")
        assert scaled.take_profit == Decimal("0.10")
        assert scaled.time_limit_s == 3600  # time not scaled

    def test_immutable(self):
        config = TripleBarrierConfig(stop_loss=Decimal("0.03"))
        assert config.model_config.get("frozen") is True

    def test_validation_non_negative(self):
        with pytest.raises(ValueError):
            TripleBarrierConfig(stop_loss=Decimal("-0.01"))
        with pytest.raises(ValueError):
            TripleBarrierConfig(take_profit=Decimal("-0.01"))
        with pytest.raises(ValueError):
            TripleBarrierConfig(time_limit_s=-1)

    def test_time_limit_rejects_non_integral_float(self):
        with pytest.raises(ValueError):
            TripleBarrierConfig(time_limit_s=1.9)

    def test_time_limit_accepts_integral_float(self):
        config = TripleBarrierConfig(time_limit_s=60.0)
        assert config.time_limit_s == 60
        assert isinstance(config.time_limit_s, int)

    @pytest.mark.parametrize(
        "bad",
        [
            Decimal("1.9"),
            Decimal("-0.9"),
            Decimal("0.5"),
            1.9,
            -0.9,
            float("nan"),
            float("inf"),
            float("-inf"),
            Decimal("NaN"),
            Decimal("sNaN"),
            Decimal("Infinity"),
            Decimal("-Infinity"),
            -1,
            Decimal("-1"),
            -3.0,
            True,
            "abc",
        ],
    )
    def test_time_limit_rejects_fractional_nonfinite_negative_and_bool(self, bad):
        with pytest.raises(ValueError) as excinfo:
            TripleBarrierConfig(time_limit_s=bad)
        assert not isinstance(excinfo.value, OverflowError)

    @pytest.mark.parametrize(
        ("good", "expected"),
        [
            (0, 0),
            (3600, 3600),
            (60.0, 60),
            (Decimal("60"), 60),
            (Decimal("60.0"), 60),
            (Decimal("1E+2"), 100),
            (Decimal("-0"), 0),
            ("90", 90),
        ],
    )
    def test_time_limit_accepts_exactly_integral_values(self, good, expected):
        config = TripleBarrierConfig(time_limit_s=good)
        assert config.time_limit_s == expected
        assert type(config.time_limit_s) is int
