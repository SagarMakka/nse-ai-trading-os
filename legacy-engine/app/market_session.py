from app.exchange_calendar import IST, calendar_status


def market_status():
    status = calendar_status("NSE_EQ")
    session_map = {
        "MARKET_OPEN": "OPEN",
        "PRE_MARKET": "PRE_OPEN",
        "POST_MARKET": "CLOSING",
        "EXCHANGE_HOLIDAY": "CLOSED",
        "WEEKEND_CLOSED": "CLOSED",
        "OUTSIDE_SESSION": "CLOSED",
        "UNKNOWN_CALENDAR": "CLOSED",
    }
    return {
        "market_open": bool(status.get("market_open")),
        "session": session_map.get(str(status.get("calendar_status")), "CLOSED"),
        "calendar_status": status.get("calendar_status"),
        "market_session_status": status.get("market_session_status"),
        "reason": status.get("reason"),
        "date_ist": status.get("date_ist"),
        "time_ist": status.get("time_ist"),
    }
