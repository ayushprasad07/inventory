import uuid
from datetime import date, datetime
from sqlalchemy import String, Date, DateTime, ForeignKey, Integer, Numeric, JSON
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base

class ForecastRun(Base):
    __tablename__ = "forecast_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stores.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    model_name: Mapped[str] = mapped_column(String(64))            # "prophet" | "lightgbm"
    model_version: Mapped[str] = mapped_column(String(32), default="v1")
    trained_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    train_window_start: Mapped[date] = mapped_column(Date)
    train_window_end: Mapped[date] = mapped_column(Date)
    params_json: Mapped[dict | None] = mapped_column(JSON)
    metrics_json: Mapped[dict | None] = mapped_column(JSON)        # {"mape": 0.14, "wape": 0.11}

    forecasts = relationship("Forecast", back_populates="run")

class Forecast(Base):
    __tablename__ = "forecasts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("forecast_runs.id", ondelete="CASCADE"), index=True
    )
    forecast_date: Mapped[date] = mapped_column(Date, index=True)
    predicted_qty: Mapped[float] = mapped_column(Numeric(12, 2))
    lower_bound: Mapped[float | None] = mapped_column(Numeric(12, 2))
    upper_bound: Mapped[float | None] = mapped_column(Numeric(12, 2))
    actual_qty: Mapped[float | None] = mapped_column(Numeric(12, 2))   # filled later

    run = relationship("ForecastRun", back_populates="forecasts")