from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Report, ReportStatus, ReportType, User
from app.schemas import (
    CampusZone,
    FoundReportCreate,
    LostReportCreate,
    MyReportsResponse,
    ReportPublicResponse,
    ReportUpdate,
)
from app.services.matching import find_and_create_matches_for_report
from app.services.storage import delete_stored_image, save_uploaded_image
from app.utils import sanitize_optional_text

router = APIRouter(prefix="/api/reports", tags=["Reports"])

IMMUTABLE_REPORT_STATUSES: frozenset[ReportStatus] = frozenset(
    {ReportStatus.CLAIMED, ReportStatus.RESOLVED, ReportStatus.CLOSED}
)


def _create_report(
    *,
    db: Session,
    current_user: User,
    report_type: ReportType,
    item_name: str,
    description: str,
    category: str,
    campus_zone: CampusZone,
    event_date: datetime,
) -> Report:
    """Persist a new lost or found report owned by the authenticated user and generate candidate matches."""
    new_report = Report(
        user_id=current_user.id,
        report_type=report_type,
        item_name=item_name,
        description=description,
        category=category,
        campus_zone=campus_zone.value,
        event_date=event_date,
        status=ReportStatus.OPEN,
    )

    try:
        db.add(new_report)
        db.flush()
        find_and_create_matches_for_report(db, new_report)
        db.commit()
        db.refresh(new_report)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save the report. Please try again.",
        ) from exc

    return new_report


@router.post(
    "/lost",
    response_model=ReportPublicResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_lost_report(
    payload: LostReportCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Report:
    """Create a new lost-item report for the authenticated user."""
    return _create_report(
        db=db,
        current_user=current_user,
        report_type=ReportType.LOST,
        item_name=payload.item_name,
        description=payload.description,
        category=payload.category,
        campus_zone=payload.campus_zone,
        event_date=payload.event_date,
    )


@router.post(
    "/found",
    response_model=ReportPublicResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_found_report(
    payload: FoundReportCreate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Report:
    """Create a new found-item report for the authenticated user."""
    return _create_report(
        db=db,
        current_user=current_user,
        report_type=ReportType.FOUND,
        item_name=payload.item_name,
        description=payload.description,
        category=payload.category,
        campus_zone=payload.campus_zone,
        event_date=payload.event_date,
    )


@router.get(
    "/search",
    response_model=list[ReportPublicResponse],
    status_code=status.HTTP_200_OK,
)
def search_reports(
    db: Annotated[Session, Depends(get_db)],
    item_name: Annotated[str | None, Query(max_length=150)] = None,
    category: Annotated[str | None, Query(max_length=80)] = None,
    campus_zone: CampusZone | None = None,
    report_type: ReportType | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Report]:
    """Search public campus reports using optional filters and pagination."""
    stmt = select(Report)

    cleaned_item_name = sanitize_optional_text(item_name, max_length=150)
    if cleaned_item_name is not None:
        stmt = stmt.where(Report.item_name.ilike(f"%{cleaned_item_name}%"))

    cleaned_category = sanitize_optional_text(category, max_length=80)
    if cleaned_category is not None:
        stmt = stmt.where(Report.category.ilike(f"%{cleaned_category}%"))

    if campus_zone is not None:
        stmt = stmt.where(Report.campus_zone == campus_zone.value)

    if report_type is not None:
        stmt = stmt.where(Report.report_type == report_type)

    stmt = (
        stmt.order_by(Report.created_at.desc(), Report.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return list(db.scalars(stmt).all())


@router.get(
    "/mine",
    response_model=MyReportsResponse,
    status_code=status.HTTP_200_OK,
)
def list_my_reports(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MyReportsResponse:
    """List reports created by the currently authenticated user."""
    total = (
        db.scalar(
            select(func.count(Report.id)).where(Report.user_id == current_user.id)
        )
        or 0
    )

    stmt = (
        select(Report)
        .where(Report.user_id == current_user.id)
        .order_by(Report.created_at.desc(), Report.id.desc())
        .offset(offset)
        .limit(limit)
    )
    reports = list(db.scalars(stmt).all())

    return MyReportsResponse(
        total=total,
        reports=[ReportPublicResponse.model_validate(report) for report in reports],
    )


@router.get(
    "/{report_id}",
    response_model=ReportPublicResponse,
    status_code=status.HTTP_200_OK,
)
def get_report_by_id(
    report_id: int,
    db: Annotated[Session, Depends(get_db)],
) -> Report:
    """Retrieve a single public report by its ID."""
    if report_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found.",
        )

    report = db.scalar(select(Report).where(Report.id == report_id))
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found.",
        )

    return report


@router.patch(
    "/{report_id}",
    response_model=ReportPublicResponse,
    status_code=status.HTTP_200_OK,
)
def update_report(
    report_id: int,
    payload: ReportUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Report:
    """Allow only the report's owner to update mutable details of an active report."""
    if report_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found.",
        )

    report = db.scalar(select(Report).where(Report.id == report_id))
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found.",
        )

    if report.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to update this report.",
        )

    if report.status in IMMUTABLE_REPORT_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot modify a report with status '{report.status.value}'.",
        )

    update_data = payload.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        if value is None:
            continue
        if field == "campus_zone" and isinstance(value, CampusZone):
            setattr(report, field, value.value)
        else:
            setattr(report, field, value)

    try:
        db.commit()
        db.refresh(report)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update the report. Please try again.",
        ) from exc

    return report


@router.post(
    "/{report_id}/image",
    response_model=ReportPublicResponse,
    status_code=status.HTTP_200_OK,
)
async def upload_report_image(
    report_id: int,
    file: Annotated[UploadFile, File(...)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Report:
    """Upload or replace the image for an active report owned by the authenticated user."""
    if report_id <= 0:
        await file.close()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found.",
        )

    report = db.scalar(select(Report).where(Report.id == report_id))
    if report is None:
        await file.close()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found.",
        )

    if report.user_id != current_user.id:
        await file.close()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to upload an image for this report.",
        )

    if report.status in IMMUTABLE_REPORT_STATUSES:
        await file.close()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot modify image for a report with status '{report.status.value}'.",
        )

    previous_image_path = report.image_path
    saved_filename = await save_uploaded_image(file)
    report.image_path = saved_filename

    try:
        db.commit()
        db.refresh(report)
    except SQLAlchemyError as exc:
        db.rollback()
        delete_stored_image(saved_filename)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to attach image to the report. Please try again.",
        ) from exc

    if previous_image_path and previous_image_path != saved_filename:
        delete_stored_image(previous_image_path)

    return report