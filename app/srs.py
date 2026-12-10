from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass(frozen=True)
class SRSUpdate:
    repetitions: int
    interval_days: float
    ease_factor: float
    lapses: int
    due_at: str


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def compute_sm2_update(
    *,
    rating: int,
    repetitions: int,
    interval_days: float,
    ease_factor: float,
    lapses: int,
    now: datetime | None = None,
) -> SRSUpdate:
    """Calculate next SM-2 scheduling state from user rating (1..4).

    1 = 忘記 (Again): reset repetitions, review in 10 minutes
    2 = 模糊 (Hard): short interval, slightly reduce ease
    3 = 記得 (Good): standard SM-2 progression (1d -> 6d -> interval * EF)
    4 = 超熟 (Easy): accelerated progression and boost ease
    """
    current_time = now or utc_now()
    next_ease = ease_factor
    next_reps = repetitions
    next_lapses = lapses

    if rating == 1:
        next_reps = 0
        next_lapses += 1
        next_interval = 10 / (24 * 60)  # 10 minutes in days
        next_ease = max(1.3, ease_factor - 0.2)
        due_dt = current_time + timedelta(minutes=10)
    elif rating == 2:
        if repetitions == 0:
            next_interval = 0.5  # 12 hours
        else:
            next_interval = max(1.0, round(interval_days * 1.2, 2))
        next_reps = max(1, repetitions)
        next_ease = max(1.3, ease_factor - 0.15)
        due_dt = current_time + timedelta(days=next_interval)
    elif rating == 3:
        if repetitions == 0:
            next_interval = 1.0
        elif repetitions == 1:
            next_interval = 6.0
        else:
            next_interval = round(interval_days * ease_factor, 2)
        next_reps = repetitions + 1
        due_dt = current_time + timedelta(days=next_interval)
    elif rating == 4:
        if repetitions == 0:
            next_interval = 3.0
        elif repetitions == 1:
            next_interval = 10.0
        else:
            next_interval = round(interval_days * ease_factor * 1.3, 2)
        next_reps = repetitions + 1
        next_ease = min(3.2, ease_factor + 0.15)
        due_dt = current_time + timedelta(days=next_interval)
    else:
        raise ValueError(f"Unsupported rating: {rating}")

    return SRSUpdate(
        repetitions=next_reps,
        interval_days=next_interval,
        ease_factor=round(next_ease, 3),
        lapses=next_lapses,
        due_at=due_dt.isoformat(),
    )


def format_interval_label(interval_days: float) -> str:
    """Format interval in human-readable Traditional Chinese for review buttons."""
    if interval_days < 1 / 24:
        minutes = max(1, round(interval_days * 24 * 60))
        return f"{minutes} 分鐘"
    if interval_days < 1:
        hours = max(1, round(interval_days * 24))
        return f"{hours} 小時"
    days = round(interval_days)
    return f"{days} 天"


def preview_intervals(
    *,
    repetitions: int,
    interval_days: float,
    ease_factor: float,
    lapses: int,
) -> dict[int, str]:
    now = utc_now()
    return {
        rating: format_interval_label(
            compute_sm2_update(
                rating=rating,
                repetitions=repetitions,
                interval_days=interval_days,
                ease_factor=ease_factor,
                lapses=lapses,
                now=now,
            ).interval_days
        )
        for rating in (1, 2, 3, 4)
    }
