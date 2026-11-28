import html
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

mcp = FastMCP("Job Search MCP Server")

REMOTIVE_JOBS_URL = "https://remotive.com/api/remote-jobs"
REMOTIVE_CATEGORIES_URL = "https://remotive.com/api/remote-jobs/categories"
REMOTEOK_JOBS_URL = "https://remoteok.com/api"
JSEARCH_JOBS_URL = "https://jsearch.p.rapidapi.com/search-v2"
JSEARCH_API_HOST = "jsearch.p.rapidapi.com"
ADZUNA_JOBS_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/1"
ADZUNA_MAX_RESULTS = 50
# Providers that already filter by location on their side; re-filtering their
# results with a plain substring check drops valid matches (e.g. "Bengaluru"
# vs "Bangalore").
LOCATION_AWARE_SOURCES = {"JSearch", "Adzuna"}
REMOTEOK_SOURCE_URL = "https://remoteok.com/"
REQUEST_TIMEOUT_SECONDS = 20
JSEARCH_TIMEOUT_SECONDS = 45
MAX_RESULT_LIMIT = 50
DESCRIPTION_LIMIT = 800


def _request_json(
    url: str,
    params: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: float = REQUEST_TIMEOUT_SECONDS,
) -> Any:
    try:
        response = requests.get(
            url,
            params=params,
            headers=headers,
            timeout=timeout,
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        failed_response = getattr(exc, "response", None)
        if failed_response is not None:
            details = f" HTTP {failed_response.status_code}: {failed_response.text[:300]}"
        else:
            details = f" {type(exc).__name__}."
        raise RuntimeError(f"Job board request failed.{details}") from exc


def _plain_text(value: Any) -> str:
    text = html.unescape(str(value or ""))
    return re.sub(r"<[^>]+>", " ", text)


def _matches_search(job: dict[str, Any], query: str, location: str) -> bool:
    searchable_text = " ".join(
        str(job.get(key, "") or "")
        for key in (
            "title",
            "company",
            "category",
            "description_snippet",
            "tags",
            "location",
        )
    ).casefold()
    terms = re.findall(r"[a-z0-9]+", query.casefold())
    if terms:
        matching_terms = sum(term in searchable_text for term in terms)
        required_matches = max(1, (len(terms) * 2 + 4) // 5)
        if matching_terms < required_matches:
            return False

    location_aware = any(
        source.get("name") in LOCATION_AWARE_SOURCES
        for source in job.get("sources", [])
    )
    if location and not location_aware:
        job_location = str(job.get("location", "") or "").casefold()
        requested_location = location.casefold()
        global_location = "anywhere" in job_location or "worldwide" in job_location
        remote_source = any(
            source.get("name") in {"Remotive", "Remote OK"}
            for source in job.get("sources", [])
        )
        if "remote" in requested_location:
            if "remote" not in job_location and not global_location and not remote_source:
                return False
        elif requested_location not in job_location and not global_location and "remote" not in job_location:
            return False
    return True


def _normalize_remotive_jobs(data: dict[str, Any]) -> list[dict[str, Any]]:
    jobs = []
    for job in data.get("jobs", []):
        jobs.append(
            {
                "id": job.get("id"),
                "title": job.get("title") or "",
                "company": job.get("company_name") or "",
                "category": job.get("category") or "",
                "location": job.get("candidate_required_location") or "",
                "job_type": job.get("job_type") or "",
                "salary": job.get("salary") or "Not listed",
                "url": job.get("url") or "",
                "description_snippet": _plain_text(job.get("description"))[:DESCRIPTION_LIMIT],
                "publication_date": job.get("publication_date") or "",
                "sources": [{"name": "Remotive", "url": "https://remotive.com/"}],
            }
        )
    return jobs


def _fetch_remotive_jobs(query: str, limit: int) -> list[dict[str, Any]]:
    data = _request_json(
        REMOTIVE_JOBS_URL,
        {"search": query, "limit": min(limit * 3, 100)},
    )
    return _normalize_remotive_jobs(data)


def _normalize_remoteok_jobs(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, list):
        raise RuntimeError("Remote OK returned an unexpected response.")

    jobs = []
    for job in data:
        if not isinstance(job, dict) or not job.get("position"):
            continue
        job_url = job.get("url") or (
            f"https://remoteok.com/remote-jobs/{job['slug']}"
            if job.get("slug")
            else ""
        )
        if not str(job_url).startswith("https://remoteok.com/"):
            job_url = (
                f"https://remoteok.com/remote-jobs/{job['slug']}"
                if job.get("slug")
                else REMOTEOK_SOURCE_URL
            )
        jobs.append(
            {
                "id": job.get("id") or job.get("slug"),
                "title": job.get("position") or "",
                "company": job.get("company") or "",
                "category": ", ".join(job.get("tags") or []),
                "tags": " ".join(job.get("tags") or []),
                "location": job.get("location") or "Remote",
                "job_type": "",
                "salary": job.get("salary") or "Not listed",
                "url": job_url,
                "description_snippet": _plain_text(job.get("description"))[:DESCRIPTION_LIMIT],
                "publication_date": job.get("date") or "",
                "sources": [{"name": "Remote OK", "url": job_url}],
            }
        )
    return jobs


def _fetch_remoteok_jobs() -> list[dict[str, Any]]:
    data = _request_json(REMOTEOK_JOBS_URL, {})
    return _normalize_remoteok_jobs(data)


def _normalize_jsearch_jobs(data: dict[str, Any]) -> list[dict[str, Any]]:
    payload = data.get("data", [])
    # /search-v2 returns {"data": {"jobs": [...]}}; the old /search returned
    # {"data": [...]}. Accept both.
    raw_jobs = payload.get("jobs", []) if isinstance(payload, dict) else payload
    jobs = []
    for job in raw_jobs or []:
        if not isinstance(job, dict):
            continue
        location = job.get("job_location") or ""
        if not location:
            city = job.get("job_city") or ""
            country = job.get("job_country") or ""
            location = ", ".join(part for part in (city, country) if part)
        if job.get("job_is_remote"):
            location = f"Remote - {location}" if location else "Remote"
        salary = job.get("job_salary_string") or job.get("job_salary") or "Not listed"
        if salary == "Not listed":
            minimum = job.get("job_min_salary")
            maximum = job.get("job_max_salary")
            if minimum is not None and maximum is not None:
                salary = f"{minimum:,.0f} - {maximum:,.0f}"
        jobs.append(
            {
                "id": job.get("job_id"),
                "title": job.get("job_title") or "",
                "company": job.get("employer_name") or "",
                "category": "",
                "location": location,
                "job_type": job.get("job_employment_type") or "",
                "salary": salary,
                "url": job.get("job_apply_link") or "",
                "description_snippet": _plain_text(job.get("job_description"))[:DESCRIPTION_LIMIT],
                "publication_date": job.get("job_posted_at_datetime_utc") or "",
                "sources": [{"name": "JSearch", "url": "https://rapidapi.com/"}],
            }
        )
    return jobs


def _fetch_jsearch_jobs(query: str, location: str, limit: int) -> list[dict[str, Any]]:
    api_key = os.getenv("JSEARCH_API_KEY")
    if not api_key:
        return []

    country = os.getenv("JSEARCH_COUNTRY", "us").strip().lower()
    search_query = " in ".join(part for part in (query, location) if part)
    data = _request_json(
        JSEARCH_JOBS_URL,
        {
            "query": search_query,
            "page": "1",
            # Each extra page makes /search-v2 noticeably slower; one page
            # keeps it inside the timeout and the other providers fill the rest.
            "num_pages": "1",
            "country": country,
        },
        headers={
            "X-RapidAPI-Key": api_key,
            "X-RapidAPI-Host": JSEARCH_API_HOST,
        },
        timeout=JSEARCH_TIMEOUT_SECONDS,
    )
    return _normalize_jsearch_jobs(data)


def _adzuna_credentials() -> tuple[str, str] | None:
    app_id = (os.getenv("ADZUNA_APP_ID") or "").strip()
    app_key = (os.getenv("ADZUNA_APP_KEY") or "").strip()
    if not app_id or not app_key:
        return None
    return app_id, app_key


def _normalize_adzuna_jobs(data: dict[str, Any]) -> list[dict[str, Any]]:
    jobs = []
    for job in data.get("results", []) or []:
        if not isinstance(job, dict):
            continue
        minimum = job.get("salary_min")
        maximum = job.get("salary_max")
        if minimum is not None and maximum is not None and minimum != maximum:
            salary = f"{minimum:,.0f} - {maximum:,.0f}"
        elif minimum is not None:
            salary = f"{minimum:,.0f}"
        else:
            salary = "Not listed"
        if salary != "Not listed" and str(job.get("salary_is_predicted")) == "1":
            salary = f"{salary} (estimated)"
        job_url = job.get("redirect_url") or ""
        jobs.append(
            {
                "id": job.get("id"),
                # Adzuna wraps matched words in <strong>; strip and tidy spacing.
                "title": " ".join(_plain_text(job.get("title")).split()),
                "company": (job.get("company") or {}).get("display_name") or "",
                "category": (job.get("category") or {}).get("label") or "",
                "location": (job.get("location") or {}).get("display_name") or "",
                "job_type": job.get("contract_time") or job.get("contract_type") or "",
                "salary": salary,
                "url": job_url,
                "description_snippet": _plain_text(job.get("description"))[:DESCRIPTION_LIMIT],
                "publication_date": job.get("created") or "",
                "sources": [{"name": "Adzuna", "url": job_url or "https://www.adzuna.com/"}],
            }
        )
    return jobs


def _fetch_adzuna_jobs(query: str, location: str, limit: int) -> list[dict[str, Any]]:
    credentials = _adzuna_credentials()
    if not credentials:
        return []

    app_id, app_key = credentials
    country = os.getenv("ADZUNA_COUNTRY", "us").strip().lower()
    params: dict[str, Any] = {
        "app_id": app_id,
        "app_key": app_key,
        "what": query,
        "results_per_page": min(limit * 2, ADZUNA_MAX_RESULTS),
        "content-type": "application/json",
    }
    # Adzuna's "where" is a place name; "remote" isn't one, so search it as a keyword.
    if location and "remote" not in location.casefold():
        params["where"] = location
    elif location:
        params["what"] = f"{query} remote"
    data = _request_json(ADZUNA_JOBS_URL.format(country=country), params)
    return _normalize_adzuna_jobs(data)


def _job_identity(job: dict[str, Any]) -> str:
    company = str(job.get("company") or "").strip().casefold()
    title = str(job.get("title") or "").strip().casefold()
    if company and title:
        location = str(job.get("location") or "").strip().casefold()
        if "remote" in location or "anywhere" in location or "worldwide" in location:
            location = "remote"
        return f"{company}|{title}|{location}"

    url = str(job.get("url") or "").strip().rstrip("/").casefold()
    if url:
        return url
    job_id = str(job.get("id") or "").strip().casefold()
    if job_id:
        return f"id:{job_id}"
    return "|".join(
        str(job.get(key) or "").strip().casefold()
        for key in ("company", "title", "location")
    )


def _merge_jobs(
    job_groups: list[list[dict[str, Any]]],
    limit: int,
) -> list[dict[str, Any]]:
    by_identity: dict[str, dict[str, Any]] = {}
    for group in job_groups:
        for job in group:
            identity = _job_identity(job)
            if not identity:
                continue
            existing = by_identity.get(identity)
            if existing:
                for source in job.get("sources", []):
                    if source not in existing["sources"]:
                        existing["sources"].append(source)
            else:
                by_identity[identity] = job

    merged = []
    seen = set()
    for index in range(max((len(group) for group in job_groups), default=0)):
        for group in job_groups:
            if index >= len(group):
                continue
            identity = _job_identity(group[index])
            job = by_identity.get(identity)
            if job is None or identity in seen:
                continue
            merged.append(job)
            seen.add(identity)
            if len(merged) >= limit:
                return merged
    return merged


@mcp.tool()
def search_jobs(query: str, location: str = "", limit: int = 20) -> dict[str, Any]:
    """Search configured job boards and return merged, deduplicated listings."""
    query = query.strip()
    if not query:
        raise ValueError("query cannot be empty")

    limit = max(1, min(limit, MAX_RESULT_LIMIT))
    providers = [
        ("Remotive", lambda: _fetch_remotive_jobs(query, limit)),
        ("Remote OK", _fetch_remoteok_jobs),
        ("JSearch", lambda: _fetch_jsearch_jobs(query, location, limit)),
        ("Adzuna", lambda: _fetch_adzuna_jobs(query, location, limit)),
    ]
    job_groups: list[list[dict[str, Any]]] = []
    source_errors = []
    active_sources = []

    provider_enabled = {
        "JSearch": bool(os.getenv("JSEARCH_API_KEY")),
        "Adzuna": _adzuna_credentials() is not None,
    }
    enabled_providers = [
        (source_name, fetch_jobs)
        for source_name, fetch_jobs in providers
        if provider_enabled.get(source_name, True)
    ]
    with ThreadPoolExecutor(max_workers=len(enabled_providers)) as executor:
        futures = [
            (source_name, executor.submit(fetch_jobs))
            for source_name, fetch_jobs in enabled_providers
        ]
        for source_name, future in futures:
            try:
                provider_jobs = future.result()
                matching_jobs = [
                    job for job in provider_jobs
                    if _matches_search(job, query, location)
                ]
            except Exception as exc:
                error = str(exc).strip() or type(exc).__name__
                source_errors.append(f"{source_name}: {error}")
                continue

            active_sources.append(source_name)
            job_groups.append(matching_jobs)

    jobs = _merge_jobs(job_groups, limit)
    return {
        "query": query,
        "location": location,
        "count": len(jobs),
        "jobs": jobs,
        "sources": active_sources,
        "source_errors": source_errors,
    }


@mcp.tool()
def get_job_categories() -> dict[str, Any]:
    """Return the list of categories supported by Remotive."""
    return _request_json(REMOTIVE_CATEGORIES_URL, {})


if __name__ == "__main__":
    mcp.run(transport="stdio")
