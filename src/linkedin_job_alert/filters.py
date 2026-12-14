"""User-customizable job classification, filtering, and relevance scoring."""

from __future__ import annotations

import re

from .models import FilterConfig, JobListing
from .recency import is_within_window

_INTERN_RE = re.compile(r"\b(?:intern|internship|co-?op)\b", re.I)
_PART_TIME_RE = re.compile(r"\bpart[\s-]?time\b", re.I)
_CONTRACT_RE = re.compile(r"\b(?:contract|contractor|temporary|freelance)\b", re.I)
_FULL_TIME_RE = re.compile(r"\bfull[\s-]?time\b", re.I)

_REMOTE_RE = re.compile(r"\b(?:fully\s+remote|100%\s+remote|remote|work\s+from\s+home)\b", re.I)
_HYBRID_RE = re.compile(r"\bhybrid\b", re.I)
_ONSITE_RE = re.compile(r"\b(?:on[\s-]?site|in[\s-]?person|in[\s-]?office)\b", re.I)

_SENIOR_TITLE_RE = re.compile(r"\b(?:senior|sr\.?|staff|principal|lead|manager|director|vp|head\s+of|architect)\b", re.I)
_ENTRY_RE = re.compile(r"\b(?:new\s*grad|entry[\s-]?level|junior|jr\.?|early\s+career|associate|university\s+grad)\b", re.I)
_YEARS_EXP_RE = re.compile(
    r"(\d{1,2})\s*\+?\s*(?:[-–to]+\s*\d{1,2}\s*)?years?\s+(?:of\s+)?(?:\w+\s+){0,3}experience",
    re.I,
)


def classify_listing(listing: JobListing) -> JobListing:
    """Populate inferred job_type, work_mode, experience_level, and years_required."""
    title = listing.title or ""
    raw_emp = str(listing.raw.get("employment_type") or listing.raw.get("job_type") or "")
    combined = f"{title}\n{listing.location}\n{listing.description}"

    if _INTERN_RE.search(title) or _INTERN_RE.search(raw_emp):
        listing.job_type = "internship"
    elif _CONTRACT_RE.search(title) or _CONTRACT_RE.search(raw_emp):
        listing.job_type = "contract"
    elif _PART_TIME_RE.search(title) or _PART_TIME_RE.search(raw_emp):
        listing.job_type = "part_time"
    elif _FULL_TIME_RE.search(combined) or listing.job_type == "unknown":
        listing.job_type = "full_time"

    if _HYBRID_RE.search(combined):
        listing.work_mode = "hybrid"
    elif _REMOTE_RE.search(f"{title} {listing.location}") or _REMOTE_RE.search(listing.description[:1200]):
        listing.work_mode = "remote"
    elif _ONSITE_RE.search(combined):
        listing.work_mode = "onsite"

    if _SENIOR_TITLE_RE.search(title):
        listing.experience_level = "senior"
    elif listing.job_type == "internship":
        listing.experience_level = "internship"
    elif _ENTRY_RE.search(combined):
        listing.experience_level = "entry"
    else:
        listing.experience_level = "mid"

    years_found = [int(m.group(1)) for m in _YEARS_EXP_RE.finditer(listing.description)]
    listing.years_required = max(years_found) if years_found else None
    return listing


def _contains_keyword(haystack: str, keyword: str) -> bool:
    kw = keyword.strip()
    if not kw:
        return False
    escaped = re.escape(kw)
    if re.match(r"^\w", kw) and re.search(r"\w$", kw):
        return re.search(rf"\b{escaped}\b", haystack, re.I) is not None
    return kw.lower() in haystack.lower()


def score_listing(listing: JobListing, filters: FilterConfig) -> JobListing:
    """Compute a 0-100 relevance score and record matched keywords."""
    haystack = f"{listing.title}\n{listing.company}\n{listing.description}"
    pool = list(dict.fromkeys([*filters.required_keywords, *filters.any_keywords]))
    if not pool:
        listing.match_score = 100.0
        listing.matched_keywords = []
        return listing

    matched = [kw for kw in pool if _contains_keyword(haystack, kw)]
    listing.matched_keywords = matched
    listing.match_score = round((len(matched) / len(pool)) * 100.0, 1)
    return listing


def matches_filters(
    listing: JobListing,
    filters: FilterConfig,
    *,
    include_unknown_age_override: bool | None = None,
    skip_description_checks: bool = False,
    reclassify: bool = True,
) -> tuple[bool, str | None]:
    """Evaluate a listing against all configured 24h and user customization filters."""
    if reclassify:
        classify_listing(listing)
    score_listing(listing, filters)

    allow_unknown = filters.include_unknown_age if include_unknown_age_override is None else include_unknown_age_override
    if not is_within_window(
        listing,
        max_age_hours=filters.max_age_hours,
        include_unknown_age=allow_unknown,
    ):
        return False, "outside_time_window"

    if filters.job_types and listing.job_type not in filters.job_types:
        return False, f"job_type={listing.job_type}"

    company_lower = listing.company.lower()
    if filters.include_companies and not any(c.lower() in company_lower for c in filters.include_companies):
        return False, "company_not_in_allowlist"
    if any(c.lower() in company_lower for c in filters.exclude_companies):
        return False, "company_excluded"

    title = listing.title
    for bad in filters.exclude_title_keywords:
        if _contains_keyword(title, bad):
            return False, f"excluded_title_keyword={bad}"

    if skip_description_checks:
        return True, None

    if filters.work_modes and listing.work_mode not in filters.work_modes:
        return False, f"work_mode={listing.work_mode}"

    if filters.experience_levels and listing.experience_level not in filters.experience_levels:
        return False, f"experience_level={listing.experience_level}"

    if (
        filters.max_years_experience is not None
        and listing.years_required is not None
        and listing.years_required > filters.max_years_experience
    ):
        return False, f"years_required={listing.years_required}"

    combined = f"{listing.title}\n{listing.company}\n{listing.location}\n{listing.description}"
    for bad in filters.exclude_keywords:
        if _contains_keyword(combined, bad):
            return False, f"excluded_keyword={bad}"

    for req in filters.required_keywords:
        if not _contains_keyword(combined, req):
            return False, f"missing_required_keyword={req}"

    if filters.any_keywords and not any(_contains_keyword(combined, kw) for kw in filters.any_keywords):
        return False, "no_any_keywords_matched"

    if listing.match_score < filters.min_match_score:
        return False, f"score_below_min={listing.match_score}"

    return True, None


def filter_listings(
    listings: list[JobListing],
    filters: FilterConfig,
    *,
    include_unknown_age_override: bool | None = None,
    skip_description_checks: bool = False,
    reclassify: bool = True,
) -> list[JobListing]:
    """Filter, deduplicate by job_id, and rank listings by recency and match score."""
    deduped: dict[str, JobListing] = {}
    for item in listings:
        ok, _ = matches_filters(
            item,
            filters,
            include_unknown_age_override=include_unknown_age_override,
            skip_description_checks=skip_description_checks,
            reclassify=reclassify,
        )
        if not ok:
            continue
        existing = deduped.get(item.job_id)
        if existing is None or len(item.description) > len(existing.description):
            deduped[item.job_id] = item

    return sorted(
        deduped.values(),
        key=lambda j: (
            j.age_hours if j.age_hours is not None else 999999.0,
            -j.match_score,
        ),
    )
