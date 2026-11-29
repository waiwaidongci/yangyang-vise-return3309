from sqlalchemy import Boolean, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class LockedPrediction(Base):
    """揭晓前冻结的单条盲测预测。唯一约束保证重试不覆盖已锁好的预测。"""

    __tablename__ = 'locked_predictions'
    __table_args__ = (UniqueConstraint('trial_id', 'model_key', 'reading_id', name='uq_locked_prediction'),)

    id: Mapped[int] = mapped_column(primary_key=True)
    trial_id: Mapped[int] = mapped_column(ForeignKey('blind_trials.id'), index=True)
    model_key: Mapped[str] = mapped_column(String(16), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey('analysis_runs.id'))
    reading_id: Mapped[str] = mapped_column(String(64), index=True)
    vise_id: Mapped[str] = mapped_column(String(64))
    family: Mapped[str] = mapped_column(String(64))
    flagged: Mapped[bool] = mapped_column(Boolean)
    action: Mapped[str] = mapped_column(String(48))
    anomaly_score: Mapped[float] = mapped_column()
    threshold: Mapped[float] = mapped_column()
    locked_at: Mapped[str] = mapped_column(String(32))


class TeardownConclusion(Base):
    """拆检员录入的真机拆检结论；揭晓前只能看到非盲测台钳的判定。"""

    __tablename__ = 'teardown_conclusions'
    __table_args__ = (UniqueConstraint('trial_id', 'reading_id', name='uq_teardown_reading'),)

    id: Mapped[int] = mapped_column(primary_key=True)
    trial_id: Mapped[int] = mapped_column(ForeignKey('blind_trials.id'), index=True)
    reading_id: Mapped[str] = mapped_column(String(64), index=True)
    vise_id: Mapped[str] = mapped_column(String(64))
    finding: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(String(1000))
    inspector_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    created_at: Mapped[str] = mapped_column(String(32))
