from copy import copy
from math import isclose

import pandas as pd

from methods import Order, divide_unit
from models import Constants, Prices, State, TradeMethod


def _buy(state: State, order: Order, trade_price: float) -> tuple[State, bool]:
    if trade_price <= 0:
        return state, False

    price_with_fee = trade_price * (1 + order.get("fee_rate", 0))
    available_cash = state.actual_cash
    if order.get("buy_at_least_one_unit"):
        target = max(state.buy_unit, divide_unit(order["value"], price_with_fee, state.buy_unit))
        affordable = divide_unit(available_cash, price_with_fee, state.buy_unit)
        quantity = min(target, affordable)
    else:
        # The strategy budget can exclude saved gains and exceed cash after losses.
        available_cash = min(state.cash, available_cash)
        if order.get("fractional"):
            quantity = min(order["value"], available_cash) / price_with_fee
        elif order["by"] == "amount":
            quantity = divide_unit(order["value"], price_with_fee, state.buy_unit)
        else:
            quantity = order["value"]

    trade_amount = trade_price * quantity
    cost = trade_amount * (1 + order.get("fee_rate", 0))
    # Fractional orders can spend their entire budget to within floating-point precision.
    if quantity <= 0 or (
        available_cash < cost
        and not (order.get("fractional") and isclose(available_cash, cost))
    ):
        return state, False

    state.average_price = (state.average_price * state.quantity + cost) / (state.quantity + quantity)
    state.quantity += quantity
    state.cash -= trade_amount
    order["actual_quantity"] = quantity
    return state, True


def _sell(state: State, order: Order, trade_price: float) -> tuple[State, bool]:
    if trade_price <= 0:
        return state, False

    if order["by"] == "amount":
        quantity = divide_unit(order["value"], trade_price, state.buy_unit)
    else:
        quantity = order["value"]

    if quantity <= 0 or state.quantity < quantity:
        return state, False

    order["actual_quantity"] = quantity
    order["realized_profit"] = (trade_price - state.average_price) * quantity
    if "cost_basis" in order:
        cost = order["cost_basis"]
        order["realized_profit"] = trade_price * quantity - cost
        if quantity < state.quantity:
            remaining_cost = state.average_price * state.quantity - cost
            state.average_price = remaining_cost / (state.quantity - quantity)
    state.quantity -= quantity
    state.cash += trade_price * quantity
    if state.quantity == 0:
        state.average_price = 0
    return state, True


def fill_order(state: State, order: Order, price: float) -> bool:
    fill = _buy if order["type"] == "buy" else _sell
    _, success = fill(state, order, price)
    if success:
        order["actual_price"] = price
        if "fee_rate" in order:
            fee = price * order["actual_quantity"] * order["fee_rate"]
            state.cash -= fee
            order["fee"] = fee
            if order["type"] == "sell":
                order["realized_profit"] -= fee
    return success


def execute(
    order_list: list[Order],
    state: State,
    prices: Prices,
) -> list[Order]:
    executed_list = []

    for order in order_list:
        if order["method"] == "MOO" and fill_order(state, order, prices.open):
            executed_list.append(order)

    for order in order_list:
        success = False
        if order["method"] == "LO":
            if order["type"] == "buy" and prices.low <= order["price"]:
                actual_price = min(order["price"], prices.open)
                success = fill_order(state, order, actual_price)
            elif order["type"] == "sell" and prices.high >= order["price"]:
                actual_price = max(order["price"], prices.open)
                success = fill_order(state, order, actual_price)
        if success:
            executed_list.append(order)

    for order in order_list:
        success = False
        if order["method"] == "MOC":
            success = fill_order(state, order, prices.close)
        elif order["method"] == "LOC":
            if order["type"] == "buy" and prices.close <= order["price"]:
                success = fill_order(state, order, prices.close)
            elif order["type"] == "sell" and prices.close >= order["price"]:
                success = fill_order(state, order, prices.close)
        if success:
            executed_list.append(order)

    return executed_list


def daily_prices(data: pd.DataFrame, row: int) -> Prices:
    csv_row = data.iloc[row]

    previous_close = csv_row.get("_Previous Close")
    if pd.isna(previous_close):
        previous_close = data.iloc[row - 1]["Close"] if row > 0 else None

    previous_five_close_average = csv_row.get("_Previous 5 Close Average")
    if pd.isna(previous_five_close_average):
        previous_closes = data.iloc[max(0, row - 5):row]["Close"]
        previous_five_close_average = (
            previous_closes.mean() if len(previous_closes) == 5 else None
        )

    twenty_close_average_before_previous = csv_row.get("_20 Close Average Before Previous")
    if pd.isna(twenty_close_average_before_previous):
        reference_closes = data["Close"].iloc[row - 21:row - 1] if row >= 21 else None
        twenty_close_average_before_previous = (
            reference_closes.mean() if reference_closes is not None and reference_closes.count() == 20 else None
        )

    previous_astra_close_average = csv_row.get("_Previous Astra Close Average")
    trading_date = csv_row.get("Date")
    return Prices(
        open=csv_row["Open"],
        high=csv_row["High"],
        low=csv_row["Low"],
        close=csv_row["Close"],
        adj_close=csv_row["Adj Close"],
        previous_close=previous_close,
        previous_five_close_average=previous_five_close_average,
        twenty_close_average_before_previous=twenty_close_average_before_previous,
        previous_astra_close_average=(
            None if pd.isna(previous_astra_close_average) else previous_astra_close_average
        ),
        trading_date=None if pd.isna(trading_date) else pd.Timestamp(trading_date).date(),
    )


def prepare_trade(
    state: State,
    constants: Constants,
    data: pd.DataFrame,
    row: int,
    method: TradeMethod,
) -> tuple[State, Prices, list[Order]]:
    new_state = copy(state)
    split_ratio = data.iloc[row]["Stock Splits"]
    if split_ratio > 0:
        new_state.buy_unit = int(new_state.buy_unit / split_ratio)
    prices = daily_prices(data, row)
    method.prepare(new_state, constants)
    return new_state, prices, method.create_orders(new_state, constants, prices)


def trade(
    state: State,
    constants: Constants,
    data: pd.DataFrame,
    row: int,
    method: TradeMethod,
) -> State:
    new_state, prices, order_list = prepare_trade(state, constants, data, row, method)
    executed_list = execute(order_list, new_state, prices)
    method.settle(new_state, executed_list, constants, prices)
    return new_state
