from datetime import datetime, timezone

from app.srs import compute_sm2_update, format_interval_label


def test_sm2_good_progression():
    now = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    step1 = compute_sm2_update(
        rating=3, repetitions=0, interval_days=0, ease_factor=2.5, lapses=0, now=now
    )
    assert step1.repetitions == 1
    assert step1.interval_days == 1.0

    step2 = compute_sm2_update(
        rating=3,
        repetitions=step1.repetitions,
        interval_days=step1.interval_days,
        ease_factor=step1.ease_factor,
        lapses=step1.lapses,
        now=now,
    )
    assert step2.repetitions == 2
    assert step2.interval_days == 6.0


def test_sm2_again_resets_and_increments_lapses():
    now = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    res = compute_sm2_update(
        rating=1, repetitions=3, interval_days=12.0, ease_factor=2.5, lapses=0, now=now
    )
    assert res.repetitions == 0
    assert res.lapses == 1
    assert res.ease_factor < 2.5
    assert format_interval_label(res.interval_days) == "10 分鐘"
