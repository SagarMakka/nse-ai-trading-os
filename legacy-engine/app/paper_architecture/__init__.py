"""Evidence-driven PAPER-only completion architecture.

This package coordinates existing canonical authorities.  It never implements
broker execution, strategy decisions, or an alternative economic state store.
"""

from .common import ARCHITECTURE_VERDICT, CAMPAIGN_ROOT, PAPER_SAFETY

__all__ = ["ARCHITECTURE_VERDICT", "CAMPAIGN_ROOT", "PAPER_SAFETY"]
