CHARGES_MODEL_VERSION = "PAPER_CHARGES_V1_ESTIMATE"

_BROKERAGE_RATE = 0.0003
_BROKERAGE_CAP_PER_LEG = 20.0
_STT_INTRADAY_SELL_RATE = 0.00025
_EXCHANGE_TXN_RATE = 0.0000297
_SEBI_RATE = 0.000001
_STAMP_DUTY_BUY_RATE = 0.00003
_GST_RATE = 0.18


def safe_float(value, default=0.0):
    try:
        if value in {None, ""}:
            return default
        return float(value)
    except Exception:
        return default


def safe_int(value, default=0) -> int:
    try:
        if value is None:
            return default
        return int(float(value))
    except Exception:
        return default


def leg_charges(price: float, qty: int, side: str) -> dict:
    side = str(side).upper().strip()
    if side not in ("BUY", "SELL"):
        side = "BUY"
    parsed_qty = max(0, safe_int(qty, 0))
    parsed_price = max(0.0, safe_float(price, 0.0))
    turnover = parsed_price * parsed_qty
    brokerage = min(turnover * _BROKERAGE_RATE, _BROKERAGE_CAP_PER_LEG)
    stt = turnover * _STT_INTRADAY_SELL_RATE if side == "SELL" else 0.0
    exchange_txn_charges = turnover * _EXCHANGE_TXN_RATE
    sebi_charges = turnover * _SEBI_RATE
    stamp_duty = turnover * _STAMP_DUTY_BUY_RATE if side == "BUY" else 0.0
    gst = _GST_RATE * (brokerage + exchange_txn_charges + sebi_charges)
    total = brokerage + stt + exchange_txn_charges + sebi_charges + stamp_duty + gst
    return {
        "side": side,
        "turnover": round(turnover, 2),
        "brokerage": round(brokerage, 2),
        "stt": round(stt, 2),
        "exchange_txn_charges": round(exchange_txn_charges, 2),
        "sebi_charges": round(sebi_charges, 2),
        "stamp_duty": round(stamp_duty, 2),
        "gst": round(gst, 2),
        "total": round(total, 2),
    }


def trade_charge_breakdown(entry_price: float, exit_price: float, qty: int, direction: str) -> dict:
    direction = str(direction).upper().strip()
    if direction in ("BUY", "LONG"):
        entry_side = "BUY"
        exit_side = "SELL"
    elif direction in ("SELL", "SHORT"):
        entry_side = "SELL"
        exit_side = "BUY"
    else:
        entry_side = "BUY"
        exit_side = "SELL"

    entry = leg_charges(entry_price, qty, entry_side)
    exit_ = leg_charges(exit_price, qty, exit_side)

    return {
        "charges_model_version": CHARGES_MODEL_VERSION,
        "entry_side": entry_side,
        "exit_side": exit_side,
        "entry_turnover": round(entry["turnover"], 2),
        "exit_turnover": round(exit_["turnover"], 2),
        "total_turnover": round(entry["turnover"] + exit_["turnover"], 2),
        "entry_charges": entry,
        "exit_charges": exit_,
        "total_charges": round(entry["total"] + exit_["total"], 2),
        "brokerage": round(entry["brokerage"] + exit_["brokerage"], 2),
        "stt": round(entry["stt"] + exit_["stt"], 2),
        "exchange_txn_charges": round(entry["exchange_txn_charges"] + exit_["exchange_txn_charges"], 2),
        "sebi_charges": round(entry["sebi_charges"] + exit_["sebi_charges"], 2),
        "stamp_duty": round(entry["stamp_duty"] + exit_["stamp_duty"], 2),
        "gst": round(entry["gst"] + exit_["gst"], 2),
    }


def apply_charges_to_pnl(gross_pnl: float, entry_price: float, exit_price: float, qty: int, direction: str) -> dict:
    charges = trade_charge_breakdown(entry_price, exit_price, qty, direction)
    gross_pnl = round(safe_float(gross_pnl), 2)
    total_charges = round(safe_float(charges["total_charges"]), 2)
    net_pnl = round(gross_pnl - total_charges, 2)
    return {
        "gross_pnl": gross_pnl,
        "net_pnl": net_pnl,
        "paper_charges": total_charges,
        "charges_model_version": CHARGES_MODEL_VERSION,
        "charges_breakdown": charges,
    }
