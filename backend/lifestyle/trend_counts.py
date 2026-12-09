"""Per-day counts behind the Lifestyle trends chart and the wall dashboard.

Lifted out of `backend/routes/lifestyle.py`'s `/trends` so the wall's 12-week
rows count journal entries and applications by exactly the same rule.
"""
from backend.day_boundary import DAY_ROLLOVER_HOUR

# Bucketing shifts the epoch back by the day-rollover hour first, so a row
# just after local midnight still lands in the previous 4am-day.
_ROLLOVER_SECONDS = DAY_ROLLOVER_HOUR * 3600

_QUERIES = {
    'journalEntries': f"""
        SELECT date(created_at - {_ROLLOVER_SECONDS}, 'unixepoch', 'localtime') AS day, COUNT(*) AS count
        FROM journal_entries WHERE created_at >= ? GROUP BY day
    """,
    # An application that went out, not a rejection or an interview reply.
    'applications': f"""
        SELECT date(received_at - {_ROLLOVER_SECONDS}, 'unixepoch', 'localtime') AS day, COUNT(*) AS count
        FROM emails
        WHERE category='job_application' AND job_status='sent' AND received_at >= ?
        GROUP BY day
    """,
}


def day_counts(db, since: int, names=tuple(_QUERIES)) -> dict[str, dict[str, int]]:
    """{'YYYY-MM-DD': {name: count}} for rows at or after unix `since`."""
    out: dict[str, dict[str, int]] = {}
    for name in names:
        for row in db.execute(_QUERIES[name], (since,)).fetchall():
            out.setdefault(row['day'], {})[name] = row['count']
    return out
