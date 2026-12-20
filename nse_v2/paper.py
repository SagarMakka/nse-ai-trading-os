"""Small deterministic paper-economics boundary.

This module has no broker client and therefore cannot place a real order.
SQLite facts are authoritative; all position views are derived from fills.
"""
from dataclasses import dataclass
from datetime import datetime, timezone

from .calendar import MarketPhase


CHARGE_MODEL = "INDIA_EQUITY_INTRADAY_APPROX_V1"


@dataclass(frozen=True)
class Proposal:
    proposal_id: str
    instrument_id: str
    side: str
    quantity: int
    entry_price_minor: int
    stop_price_minor: int
    target_price_minor: int
    strategy: str = "DETERMINISTIC_SMOKE"
    confidence: float = 1.0
    created_at: str = ""
    expires_at: str = ""
    data_timestamp: str = ""


@dataclass(frozen=True)
class PaperQuote:
    price_minor: int
    provider_ts: datetime
    received_ts: datetime
    instrument_id: str


@dataclass(frozen=True)
class RiskLimits:
    max_capital_minor: int = 1_000_000
    max_trade_risk_minor: int = 10_000
    max_positions: int = 3
    max_daily_trades: int = 10
    max_daily_loss_minor: int = 10_000
    quote_max_age_seconds: float = 10.0


def _dt(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def charges_minor(price_minor: int, quantity: int) -> int:
    # Conservative, explicit approximation; this is not broker settlement.
    gross = price_minor * quantity
    return max(1, round(gross * 0.0005))


class RiskEngine:
    def __init__(self, limits: RiskLimits | None = None):
        self.limits = limits or RiskLimits()

    def validate(self, proposal: Proposal, quote: PaperQuote, *, phase: MarketPhase,
                 open_positions: list[tuple], halted: bool, instrument: tuple,
                 daily_trade_count: int, daily_realized_pnl_minor: int,
                 protection_ready: bool, now: datetime | None = None) -> tuple[bool, str]:
        now = now or datetime.now(timezone.utc)
        if halted:
            return False, "EMERGENCY_HALT"
        if phase != MarketPhase.OPEN:
            return False, "MARKET_NOT_OPEN"
        if not protection_ready:
            return False, "PROTECTION_NOT_READY"
        if len(instrument) != 5:
            return False, "INSTRUMENT_NOT_FOUND"
        exchange, segment, tradable, tick_minor, lot_size = instrument
        if exchange != "NSE" or segment != "EQUITY" or not tradable:
            return False, "INSTRUMENT_NOT_ALLOWED"
        if proposal.side not in {"BUY", "SELL"} or proposal.quantity <= 0:
            return False, "INVALID_SIDE_OR_QUANTITY"
        if proposal.entry_price_minor <= 0:
            return False, "INVALID_STOP_TARGET_GEOMETRY"
        if proposal.side == "BUY" and not proposal.stop_price_minor < proposal.entry_price_minor < proposal.target_price_minor:
            return False, "INVALID_STOP_TARGET_GEOMETRY"
        if proposal.side == "SELL" and not proposal.target_price_minor < proposal.entry_price_minor < proposal.stop_price_minor:
            return False, "INVALID_STOP_TARGET_GEOMETRY"
        if quote.instrument_id != proposal.instrument_id:
            return False, "QUOTE_INSTRUMENT_MISMATCH"
        if quote.price_minor <= 0 or abs(quote.price_minor - proposal.entry_price_minor) > max(2, proposal.entry_price_minor // 100):
            return False, "PRICE_SANITY"
        age = (now - _dt(quote.received_ts)).total_seconds()
        if age < -2 or age > self.limits.quote_max_age_seconds:
            return False, "STALE_QUOTE"
        if (now - _dt(quote.provider_ts)).total_seconds() < -2:
            return False, "FUTURE_PROVIDER_TIMESTAMP"
        if proposal.expires_at and _dt(proposal.expires_at) <= now:
            return False, "PROPOSAL_EXPIRED"
        if len(open_positions) >= self.limits.max_positions:
            return False, "MAX_POSITIONS"
        if daily_trade_count >= self.limits.max_daily_trades:
            return False, "MAX_DAILY_TRADES"
        if daily_realized_pnl_minor <= -self.limits.max_daily_loss_minor:
            return False, "MAX_DAILY_LOSS"
        if lot_size <= 0 or proposal.quantity % lot_size:
            return False, "INVALID_LOT_SIZE"
        if tick_minor <= 0 or quote.price_minor % tick_minor or proposal.stop_price_minor % tick_minor or proposal.target_price_minor % tick_minor:
            return False, "TICK_SIZE"
        capital = proposal.quantity * quote.price_minor
        risk = proposal.quantity * abs(quote.price_minor - proposal.stop_price_minor)
        total_capital = capital + sum(row[2] * row[3] for row in open_positions)
        total_risk = risk + sum(row[2] * abs(row[3] - (row[6] or row[3])) for row in open_positions)
        if total_capital > self.limits.max_capital_minor:
            return False, "MAX_AGGREGATE_CAPITAL"
        if total_risk > self.limits.max_trade_risk_minor:
            return False, "MAX_AGGREGATE_RISK"
        if capital > self.limits.max_capital_minor:
            return False, "MAX_CAPITAL"
        if risk > self.limits.max_trade_risk_minor:
            return False, "MAX_TRADE_RISK"
        return True, "APPROVED"


class PaperLedger:
    def __init__(self, database, risk: RiskEngine | None = None):
        self.database = database
        self.risk = risk or RiskEngine()

    def submit(self, proposal: Proposal, quote: PaperQuote, *, phase: MarketPhase,
               protection_ready: bool = False, now: datetime | None = None) -> tuple[bool, str]:
        result, reason = self.database.paper_entry(
            proposal, quote, charges_minor(quote.price_minor, proposal.quantity), CHARGE_MODEL,
            risk=self.risk, phase=phase, now=now, protection_ready=protection_ready,
        )
        return result, reason

    def protect(self, quote: PaperQuote, *, phase: MarketPhase, now: datetime | None = None) -> list[str]:
        now = now or datetime.now(timezone.utc)
        age = (now - _dt(quote.received_ts)).total_seconds()
        provider_age = (now - _dt(quote.provider_ts)).total_seconds()
        if (age < -2 or age > self.risk.limits.quote_max_age_seconds
                or provider_age < -2 or provider_age > self.risk.limits.quote_max_age_seconds):
            return []
        exits = []
        for row in self.database.open_positions():
            position_id, side, quantity, entry_price, _, _, stop, target, _ = row
            canonical_id = row[5]
            if quote.instrument_id != canonical_id:
                continue
            reason = None
            if side == "BUY" and quote.price_minor <= stop:
                reason = "STOP"
            elif side == "BUY" and quote.price_minor >= target:
                reason = "TARGET"
            elif side == "SELL" and quote.price_minor >= stop:
                reason = "STOP"
            elif side == "SELL" and quote.price_minor <= target:
                reason = "TARGET"
            elif phase in {MarketPhase.POSTCLOSE, MarketPhase.CLOSED}:
                reason = "EOD"
            if reason:
                order = self.database.paper_exit(position_id, quote, reason,
                                                 charges_minor(quote.price_minor, quantity), CHARGE_MODEL,
                                                 phase=phase, now=now,
                                                 quote_max_age=self.risk.limits.quote_max_age_seconds)
                if order:
                    exits.append(order)
        return exits

    def reconcile(self) -> list[str]:
        errors = []
        conn = self.database.connection
        rows = conn.execute("SELECT position_id,side,quantity FROM fills").fetchall()
        if any(quantity <= 0 for _, _, quantity in rows):
            errors.append("NON_POSITIVE_FILL")
        orphan_fills = conn.execute("SELECT f.fill_id FROM fills f LEFT JOIN orders o ON o.order_id=f.order_id WHERE o.order_id IS NULL").fetchall()
        errors.extend(f"ORPHAN_FILL:{row[0]}" for row in orphan_fills)
        missing_entry = conn.execute("SELECT o.order_id FROM orders o LEFT JOIN fills f ON f.order_id=o.order_id WHERE f.fill_id IS NULL AND o.status='FILLED'").fetchall()
        errors.extend(f"ORDER_WITHOUT_FILL:{row[0]}" for row in missing_entry)
        for position_id, *_ in self.database.open_positions():
            if not self.database.connection.execute("SELECT 1 FROM protective_plans WHERE position_id=? AND status='ARMED'", (position_id,)).fetchone():
                errors.append(f"UNPROTECTED:{position_id}")
        orphan = self.database.connection.execute(
            "SELECT position_id FROM protective_plans WHERE position_id NOT IN (SELECT position_id FROM fills)"
        ).fetchall()
        errors.extend(f"ORPHAN_PLAN:{row[0]}" for row in orphan)
        closed_unarmed = conn.execute(
            """SELECT p.position_id FROM protective_plans p WHERE p.status!='CLOSED' AND EXISTS
            (SELECT 1 FROM orders o WHERE o.position_id=p.position_id AND o.kind='EXIT')"""
        ).fetchall()
        errors.extend(f"CLOSED_PLAN_STATE:{row[0]}" for row in closed_unarmed)
        wrong_qty = conn.execute(
            """SELECT e.position_id FROM fills e JOIN orders eo ON eo.order_id=e.order_id
            JOIN fills x ON x.position_id=e.position_id JOIN orders xo ON xo.order_id=x.order_id
            WHERE eo.kind='ENTRY' AND xo.kind='EXIT' AND (e.quantity!=x.quantity OR e.side=x.side)"""
        ).fetchall()
        errors.extend(f"QUANTITY_OR_SIDE_MISMATCH:{row[0]}" for row in wrong_qty)
        bad_entry_protection = conn.execute(
            """SELECT o.position_id FROM orders o LEFT JOIN protective_plans p ON p.position_id=o.position_id
            WHERE o.kind='ENTRY' AND (p.position_id IS NULL OR p.status NOT IN ('ARMED','CLOSED'))"""
        ).fetchall()
        errors.extend(f"ENTRY_WITHOUT_VALID_PLAN:{row[0]}" for row in bad_entry_protection)
        duplicate_facts = conn.execute(
            """SELECT position_id FROM fills GROUP BY position_id HAVING
            SUM(CASE WHEN (SELECT kind FROM orders WHERE order_id=fills.order_id)='ENTRY' THEN 1 ELSE 0 END)!=1 OR
            SUM(CASE WHEN (SELECT kind FROM orders WHERE order_id=fills.order_id)='EXIT' THEN 1 ELSE 0 END)>1"""
        ).fetchall()
        errors.extend(f"INVALID_FILL_CARDINALITY:{row[0]}" for row in duplicate_facts)
        return errors

    def accounting(self) -> dict:
        realized = 0
        charges = 0
        for position_id, side, quantity, entry, entry_charges, *_ in self.database.connection.execute(
            """SELECT f.position_id,f.side,f.quantity,f.price_minor,f.charges_minor
            FROM fills f JOIN orders o ON o.order_id=f.order_id WHERE o.kind='ENTRY'"""
        ).fetchall():
            charges += entry_charges
            exit_row = self.database.connection.execute(
                "SELECT f.price_minor,f.charges_minor FROM fills f JOIN orders o ON o.order_id=f.order_id WHERE f.position_id=? AND o.kind='EXIT'",
                (position_id,)).fetchone()
            if exit_row:
                gross = (exit_row[0] - entry) * quantity if side == "BUY" else (entry - exit_row[0]) * quantity
                charges += exit_row[1]
                realized += gross - entry_charges - exit_row[1]
        return {"realized_pnl_minor": realized, "charges_minor": charges,
                "open_positions": len(self.database.open_positions())}
