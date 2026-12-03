import hashlib
import hmac
import secrets
from datetime import datetime, timezone
from enum import Enum as PyEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


class UserRole(str, PyEnum):
    STUDENT = "student"
    ADMIN = "admin"


class ReportType(str, PyEnum):
    LOST = "lost"
    FOUND = "found"


class ReportStatus(str, PyEnum):
    OPEN = "open"
    MATCHED = "matched"
    CLAIMED = "claimed"
    RESOLVED = "resolved"
    CLOSED = "closed"


class MatchStatus(str, PyEnum):
    PENDING = "pending"
    UNDER_REVIEW = "under_review"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class ClaimStatus(str, PyEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class User(Base):
    """College student or administrator account."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), deferred=True, nullable=False)
    role: Mapped[UserRole] = mapped_column(
        Enum(UserRole, name="user_role_enum"),
        default=UserRole.STUDENT,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Relationships (no delete-orphan so user removal never destroys historical records)
    reports: Mapped[list["Report"]] = relationship(
        "Report",
        back_populates="user",
    )
    claims: Mapped[list["Claim"]] = relationship(
        "Claim",
        back_populates="claimant",
    )

    def to_public_dict(self) -> dict[str, object]:
        """Serialize only safe, public-facing user attributes."""
        return {
            "id": self.id,
            "name": self.name,
            "role": self.role.value,
            "is_active": self.is_active,
        }


class Report(Base):
    """Lost or found item report submitted on campus."""

    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    report_type: Mapped[ReportType] = mapped_column(
        Enum(ReportType, name="report_type_enum"),
        index=True,
        nullable=False,
    )
    item_name: Mapped[str] = mapped_column(String(150), index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    campus_zone: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    image_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    event_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[ReportStatus] = mapped_column(
        Enum(ReportStatus, name="report_status_enum"),
        default=ReportStatus.OPEN,
        index=True,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    # Relationships (no cascade delete to protect linked matches and claims)
    user: Mapped["User | None"] = relationship("User", back_populates="reports")

    lost_matches: Mapped[list["Match"]] = relationship(
        "Match",
        foreign_keys="Match.lost_report_id",
        back_populates="lost_report",
    )
    found_matches: Mapped[list["Match"]] = relationship(
        "Match",
        foreign_keys="Match.found_report_id",
        back_populates="found_report",
    )

    def to_public_dict(self) -> dict[str, object]:
        """Serialize safe, public-facing report attributes without internal file paths."""
        return {
            "id": self.id,
            "user_id": self.user_id,
            "report_type": self.report_type.value,
            "item_name": self.item_name,
            "description": self.description,
            "category": self.category,
            "campus_zone": self.campus_zone,
            "has_image": bool(self.image_path),
            "event_date": self.event_date,
            "status": self.status.value,
            "created_at": self.created_at,
        }


class Match(Base):
    """Candidate pairing between a lost report and a found report."""

    __tablename__ = "matches"
    __table_args__ = (
        UniqueConstraint(
            "lost_report_id",
            "found_report_id",
            name="uq_lost_found_report_pair",
        ),
        CheckConstraint(
            "lost_report_id != found_report_id",
            name="ck_match_distinct_reports",
        ),
        CheckConstraint(
            "similarity_score >= 0.0 AND similarity_score <= 1.0",
            name="ck_match_similarity_range",
        ),
        Index("ix_matches_status_score", "status", "similarity_score"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    lost_report_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("reports.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    found_report_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("reports.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    similarity_score: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[MatchStatus] = mapped_column(
        Enum(MatchStatus, name="match_status_enum"),
        default=MatchStatus.PENDING,
        index=True,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    # Relationships
    lost_report: Mapped["Report"] = relationship(
        "Report",
        foreign_keys=[lost_report_id],
        back_populates="lost_matches",
    )
    found_report: Mapped["Report"] = relationship(
        "Report",
        foreign_keys=[found_report_id],
        back_populates="found_matches",
    )
    claims: Mapped[list["Claim"]] = relationship(
        "Claim",
        back_populates="match",
    )


class Claim(Base):
    """Ownership verification claim submitted against a candidate match."""

    __tablename__ = "claims"
    __table_args__ = (
        # Enforce uniqueness for active claimants while allowing multiple anonymized (NULL) historical rows
        Index(
            "ix_claims_unique_match_claimant",
            "match_id",
            "claimant_id",
            unique=True,
            sqlite_where=text("claimant_id IS NOT NULL"),
            postgresql_where=text("claimant_id IS NOT NULL"),
        ),
        CheckConstraint(
            "length(verification_answer_hash) > 0",
            name="ck_claim_verification_hash_nonempty",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    match_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("matches.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    claimant_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    # Private fields: deferred from default queries and excluded from public serialization
    verification_answer_hash: Mapped[str] = mapped_column(
        String(255),
        deferred=True,
        nullable=False,
    )
    admin_notes: Mapped[str | None] = mapped_column(
        Text,
        deferred=True,
        nullable=True,
    )

    status: Mapped[ClaimStatus] = mapped_column(
        Enum(ClaimStatus, name="claim_status_enum"),
        default=ClaimStatus.PENDING,
        index=True,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Relationships
    match: Mapped["Match"] = relationship("Match", back_populates="claims")
    claimant: Mapped["User | None"] = relationship("User", back_populates="claims")

    @staticmethod
    def _normalize_answer(answer: str) -> bytes:
        """Normalize whitespace and case before hashing or verifying."""
        return " ".join(answer.strip().lower().split()).encode("utf-8")

    def set_verification_answer(self, plain_answer: str) -> None:
        """Hash and store the claimant's verification answer using salted PBKDF2-SHA256."""
        normalized = self._normalize_answer(plain_answer)
        if not normalized:
            raise ValueError("Verification answer cannot be empty.")

        salt = secrets.token_hex(16)
        iterations = 310_000
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            normalized,
            salt.encode("utf-8"),
            iterations,
        ).hex()
        self.verification_answer_hash = f"pbkdf2_sha256${iterations}${salt}${digest}"

    def verify_answer(self, candidate_answer: str) -> bool:
        """Verify a candidate answer against the stored one-way hash in constant time."""
        normalized = self._normalize_answer(candidate_answer)
        if not normalized or not self.verification_answer_hash:
            return False

        try:
            algorithm, iter_str, salt, stored_digest = self.verification_answer_hash.split("$", 3)
            if algorithm != "pbkdf2_sha256":
                return False
            candidate_digest = hashlib.pbkdf2_hmac(
                "sha256",
                normalized,
                salt.encode("utf-8"),
                int(iter_str),
            ).hex()
            return hmac.compare_digest(candidate_digest, stored_digest)
        except (ValueError, TypeError):
            return False

    def to_public_dict(self) -> dict[str, object]:
        """Serialize safe claim metadata while strictly excluding private verification data."""
        return {
            "id": self.id,
            "match_id": self.match_id,
            "claimant_id": self.claimant_id,
            "status": self.status.value,
            "created_at": self.created_at,
            "reviewed_at": self.reviewed_at,
        }