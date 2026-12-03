from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Match, MatchStatus, Report, ReportType
from app.utils import normalize_text_for_matching


def calculate_similarity(a: str, b: str) -> float:
    a = normalize_text_for_matching(a)
    b = normalize_text_for_matching(b)

    if not a or not b:
        return 0.0

    if a == b:
        return 1.0

    a_words = set(a.split())
    b_words = set(b.split())

    common = a_words.intersection(b_words)

    return len(common) / max(len(a_words.union(b_words)), 1)


def find_and_create_matches_for_report(
    db: Session,
    report: Report,
) -> None:
    """
    Compare a newly created report with opposite report types
    and create possible matches.
    """

    opposite_type = (
        ReportType.FOUND
        if report.report_type == ReportType.LOST
        else ReportType.LOST
    )

    reports = db.scalars(
        select(Report).where(
            Report.report_type == opposite_type,
            Report.id != report.id,
        )
    ).all()

    for other in reports:
        item_score = calculate_similarity(
            report.item_name,
            other.item_name,
        )

        desc_score = calculate_similarity(
            report.description,
            other.description,
        )

        category_score = (
            1.0
            if normalize_text_for_matching(report.category)
            == normalize_text_for_matching(other.category)
            else 0.0
        )

        zone_score = (
            1.0
            if report.campus_zone == other.campus_zone
            else 0.0
        )

        similarity_score = (
            item_score * 0.5
            + desc_score * 0.2
            + category_score * 0.2
            + zone_score * 0.1
        )

        if similarity_score < 0.5:
            continue

        if report.report_type == ReportType.LOST:
            lost_id = report.id
            found_id = other.id
        else:
            lost_id = other.id
            found_id = report.id

        existing = db.scalar(
            select(Match).where(
                Match.lost_report_id == lost_id,
                Match.found_report_id == found_id,
            )
        )

        if existing:
            continue

        match = Match(
            lost_report_id=lost_id,
            found_report_id=found_id,
            similarity_score=similarity_score,
            status=MatchStatus.PENDING,
        )

        db.add(match)