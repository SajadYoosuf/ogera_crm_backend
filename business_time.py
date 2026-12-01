"""The business clock: "today" and date ranges follow the server's own local time zone.

Nothing here is hardcoded to India any more. The offset is read from the machine the API runs on
(`datetime.now().astimezone()`), so a server in UTC uses UTC days, and a server set to IST uses IST days.
Keep the server's time zone set to the company's zone when day boundaries must match local work hours.

The function names keep the old `ist_` prefix so existing callers do not change; they mean "business clock".
Stored timestamps are naive UTC, as before.
"""
import datetime


def server_offset() -> datetime.timedelta:
    """The server's current UTC offset (zero on a UTC server)."""
    offset = datetime.datetime.now().astimezone().utcoffset()
    return offset or datetime.timedelta(0)


def ist_now() -> datetime.datetime:
    """The current business wall-clock time as a naive datetime, the form due times are stored in."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + server_offset()


def today_ist() -> datetime.date:
    return ist_now().date()


def ist_day_start_utc(day: datetime.date) -> datetime.datetime:
    """Midnight of `day` in the server's zone, as the naive UTC value that created_at and changed_at store."""
    return datetime.datetime.combine(day, datetime.time.min) - server_offset()


def ist_day_bounds(day: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """Return the UTC start and exclusive end for one business calendar day."""
    start = ist_day_start_utc(day)
    return start, start + datetime.timedelta(days=1)
