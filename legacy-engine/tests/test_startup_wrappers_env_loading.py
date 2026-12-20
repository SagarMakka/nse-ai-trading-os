from __future__ import annotations

from pathlib import Path


WRAPPERS = [
    Path("nse-start"),
    Path("nse-paper-start"),
    Path("nse-paper-session"),
    Path("nse-paper-watch"),
    Path("nse-preflight"),
    Path("nse-market-open-validation"),
    Path("scripts/nse_start.sh"),
    Path("scripts/nse_paper_start.sh"),
    Path("scripts/nse_paper_session.sh"),
    Path("scripts/nse_paper_watch.sh"),
    Path("scripts/nse_preflight.sh"),
    Path("scripts/nse_market_open_validation.sh"),
]


def test_startup_wrappers_source_dotenv_without_printing_values():
    for wrapper in WRAPPERS:
        text = wrapper.read_text()
        assert "if [ -f .env ]; then" in text
        assert "set -a" in text
        assert ". ./.env" in text
        assert "set +a" in text
        assert "cat .env" not in text
        assert "echo $DHAN" not in text
