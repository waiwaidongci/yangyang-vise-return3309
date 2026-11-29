"""Reproducible maintenance readings from two mechanically distinct vise families."""

from datetime import date, timedelta
from random import Random

from .spec import COLUMNS

_FAMILIES = (
    ("BENCH-100", "V-100", (340.0, 1.200, 0.028)),
    ("BENCH-150", "V-150", (610.0, 2.200, -0.060)),
)

# Same-day candidate readings include normal, slow/high-resistance, offset and
# other unusual combinations. The CSV carries no anomaly labels.
_CANDIDATES = (
    ("BENCH-100", "V-100-01", (343.0, 1.211, 0.025)),
    ("BENCH-100", "V-100-03", (623.0, 2.070, 0.037)),
    ("BENCH-100", "V-100-04", (346.0, 1.190, 0.440)),
    ("BENCH-100", "V-100-05", (173.0, 0.440, 0.032)),
    ("BENCH-150", "V-150-01", (668.0, 2.370, -0.032)),
    ("BENCH-150", "V-150-02", (608.0, 2.234, -0.470)),
    ("BENCH-150", "V-150-04", (884.0, 3.040, -0.033)),
)


def _row(reading_id, vise, family, session, day, split, measurements):
    time, torque, offset = measurements
    return dict(zip(COLUMNS, (
        reading_id, vise, family, session, day.isoformat(), split,
        f"{time:.1f}", f"{torque:.3f}", f"{offset:.3f}",
    )))


def demo_rows() -> list[dict[str, str]]:
    rng = Random(20261129)
    rows = []
    for family, prefix, center in _FAMILIES:
        for split, tag, start, sessions, readings in (
            ("baseline", "B", date(2026, 11, 2), 4, 12),
            ("calibration", "K", date(2026, 11, 12), 10, 4),
        ):
            for index in range(sessions):
                session = f"{tag}-{index + 1:02d}"
                day = start + timedelta(days=index)
                for shot in range(readings):
                    mode = shot % 2
                    vise = f"{prefix}-{shot % 6 + 1:02d}"
                    measurements = (
                        rng.gauss(center[0] + mode * 65, 12),
                        rng.gauss(center[1] + mode * 0.18, 0.038),
                        rng.gauss(center[2] + mode * 0.03, 0.013),
                    )
                    rows.append(_row(
                        f"{prefix}-{session}-{shot + 1:02d}", vise, family, session, day, split, measurements,
                    ))
    for index, (family, vise, measurements) in enumerate(_CANDIDATES, start=1):
        rows.append(_row(f"C-01-{index:02d}", vise, family, "C-01", date(2026, 11, 27), "candidate", measurements))
    return rows
