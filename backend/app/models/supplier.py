import uuid
from sqlalchemy import String, Integer, Numeric
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base

class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255))
    contact_number: Mapped[str | None] = mapped_column(String(32))
    lead_time_days: Mapped[int] = mapped_column(Integer, default=5)
    min_order_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pack_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    credit_terms_days: Mapped[int] = mapped_column(Integer, default=0)

    products = relationship("Product", back_populates="supplier")