import csv
import os
import smtplib
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from email.message import EmailMessage

from dotenv import load_dotenv
from app.storage import read_json

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parent.parent
REPORT_DIR = ROOT / "reports"


def money(v):
    try:
        return round(float(v), 2)
    except Exception:
        return 0.0


def points_captured(entry, exit_price, direction):
    entry = money(entry)
    exit_price = money(exit_price)
    direction = str(direction or "").upper()

    if not entry or not exit_price:
        return 0.0

    if direction in ["BUY", "LONG"]:
        return round(exit_price - entry, 2)

    if direction in ["SELL", "SHORT"]:
        return round(entry - exit_price, 2)

    return round(exit_price - entry, 2)


def collect_rows():
    orders = read_json("orders.json", [])
    positions = read_json("positions.json", [])
    journal = read_json("trade_journal.json", [])
    daily_state = read_json("daily_state.json", {})

    source = journal if isinstance(journal, list) and journal else orders
    rows = []

    if not isinstance(source, list):
        source = []

    for item in source:
        if not isinstance(item, dict):
            continue

        stock = item.get("symbol") or item.get("stock_name") or item.get("trading_symbol") or ""
        direction = item.get("direction") or item.get("side") or item.get("transactionType") or ""
        entry_price = item.get("entry_price") or item.get("purchase_price") or item.get("price") or ""
        exit_price = item.get("exit_price") or item.get("sell_price") or ""
        qty = item.get("quantity") or item.get("qty") or 0

        pts = points_captured(entry_price, exit_price, direction)
        gross_pnl = round(pts * money(qty), 2)

        item_net_pnl = item.get("net_pnl")
        item_gross_pnl = item.get("gross_pnl")
        item_charges = item.get("paper_charges", 0)
        item_pnl_basis = item.get("pnl_basis")
        if item_net_pnl is not None:
            net_pnl_val = money(item_net_pnl)
            gross_pnl_val = money(item_gross_pnl) if item_gross_pnl is not None else gross_pnl
            basis = item_pnl_basis or "NET_AFTER_PAPER_CHARGES"
        else:
            net_pnl_val = gross_pnl
            gross_pnl_val = gross_pnl
            basis = "GROSS_FALLBACK"

        eq_audit = item.get("execution_quality_audit") or {}
        rows.append({
            "date": datetime.now(IST).date().isoformat(),
            "stock_name": stock,
            "exchange_segment": item.get("exchange_segment") or item.get("exchangeSegment") or "NSE_EQ",
            "product_type": item.get("product_type") or item.get("productType") or "INTRADAY",
            "trade_mode": item.get("mode") or "PAPER",
            "trade_status": item.get("status") or "",
            "strategy_used": item.get("strategy") or item.get("strategy_used") or "",
            "direction": direction,
            "trade_take_time": item.get("entry_time") or item.get("created_at") or item.get("timestamp") or "",
            "purchase_price": entry_price,
            "sell_time": item.get("exit_time") or item.get("updated_at") or "",
            "sell_price": exit_price,
            "quantity": qty,
            "points_captured": pts,
            "profit": gross_pnl if gross_pnl > 0 else 0,
            "loss": abs(gross_pnl) if gross_pnl < 0 else 0,
            "net_pnl": net_pnl_val,
            "gross_pnl": gross_pnl_val,
            "paper_charges": money(item_charges),
            "pnl_basis": basis,
            "stop_loss": item.get("stop_loss") or "",
            "target": item.get("target") or "",
            "reason": item.get("reason") or item.get("entry_reason") or "",
            "exit_reason": item.get("exit_reason") or "",
            "confidence_score": item.get("confidence") or item.get("confidence_score") or "",
            "trade_quality_score": item.get("trade_quality_score") or "",
            "trade_quality_grade": item.get("trade_quality_grade") or "",
            "execution_quality_score": eq_audit.get("execution_quality_score") if isinstance(eq_audit, dict) else "",
            "execution_quality_flags": ",".join(eq_audit.get("quality_flags", [])) if isinstance(eq_audit, dict) and eq_audit.get("quality_flags") else "",
            "smart_exit_reason": item.get("smart_exit_metadata", {}).get("reason") if isinstance(item.get("smart_exit_metadata"), dict) else "",
            "lifecycle_status": item.get("lifecycle_diagnostics", {}).get("status") if isinstance(item.get("lifecycle_diagnostics"), dict) else "",
            "order_id": item.get("order_id") or item.get("orderId") or "",
            "notes": item.get("notes") or "",
        })

    meta = {
        "orders_count": len(orders) if isinstance(orders, list) else 0,
        "positions_count": len(positions) if isinstance(positions, list) else 0,
        "journal_count": len(journal) if isinstance(journal, list) else 0,
        "daily_state": daily_state,
    }

    return rows, meta


def generate_report():
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    now = datetime.now(IST)
    date_str = now.date().isoformat()

    rows, meta = collect_rows()

    csv_path = REPORT_DIR / f"daily_performance_{date_str}.csv"
    md_path = REPORT_DIR / f"daily_performance_{date_str}.md"

    fields = [
        "date",
        "stock_name",
        "exchange_segment",
        "product_type",
        "trade_mode",
        "trade_status",
        "strategy_used",
        "direction",
        "trade_take_time",
        "purchase_price",
        "sell_time",
        "sell_price",
        "quantity",
        "points_captured",
        "profit",
        "loss",
        "net_pnl",
        "gross_pnl",
        "paper_charges",
        "pnl_basis",
        "stop_loss",
        "target",
        "reason",
        "exit_reason",
        "confidence_score",
        "trade_quality_score",
        "trade_quality_grade",
        "execution_quality_score",
        "execution_quality_flags",
        "smart_exit_reason",
        "lifecycle_status",
        "order_id",
        "notes",
    ]

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    total_profit = round(sum(money(r["profit"]) for r in rows), 2)
    total_loss = round(sum(money(r["loss"]) for r in rows), 2)
    net_pnl = round(sum(money(r["net_pnl"]) for r in rows), 2)
    total_gross_pnl = round(sum(money(r.get("gross_pnl", r["net_pnl"])) for r in rows), 2)
    total_paper_charges = round(sum(money(r.get("paper_charges", 0)) for r in rows), 2)

    md = []
    md.append(f"# NSE Intraday Performance Report — {date_str}")
    md.append("")
    md.append(f"Generated at: {now.strftime('%Y-%m-%d %H:%M:%S IST')}")
    md.append("")
    md.append("## Summary")
    md.append("")
    md.append(f"- Total trades captured: {len(rows)}")
    md.append(f"- Total profit: ₹{total_profit}")
    md.append(f"- Total loss: ₹{total_loss}")
    md.append(f"- Gross P&L: ₹{total_gross_pnl}")
    md.append(f"- Paper charges: ₹{total_paper_charges}")
    md.append(f"- Net P&L: ₹{net_pnl}")
    md.append(f"- Orders count: {meta['orders_count']}")
    md.append(f"- Positions count: {meta['positions_count']}")
    md.append(f"- Journal count: {meta['journal_count']}")
    md.append("")
    md.append("## Scope")
    md.append("")
    md.append("- NSE cash-equity stocks only")
    md.append("- Intraday only")
    md.append("- No F&O")
    md.append("- No positional trades")
    md.append("- No overnight carry")
    md.append("")
    md.append("## Trade Details")
    md.append("")

    if rows:
        for i, r in enumerate(rows, 1):
            md.append(f"### Trade {i}: {r['stock_name'] or 'Unknown'}")
            md.append(f"- Strategy: {r['strategy_used']}")
            md.append(f"- Direction: {r['direction']}")
            md.append(f"- Entry time: {r['trade_take_time']}")
            md.append(f"- Entry price: {r['purchase_price']}")
            md.append(f"- Exit time: {r['sell_time']}")
            md.append(f"- Exit price: {r['sell_price']}")
            md.append(f"- Points captured: {r['points_captured']}")
            md.append(f"- Gross P&L: ₹{r['gross_pnl']}")
            md.append(f"- Paper charges: ₹{r['paper_charges']}")
            md.append(f"- Net P&L: ₹{r['net_pnl']} ({r['pnl_basis']})")
            md.append(f"- Reason: {r['reason']}")
            md.append(f"- Exit reason: {r['exit_reason']}")
            quality_parts = []
            if r.get("trade_quality_score"):
                quality_parts.append(f"TQ={r['trade_quality_score']}")
            if r.get("execution_quality_score"):
                quality_parts.append(f"EQ={r['execution_quality_score']}")
            if r.get("smart_exit_reason"):
                quality_parts.append(f"SE={r['smart_exit_reason']}")
            if r.get("lifecycle_status"):
                quality_parts.append(f"LC={r['lifecycle_status']}")
            if quality_parts:
                md.append(f"- Quality: {' '.join(quality_parts)}")
            md.append("")
    else:
        md.append("No trades were recorded for this session.")
        md.append("")

    md_path.write_text("\n".join(md), encoding="utf-8")

    return csv_path, md_path, {
        "date": date_str,
        "rows": len(rows),
        "profit": total_profit,
        "loss": total_loss,
        "gross_pnl": total_gross_pnl,
        "paper_charges": total_paper_charges,
        "net_pnl": net_pnl,
    }


def send_email():
    load_dotenv(ROOT / ".env")

    enabled = os.getenv("EMAIL_REPORT_ENABLED", "false").lower() == "true"
    if not enabled:
        print("EMAIL_REPORT_DISABLED")
        print("Report generation works, but email sending is disabled.")
        return

    to_email = os.getenv("EMAIL_TO", "").strip()
    smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    smtp_port = int(os.getenv("SMTP_PORT", "465"))
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_password = os.getenv("SMTP_APP_PASSWORD", "").strip()

    if not all([to_email, smtp_host, smtp_user, smtp_password]):
        raise RuntimeError("Missing email config in .env")

    csv_path, md_path, summary = generate_report()

    subject = f"NSE Intraday Performance Report — {summary['date']} — Net P&L ₹{summary['net_pnl']}"

    body = f"""NSE Intraday Performance Report

Date: {summary['date']}
Total trades: {summary['rows']}
Total Profit: ₹{summary['profit']}
Total Loss: ₹{summary['loss']}
Gross P&L: ₹{summary['gross_pnl']}
Paper charges: ₹{summary['paper_charges']}
Net P&L: ₹{summary['net_pnl']}

Scope:
- NSE cash-equity stocks only
- INTRADAY only
- No F&O
- No positional trades
- No overnight carry

Attached:
- CSV performance report
- Markdown summary report
"""

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = smtp_user
    msg["To"] = to_email
    msg.set_content(body)

    for path in [csv_path, md_path]:
        subtype = "csv" if path.suffix == ".csv" else "plain"
        msg.add_attachment(
            path.read_bytes(),
            maintype="text",
            subtype=subtype,
            filename=path.name,
        )

    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30) as smtp:
            smtp.login(smtp_user, smtp_password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(smtp_user, smtp_password)
            smtp.send_message(msg)

    print("EMAIL_SENT")
    print("TO:", to_email)
    print("CSV:", csv_path)
    print("MD:", md_path)


def main():
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["generate", "send"])
    args = parser.parse_args()

    if args.command == "generate":
        print(generate_report())
    else:
        send_email()


if __name__ == "__main__":
    main()
