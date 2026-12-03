from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import get_current_active_admin
from app.models import (
    Claim,
    ClaimStatus,
    Match,
    MatchStatus,
    Report,
    ReportStatus,
    User,
)
from app.schemas import (
    AdminClaimStatusUpdate,
    AdminReportStatusUpdate,
    ClaimResponse,
    ReportPublicResponse,
)

router = APIRouter(prefix="/api/admin", tags=["Admin"])


def _acquire_sqlite_write_lock(db: Session) -> None:
    """Acquire an immediate SQLite write lock before reading state when no transaction is active."""
    bind = db.get_bind()
    if bind is None or bind.dialect.name != "sqlite":
        return

    if not db.in_transaction():
        db.execute(text("BEGIN IMMEDIATE"))


@router.get(
    "/reports",
    response_model=list[ReportPublicResponse],
    status_code=status.HTTP_200_OK,
)
def list_all_reports_admin(
    current_admin: Annotated[User, Depends(get_current_active_admin)],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Report]:
    """List all campus lost and found reports for administrative review."""
    stmt = (
        select(Report)
        .order_by(Report.created_at.desc(), Report.id.desc())
        .offset(offset)
        .limit(limit)
    )

    try:
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve reports. Please try again.",
        ) from exc


@router.get(
    "/claims",
    response_model=list[ClaimResponse],
    status_code=status.HTTP_200_OK,
)
def list_all_claims_admin(
    current_admin: Annotated[User, Depends(get_current_active_admin)],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Claim]:
    """List all submitted ownership claims without exposing private verification hashes or notes."""
    stmt = (
        select(Claim)
        .order_by(Claim.created_at.desc(), Claim.id.desc())
        .offset(offset)
        .limit(limit)
    )

    try:
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve claims. Please try again.",
        ) from exc


@router.patch(
    "/claims/{claim_id}",
    response_model=ClaimResponse,
    status_code=status.HTTP_200_OK,
)
def review_claim_admin(
    claim_id: int,
    payload: AdminClaimStatusUpdate,
    current_admin: Annotated[User, Depends(get_current_active_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> Claim:
    """Approve or reject a pending claim based on explicit administrator review."""
    if claim_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Claim not found.",
        )

    bind = db.get_bind()
    use_row_lock = bind is not None and bind.dialect.name != "sqlite"

    try:
        _acquire_sqlite_write_lock(db)

        stmt = (
            select(Claim)
            .options(
                joinedload(Claim.match).joinedload(Match.lost_report),
                joinedload(Claim.match).joinedload(Match.found_report),
            )
            .where(Claim.id == claim_id)
        )
        if use_row_lock:
            stmt = stmt.with_for_update()

        claim = db.scalar(stmt)

        if claim is None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Claim not found.",
            )

        if claim.status != ClaimStatus.PENDING:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot update a claim that has already been {claim.status.value}.",
            )

        if payload.status == ClaimStatus.APPROVED:
            if claim.match is None:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Cannot approve a claim without an associated match.",
                )

            if claim.match.status in {MatchStatus.CONFIRMED, MatchStatus.REJECTED}:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Cannot approve a claim on a match that is already "
                        f"{claim.match.status.value}."
                    ),
                )

            existing_approved_count = (
                db.scalar(
                    select(func.count(Claim.id)).where(
                        Claim.match_id == claim.match_id,
                        Claim.id != claim.id,
                        Claim.status == ClaimStatus.APPROVED,
                    )
                )
                or 0
            )
            if existing_approved_count > 0:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Another claim for this match has already been approved.",
                )

            if (
                claim.match.lost_report is None
                or claim.match.found_report is None
                or claim.match.lost_report.status
                in {ReportStatus.CLAIMED, ReportStatus.RESOLVED, ReportStatus.CLOSED}
                or claim.match.found_report.status
                in {ReportStatus.CLAIMED, ReportStatus.RESOLVED, ReportStatus.CLOSED}
            ):
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Cannot approve a claim when one or both linked reports are "
                        "already claimed, resolved, or closed."
                    ),
                )

            claim.match.status = MatchStatus.CONFIRMED
            claim.match.lost_report.status = ReportStatus.CLAIMED
            claim.match.found_report.status = ReportStatus.CLAIMED

        claim.status = payload.status
        claim.reviewed_at = datetime.now(timezone.utc)
        if payload.admin_notes is not None:
            claim.admin_notes = payload.admin_notes

        db.commit()
        db.refresh(claim)
        return claim
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update claim status. Please try again.",
        ) from exc


@router.patch(
    "/reports/{report_id}/status",
    response_model=ReportPublicResponse,
    status_code=status.HTTP_200_OK,
)
def update_report_status_admin(
    report_id: int,
    payload: AdminReportStatusUpdate,
    current_admin: Annotated[User, Depends(get_current_active_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> Report:
    """Update a report's lifecycle status as an administrator."""
    if report_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found.",
        )

    try:
        report = db.scalar(select(Report).where(Report.id == report_id))
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve report. Please try again.",
        ) from exc

    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found.",
        )

    if report.status == ReportStatus.CLOSED and payload.status != ReportStatus.CLOSED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Closed reports cannot be transitioned to another status.",
        )

    if report.status == payload.status:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Report status is already '{payload.status.value}'.",
        )

    report.status = payload.status

    try:
        db.commit()
        db.refresh(report)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update report status. Please try again.",
        ) from exc

    return report