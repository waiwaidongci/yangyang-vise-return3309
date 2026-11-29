"""Fit novelty LOF to robustly scaled baseline readings from one vise family."""

from dataclasses import dataclass

import numpy as np
from sklearn.neighbors import LocalOutlierFactor

from .records import Reading
from .spec import FEATURES, MIN_BASELINE_SESSIONS, READING_LIMITS


@dataclass(slots=True)
class FamilyModel:
    estimator: LocalOutlierFactor
    center: np.ndarray
    scale: np.ndarray
    scaled_baseline: np.ndarray

    def score(self, readings: list[Reading]) -> tuple[np.ndarray, np.ndarray]:
        """Return higher-is-rarer LOF scores and signed local deviations in scale units."""
        scaled = (np.asarray([reading.values for reading in readings]) - self.center) / self.scale
        scores = -self.estimator.score_samples(scaled)
        neighbors = self.estimator.kneighbors(scaled, return_distance=False)
        local_deltas = scaled - np.median(self.scaled_baseline[neighbors], axis=1)
        if not np.isfinite(scores).all() or not np.isfinite(local_deltas).all():
            raise ValueError("台钳读数未生成有限的 LOF 评分或近邻差值。")
        return scores, local_deltas


def fit_family(family: str, baseline: list[Reading], n_neighbors: int) -> FamilyModel:
    if len({reading.session_id for reading in baseline}) < MIN_BASELINE_SESSIONS:
        raise ValueError(f"系列 {family} 至少需要 {MIN_BASELINE_SESSIONS} 个基线场次。")
    if len({reading.values for reading in baseline}) <= n_neighbors:
        raise ValueError(f"系列 {family} 至少需要 {n_neighbors + 1} 组不同的基线读数。")

    values = np.asarray([reading.values for reading in baseline])
    first, center, third = np.percentile(values, [25, 50, 75], axis=0)
    spread = third - first
    resolution = np.asarray([READING_LIMITS[key][2] for key in FEATURES])
    scale = np.maximum(np.where(spread > 0, spread, np.ptp(values, axis=0)), resolution)
    scaled = (values - center) / scale
    estimator = LocalOutlierFactor(n_neighbors=n_neighbors, novelty=True, algorithm="kd_tree", metric="euclidean")
    estimator.fit(scaled)
    return FamilyModel(estimator, center, scale, scaled)
