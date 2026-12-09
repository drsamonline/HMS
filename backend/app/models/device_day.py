"""HHMS Device Day (census) ORM model.

A device-day is a **daily census**, not an event: one row per inpatient per day,
saying which devices that patient was on that day. VAP, CAUTI and bloodstream-infection
rates are all reported per 1,000 device-days, so the denominator has to be a day count
per device - and a day on which nobody was on a ventilator is a fact worth recording,
which is why a row exists even when all three flags are false.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class DeviceDay(Base):
    """One inpatient's device status on one calendar day."""

    __tablename__ = "DeviceDay"
    __table_args__ = (
        UniqueConstraint(
            "admission_id",
            "census_date",
            name="uq_DeviceDay_admission_id_census_date",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    admission_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("Admission.id", name="fk_device_day_admission"),
        nullable=False,
        index=True,
    )
    #: The census day, stored at midnight in the hospital's timezone.
    census_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    ventilator: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    urinary_catheter: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    central_line: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    recorded_by: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("User.id", name="fk_device_day_recorded_by"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


__all__ = ["DeviceDay"]
