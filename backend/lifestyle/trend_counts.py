"""Weekly counts of journal entries written and job applications sent.

The SQL half of `GET /api/lifestyle/trends` (bucketing is pure, in
`trends.py`), moved out of the route so the wall dashboard (`backend/wall.py`)
reads exactly the same numbers as the Lifestyle chart rather than a copy that
drifts.

Applications come from the email classifier — `category='job_application'`
with `job_status='sent'`, i.e. an application that went out, not a rejection
or an interview reply coming back. Days are local 4am days, not UTC: an entry
written at 11pm belongs to that evening's week.
"""
from datetime import date, timedelta

from backend.day_boundary import DAY_ROLLOVER_HOUR, day_bounds, day_key_for
from backend.lifestyle.trends import week_start, weekly_series


def weekly_counts(db, weeks: int, today: date | None = None) -> list[dict]:
    """`weeks` consecutive Monday-start weeks ending with today's, each
    {weekStart, journalEntries, applications}, zeros included."""
    today = today or date.fromisoformat(day_key_for())
    window_start = week_start(today) - timedelta(weeks=weeks - 1)
    # 4am local boundary of the first day in the window; the columns are unix ints.
    since = day_bounds(window_start.isoformat())[0]

    day_counts: dict[str, dict[str, int]] = {}
    rollover_seconds = DAY_ROLLOVER_HOUR * 3600

    def collect(name: str, sql: str) -> None:
        for row in db.execute(sql, (since,)).fetchall():
            day_counts.setdefault(row['day'], {})[name] = row['count']

    # Bucketing shifts the epoch back by the day-rollover hour first, so a row
    # just after local midnight still lands in the previous 4am-day.
    collect('journalEntries', f"""
        SELECT date(created_at - {rollover_seconds}, 'unixepoch', 'localtime') AS day, COUNT(*) AS count
        FROM journal_entries WHERE created_at >= ? GROUP BY day
    """)
    collect('applications', f"""
        SELECT date(received_at - {rollover_seconds}, 'unixepoch', 'localtime') AS day, COUNT(*) AS count
        FROM emails
        WHERE category='job_application' AND job_status='sent' AND received_at >= ?
        GROUP BY day
    """)

    # weekly_series only emits the series it saw, so name them here — a stretch
    # with no applications at all must still draw a zero line, not vanish.
    for key in ('applications', 'journalEntries'):
        day_counts.setdefault(today.isoformat(), {}).setdefault(key, 0)

    return weekly_series(day_counts, today, weeks)
