"""Times as people and the model see them: always India time, always with the day of the week."""

from datetime import date, datetime
from itertools import groupby
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def now() -> datetime:
    return datetime.now(IST)


def parse(value: str) -> datetime:
    """An API time, or one from the model. Without an offset it is India time."""
    moment = datetime.fromisoformat(value)
    return moment.replace(tzinfo=IST) if moment.tzinfo is None else moment.astimezone(IST)


def for_model(moment: datetime) -> str:
    """Tue 2027-01-05 10:00"""
    return f"{moment.astimezone(IST):%a %Y-%m-%d %H:%M}"


def for_people(moment: datetime) -> str:
    """Tue, 5 Jan, 10:00 AM"""
    local = moment.astimezone(IST)
    return f"{local:%a}, {local.day} {local:%b}, {clock(local)}"


def clock(moment: datetime) -> str:
    return f"{moment.hour % 12 or 12}:{moment:%M %p}"


def day_name(day: date) -> str:
    return f"{day:%a %Y-%m-%d}"


def start_times(starts: list[datetime]) -> dict[str, str]:
    """Half-hourly start times by day, runs joined up: {"Tue 2027-01-05": "09:00-11:30, 14:00"}."""
    days = {}
    for day, group in groupby(sorted(starts), key=lambda s: s.date()):
        runs: list[list[datetime]] = []
        for start in group:
            if runs and (start - runs[-1][-1]).total_seconds() == 1800:
                runs[-1].append(start)
            else:
                runs.append([start])
        days[day_name(day)] = ", ".join(
            f"{run[0]:%H:%M}" if len(run) == 1 else f"{run[0]:%H:%M}-{run[-1]:%H:%M}" for run in runs
        )
    return days
