from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, aliased, joinedload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Match, Report, User
from app.schemas import MatchListResponse, MatchResponse

router = APIRouter(prefix="/api/matches", tags=["Matches"])


@router.get(
    "",
    response_model=MatchListResponse,
    status_code=status.HTTP_200_OK,
)
def list_user_matches(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MatchListResponse:
    """List possible matches involving at least one report owned by the current user."""
    lost_report_alias = aliased(Report)
    found_report_alias = aliased(Report)

    ownership_filter = or_(
        lost_report_alias.user_id == current_user.id,
        found_report_alias.user_id == current_user.id,
    )

    try:
        count_stmt = (
            select(func.count(Match.id))
            .join(lost_report_alias, Match.lost_report_id == lost_report_alias.id)
            .join(found_report_alias, Match.found_report_id == found_report_alias.id)
            .where(ownership_filter)
        )
        total = db.scalar(count_stmt) or 0

        stmt = (
            select(Match)
            .join(lost_report_alias, Match.lost_report_id == lost_report_alias.id)
            .join(found_report_alias, Match.found_report_id == found_report_alias.id)
            .options(
                joinedload(Match.lost_report),
                joinedload(Match.found_report),
            )
            .where(ownership_filter)
            .order_by(Match.created_at.desc(), Match.id.desc())
            .offset(offset)
            .limit(limit)
        )
        matches = list(db.scalars(stmt).unique().all())
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve possible matches. Please try again.",
        ) from exc

    return MatchListResponse(
        total=total,
        matches=[MatchResponse.model_validate(match) for match in matches],
    )


@router.get(
    "/{match_id}",
    response_model=MatchResponse,
    status_code=status.HTTP_200_OK,
)
def get_match_by_id(
    match_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Match:
    """Retrieve one possible match if the current user owns at least one linked report."""
    if match_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Possible match not found.",
        )

    lost_report_alias = aliased(Report)
    found_report_alias = aliased(Report)

    stmt = (
        select(Match)
        .join(lost_report_alias, Match.lost_report_id == lost_report_alias.id)
        .join(found_report_alias, Match.found_report_id == found_report_alias.id)
        .options(
            joinedload(Match.lost_report),
            joinedload(Match.found_report),
        )
        .where(
            Match.id == match_id,
            or_(
                lost_report_alias.user_id == current_user.id,
                found_report_alias.user_id == current_user.id,
            ),
        )
    )

    try:
        match = db.scalar(stmt)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve the possible match. Please try again.",
        ) from exc

    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Possible match not found.",
        )

    return match