from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.database.db import IS_POSTGRES, Job, CandidateProfile
from backend.app.retrieval.embeddings import cosine_similarity, embed_text, embedding_text
from backend.app.retrieval.rrf import reciprocal_rank_fusion


def tokens(text: str) -> set[str]:
    return {x for x in re.findall(r"[a-z0-9+#.-]{2,}", (text or "").lower()) if x not in {"and", "the", "for", "with"}}


def whole_word_match(needle: str, haystack: str) -> bool:
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(needle.lower())}(?![a-z0-9])", haystack.lower()))



def _phrase_matches(phrase: str, text: str) -> bool:
    phrase = (phrase or "").strip().lower()
    text = (text or "").lower()
    if not phrase or not text:
        return False
    return whole_word_match(phrase, text)


def score_job(
    job: Job,
    query: str = "",
    skills: list[str] | None = None,
    profile: CandidateProfile | None = None,
) -> tuple[float, str]:

    skills = skills or []

    title = job.title or ""
    description = job.description or ""
    required_skills = job.required_skills or []
    job_location = job.location or ""

    corpus = " ".join([
        title,
        description,
        " ".join(required_skills),
        job.company_name or "",
    ])

    # 1. Search relevance
    query_tokens = tokens(f"{query} {' '.join(skills)}")
    corpus_tokens = tokens(corpus)
    title_tokens = tokens(title)

    query_overlap = (
        len(query_tokens & corpus_tokens) / max(1, len(query_tokens))
    )

    title_overlap = (
        len(query_tokens & title_tokens) / max(1, len(query_tokens))
    )

    # 2. Candidate skill matching
    profile_skills = profile.technical_skills if profile else []
    matched_skills = [
        skill for skill in profile_skills
        if any(
            _phrase_matches(skill, target)
            for target in [title, description, *required_skills]
        )
    ]

    skill_score = len(matched_skills) / max(1, len(profile_skills))

    # 3. Preferred role matching
    preferred_roles = profile.preferred_roles if profile else []

    matched_roles = [
        role for role in preferred_roles
        if _phrase_matches(role, title)
    ]

    role_score = len(matched_roles) / max(1, len(preferred_roles))

    # 4. Experience preference
    experience_score = 0.0

    if profile and profile.preferred_experience_levels:
        preferred_levels = {
            level.lower().replace("-", "_").replace(" ", "_")
            for level in profile.preferred_experience_levels
        }

        job_level = (job.experience_level or "unknown").lower()

        aliases = {
            "entry_level": "entry",
            "fresher": "entry",
            "intern": "internship",
            "mid_level": "mid",
            "experienced": "senior",
        }

        preferred_levels = {
            aliases.get(level, level) for level in preferred_levels
        }

        if job_level in preferred_levels:
            experience_score = 1.0

    # 5. Preferred location matching
    location_score = 0.0

    if profile and profile.preferred_locations:
        if any(
            _phrase_matches(location, job_location)
            for location in profile.preferred_locations
        ):
            location_score = 1.0

    # 6. Remote preference
    remote_score = 0.0

    if profile:
        preference = (profile.remote_preference or "any").lower()
        work_mode = (job.work_mode or "unknown").lower()

        if preference == "remote" and work_mode == "remote":
            remote_score = 1.0
        elif preference == "hybrid" and work_mode == "hybrid":
            remote_score = 1.0
        elif preference == "onsite" and work_mode == "on-site":
            remote_score = 1.0

    # 7. Final weighted score
    if profile and not query and not skills:
        score = (
            0.30 * skill_score
            + 0.25 * role_score
            + 0.20 * experience_score
            + 0.15 * location_score
            + 0.10 * remote_score
        )
    else:
        score = (
            0.35 * query_overlap
            + 0.15 * title_overlap
            + 0.25 * skill_score
            + 0.15 * role_score
            + 0.10 * experience_score
        )

    score = round(min(0.99, score), 3)

    # 8. Generate an honest explanation
    reasons = []

    if matched_skills:
        reasons.append(
            f"matching skills: {', '.join(matched_skills[:3])}"
        )

    if matched_roles:
        reasons.append("matches your preferred role")

    if experience_score:
        reasons.append("matches your experience preference")

    if location_score:
        reasons.append("matches your preferred location")

    if remote_score:
        reasons.append("matches your work-mode preference")

    if score >= 0.65:
        prefix = "Strong match"
    elif score >= 0.35:
        prefix = "Moderate match"
    else:
        prefix = "Potential match"

    if reasons:
        explanation = f"{prefix} because " + "; ".join(reasons[:3]) + "."
    else:
        explanation = "Limited profile overlap; surfaced through job retrieval."

    return score, explanation


def _date_key(job: Job) -> tuple[bool, datetime]:
    """Sort key for reverse order: newest first, undated last. Tolerates naive datetimes."""
    value = job.publication_date
    if value is None:
        return False, datetime.min.replace(tzinfo=timezone.utc)
    return True, value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _filters(stmt, *, location, work_mode, employment_type, experience_level, company, source, date_posted):
    if source:
        stmt = stmt.where(Job.source_name == source)
    if work_mode:
        stmt = stmt.where(Job.work_mode == work_mode)
    if employment_type:
        stmt = stmt.where(Job.employment_type == employment_type)
    if experience_level:
        stmt = stmt.where(Job.experience_level == experience_level)
    if company:
        stmt = stmt.where(Job.company_name.ilike(f"%{company}%"))
    if location:
        stmt = stmt.where(Job.location.ilike(f"%{location}%"))
    if date_posted:
        days = {"24h": 1, "7d": 7, "30d": 30}.get(date_posted)
        if days:
            stmt = stmt.where(Job.publication_date >= datetime.now(timezone.utc) - timedelta(days=days))
    return stmt


def _keyword_rankings(db: Session, query: str, base_stmt) -> list[int]:
    if not query.strip():
        return []
    if IS_POSTGRES:
        corpus = func.concat_ws(" ", Job.title, Job.company_name, Job.description, Job.location)
        vector = func.to_tsvector("simple", corpus)
        tsquery = func.plainto_tsquery("simple", query)
        stmt = base_stmt.where(vector.op("@@")(tsquery)).order_by(func.ts_rank_cd(vector, tsquery).desc()).limit(200).with_only_columns(Job.id)
        rows = db.execute(stmt).scalars().all()
        return list(rows)
    q_tokens = tokens(query)
    jobs = list(db.scalars(base_stmt).all())
    ranked = []
    for job in jobs:
        corpus = " ".join([job.title, job.company_name, job.description, *(job.required_skills or []), job.location or ""])
        overlap = len(q_tokens & tokens(corpus))
        if overlap:
            ranked.append((job.id, overlap))
    return [job_id for job_id, _ in sorted(ranked, key=lambda item: (-item[1], item[0]))]


def _semantic_rankings(db: Session, query_vector: list[float], base_stmt) -> list[int]:
    if not query_vector:
        return []
    if IS_POSTGRES:
        stmt = base_stmt.where(Job.embedding_vector.is_not(None)).order_by(Job.embedding_vector.cosine_distance(query_vector)).limit(200).with_only_columns(Job.id)
        rows = db.execute(stmt).scalars().all()
        return list(rows)
    jobs = list(db.scalars(base_stmt).all())
    ranked = [(job.id, cosine_similarity(job.embedding_vector, query_vector)) for job in jobs if job.embedding_vector]
    return [job_id for job_id, _ in sorted(ranked, key=lambda item: (-item[1], item[0]))]


def search_jobs(db: Session, *, query: str = "", skills: list[str] | None = None, location: str | None = None, work_mode: str | None = None, employment_type: str | None = None, experience_level: str | None = None, company: str | None = None, source: str | None = None, date_posted: str | None = None, sort: str = "relevance", page: int = 1, page_size: int = 12, profile: CandidateProfile | None = None) -> tuple[list[tuple[Job, float, str]], int]:
    skills = skills or []
    profile_query = " ".join((profile.technical_skills if profile else []) + (profile.preferred_roles if profile else []))
    retrieval_query = " ".join(x for x in [query, " ".join(skills), profile_query if not query and not skills else ""] if x).strip()
    base_stmt = _filters(select(Job).where(Job.active.is_(True)), location=location, work_mode=work_mode, employment_type=employment_type, experience_level=experience_level, company=company, source=source, date_posted=date_posted)
    query_vector = embed_text(retrieval_query) if retrieval_query else []
    keyword_ids = _keyword_rankings(db, retrieval_query, base_stmt)
    semantic_ids = _semantic_rankings(db, query_vector, base_stmt)
    fused = reciprocal_rank_fusion(semantic_ids, keyword_ids)
    candidate_ids = list(fused)
    if not candidate_ids:
        candidate_ids = list(db.scalars(base_stmt).all())
        candidate_ids = [job.id for job in candidate_ids]
    jobs_by_id = {job.id: job for job in db.scalars(select(Job).where(Job.id.in_(candidate_ids))).all()}
    ranked: list[tuple[Job, float, str]] = []
    max_rrf = max(fused.values(), default=1.0)
    for job_id in candidate_ids:
        job = jobs_by_id.get(job_id)
        if not job:
            continue
        lexical_score, explanation = score_job(job, query, skills, profile)
        rrf_score = fused.get(job_id, 0.0) / max_rrf
        final_score = round(min(0.99, 0.62 * rrf_score + 0.38 * lexical_score), 3) if fused else lexical_score
        if fused and semantic_ids and job_id in semantic_ids and job_id not in keyword_ids:
            explanation = explanation.replace("Relevant listing surfaced by semantic and keyword retrieval.", "Semantic similarity surfaced this role for the intent in your query.")
        ranked.append((job, final_score, explanation))
    if sort == "latest":
        ranked.sort(key=lambda item: (_date_key(item[0]), item[0].id), reverse=True)
    else:
        ranked.sort(key=lambda item: (item[1], _date_key(item[0]), item[0].id), reverse=True)
    total = len(ranked)
    start = (page - 1) * page_size
    return ranked[start:start + page_size], total
