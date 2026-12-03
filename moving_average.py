"""Configurable moving-average trend filter for MARKET-STATE."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

SUPPORTED_MA_TYPES = ("SMA", "EMA", "WMA", "RMA")
VALID_TIMEFRAMES = ("5m", "15m", "30m", "1h", "4h", "1d")


@dataclass(frozen=True)
class MovingAverageConfig:
    enabled: bool = True
    timeframes: dict[str, bool] = field(default_factory=lambda: {tf: True for tf in VALID_TIMEFRAMES})
    fast_period: int = 50
    slow_period: int = 200
    fast_type: str = "SMA"
    slow_type: str = "SMA"
    close_column: str = "Close"
    ema_rma_warmup_multiplier: int = 3

    def __post_init__(self):
        if not isinstance(self.enabled, bool):
            raise ValueError("moving_average.enabled must be true or false")
        if not isinstance(self.timeframes, dict):
            raise ValueError("moving_average.timeframes must be an object")
        unknown = set(self.timeframes) - set(VALID_TIMEFRAMES)
        if unknown:
            raise ValueError(f"unknown MA timeframe(s): {', '.join(sorted(unknown))}")
        for timeframe, enabled in self.timeframes.items():
            if not isinstance(enabled, bool):
                raise ValueError(f"timeframes.{timeframe} must be true or false")
        object.__setattr__(
            self, "timeframes",
            {timeframe: self.timeframes.get(timeframe, True) for timeframe in VALID_TIMEFRAMES},
        )
        for name, value, minimum in (
            ("fast_period", self.fast_period, 1),
            ("slow_period", self.slow_period, 2),
            ("ema_rma_warmup_multiplier", self.ema_rma_warmup_multiplier, 1),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
                raise ValueError(f"{name} must be an integer of at least {minimum}")
        if self.fast_period >= self.slow_period:
            raise ValueError("fast_period must be less than slow_period")
        for name in ("fast_type", "slow_type"):
            value = getattr(self, name)
            if not isinstance(value, str) or value.upper() not in SUPPORTED_MA_TYPES:
                raise ValueError(f"{name} must be one of: {', '.join(SUPPORTED_MA_TYPES)}")
            object.__setattr__(self, name, value.upper())
        if not isinstance(self.close_column, str) or not self.close_column:
            raise ValueError("close_column must be a non-empty string")

    @classmethod
    def from_json(cls, path: str | Path) -> "MovingAverageConfig":
        try:
            with Path(path).open(encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"cannot load moving-average configuration: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("moving_average"), dict):
            raise ValueError("configuration must contain a moving_average object")
        try:
            return cls(**data["moving_average"])
        except TypeError as exc:
            raise ValueError(f"invalid moving_average settings: {exc}") from exc

    def enabled_for(self, timeframe: str) -> bool:
        return self.enabled and self.timeframes.get(timeframe, False)


@dataclass(frozen=True)
class MAEvaluation:
    status: str  # READY, WARMING_UP, INVALID, or DISABLED
    direction: str | None = None  # BULLISH, BEARISH, NEUTRAL
    fast_value: float | None = None
    slow_value: float | None = None
    valid_candles: int = 0
    required_candles: int = 0


def _required_history(period: int, ma_type: str, multiplier: int) -> int:
    return period * multiplier if ma_type in ("EMA", "RMA") else period


def calculate_moving_average(values: pd.Series, period: int, ma_type: str) -> float | None:
    """Calculate the latest SMA, EMA, WMA, or Wilder RMA."""
    kind = ma_type.upper()
    if len(values) < period:
        return None
    if kind == "SMA":
        value = values.rolling(period, min_periods=period).mean().iloc[-1]
    elif kind == "EMA":
        value = values.ewm(span=period, adjust=False, min_periods=period).mean().iloc[-1]
    elif kind == "WMA":
        weights = list(range(1, period + 1))
        value = values.rolling(period, min_periods=period).apply(
            lambda window: sum(float(x) * weight for x, weight in zip(window, weights)) / sum(weights),
            raw=True,
        ).iloc[-1]
    elif kind == "RMA":
        value = values.ewm(alpha=1 / period, adjust=False, min_periods=period).mean().iloc[-1]
    else:
        raise ValueError(f"unsupported moving-average type: {ma_type}")
    return None if pd.isna(value) else float(value)


def evaluate_moving_average(candles: pd.DataFrame, config: MovingAverageConfig,
                            timeframe: str) -> MAEvaluation:
    """Evaluate MA trend. Missing/short history is explicitly non-blocking."""
    if not config.enabled_for(timeframe):
        return MAEvaluation("DISABLED")
    if config.close_column not in candles.columns:
        return MAEvaluation("INVALID")
    close = pd.to_numeric(candles[config.close_column], errors="coerce").dropna()
    required = max(
        _required_history(config.fast_period, config.fast_type, config.ema_rma_warmup_multiplier),
        _required_history(config.slow_period, config.slow_type, config.ema_rma_warmup_multiplier),
    )
    if len(close) < required:
        return MAEvaluation("WARMING_UP", valid_candles=len(close), required_candles=required)
    fast = calculate_moving_average(close, config.fast_period, config.fast_type)
    slow = calculate_moving_average(close, config.slow_period, config.slow_type)
    if fast is None or slow is None:
        return MAEvaluation("INVALID", valid_candles=len(close), required_candles=required)
    direction = "BULLISH" if fast > slow else "BEARISH" if fast < slow else "NEUTRAL"
    return MAEvaluation("READY", direction, fast, slow, len(close), required)


def filter_state(state: str, evaluation: MAEvaluation) -> str:
    """Apply MA direction to BUY/SELL; fail open if MA is unavailable."""
    if state not in ("BUY", "SELL") or evaluation.status != "READY":
        return state
    if evaluation.direction == "NEUTRAL":
        return "NEUTRAL"
    if evaluation.direction == "BULLISH" and state == "SELL":
        return "NEUTRAL"
    if evaluation.direction == "BEARISH" and state == "BUY":
        return "NEUTRAL"
    return state
