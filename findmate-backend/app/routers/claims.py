from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Claim, ClaimStatus, Match, MatchStatus, User
from app.schemas import ClaimCreateRequest, ClaimResponse

router = APIRouter(prefix="/api", tags=["Claims"])


@router.post(
    "/matches/{match_id}/claims",
    response_model=ClaimResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_claim_for_match(
    match_id: int,
    payload: ClaimCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Claim:
    """Submit a private ownership verification claim for a possible match."""
    if match_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Possible match not found.",
        )

    stmt = (
        select(Match)
        .options(
            joinedload(Match.lost_report),
            joinedload(Match.found_report),
        )
        .where(Match.id == match_id)
    )

    try:
        match = db.scalar(stmt)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve possible match. Please try again.",
        ) from exc

    if match is None or match.lost_report is None or match.found_report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Possible match not found.",
        )

    if match.lost_report.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the owner of the lost report can submit a claim for this match.",
        )

    if match.found_report.user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot submit a claim against your own found report.",
        )

    if match.status == MatchStatus.REJECTED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Claims cannot be submitted for a rejected match.",
        )

    try:
        existing_claim = db.scalar(
            select(Claim).where(
                Claim.match_id == match.id,
                Claim.claimant_id == current_user.id,
            )
        )
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to verify existing claims. Please try again.",
        ) from exc

    if existing_claim is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You have already submitted a claim for this possible match.",
        )

    new_claim = Claim(
        match_id=match.id,
        claimant_id=current_user.id,
        status=ClaimStatus.PENDING,
    )
    try:
        new_claim.set_verification_answer(payload.verification_answer)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    try:
        db.add(new_claim)
        db.commit()
        db.refresh(new_claim)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You have already submitted a claim for this possible match.",
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to submit claim. Please try again.",
        ) from exc

    return new_claim


@router.get(
    "/claims/mine",
    response_model=list[ClaimResponse],
    status_code=status.HTTP_200_OK,
)
def list_my_claims(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Claim]:
    """List ownership verification claims submitted by the current user."""
    stmt = (
        select(Claim)
        .where(Claim.claimant_id == current_user.id)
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
            detail="Failed to retrieve your claims. Please try again.",
        ) from exc