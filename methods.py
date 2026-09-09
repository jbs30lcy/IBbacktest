from dataclasses import replace
from typing import Any, Dict, List

from models import CompoundMode, Constants, Prices, State, Strategy, TEffect, TradeMethod


Order = Dict[str, Any]

e_half = TEffect(increment=0.5)
e_1 = TEffect(increment=1)
e_x75 = TEffect(multiplier=0.75)
e_x25 = TEffect(multiplier=0.25)
e_zero = TEffect(multiplier=0)

c_no = CompoundMode(0, True)
c_half_realtime = CompoundMode(0.5, True)
c_half_round = CompoundMode(0.5, False)
c_full_realtime = CompoundMode(1, True)
c_full_round = CompoundMode(1, False)


def create_order(
    method: str,
    order_type: str,
    amount: float | None = None,
    quantity: int | None = None,
    price: float | None = None,
    t_effect: TEffect | None = None,
) -> Order:
    if amount is None and quantity is None:
        raise ValueError("amount 또는 quantity 중 하나를 정해야 합니다.")
    if amount is not None and quantity is not None:
        raise ValueError("amount 또는 quantity 중 하나만 정해야 합니다.")

    order: Order = {
        "method": method,
        "type": order_type,
        "by": "amount" if quantity is None else "quantity",
        "value": amount if quantity is None else quantity,
    }
    if price is not None:
        if price <= 0:
            raise ValueError("price는 0보다 커야 합니다.")
        order["price"] = price
    if t_effect is not None:
        order["t_effect"] = t_effect
    return order


def LOCbuy(
    price: float,
    amount: float | None = None,
    quantity: int | None = None,
    t_effect: TEffect | None = None,
) -> Order:
    return create_order("LOC", "buy", amount, quantity, price, t_effect)


def LOCsell(
    price: float,
    amount: float | None = None,
    quantity: int | None = None,
    t_effect: TEffect | None = None,
) -> Order:
    return create_order("LOC", "sell", amount, quantity, price, t_effect)


def LObuy(
    price: float,
    amount: float | None = None,
    quantity: int | None = None,
    t_effect: TEffect | None = None,
) -> Order:
    return create_order("LO", "buy", amount, quantity, price, t_effect)


def LOsell(
    price: float,
    amount: float | None = None,
    quantity: int | None = None,
    t_effect: TEffect | None = None,
) -> Order:
    return create_order("LO", "sell", amount, quantity, price, t_effect)


def MOObuy(
    amount: float | None = None,
    quantity: int | None = None,
    t_effect: TEffect | None = None,
) -> Order:
    return create_order("MOO", "buy", amount, quantity, t_effect=t_effect)


def MOCsell(
    amount: float | None = None,
    quantity: int | None = None,
    t_effect: TEffect | None = None,
) -> Order:
    return create_order("MOC", "sell", amount, quantity, t_effect=t_effect)


def divide_unit(a: float, b: float, unit: int) -> int:
    return int(a // (b * unit)) * unit


def star_price(state: State, constants: Constants) -> float:
    star = (2 * constants.star_reference / constants.division_count) * (constants.division_count / 2 - state.t)
    star = max(star, -constants.star_reference)
    return state.average_price * (1 + star * 0.01)


def prepare_fixed_amount(state: State, constants: Constants) -> None:
    state.buy_amount = state.capital / constants.division_count


def prepare_IB2_2(state: State, constants: Constants) -> None:
    if state.mode == "normal" or state.buy_amount <= 0:
        prepare_fixed_amount(state, constants)


def prepare_IB4(state: State, constants: Constants) -> None:
    if state.mode == "alternate":
        state.buy_amount = state.cash / 4
    else:
        remaining_turns = constants.division_count - state.t
        if remaining_turns == 0:
            raise RuntimeError("이게 0이면 alternate여야 하는데 이상하당")
        state.buy_amount = state.cash / remaining_turns

def create_orders_IB1(
    state: State,
    constants: Constants,
    prices: Prices,
) -> List[Order]:
    amount = state.buy_amount
    if state.quantity > 0 and state.cash < amount:
        return [MOCsell(quantity=state.quantity, t_effect=e_zero)]

    if state.t == 0:
        return [MOObuy(amount=amount, t_effect=e_1)]

    average_price = state.average_price
    return [
        LObuy(average_price, amount=amount / 2, t_effect=e_half),
        LOCbuy(prices.open * 1.1, amount=amount / 2, t_effect=e_half),
        LOsell(
            average_price * (1 + constants.sell_reference * 0.01),
            quantity=state.quantity,
            t_effect=e_zero,
        ),
    ]


def create_orders_alternate_IB2_2(
    state: State,
    constants: Constants,
    prices: Prices,
) -> List[Order]:
    ad_count = constants.division_count // 4
    quarter_quantity = divide_unit(state.quantity, 4, state.buy_unit)
    rest_quantity = state.quantity - quarter_quantity

    if state.alter_t > ad_count - 1:
        return [MOCsell(quantity=quarter_quantity, t_effect=e_x75)]

    loc_price = state.average_price * (1 - constants.star_reference * 0.01)
    return [
        LOCbuy(loc_price - 0.01, amount=state.buy_amount, t_effect=e_1),
        LOCsell(loc_price, quantity=quarter_quantity, t_effect=e_x75),
        LOsell(
            state.average_price * (1 + constants.sell_reference * 0.01),
            quantity=rest_quantity,
            t_effect=e_x25,
        ),
    ]


def create_orders_IB2_2(
    state: State,
    constants: Constants,
    prices: Prices,
) -> List[Order]:
    if state.mode == "alternate":
        return create_orders_alternate_IB2_2(state, constants, prices)

    amount = state.buy_amount
    if state.t == 0:
        return [MOObuy(amount=amount, t_effect=e_1)]

    star = star_price(state, constants)
    if state.t < constants.division_count / 2:
        orders = [
            LOCbuy(state.average_price, amount=amount / 2, t_effect=e_half),
            LOCbuy(star - 0.01, amount=amount / 2, t_effect=e_half),
        ]
    else:
        orders = [LOCbuy(star - 0.01, amount=amount, t_effect=e_1)]

    loc_sell_quantity = divide_unit(state.quantity, 4, state.buy_unit)
    orders.extend([
        LOCsell(star, quantity=loc_sell_quantity, t_effect=e_x75),
        LOsell(
            state.average_price * (1 + constants.sell_reference * 0.01),
            quantity=state.quantity - loc_sell_quantity,
            t_effect=e_x25,
        ),
    ])
    return orders


def create_orders_alternate_IB3(
    state: State,
    constants: Constants,
    prices: Prices,
) -> List[Order]:
    max_extra_buys = constants.division_count // 4
    quarter_quantity = divide_unit(state.quantity, 4, state.buy_unit)
    rest_quantity = state.quantity - quarter_quantity
    target_price = state.average_price * (1 + constants.sell_reference * 0.01)

    if state.alter_t >= max_extra_buys or state.cash < state.buy_amount:
        return [
            MOCsell(quantity=quarter_quantity, t_effect=e_x75),
            LOsell(target_price, quantity=rest_quantity, t_effect=e_x25),
        ]

    star = star_price(state, constants)
    buy_price = star - 0.01
    return [
        LOCbuy(buy_price, amount=state.buy_amount, t_effect=e_1),
        LOCsell(star, quantity=quarter_quantity, t_effect=e_x75),
        LOsell(target_price, quantity=rest_quantity, t_effect=e_x25),
    ]


def create_orders_IB3(
    state: State,
    constants: Constants,
    prices: Prices,
) -> List[Order]:
    if state.mode == "alternate":
        return create_orders_alternate_IB3(state, constants, prices)

    amount = state.buy_amount
    if state.t == 0:
        return [MOObuy(amount=amount, t_effect=e_1)]

    star = star_price(state, constants)
    if state.t < constants.division_count / 2:
        orders = [
            LOCbuy(state.average_price, amount=amount / 2, t_effect=e_half),
            LOCbuy(star - 0.01, amount=amount / 2, t_effect=e_half),
        ]
    else:
        orders = [LOCbuy(star - 0.01, amount=amount, t_effect=e_1)]

    quarter_quantity = divide_unit(state.quantity, 4, state.buy_unit)
    orders.extend([
        LOCsell(star, quantity=quarter_quantity, t_effect=e_x75),
        LOsell(
            state.average_price * (1 + constants.sell_reference * 0.01),
            quantity=state.quantity - quarter_quantity,
            t_effect=e_x25,
        ),
    ])
    return orders


def create_orders_alternate_IB4(
    state: State,
    constants: Constants,
    prices: Prices,
) -> List[Order]:
    sell_divisor = constants.division_count // 2
    sell_quantity = divide_unit(state.quantity, sell_divisor, state.buy_unit)
    e_sell = TEffect(multiplier=1 - 2 / constants.division_count)
    e_buy = TEffect(
        multiplier=0.75,
        increment=constants.division_count * 0.25,
    )

    if state.alter_t == 0:
        return [MOCsell(quantity=sell_quantity, t_effect=e_sell)] if sell_quantity > 0 else []

    star = prices.previous_five_close_average
    if star is None:
        raise ValueError("IB4 alternate mode requires five previous closing prices.")

    if star > state.buy_amount:
        return [MOCsell(quantity=sell_quantity, t_effect=e_sell)] if sell_quantity > 0 else []

    orders: List[Order] = []
    if state.buy_amount > 0:
        orders.append(LOCbuy(star - 0.01, amount=state.buy_amount, t_effect=e_buy))
    if sell_quantity > 0:
        orders.append(LOCsell(star, quantity=sell_quantity, t_effect=e_sell))
    return orders


def create_orders_IB4(
    state: State,
    constants: Constants,
    prices: Prices,
) -> List[Order]:
    if state.mode == "alternate":
        return create_orders_alternate_IB4(state, constants, prices)

    amount = state.buy_amount
    if state.t == 0:
        reference_price = prices.previous_close or prices.open
        return [LOCbuy(reference_price * 1.15, amount=amount, t_effect=e_1)]

    star = star_price(state, constants)
    if state.t < constants.division_count / 2:
        orders = [
            LOCbuy(state.average_price, amount=amount / 2, t_effect=e_half),
            LOCbuy(star - 0.01, amount=amount / 2, t_effect=e_half),
        ]
    else:
        orders = [
            LOCbuy(star - 0.01, amount=amount, t_effect=e_1),
        ]

    quarter_quantity = divide_unit(state.quantity, 4, state.buy_unit)
    orders.extend([
        LOCsell(star, quantity=quarter_quantity, t_effect=e_x75),
        LOsell(
            state.average_price * (1 + constants.sell_reference * 0.01),
            quantity = state.quantity - quarter_quantity,
            t_effect=e_x25,
        ),
    ])
    return orders

def create_orders_IB4quartersell(
    state: State,
    constants: Constants,
    prices: Prices,
) -> List[Order]:
    if state.mode == "alternate":
        quarter_quantity = divide_unit(state.quantity, 4, state.buy_unit)
        return [MOCsell(quantity=quarter_quantity, t_effect=e_x75)]

    amount = state.buy_amount
    if state.t == 0:
        reference_price = prices.previous_close or prices.open
        return [LOCbuy(reference_price * 1.15, amount=amount, t_effect=e_1)]

    star = star_price(state, constants)
    if state.t < constants.division_count / 2:
        orders = [
            LOCbuy(state.average_price, amount=amount / 2, t_effect=e_half),
            LOCbuy(star - 0.01, amount=amount / 2, t_effect=e_half),
        ]
    else:
        orders = [
            LOCbuy(star - 0.01, amount=amount, t_effect=e_1),
        ]

    quarter_quantity = divide_unit(state.quantity, 4, state.buy_unit)
    orders.extend([
        LOCsell(star, quantity=quarter_quantity, t_effect=e_x75),
        LOsell(
            state.average_price * (1 + constants.sell_reference * 0.01),
            quantity = state.quantity - quarter_quantity,
            t_effect=e_x25,
        ),
    ])
    return orders


def create_orders_IB4entiresell(
    state: State,
    constants: Constants,
    prices: Prices,
) -> List[Order]:
    if state.mode == "alternate":
        return [MOCsell(quantity=state.quantity, t_effect=e_zero)]
    return create_orders_IB4(state, constants, prices)


def create_orders_IB4_WeakHalt(
    state: State,
    constants: Constants,
    prices: Prices,
) -> List[Order]:
    """In alternate mode, wait for recovery to the star-reference price."""
    if state.mode == "alternate":
        recovery_price = state.average_price * (1 - constants.star_reference * 0.01)
        return [LOsell(recovery_price, quantity=state.quantity, t_effect=e_zero)]
    return create_orders_IB4(state, constants, prices)


def create_orders_IB4_OHalt(
    state: State,
    constants: Constants,
    prices: Prices,
) -> List[Order]:
    """In alternate mode, wait until the position can be sold at break-even."""
    if state.mode == "alternate":
        return [LOsell(state.average_price, quantity=state.quantity, t_effect=e_zero)]
    return create_orders_IB4(state, constants, prices)


def create_orders_IB4_StrongHalt(
    state: State,
    constants: Constants,
    prices: Prices,
) -> List[Order]:
    """In alternate mode, wait for the standard IB4 profit target."""
    if state.mode == "alternate":
        target_price = state.average_price * (1 + constants.sell_reference * 0.01)
        return [LOsell(target_price, quantity=state.quantity, t_effect=e_zero)]
    return create_orders_IB4(state, constants, prices)


def calculate_compound_profit(
    state: State,
    realized_profit: float,
    mode: CompoundMode,
) -> tuple[float, float]:
    state.realized_profit += realized_profit
    new_peak = max(state.peak_profit, state.realized_profit)
    compound_profit = (new_peak - state.peak_profit) * mode.ratio
    saved_profit = realized_profit - compound_profit

    state.peak_profit = new_peak
    return compound_profit, saved_profit

def apply_profit(
    state: State,
    realized_profit: float,
    constants: Constants,
) -> None:
    compound_profit, saved_profit = calculate_compound_profit(
        state,
        realized_profit,
        constants.compound,
    )
    state.capital += compound_profit
    state.buy_amount = state.capital / constants.division_count
    state.profit += saved_profit
    state.cash -= saved_profit


def restart(state: State, constants: Constants) -> None:
    if not constants.compound.is_realtime:
        apply_profit(
            state,
            state.pending_profit,
            constants,
        )
        state.pending_profit = 0

    state.profit += state.cash - state.capital
    state.cash = state.capital
    state.average_price = 0
    state.t = 0
    state.mode = "normal"
    state.alter_t = 0


def settle_IB1(
    state: State,
    executed: list[Order],
    constants: Constants,
    prices: Prices | None = None,
) -> None:
    for order in executed:
        if order["type"] != "sell":
            continue
        if constants.compound.is_realtime:
            apply_profit(
                state,
                order["realized_profit"],
                constants,
            )
        else:
            state.pending_profit += order["realized_profit"]

    if state.quantity == 0:
        restart(state, constants)
        return

    for order in executed:
        if order["type"] != "buy":
            continue
        state.t += 1 if order["method"] == "MOO" else 0.5


def settle_IB1_IB2_2(
    state: State,
    executed: list[Order],
    constants: Constants,
    prices: Prices | None = None,
) -> None:
    for order in executed:
        if order["type"] != "sell":
            continue
        if constants.compound.is_realtime:
            apply_profit(
                state,
                order["realized_profit"],
                constants,
            )
        else:
            state.pending_profit += order["realized_profit"]

    if state.quantity == 0:
        restart(state, constants)
        return

    if state.mode == "alternate":
        for order in executed:
            method_type = order["method"] + order["type"]
            if method_type == "MOCsell":
                state.alter_t = 0
                if order["actual_price"] >= state.average_price * (1 - constants.star_reference * 0.01):
                    state.mode = "normal"
                    state.buy_amount = 0
                else:
                    state.buy_amount = order["actual_price"] * order["actual_quantity"] / (constants.division_count // 4)
            elif method_type == "LOCbuy":
                state.alter_t += 1
            elif method_type in ("LOCsell", "LOsell"):
                state.alter_t = 0
                state.mode = "normal"
                state.buy_amount = 0

    if state.mode == "normal":
        state.t = state.average_price * state.quantity / (state.capital / constants.division_count)
        if state.t > constants.division_count - 1:
            state.mode = "alternate"
            state.alter_t = constants.division_count // 4


def settle_IB3(
    state: State,
    executed: list[Order],
    constants: Constants,
    prices: Prices | None = None,
) -> None:
    for order in executed:
        if order["type"] != "sell":
            continue
        if constants.compound.is_realtime:
            apply_profit(
                state,
                order["realized_profit"],
                constants,
            )
        else:
            state.pending_profit += order["realized_profit"]

    if state.quantity == 0:
        restart(state, constants)
        return

    if state.mode == "alternate":
        for order in executed:
            method_type = order["method"] + order["type"]
            if method_type == "MOCsell":
                state.alter_t = 0
                if order["actual_price"] >= state.average_price * (1 - constants.star_reference * 0.01):
                    state.mode = "normal"
                else:
                    target_cash = (constants.division_count // 4) * state.buy_amount
                    state.profit += state.cash - target_cash
                    state.cash = target_cash
            elif method_type == "LOCbuy":
                state.alter_t += 1
            elif method_type in ("LOCsell", "LOsell"):
                state.mode = "normal"
                state.alter_t = 0

    state.t = state.average_price * state.quantity / state.buy_amount
    if state.mode == "normal" and state.t > constants.division_count - 1:
        state.mode = "alternate"
        state.alter_t = constants.division_count // 4


def apply_sell_profits_IB4(
    state: State,
    executed: list[Order],
    constants: Constants,
) -> None:
    for order in executed:
        if order["type"] != "sell":
            continue
        if constants.compound.is_realtime:
            apply_profit(
                state,
                order["realized_profit"],
                constants,
            )
        else:
            state.pending_profit += order["realized_profit"]


def apply_t_effect(state: State, order: Order) -> None:
    effect = order.get("t_effect")
    if effect is None:
        raise ValueError(
            "settle_IB4를 사용하려면 주문에 t_effect를 지정해야 합니다."
        )
    state.t = state.t * effect.multiplier + effect.increment


def settle_normal_IB4(
    state: State,
    executed: list[Order],
    constants: Constants,
) -> None:
    for order in executed:
        if order["type"] == "sell":
            apply_t_effect(state, order)

    for order in executed:
        if order["type"] == "buy":
            apply_t_effect(state, order)

    apply_sell_profits_IB4(state, executed, constants)

    if state.quantity == 0:
        restart(state, constants)
        return

    if state.t > constants.division_count - 1:
        state.mode = "alternate"
        state.alter_t = 0


def settle_alternate_IB4(
    state: State,
    executed: list[Order],
    constants: Constants,
    prices: Prices,
) -> None:
    for order in executed:
        apply_t_effect(state, order)

    apply_sell_profits_IB4(state, executed, constants)

    if state.quantity == 0:
        restart(state, constants)
        return

    state.alter_t += 1
    recovery_price = state.average_price * (
        1 - constants.star_reference * 0.01
    )
    if prices.close > recovery_price:
        state.mode = "normal"
        state.alter_t = 0


def settle_alternate_IB4quartersell(
    state: State,
    executed: list[Order],
    constants: Constants,
) -> None:
    for order in executed:
        apply_t_effect(state, order)

    apply_sell_profits_IB4(state, executed, constants)

    if state.quantity == 0:
        restart(state, constants)
        return

    state.mode = "normal"
    state.alter_t = 0


def settle_IB4(
    state: State,
    executed: list[Order],
    constants: Constants,
    prices: Prices | None = None,
) -> None:
    if state.mode == "normal":
        settle_normal_IB4(state, executed, constants)
        return

    if state.mode == "alternate":
        settle_alternate_IB4(state, executed, constants, prices)
        return

    raise ValueError(f"Unsupported IB4 mode: {state.mode}")


def settle_IB4quartersell(
    state: State,
    executed: list[Order],
    constants: Constants,
    prices: Prices | None = None,
) -> None:
    if state.mode == "normal":
        settle_normal_IB4(state, executed, constants)
        return

    if state.mode == "alternate":
        settle_alternate_IB4quartersell(state, executed, constants)
        return

    raise ValueError(f"Unsupported IB4 quarter-sell mode: {state.mode}")


def settle_IB4entiresell(
    state: State,
    executed: list[Order],
    constants: Constants,
    prices: Prices | None = None,
) -> None:
    if state.mode == "normal":
        settle_normal_IB4(state, executed, constants)
        return

    if state.mode == "alternate":
        settle_alternate_IB4quartersell(state, executed, constants)
        return

    raise ValueError(f"Unsupported IB4 entire-sell mode: {state.mode}")


def settle_alternate_IB4_halt(
    state: State,
    executed: list[Order],
    constants: Constants,
) -> None:
    """Settle a halt strategy without leaving alternate mode before its LO sells."""
    for order in executed:
        apply_t_effect(state, order)

    apply_sell_profits_IB4(state, executed, constants)

    if state.quantity == 0:
        restart(state, constants)


def settle_IB4_halt(
    state: State,
    executed: list[Order],
    constants: Constants,
    prices: Prices | None = None,
) -> None:
    if state.mode == "normal":
        settle_normal_IB4(state, executed, constants)
        return

    if state.mode == "alternate":
        settle_alternate_IB4_halt(state, executed, constants)
        return

    raise ValueError(f"Unsupported IB4 halt mode: {state.mode}")


def settle_IB4_intervalx2(
    state: State,
    executed: list[Order],
    constants: Constants,
    prices: Prices | None = None,
) -> None:
    """Apply IB4 settlement and slow the trading interval after alternate recovery."""
    was_alternate = state.mode == "alternate"
    restart_required = state.quantity == 0

    settle_IB4(state, executed, constants, prices)

    if restart_required:
        state.interval = 1
    elif was_alternate and state.mode == "normal":
        state.interval = min(state.interval * 2, 8)


def settle_IB4_qsIntx2(
    state: State,
    executed: list[Order],
    constants: Constants,
    prices: Prices | None = None,
) -> None:
    """Apply QuarterSell settlement with the Interval x2 timing rule."""
    was_alternate = state.mode == "alternate"
    restart_required = state.quantity == 0

    settle_IB4quartersell(state, executed, constants, prices)

    if restart_required:
        state.interval = 1
    elif was_alternate and state.mode == "normal":
        state.interval = min(state.interval * 2, 8)


def settle_IB4_esIntx2(
    state: State,
    executed: list[Order],
    constants: Constants,
    prices: Prices | None = None,
) -> None:
    """Apply EntireSell settlement and slow the next cycle after exhaustion."""
    was_alternate = state.mode == "alternate"

    settle_IB4entiresell(state, executed, constants, prices)

    if was_alternate:
        state.interval = min(state.interval * 2, 8)
    elif state.quantity == 0:
        state.interval = 1


def get_default_constants(product: str, method: TradeMethod) -> Constants:
    product_key = product.upper()
    try:
        defaults = DEFAULTS_BY_PRODUCT[product_key][method.key]
    except KeyError:
        raise ValueError(
            f"No defaults registered for product={product_key!r}, "
            f"strategy={method.key!r}. Pass constants explicitly."
        ) from None
    return replace(defaults)

IB1 = Strategy(
    key="IB1",
    name="V1",
    description="최초의 무한매수법",
    prepare=prepare_fixed_amount,
    create_orders=create_orders_IB1,
    settle=settle_IB1,
)

IB2_2 = Strategy(
    key="IB2_2",
    name="V2.2",
    description="별지점 매수 + 쿼터손절 매도",
    prepare=prepare_IB2_2,
    create_orders=create_orders_IB2_2,
    settle=settle_IB1_IB2_2,
)

IB3 = Strategy(
    key="IB3",
    name="V3",
    description="V2.2에서 자잘하게 수정됨, 반복리 기반",
    prepare=prepare_fixed_amount,
    create_orders=create_orders_IB3,
    settle=settle_IB3,
)

IB4 = Strategy(
    key="IB4",
    name="V4",
    description="별지점 일반모드 + 리버스모드",
    prepare=prepare_IB4,
    create_orders=create_orders_IB4,
    settle=settle_IB4,
)

IB4quartersell = Strategy(
    key="IB4quartersell",
    name="V4 QuarterSell",
    description="리버스 모드 대신 쿼터매도만",
    prepare=prepare_IB4,
    create_orders=create_orders_IB4quartersell,
    settle=settle_IB4quartersell,
)

IB4entiresell = Strategy(
    key="IB4entiresell",
    name="V4 EntireSell",
    description="리버스 모드 대신 전량매도",
    prepare=prepare_IB4,
    create_orders=create_orders_IB4entiresell,
    settle=settle_IB4entiresell,
)

IB4_WeakHalt = Strategy(
    key="IB4_WeakHalt",
    name="V4 Weak Halt",
    description="소진 시 별 지점 회복가까지 기다리기",
    prepare=prepare_IB4,
    create_orders=create_orders_IB4_WeakHalt,
    settle=settle_IB4,
)

IB4_OHalt = Strategy(
    key="IB4_OHalt",
    name="V4 O Halt",
    description="소진 시 평단가까지 기다리기",
    prepare=prepare_IB4,
    create_orders=create_orders_IB4_OHalt,
    settle=settle_IB4_halt,
)

IB4_StrongHalt = Strategy(
    key="IB4_StrongHalt",
    name="V4 Strong Halt",
    description="소진시 지정가 매도가까지 기다리기",
    prepare=prepare_IB4,
    create_orders=create_orders_IB4_StrongHalt,
    settle=settle_IB4_halt,
)

IB4_intervalx2 = Strategy(
    key="IB4_intervalx2",
    name="V4 Interval x2",
    description="하락장 지속 시 거래 간격을 2배",
    prepare=prepare_IB4,
    create_orders=create_orders_IB4,
    settle=settle_IB4_intervalx2,
)

IB4_qsIntx2 = Strategy(
    key="IB4_qsIntx2",
    name="V4 QSInt x2",
    description="QuarterSell + intervalx2",
    prepare=prepare_IB4,
    create_orders=create_orders_IB4quartersell,
    settle=settle_IB4_qsIntx2,
)

IB4_esIntx2 = Strategy(
    key="IB4_esIntx2",
    name="V4 ESInt x2",
    description="EntireSell + intervalx2",
    prepare=prepare_IB4,
    create_orders=create_orders_IB4entiresell,
    settle=settle_IB4_esIntx2,
)

DEFAULTS_BY_PRODUCT: dict[str, dict[str, Constants]] = {
    "TQQQ": {
        "IB1": Constants(10, 10, 40, c_no),
        "IB2_2": Constants(10, 10, 40, c_no),
        "IB3": Constants(15, 15, 20, c_half_realtime),
        "IB4": Constants(15, 15, 20, c_half_realtime),
        "IB4quartersell": Constants(15, 15, 20, c_half_realtime),
        "IB4entiresell": Constants(15, 15, 20, c_half_realtime),
        "IB4_WeakHalt": Constants(15, 15, 20, c_half_realtime),
        "IB4_OHalt": Constants(15, 15, 20, c_half_realtime),
        "IB4_StrongHalt": Constants(15, 15, 20, c_half_realtime),
        "IB4_intervalx2": Constants(15, 15, 20, c_half_realtime),
        "IB4_qsIntx2": Constants(15, 15, 20, c_half_realtime),
        "IB4_esIntx2": Constants(15, 15, 20, c_half_realtime),
    },
    "SOXL": {
        "IB1": Constants(10, 10, 40, c_no),
        "IB2_2": Constants(10, 10, 40, c_no),
        "IB3": Constants(20, 20, 20, c_half_realtime),
        "IB4": Constants(20, 20, 20, c_half_realtime),
        "IB4quartersell": Constants(20, 20, 20, c_half_realtime),
        "IB4entiresell": Constants(20, 20, 20, c_half_realtime),
        "IB4_WeakHalt": Constants(20, 20, 20, c_half_realtime),
        "IB4_OHalt": Constants(20, 20, 20, c_half_realtime),
        "IB4_StrongHalt": Constants(20, 20, 20, c_half_realtime),
        "IB4_intervalx2": Constants(20, 20, 20, c_half_realtime),
        "IB4_qsIntx2": Constants(20, 20, 20, c_half_realtime),
        "IB4_esIntx2": Constants(20, 20, 20, c_half_realtime),
    },
}
