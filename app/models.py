import uuid
from datetime import datetime, timezone
from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class UserNode(Base):
    """Equal peer-to-peer industrial node (factory, dealer, or repair shop)."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    clerk_user_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True, unique=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    factory_name: Mapped[str] = mapped_column(String(200), nullable=False)
    node_type: Mapped[str] = mapped_column(String(40), nullable=False)  # factory | dealer | repair_shop
    contact_number: Mapped[str] = mapped_column(String(40), nullable=False)
    gst_number: Mapped[str] = mapped_column(String(40), default="")
    address: Mapped[str] = mapped_column(String(300), default="")
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    location_source: Mapped[str] = mapped_column(String(30), default="seeded")  # gps_pin | geocoded | manual_cluster | seeded
    location_verified: Mapped[bool] = mapped_column(default=False)

    parts: Mapped[list["SparePart"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan"
    )


class EquivalentPart(Base):
    """Cross-brand equivalence groups (e.g., EQ_BEARING_6205_2RS)."""

    __tablename__ = "equivalents"

    canonical_sku: Mapped[str] = mapped_column(String(140), primary_key=True)
    part_code_normalized: Mapped[str] = mapped_column(String(100), default="", index=True)
    group_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    brand: Mapped[str] = mapped_column(String(80), nullable=False)
    category: Mapped[str] = mapped_column(String(80), default="Industrial Spare")
    specs: Mapped[str] = mapped_column(Text, default="")
    aliases: Mapped[str] = mapped_column(Text, default="")


class SparePart(Base):
    """Normalized spare-part inventory owned by any user node."""

    __tablename__ = "spare_parts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_sku: Mapped[str] = mapped_column(String(140), nullable=False, index=True)
    part_code_normalized: Mapped[str] = mapped_column(String(100), default="", index=True)
    brand: Mapped[str] = mapped_column(String(80), default="Generic")
    category: Mapped[str] = mapped_column(String(80), default="Industrial Spare")
    specs: Mapped[str] = mapped_column(Text, default="")
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    source_type: Mapped[str] = mapped_column(String(30), default="whatsapp_text")  # image | csv | whatsapp_text
    extraction_model: Mapped[str] = mapped_column(String(80), default="rapidfuzz-hybrid")
    raw_json_payload: Mapped[str] = mapped_column(Text, default="{}")
    image_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    owner: Mapped["UserNode"] = relationship(back_populates="parts")
