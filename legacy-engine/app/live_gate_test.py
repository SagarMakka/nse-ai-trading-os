"""Legacy diagnostic entry point for the permanently disabled live order path.

This module intentionally does not load configuration, inspect credentials,
construct an order payload, touch runtime state, or invoke broker execution.
"""

from __future__ import annotations

import json

from app.dhan_broker import LIVE_ORDER_EXECUTION_REASON, LIVE_ORDER_EXECUTION_STATUS


def main() -> None:
    print(
        json.dumps(
            {
                "broker": "DHAN",
                "blocked": True,
                "status": LIVE_ORDER_EXECUTION_STATUS,
                "reason": LIVE_ORDER_EXECUTION_REASON,
                "paper_only": True,
                "execution_supported": False,
                "real_broker_order_path_called": False,
                "credentials_printed": False,
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
