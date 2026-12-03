from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from app.models import ClaimStatus, MatchStatus, ReportStatus, ReportType, UserRole


class CampusZone(str, Enum):
    """Fixed campus zones supported by FINDMATE."""

    MAIN_BLOCK = "Main Block"
    LIBRARY = "Library"
    CANTEEN = "Canteen"
    AUDITORIUM = "Auditorium"
    PLAYGROUND = "Playground"
    LABS = "Labs"
    PARKING = "Parking"
    OTHER = "Other"


# ==============================================================================
# 1. USER SCHEMAS
# ==============================================================================


class UserRegisterRequest(BaseModel):
    """Input schema for college user registration."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr = Field(..., max_length=255)
    password: str = Field(..., min_length=8, max_length=128)


class UserLoginRequest(BaseModel):
    """Input schema for user login."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    email: EmailStr = Field(..., max_length=255)
    password: str = Field(..., min_length=1, max_length=128)


class UserPublicResponse(BaseModel):
    """Safe public/authenticated user response without sensitive credentials."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: EmailStr
    role: UserRole
    is_active: bool
    created_at: datetime


# ==============================================================================
# 2. REPORT SCHEMAS
# ==============================================================================


class ReportCreateBase(BaseModel):
    """Shared input fields for creating a lost or found report."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    item_name: str = Field(..., min_length=2, max_length=150)
    description: str = Field(..., min_length=10, max_length=2000)
    category: str = Field(..., min_length=2, max_length=80)
    campus_zone: CampusZone
    event_date: datetime


class LostReportCreate(ReportCreateBase):
    """Input schema for submitting a lost item report."""

    report_type: Literal[ReportType.LOST] = ReportType.LOST


class FoundReportCreate(ReportCreateBase):
    """Input schema for submitting a found item report."""

    report_type: Literal[ReportType.FOUND] = ReportType.FOUND


class ReportUpdate(BaseModel):
    """Input schema for updating an existing report by its owner."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    item_name: str | None = Field(default=None, min_length=2, max_length=150)
    description: str | None = Field(default=None, min_length=10, max_length=2000)
    category: str | None = Field(default=None, min_length=2, max_length=80)
    campus_zone: CampusZone | None = None
    event_date: datetime | None = None

    @model_validator(mode="after")
    def validate_at_least_one_field(self) -> "ReportUpdate":
        """Reject empty update payloads where no updatable field was supplied."""
        if not self.model_fields_set or all(
            getattr(self, field) is None for field in self.model_fields_set
        ):
            raise ValueError("At least one valid field must be provided for update.")
        return self


class ReportPublicResponse(BaseModel):
    """Public report response; omits internal filesystem image_path."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int | None
    report_type: ReportType
    item_name: str
    description: str
    category: str
    campus_zone: CampusZone
    event_date: datetime
    status: ReportStatus
    created_at: datetime
    image_path: str | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def has_image(self) -> bool:
        """Indicate whether an image was uploaded without exposing the server file path."""
        return bool(self.image_path)


class MyReportsResponse(BaseModel):
    """Response listing reports submitted by the authenticated user."""

    total: int = Field(..., ge=0)
    reports: list[ReportPublicResponse]


# ==============================================================================
# 3. MATCH SCHEMAS
# ==============================================================================


class MatchResponse(BaseModel):
    """Candidate match response explicitly labeled as a possible match, not confirmed ownership."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    lost_report_id: int
    found_report_id: int
    similarity_score: float = Field(..., ge=0.0, le=1.0)
    status: MatchStatus
    created_at: datetime
    match_label: Literal["Possible match — ownership not confirmed"] = (
        "Possible match — ownership not confirmed"
    )
    ownership_confirmed: Literal[False] = False
    lost_report: ReportPublicResponse | None = None
    found_report: ReportPublicResponse | None = None


class MatchListResponse(BaseModel):
    """Paginated or filtered list of candidate possible matches."""

    total: int = Field(..., ge=0)
    notice: Literal[
        "All listed matches are possible candidates only and do not confirm ownership."
    ] = "All listed matches are possible candidates only and do not confirm ownership."
    matches: list[MatchResponse]


# ==============================================================================
# 4. CLAIM SCHEMAS
# ==============================================================================


class ClaimCreateRequest(BaseModel):
    """Input schema for submitting an ownership verification claim on a possible match."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    match_id: int = Field(..., gt=0)
    verification_answer: str = Field(..., min_length=2, max_length=500)

    @field_validator("verification_answer")
    @classmethod
    def validate_non_blank_answer(cls, value: str) -> str:
        normalized = " ".join(value.strip().split())
        if not normalized:
            raise ValueError("Verification answer cannot be blank.")
        return normalized


class ClaimResponse(BaseModel):
    """Safe claim response for claimants; excludes verification_answer_hash and admin_notes."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    match_id: int
    claimant_id: int | None
    status: ClaimStatus
    created_at: datetime
    reviewed_at: datetime | None = None


class AdminClaimReviewResponse(BaseModel):
    """Admin-only claim review response; includes admin_notes but never verification hashes/answers."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    match_id: int
    claimant_id: int | None
    status: ClaimStatus
    admin_notes: str | None = None
    created_at: datetime
    reviewed_at: datetime | None = None
    claimant: UserPublicResponse | None = None
    match: MatchResponse | None = None


# ==============================================================================
# 5. ADMIN ACTION SCHEMAS
# ==============================================================================


class AdminReportStatusUpdate(BaseModel):
    """Admin input schema for updating a report's lifecycle status."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    status: ReportStatus


class AdminClaimStatusUpdate(BaseModel):
    """Admin input schema for approving or rejecting a claim with optional review notes."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    status: Literal[ClaimStatus.APPROVED, ClaimStatus.REJECTED]
    admin_notes: str | None = Field(default=None, max_length=2000)