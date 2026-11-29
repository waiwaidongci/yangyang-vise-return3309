"""Fit per-family novelty detectors on robustly scaled baseline readings.

两套回位模型共用同一套稳健缩放（中位数 + 四分位距，保留分辨率下限），差异只在
离群估计器：lof 使用局部离群因子，iforest 使用隔离森林。两者都输出越大越异常、
并保持有限的异常分数，后续校准与判定逻辑完全一致，便于盲测对照。
"""

from dataclasses import dataclass

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.neighbors import LocalOutlierFactor, NearestNeighbors

from .records import Reading
from .spec import FEATURES, MIN_BASELINE_SESSIONS, READING_LIMITS


def _robust_scale(values: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    first, center, third = np.percentile(values, [25, 50, 75], axis=0)
    spread = third - first
    resolution = np.asarray([READING_LIMITS[key][2] for key in FEATURES])
    scale = np.maximum(np.where(spread > 0, spread, np.ptp(values, axis=0)), resolution)
    return center, scale, (values - center) / scale


@dataclass(slots=True)
class FamilyModel:
    estimator: object
    center: np.ndarray
    scale: np.ndarray
    scaled_baseline: np.ndarray
    neighbor_index: NearestNeighbors
    n_neighbors: int

    def score(self, readings: list[Reading]) -> tuple[np.ndarray, np.ndarray]:
        """Return higher-is-rarer anomaly scores and signed local deviations in scale units."""
        scaled = (np.asarray([reading.values for reading in readings]) - self.center) / self.scale
        scores = -self.estimator.score_samples(scaled)
        neighbors = self.neighbor_index.kneighbors(scaled, return_distance=False)
        local_deltas = scaled - np.median(self.scaled_baseline[neighbors], axis=1)
        if not np.isfinite(scores).all() or not np.isfinite(local_deltas).all():
            raise ValueError("台钳读数未生成有限的异常评分或近邻差值。")
        return scores, local_deltas


def fit_family(family: str, baseline: list[Reading], model_key: str, n_neighbors: int) -> FamilyModel:
    if len({reading.session_id for reading in baseline}) < MIN_BASELINE_SESSIONS:
        raise ValueError(f"系列 {family} 至少需要 {MIN_BASELINE_SESSIONS} 个基线场次。")
    if len({reading.values for reading in baseline}) <= n_neighbors:
        raise ValueError(f"系列 {family} 至少需要 {n_neighbors + 1} 组不同的基线读数。")

    values = np.asarray([reading.values for reading in baseline])
    center, scale, scaled = _robust_scale(values)
    if model_key == "lof":
        estimator = LocalOutlierFactor(
            n_neighbors=n_neighbors, novelty=True, algorithm="kd_tree", metric="euclidean",
        )
    elif model_key == "iforest":
        estimator = IsolationForest(random_state=20261129)
    else:  # pragma: no cover - 由 resolve_options 兜底
        raise ValueError(f"未知回位模型：{model_key}。")
    estimator.fit(scaled)
    neighbor_index = NearestNeighbors(n_neighbors=n_neighbors, algorithm="kd_tree", metric="euclidean")
    neighbor_index.fit(scaled)
    return FamilyModel(estimator, center, scale, scaled, neighbor_index, n_neighbors)
