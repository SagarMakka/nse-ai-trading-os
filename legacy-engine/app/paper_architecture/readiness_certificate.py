from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import ArchitectureError, CAMPAIGN_ROOT, REPOSITORY_ROOT, atomic_text, iso_utc


ALLOWED_VERDICTS = {
    "READY_FOR_SUPERVISED_AUTONOMOUS_PAPER_OPERATION",
    "READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT",
    "BLOCKED",
    "INCONCLUSIVE",
}


def render_readiness_certificate(audit: dict[str, Any]) -> str:
    verdict = str(audit.get("verdict") or "")
    if verdict not in ALLOWED_VERDICTS:
        raise ArchitectureError("READINESS_VERDICT_INVALID")
    lines = [
        "# NSE PAPER Runtime Readiness Certificate",
        "",
        f"Generated: `{iso_utc()}`",
        "",
        f"Verdict: `{verdict}`",
        "",
        "This certificate is evidence-derived and PAPER-only. It does not enable live trading.",
        "",
        "## Claim results",
        "",
    ]
    for claim, row in sorted((audit.get("claims") or {}).items()):
        lines.append(f"- `{claim}`: `{row.get('classification', 'NOT_VERIFIED')}`; verified=`{bool(row.get('verified'))}`")
    blockers = audit.get("blockers") or []
    lines.extend(["", "## Blockers", ""])
    lines.extend(f"- `{value}`" for value in blockers) if blockers else lines.append("- None")
    return "\n".join(lines) + "\n"


def write_readiness_certificate(audit: dict[str, Any], output: Path) -> None:
    repository_output = REPOSITORY_ROOT / "docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md"
    candidate = output if output.is_absolute() else Path.cwd() / output
    if candidate.absolute() == repository_output.absolute():
        atomic_text(repository_output, render_readiness_certificate(audit), root=REPOSITORY_ROOT)
        return
    try:
        candidate.absolute().relative_to(CAMPAIGN_ROOT.absolute())
    except ValueError as exc:
        raise ArchitectureError("READINESS_CERTIFICATE_OUTPUT_NOT_APPROVED") from exc
    atomic_text(candidate, render_readiness_certificate(audit), root=CAMPAIGN_ROOT)
