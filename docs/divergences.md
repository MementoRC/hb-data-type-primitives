# Intentional divergences from hummingbot core

These are intentional divergences from hummingbot core carried by `data_type_primitives`,
inherited from hb-order-book `docs/divergences.md` @ 9718f7d.

Rule: contract parity, not defect parity. The package matches core's observable contract
and deliberately does not reproduce core defects. Tests asserting a divergence carry
`@pytest.mark.divergence`, so a run against core can deselect or xfail them
(`-m "not divergence"`). Paths are relative to `hummingbot/core/data_type/`.

| # | Divergence | Core location | Rationale |
|---|---|---|---|
| 1 | `OrderBookMessage.__hash__` hashes the tuple `(type, id)` | `order_book_message.py:82` | Core calls `hash(a, b, c)`, which always raises `TypeError`. |
| 2 | `OrderBookMessage.__lt__` / `__eq__` are strict (irreflexive, consistent) | `order_book_message.py:75-79`, `:84-93` | In `__lt__` the trailing `or self.has_update_id` sits outside the equal-timestamp branch, so a snapshot or diff is `<` anything. `restore_from_snapshot_and_diffs` (`order_book.pyx:479`) then gets `bisect_right == 0` and replays stale diffs. `__eq__` falls through to `trade_id` (-1 == -1), so DIFFs with different `update_id` compare equal. |
| 3 | `InFlightOrder.is_filled` / `is_done` use an exact Decimal comparison (`executed_amount_base >= amount`), so dust remainders are no longer reported filled/done | `in_flight_order.py` `is_filled` / `is_done` | Core uses float `math.isclose` (rel_tol 1e-9) on Decimal amounts, which misreports partially filled orders (hb-data-type-primitives#47, reported by hb-market-connector#211). |
| 4 | dtp-only `OrderState.UNKNOWN = 11` (open, not done, not processed by exchange) | `in_flight_order.py` `OrderState` / `is_open` / `check_processed_by_exchange_condition` | Core has no state for an order whose create response was lost; it fails it, so a possibly-live order can be re-placed (hb-data-type-primitives#48, requested by hb-market-connector#214). Core code with explicit state lists (`client_order_tracker`) does not know it, and persisted `last_state=11` is unreadable by non-dtp hummingbot. |
| 5 | `InFlightOrder.update_with_order_update` and `update_with_trade_update` require a non-None match: equal `client_order_id`, or a non-None equal `exchange_order_id` | `in_flight_order.py` `update_with_order_update` / `update_with_trade_update` | Core compares `exchange_order_id` with `!=` only, so an unrelated update or fill matches while both ids are None (#87 item 1). |
| 6 | `InFlightOrder.to_json` writes `price=None` as JSON null; `from_json` accepts null and the legacy `"None"` string as None | `in_flight_order.py` `to_json` / `from_json` | Core writes `"None"` and then fails `Decimal("None")` on restore, so market orders cannot round-trip (#87 item 4). |
| 7 | `TradeUpdate.from_json` restores `is_taker` (default True for old payloads) | `in_flight_order.py` `TradeUpdate.from_json` | Core drops the flag, so a restored maker fill reads as taker (#87 item 5). |
| 8 | `OrderBookMessage.__lt__` is a strict weak order derived from one key per message: book messages (SNAPSHOT/DIFF) order by `update_id`, trades by `trade_id`, and every book message sorts before every trade. Timestamps are not used by `<`; sort by `OrderBookMessage.timestamp_sort_key` (None first) for a timestamp ordering | `order_book_message.py` `__lt__` | Core mixes id and timestamp comparisons, which is not transitive (A<B<C<A cycles, so `sorted` depends on input order), and raises `TypeError` comparing a None timestamp with a float (#87 item 11). |
| 9 | `InFlightOrder.update_with_order_update` terminal states are sticky: once `current_state` is CANCELED, FILLED, FAILED or COMPLETED, an update moving it back to an open-like state (PENDING_CREATE, OPEN, PARTIALLY_FILLED, PENDING_CANCEL, PENDING_APPROVAL, APPROVED, CREATED, UNKNOWN) is ignored (returns False, no state or timestamp change, though a first `exchange_order_id` carried by the ignored update is adopted). Terminal-to-terminal updates and transitions INTO COMPLETED still apply. COMPLETED is protected but, matching core, is not `is_done` | `in_flight_order.py` `update_with_order_update` | Core is last-write-wins, so a stale or out-of-order REST/WS update (e.g. OPEN after FILLED) resurrects a finished order (#87 item 2). |
| 11 | `TradingRules` validates its fields (no negative values, `max < min` rejected) | `trading_rules.py` | Upstream `TradingRule` (`connector/trading_rule.pyx`) is an unvalidated container that accepts such values; invalid exchange rules are rejected at construction instead of failing later in order sizing. |
| 10 | `InFlightOrder.from_json` builds `cls(...)`, so subclasses round-trip as themselves | `in_flight_order.py` `from_json` | Core hard-codes `InFlightOrder(...)`, so `PerpetualDerivativeInFlightOrder.from_json` silently returns the base class (#87 item 8). Subclasses must accept the base constructor kwargs (`GatewayInFlightOrder` does and overrides `from_json` anyway). |

## Draft core bug report (not filed)

Three defects in `hummingbot/core/data_type/order_book_message.py`.

```python
from hummingbot.core.data_type.order_book_message import OrderBookMessage, OrderBookMessageType

def diff(uid, ts):
    return OrderBookMessage(OrderBookMessageType.DIFF, {"update_id": uid}, ts)

def snap(uid, ts):
    return OrderBookMessage(OrderBookMessageType.SNAPSHOT, {"update_id": uid}, ts)

# 1. __lt__: a snapshot/diff is less than everything, including itself and older messages.
assert snap(10, 1.0) < diff(9, 0.5)      # passes, expected False (id 10 > 9, older ts)
assert diff(1, 1.0) < diff(1, 1.0)       # passes, expected False

# 1b. Consequence: OrderBook.restore_from_snapshot_and_diffs uses bisect_right(diffs, snapshot).
#     Since diff < snapshot is always True... and snapshot < diff is also True, the
#     bisect result is 0, so diffs with update_id <= snapshot.update_id are replayed.

# 2. __eq__: for non-trade messages the trade_id fall-through (-1 == -1) makes
#    DIFFs with different update_id equal.
assert diff(1, 1.0) == diff(2, 1.0)      # passes, expected False

# 3. __hash__: hash() takes one argument.
hash(diff(1, 1.0))                       # TypeError: hash() takes exactly one argument (3 given)
```

Suggested fix: move `or self.has_update_id` inside the equal-timestamp branch of `__lt__`,
guard the `trade_id` branch of `__eq__` with `not self.has_update_id`, and use
`hash((self.type, self.update_id, self.trade_id))`.
