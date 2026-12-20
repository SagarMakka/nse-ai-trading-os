# NSE Trading Engine

Execution mode: PAPER only.

Real Dhan broker order execution is permanently hard-disabled at the broker
boundary. LIVE-related configuration values are retained only for compatibility
and safety diagnostics; they cannot enable order submission.

Commands:
python3 -m app.main --once
python3 -m app.mode_manager status
python3 -m app.mode_manager paper
uvicorn app.api_server:app --host 0.0.0.0 --port 8080
