from __future__ import annotations

from pathlib import Path
from typing import Iterable

import pandas as pd
import yfinance as yf


MARKET_TICKERS = ("TQQQ", "SOXL")
MARKET_COLUMNS = (
    "Adj Close",
    "Capital Gains",
    "Close",
    "Dividends",
    "High",
    "Low",
    "Open",
    "Stock Splits",
    "Volume",
)


def _download_ticker(ticker: str) -> pd.DataFrame:
    data = yf.download(
        ticker,
        period="max",
        interval="1d",
        auto_adjust=False,
        actions=True,
        progress=False,
        multi_level_index=False,
    )
    if data.empty:
        raise RuntimeError(f"{ticker} 데이터를 내려받지 못했습니다.")

    if isinstance(data.columns, pd.MultiIndex):
        data.columns = data.columns.get_level_values(0)

    data = data.copy()
    for column in MARKET_COLUMNS:
        if column not in data.columns:
            if column in ("Capital Gains", "Dividends", "Stock Splits"):
                data[column] = 0.0
            else:
                raise ValueError(f"{ticker} 데이터에 {column} 열이 없습니다.")

    data = data.loc[:, list(MARKET_COLUMNS)]
    data.index = pd.to_datetime(data.index).tz_localize(None)
    data.index.name = "Date"
    return data.sort_index().loc[lambda frame: ~frame.index.duplicated(keep="last")]


def download_market_data(
    output_directory: str | Path,
    tickers: Iterable[str] = MARKET_TICKERS,
) -> list[Path]:
    """Download daily market data and replace the external CSV files."""
    output_directory = Path(output_directory)
    normalized_tickers = tuple(ticker.upper() for ticker in tickers)

    # Finish every network request before replacing an existing local file.
    downloaded = {
        ticker: _download_ticker(ticker)
        for ticker in normalized_tickers
    }

    output_directory.mkdir(parents=True, exist_ok=True)
    temporary_paths: list[Path] = []
    output_paths: list[Path] = []
    try:
        for ticker, data in downloaded.items():
            output_path = output_directory / f"{ticker}_daily.csv"
            temporary_path = output_directory / f".{ticker}_daily.csv.tmp"
            data.to_csv(temporary_path, encoding="utf-8-sig", date_format="%Y-%m-%d")
            temporary_paths.append(temporary_path)
            output_paths.append(output_path)

        for temporary_path, output_path in zip(temporary_paths, output_paths):
            temporary_path.replace(output_path)
    finally:
        for temporary_path in temporary_paths:
            temporary_path.unlink(missing_ok=True)

    return output_paths


if __name__ == "__main__":
    paths = download_market_data(Path(__file__).resolve().parent / "market_data")
    for path in paths:
        print(path)
