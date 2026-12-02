"""Trading rules primitive — exchange constraints for a trading pair."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, ValidationInfo, field_validator, model_validator


class TradingRules(BaseModel):
    """Immutable snapshot of exchange trading rules for a pair.

    Mirrors the essential fields from hummingbot's TradingRule
    without the hummingbot dependency.

    Default semantics:
        A value of ``Decimal("0")`` for any ``min_*`` field means "no constraint":
        ``min_order_size`` / ``min_notional_size`` impose no minimum, and
        ``min_price_increment`` / ``min_base_amount_increment`` mean "no
        quantization" (consumers must skip rounding rather than divide or
        quantize by zero). ``max_order_size=None`` means unbounded; ``0`` is
        not an "unbounded" sentinel for it.
    """

    model_config = ConfigDict(frozen=True)

    trading_pair: str
    min_order_size: Decimal = Decimal("0")
    max_order_size: Decimal | None = None
    min_price_increment: Decimal = Decimal("0")
    min_base_amount_increment: Decimal = Decimal("0")
    min_notional_size: Decimal = Decimal("0")
    supports_limit_orders: bool = True
    supports_market_orders: bool = True

    @field_validator(
        "min_order_size",
        "max_order_size",
        "min_price_increment",
        "min_base_amount_increment",
        "min_notional_size",
    )
    @classmethod
    def _non_negative(cls, value: Decimal | None, info: ValidationInfo) -> Decimal | None:
        if value is not None and value < 0:
            msg = f"{info.field_name} must not be negative, got {value}"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _max_not_below_min(self) -> TradingRules:
        if self.max_order_size is not None and self.max_order_size < self.min_order_size:
            msg = (
                f"max_order_size ({self.max_order_size}) must not be below "
                f"min_order_size ({self.min_order_size})"
            )
            raise ValueError(msg)
        return self
