from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import ROOT
from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticSeverity, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.constants import SYMBOL_MASTER_STALE_THRESHOLD_DAYS
from app.auto_healer_intelligence.read_only_snapshots import read_symbol_master_metadata_read_only
from app.auto_healer_intelligence.utils import utc_now, safe_env_bool


def diagnose_startup() -> DoctorResult:
    facts: list[DiagnosticFact] = []
    blockers: list[str] = []
    warnings: list[str] = []
    timestamps: list[datetime] = []
    now = utc_now()

    project_root = ROOT
    if project_root.exists() and (project_root / ".git").exists():
        facts.append(DiagnosticFact(
            fact_id="STARTUP_PROJECT_ROOT_OK",
            category="STARTUP",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message="Project root found",
            evidence={"path": str(project_root)},
            confidence=1.0,
        ))
    else:
        facts.append(DiagnosticFact(
            fact_id="STARTUP_PROJECT_ROOT_MISSING",
            category="STARTUP",
            status=DiagnosticStatus.BLOCKED.value,
            severity=DiagnosticSeverity.P1.value,
            message="Project root not found or not a git repository",
            evidence={"path": str(project_root)},
            confidence=1.0,
            human_required=True,
        ))
        blockers.append("PROJECT_ROOT_MISSING_OR_INVALID")

    dotenv_path = project_root / ".env"
    if dotenv_path.exists():
        facts.append(DiagnosticFact(
            fact_id="STARTUP_ENV_FILE_EXISTS",
            category="STARTUP",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message=".env file exists",
            evidence={"path": str(dotenv_path)},
            confidence=1.0,
        ))
    else:
        facts.append(DiagnosticFact(
            fact_id="STARTUP_ENV_FILE_MISSING",
            category="STARTUP",
            status=DiagnosticStatus.BLOCKED.value,
            severity=DiagnosticSeverity.P0.value,
            message=".env file is missing",
            evidence={"path": str(dotenv_path)},
            confidence=1.0,
            human_required=True,
            recommended_next_action="Create .env from setup_engine.py template",
        ))
        blockers.append("ENV_FILE_MISSING")

    live_mode = safe_env_bool("ALLOW_LIVE_TRADING", False)
    live_order = safe_env_bool("DHAN_LIVE_ORDER_ENABLED", False)
    if live_mode or live_order:
        facts.append(DiagnosticFact(
            fact_id="STARTUP_LIVE_FLAGS_UNSAFE",
            category="STARTUP",
            status=DiagnosticStatus.STOP.value,
            severity=DiagnosticSeverity.P0.value,
            message="Live trading flags are enabled in environment",
            evidence={"allow_live_trading": live_mode, "live_order_enabled": live_order},
            confidence=1.0,
            human_required=True,
            recommended_next_action="Set ALLOW_LIVE_TRADING=false and DHAN_LIVE_ORDER_ENABLED=false in .env",
        ))
        blockers.append("LIVE_FLAGS_ENABLED")
    else:
        facts.append(DiagnosticFact(
            fact_id="STARTUP_PAPER_MODE_OK",
            category="STARTUP",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message="Paper mode confirmed (live trading flags are off)",
            confidence=1.0,
        ))

    trading_mode = str(os.environ.get("TRADING_MODE", "")).upper()
    if trading_mode and trading_mode != "PAPER":
        facts.append(DiagnosticFact(
            fact_id="STARTUP_TRADING_MODE_NON_PAPER",
            category="STARTUP",
            status=DiagnosticStatus.STOP.value,
            severity=DiagnosticSeverity.P0.value,
            message=f"Trading mode is {trading_mode}, not PAPER",
            evidence={"trading_mode": trading_mode},
            confidence=1.0,
            human_required=True,
            recommended_next_action="Set TRADING_MODE=PAPER in .env",
        ))
        blockers.append(f"TRADING_MODE_{trading_mode}")

    try:
        import dotenv
        facts.append(DiagnosticFact(
            fact_id="STARTUP_DOTENV_OK",
            category="STARTUP",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message="python-dotenv is importable",
            confidence=1.0,
        ))
    except ImportError:
        facts.append(DiagnosticFact(
            fact_id="STARTUP_DOTENV_MISSING",
            category="STARTUP",
            status=DiagnosticStatus.BLOCKED.value,
            severity=DiagnosticSeverity.P1.value,
            message="python-dotenv is not installed",
            confidence=1.0,
            human_required=True,
            recommended_next_action="pip install python-dotenv",
        ))
        blockers.append("DOTENV_MISSING")

    websocket_ok = False
    try:
        import websocket
        websocket_ok = True
    except ImportError:
        pass
    if websocket_ok:
        facts.append(DiagnosticFact(
            fact_id="STARTUP_WEBSOCKET_CLIENT_OK",
            category="STARTUP",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message="websocket-client is importable",
            confidence=1.0,
        ))
    else:
        facts.append(DiagnosticFact(
            fact_id="STARTUP_WEBSOCKET_CLIENT_MISSING",
            category="STARTUP",
            status=DiagnosticStatus.BLOCKED.value,
            severity=DiagnosticSeverity.P1.value,
            message="websocket-client is not installed",
            confidence=1.0,
            human_required=True,
            recommended_next_action="pip install websocket-client",
        ))
        blockers.append("WEBSOCKET_CLIENT_MISSING")

    symbol_master = read_symbol_master_metadata_read_only()
    symbol_master_path = symbol_master.get("path") or str(project_root / "data" / "symbol_master.json")
    age_seconds = symbol_master.get("age_seconds")
    age_days = (float(age_seconds) / 86400.0) if isinstance(age_seconds, (int, float)) else None
    if not symbol_master.get("exists"):
        facts.append(DiagnosticFact(
            fact_id="STARTUP_SYMBOL_MASTER_MISSING",
            category="STARTUP",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message="Symbol master file not found",
            evidence={"path": str(symbol_master_path), "candidates": ["dhan_api_scrip_master.csv", "symbol_master.json", "dhan_symbol_master.json", "nse_symbol_master.json"]},
            confidence=0.9,
            recommended_next_action="Run nse-universe-discovery or dhan-data-once to populate symbol master",
        ))
        warnings.append("SYMBOL_MASTER_MISSING")
    elif not symbol_master.get("ok") or age_days is None:
        facts.append(DiagnosticFact(
            fact_id="STARTUP_SYMBOL_MASTER_METADATA_UNKNOWN",
            category="STARTUP",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message="Symbol master metadata could not be read",
            evidence={
                "path": str(symbol_master_path),
                "error": symbol_master.get("error"),
                "exists": symbol_master.get("exists"),
                "size_bytes": symbol_master.get("size_bytes"),
            },
            confidence=0.8,
            recommended_next_action="Verify symbol master file metadata",
        ))
        warnings.append("SYMBOL_MASTER_METADATA_UNKNOWN")
    elif age_days > SYMBOL_MASTER_STALE_THRESHOLD_DAYS:
        facts.append(DiagnosticFact(
            fact_id="STARTUP_SYMBOL_MASTER_STALE",
            category="STARTUP",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message=f"Symbol master is {age_days:.1f} days old",
            evidence={"path": str(symbol_master_path), "age_days": round(age_days, 1), "entry_count": symbol_master.get("entry_count"), "size_bytes": symbol_master.get("size_bytes")},
            confidence=0.8,
            recommended_next_action="Refresh symbol master data",
        ))
        warnings.append("SYMBOL_MASTER_STALE")
    else:
        facts.append(DiagnosticFact(
            fact_id="STARTUP_SYMBOL_MASTER_OK",
            category="STARTUP",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message=f"Symbol master is {age_days:.1f} days old",
            evidence={"path": str(symbol_master_path), "age_days": round(age_days, 1), "entry_count": symbol_master.get("entry_count"), "size_bytes": symbol_master.get("size_bytes")},
            confidence=1.0,
        ))

    overall_status = _derive_overall_status(facts)
    return DoctorResult(
        doctor_name="startup_doctor",
        status=overall_status,
        blockers=blockers,
        warnings=warnings,
        facts=facts,
        confidence=_compute_confidence(facts),
        evidence_summary=f"Startup diagnostics: {len(facts)} facts, {len(blockers)} blockers, {len(warnings)} warnings",
        human_required=any(f.human_required for f in facts),
        recommended_next_action=_recommend_next(overall_status, blockers),
    )


def _derive_overall_status(facts: list[DiagnosticFact]) -> str:
    if any(f.status == DiagnosticStatus.STOP.value for f in facts):
        return DiagnosticStatus.STOP.value
    if any(f.status == DiagnosticStatus.BLOCKED.value for f in facts):
        return DiagnosticStatus.BLOCKED.value
    if any(f.status == DiagnosticStatus.HUMAN_REQUIRED.value for f in facts):
        return DiagnosticStatus.HUMAN_REQUIRED.value
    if any(f.status == DiagnosticStatus.WARN.value for f in facts):
        return DiagnosticStatus.WARN.value
    return DiagnosticStatus.OK.value


def _compute_confidence(facts: list[DiagnosticFact]) -> float:
    if not facts:
        return 0.0
    return sum(f.confidence for f in facts) / len(facts)


def _recommend_next(overall_status: str, blockers: list[str]) -> str:
    if overall_status == DiagnosticStatus.STOP.value:
        return "Resolve STOP conditions before proceeding"
    if overall_status == DiagnosticStatus.BLOCKED.value:
        return "Resolve blockers: " + ", ".join(blockers[:3])
    if overall_status == DiagnosticStatus.HUMAN_REQUIRED.value:
        return "Human action required for startup readiness"
    if overall_status == DiagnosticStatus.WARN.value:
        return "Address warnings to improve startup reliability"
    return "No action required"
