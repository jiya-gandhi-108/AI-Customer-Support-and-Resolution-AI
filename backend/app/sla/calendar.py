"""Business-time arithmetic for SLA clocks: working hours, time zones and holidays.

All inputs and outputs are timezone-aware UTC datetimes; the policy's time zone decides which local hours count.
When a policy doesn't use business hours, every minute counts (24/7 support).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MAX_DAYS = 400  # safety bound when a calendar has very few working hours


@dataclass
class BusinessCalendar:
    timezone: str = "UTC"
    use_business_hours: bool = True
    hours: dict[str, list[list[str]]] = field(default_factory=dict)  # {"mon": [["09:00","18:00"]], ...}
    holidays: set[date] = field(default_factory=set)

    @classmethod
    def from_policy(cls, policy) -> BusinessCalendar:
        hols = set()
        for h in policy.holidays or []:
            try:
                hols.add(date.fromisoformat(str(h)[:10]))
            except ValueError:
                continue
        return cls(
            timezone=policy.timezone or "UTC",
            use_business_hours=bool(policy.use_business_hours) and bool(policy.business_hours),
            hours=policy.business_hours or {},
            holidays=hols,
        )

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def _windows(self, day: date) -> list[tuple[datetime, datetime]]:
        """Working windows for a local calendar day, as UTC datetimes."""
        if day in self.holidays:
            return []
        out = []
        for start_s, end_s in self.hours.get(DAYS[day.weekday()], []):
            s = datetime.combine(day, time.fromisoformat(start_s), self.tz)
            e = datetime.combine(day, time.fromisoformat(end_s), self.tz)
            if e > s:
                out.append((s.astimezone(UTC), e.astimezone(UTC)))
        return sorted(out)

    def add_minutes(self, start: datetime, minutes: float) -> datetime:
        """The moment when `minutes` of working time have elapsed after `start`."""
        if not self.use_business_hours:
            return start + timedelta(minutes=minutes)
        remaining = timedelta(minutes=minutes)
        day = start.astimezone(self.tz).date()
        for _ in range(MAX_DAYS):
            for s, e in self._windows(day):
                if e <= start:
                    continue
                s = max(s, start)
                span = e - s
                if remaining <= span:
                    return s + remaining
                remaining -= span
            day += timedelta(days=1)
        return start + timedelta(minutes=minutes)  # degenerate calendar: fall back to wall clock

    def minutes_between(self, a: datetime, b: datetime) -> float:
        """Working minutes from a to b (negative if b < a)."""
        if b < a:
            return -self.minutes_between(b, a)
        if not self.use_business_hours:
            return (b - a).total_seconds() / 60
        total = timedelta()
        day = a.astimezone(self.tz).date()
        last = b.astimezone(self.tz).date()
        while day <= last:
            for s, e in self._windows(day):
                lo, hi = max(s, a), min(e, b)
                if hi > lo:
                    total += hi - lo
            day += timedelta(days=1)
        return total.total_seconds() / 60

    def is_working_time(self, at: datetime) -> bool:
        if not self.use_business_hours:
            return True
        return any(s <= at < e for s, e in self._windows(at.astimezone(self.tz).date()))
