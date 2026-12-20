from app.position_manager import _exit_decision


def _position(direction):
    return {"direction": direction, "entry_price": 100, "quantity": 1, "stop_loss": 95 if direction == "BUY" else 105, "target": 105 if direction == "BUY" else 95}


def test_buy_both_touched_uses_conservative_sl():
    out = _exit_decision(_position("BUY"), 100, candle_ctx={"fresh": True, "exit_eligible": True, "completed_bar": True, "high": 106, "low": 94})
    assert out["exit_reason"].startswith("STOP_LOSS")
    assert out["intrabar_reason"] == "INTRABAR_AMBIGUITY_CONSERVATIVE_SL"


def test_sell_both_touched_uses_conservative_sl():
    out = _exit_decision(_position("SELL"), 100, candle_ctx={"fresh": True, "exit_eligible": True, "completed_bar": True, "high": 106, "low": 94})
    assert out["exit_reason"].startswith("STOP_LOSS")
    assert out["intrabar_reason"] == "INTRABAR_AMBIGUITY_CONSERVATIVE_SL"
