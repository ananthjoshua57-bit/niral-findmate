import re
import unicodedata
from app.schemas import CampusZone

_WHITESPACE_RE = re.compile(r"\s+")


def normalize_text_for_matching(text: str | None) -> str:
    """Normalize item names or descriptions into clean lowercase Unicode tokens for matching."""
    if not text:
        return ""

    # Normalize Unicode composition (NFC keeps Tamil and other Indic combining marks intact)
    normalized = unicodedata.normalize("NFC", text).strip().lower()

    # Keep Unicode letters (L*), marks (M* for Indic vowel signs/diacritics), numbers (N*), and spaces
    filtered_chars: list[str] = []
    for char in normalized:
        category = unicodedata.category(char)
        if category[0] in {"L", "M", "N"}:
            filtered_chars.append(char)
        else:
            filtered_chars.append(" ")

    return _WHITESPACE_RE.sub(" ", "".join(filtered_chars)).strip()


def sanitize_optional_text(value: str | None, max_length: int | None = None) -> str | None:
    """Trim whitespace from optional text input and return None if empty."""
    if value is None:
        return None

    cleaned = _WHITESPACE_RE.sub(" ", value).strip()
    if not cleaned:
        return None

    if max_length is not None and max_length > 0:
        return cleaned[:max_length]

    return cleaned


def validate_campus_zone(zone: str | CampusZone) -> CampusZone:
    """Validate and coerce a raw string or CampusZone value against the fixed campus zones."""
    if isinstance(zone, CampusZone):
        return zone

    if not isinstance(zone, str) or not zone.strip():
        raise ValueError("Campus zone must be a non-empty valid campus zone.")

    normalized_input = _WHITESPACE_RE.sub(" ", zone).strip().lower()
    for member in CampusZone:
        if member.value.lower() == normalized_input or member.name.lower() == normalized_input:
            return member

    valid_zones = ", ".join(member.value for member in CampusZone)
    raise ValueError(f"Invalid campus zone '{zone}'. Must be one of: {valid_zones}.")