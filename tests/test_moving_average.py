import json

import pandas as pd
import pytest

from moving_average import (
    MAEvaluation,
    MovingAverageConfig,
    calculate_moving_average,
    evaluate_moving_average,
    filter_state,
)


@pytest.mark.parametrize(
    ("kind", "expected"),
    [("SMA", 3.5), ("EMA", 3.5185185185185186), ("WMA", 11 / 3), ("RMA", 3.125)],
)
def test_supported_moving_average_values(kind, expected):
    assert calculate_moving_average(pd.Series([1.0, 2.0, 3.0, 4.0]), 2, kind) == pytest.approx(expected)


def test_bullish_ma_allows_buy_and_blocks_sell():
    cfg = MovingAverageConfig(fast_period=2, slow_period=4)
    evaluation = evaluate_moving_average(pd.DataFrame({"Close": [1, 2, 3, 4, 5]}), cfg, "5m")
    assert evaluation.status == "READY" and evaluation.direction == "BULLISH"
    assert filter_state("BUY", evaluation) == "BUY"
    assert filter_state("SELL", evaluation) == "NEUTRAL"


def test_bearish_ma_allows_sell_and_blocks_buy():
    cfg = MovingAverageConfig(fast_period=2, slow_period=4)
    evaluation = evaluate_moving_average(pd.DataFrame({"Close": [5, 4, 3, 2, 1]}), cfg, "1h")
    assert evaluation.direction == "BEARISH"
    assert filter_state("SELL", evaluation) == "SELL"
    assert filter_state("BUY", evaluation) == "NEUTRAL"


def test_equal_averages_block_both_directions():
    cfg = MovingAverageConfig(fast_period=2, slow_period=4)
    evaluation = evaluate_moving_average(pd.DataFrame({"Close": [10, 10, 10, 10]}), cfg, "4h")
    assert evaluation.direction == "NEUTRAL"
    assert filter_state("BUY", evaluation) == "NEUTRAL"
    assert filter_state("SELL", evaluation) == "NEUTRAL"


def test_insufficient_history_fails_open_and_reports_warmup():
    cfg = MovingAverageConfig(fast_period=2, slow_period=4)
    evaluation = evaluate_moving_average(pd.DataFrame({"Close": [1, 2, 3]}), cfg, "5m")
    assert evaluation.status == "WARMING_UP"
    assert evaluation.valid_candles == 3 and evaluation.required_candles == 4
    assert filter_state("BUY", evaluation) == "BUY"
    assert filter_state("SELL", evaluation) == "SELL"


def test_ema_rma_use_configurable_longer_warmup():
    cfg = MovingAverageConfig(fast_period=2, slow_period=4, fast_type="EMA", slow_type="RMA",
                              ema_rma_warmup_multiplier=3)
    evaluation = evaluate_moving_average(pd.DataFrame({"Close": range(11)}), cfg, "5m")
    assert evaluation.status == "WARMING_UP"
    assert evaluation.required_candles == 12


def test_disabled_timeframe_bypasses_ma():
    cfg = MovingAverageConfig(fast_period=2, slow_period=4,
                              timeframes={"5m": False, "1h": True})
    evaluation = evaluate_moving_average(pd.DataFrame({"Close": [5, 4, 3, 2, 1]}), cfg, "5m")
    assert evaluation.status == "DISABLED"
    assert filter_state("BUY", evaluation) == "BUY"


def test_missing_close_column_fails_open():
    cfg = MovingAverageConfig(fast_period=2, slow_period=4)
    evaluation = evaluate_moving_average(pd.DataFrame({"ClosePrice": [1, 2, 3]}), cfg, "5m")
    assert evaluation.status == "INVALID"
    assert filter_state("BUY", evaluation) == "BUY"


def test_config_load_and_validation(tmp_path):
    path = tmp_path / "ma.json"
    path.write_text(json.dumps({"moving_average": {"enabled": True, "timeframes": {"5m": False},
        "fast_period": 5, "slow_period": 20, "fast_type": "ema"}}))
    cfg = MovingAverageConfig.from_json(path)
    assert cfg.fast_type == "EMA" and not cfg.enabled_for("5m") and cfg.enabled_for("1h")
    with pytest.raises(ValueError):
        MovingAverageConfig(fast_period=200, slow_period=50)
