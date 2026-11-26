from copy import copy
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from engine import trade
from methods import ASTRA_1_TREND_DAYS, get_default_constants
from models import Constants, State, TradeMethod
from report import (
    DEFAULT_GRAPH_TYPES,
    comparison_graph_paths,
    export_comparison_graph,
    export_csv,
)


@dataclass
class BacktestCase:
    name: str
    csv_path: str | Path
    initial_state: State
    methods: list[TradeMethod]
    product: str
    constants: Constants | None = None
    graph_path: str | Path | None = None


def calculate_buy_unit(
    csv_path: str | Path,
    start_date: str | int | None = None,
) -> int:
    data = pd.read_csv(csv_path, parse_dates=["Date"])
    start = data["Date"].min() if start_date is None else pd.to_datetime(str(start_date))
    splits = data.loc[data["Date"] >= start, "Stock Splits"].replace(0, 1)
    return int(round(splits.prod()))


def load_market_data(csv_path: str | Path, *, adjust_prices: bool = False) -> pd.DataFrame:
    data = pd.read_csv(csv_path, parse_dates=["Date"])
    if adjust_prices:
        adjustment = data["Adj Close"] / data["Close"]
        ohlc = ["Open", "High", "Low", "Close"]
        data[ohlc] = data[ohlc].mul(adjustment, axis=0)
    previous_close = data["Close"].shift(1)
    data["_Previous Close"] = previous_close
    data["_Previous 5 Close Average"] = previous_close.rolling(5).mean()
    data["_20 Close Average Before Previous"] = previous_close.shift(1).rolling(20).mean()
    data["_Previous Astra Close Average"] = previous_close.rolling(ASTRA_1_TREND_DAYS).mean()
    return data


def _run_method_backtest(
    csv_path: str | Path,
    initial_state: State,
    method: TradeMethod,
    product: str,
    constants: Constants | None = None,
    start_date: str | int | None = None,
    end_date: str | int | None = None,
    output_csv_path: str | Path | None = None,
) -> tuple[State, pd.DataFrame]:
    if constants is None:
        constants = get_default_constants(product, method)
    else:
        constants = copy(constants)

    data = load_market_data(csv_path, adjust_prices=method.adjust_prices)

    first_date = data["Date"].min()
    last_date = data["Date"].max()
    start = first_date if start_date is None else pd.to_datetime(str(start_date))
    end = last_date if end_date is None else pd.to_datetime(str(end_date))

    if start > end:
        raise ValueError("시작 날짜는 끝 날짜보다 늦을 수 없습니다.")

    selected_data = data[(data["Date"] >= start) & (data["Date"] <= end)].reset_index(drop=True)
    if selected_data.empty:
        raise ValueError("지정한 기간에 거래 데이터가 없습니다.")

    state = copy(initial_state)
    state.buy_unit = calculate_buy_unit(csv_path, selected_data.iloc[0]["Date"])
    records = []

    for row in range(len(selected_data)):
        if state.wait_t >= state.interval - 1:
            state = trade(state, constants, selected_data, row, method)
            state.wait_t = 0
        else:
            state.wait_t += 1
        csv_row = selected_data.iloc[row]
        position_value = state.quantity * csv_row["Close"]
        records.append({
            "Date": csv_row["Date"],
            "Close": csv_row["Close"],
            "Profit": state.profit,
            "Capital": state.capital,
            "Cash": state.cash,
            "Quantity": state.quantity,
            "Average Price": state.average_price,
            "T": state.t,
            "Buy Unit": state.buy_unit,
            "Mode": state.mode,
            "Position Value": position_value,
            "Actual Cash": state.actual_cash,
            "Total Value": state.actual_cash + position_value,
        })

    result = pd.DataFrame(records)
    peak_value = result["Total Value"].cummax()
    result["Drawdown"] = (peak_value - result["Total Value"]).clip(lower=0)
    result["Drawdown Ratio (%)"] = (
        result["Drawdown"]
        .div(peak_value.where(peak_value != 0))
        .mul(100)
        .fillna(0)
        .clip(lower=0)
    )
    # Keep the requested period and principal with the in-memory result so the
    # graph renderer can calculate returns without changing the exported CSV.
    result.attrs.update(
        initial_capital=float(state.initial_capital),
        start_date=start,
        end_date=end,
    )
    if output_csv_path is not None:
        export_csv(result, output_csv_path)
    return state, result


def _run_backtest_case(
    test: BacktestCase,
    start_date: str | int | None = None,
    end_date: str | int | None = None,
    graph_types=DEFAULT_GRAPH_TYPES,
) -> dict[str, tuple[State, pd.DataFrame]]:
    if not test.methods:
        raise ValueError("methods에 하나 이상의 방법을 넣어야 합니다.")

    results: dict[str, tuple[State, pd.DataFrame]] = {}
    for method in test.methods:
        base_name = method.name
        name = base_name
        number = 2
        while name in results:
            name = f"{base_name}_{number}"
            number += 1

        results[name] = _run_method_backtest(
            csv_path=test.csv_path,
            initial_state=test.initial_state,
            method=method,
            product=test.product,
            constants=test.constants,
            start_date=start_date,
            end_date=end_date,
        )

    if test.graph_path is not None:
        comparison_results = {
            name: (result, None) for name, (_, result) in results.items()
        }
        for graph_type, graph_path in comparison_graph_paths(
            test.graph_path,
            graph_types,
        ):
            export_comparison_graph(comparison_results, graph_path, graph_type)
    return results


def run_backtest(
    tests: list[BacktestCase],
    start_date: str | int | None = None,
    end_date: str | int | None = None,
    graph_types=DEFAULT_GRAPH_TYPES,
) -> dict[str, dict[str, tuple[State, pd.DataFrame]]]:
    if not tests:
        raise ValueError("tests에 하나 이상의 백테스트를 넣어야 합니다.")

    results: dict[str, dict[str, tuple[State, pd.DataFrame]]] = {}
    for test in tests:
        if test.name in results:
            raise ValueError(f"백테스트 이름이 중복되었습니다: {test.name!r}")
        results[test.name] = _run_backtest_case(
            test,
            start_date=start_date,
            end_date=end_date,
            graph_types=graph_types,
        )
    return results
