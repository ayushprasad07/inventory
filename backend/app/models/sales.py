import uuid
from datetime import date
from sqlalchemy import Integer, Date, Boolean, ForeignKey, Numeric, UniqueConstraint, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base

class Sale(Base):
    __tablename__ = "sales"
    __table_args__ = (
        UniqueConstraint("store_id", "product_id", "sale_date", name="uq_sales_store_product_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stores.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    sale_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    quantity_sold: Mapped[int] = mapped_column(Integer, nullable=False)
    selling_price: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    promotion: Mapped[bool] = mapped_column(Boolean, default=False)

    # --- new columns for censored-demand handling ---
    latent_demand: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stockout: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    discount_pct: Mapped[float | None] = mapped_column(Numeric(5, 2), nullable=True)
    split: Mapped[str] = mapped_column(String(16), default="train", index=True)

    store = relationship("Store", back_populates="sales")
    product = relationship("Product", back_populates="sales")