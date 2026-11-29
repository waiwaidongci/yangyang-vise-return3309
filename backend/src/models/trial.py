from sqlalchemy import JSON, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class BlindTrial(Base):
    __tablename__ = 'blind_trials'

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(140))
    dataset_id: Mapped[int] = mapped_column(ForeignKey('datasets.id'), index=True)
    created_by: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    created_at: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), index=True)
    blind_vises: Mapped[list] = mapped_column(JSON)
    model_fingerprints: Mapped[dict] = mapped_column(JSON)
    revealed_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    revealed_by: Mapped[int | None] = mapped_column(ForeignKey('accounts.id'), nullable=True)
    comparison_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
