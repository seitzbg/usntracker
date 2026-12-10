"""Monthly counts and the summary figures shown on the page."""

FULL_MONTHS = 24


def month_add(month, delta):
    """'2026-01' + (-2) -> '2025-11'."""
    year, mon = int(month[:4]), int(month[5:7])
    index = year * 12 + (mon - 1) + delta
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def window(today, full_months=FULL_MONTHS):
    """Months to report for a date: `full_months` complete months, then the current one."""
    current = today.strftime("%Y-%m")
    return [month_add(current, delta) for delta in range(-full_months, 1)]


def build(store, now, full_months=FULL_MONTHS):
    months = window(now, full_months)
    current = months[-1]
    counts = {}
    for month, kind, count in store.monthly_counts(months[0], current):
        counts.setdefault(month, {})[kind] = count

    rows = []
    for month in months:
        by_kind = counts.get(month, {})
        usn = by_kind.get("USN", 0)
        lsn = by_kind.get("LSN", 0)
        rows.append({"month": month, "usn": usn, "lsn": lsn, "total": usn + lsn, "partial": month == current})

    full = rows[:-1]
    total = sum(r["total"] for r in full)
    last12 = sum(r["total"] for r in full[-12:])
    prior12 = sum(r["total"] for r in full[-24:-12])
    peak = max(full, key=lambda r: r["total"])
    summary = {
        "full_months": len(full),
        "first_month": full[0]["month"],
        "last_month": full[-1]["month"],
        "total": total,
        "avg_per_month": round(total / len(full)),
        "last12": last12,
        "prior12": prior12,
        "change_pct": round((last12 / prior12 - 1) * 100) if prior12 else None,
        "peak_month": peak["month"],
        "peak_total": peak["total"],
        "current_month": current,
        "current_total": rows[-1]["total"],
        "through": now.strftime("%Y-%m-%d"),
    }
    return {"months": rows, "summary": summary}
