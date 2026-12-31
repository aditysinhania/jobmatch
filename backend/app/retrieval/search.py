from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from sqlalchemy import and_, case, false, func, literal, literal_column, or_, select
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.database.db import IS_POSTGRES, Job, CandidateProfile
from backend.app.retrieval.embeddings import cosine_similarity, embed_text, embedding_text
from backend.app.retrieval.levels import profile_levels
from backend.app.retrieval.rrf import reciprocal_rank_fusion
from backend.app.transform import location as places

logger = logging.getLogger(__name__)

# Each ranked list is cut here, so a relevance-sorted query shows at most twice this many jobs.
CANDIDATE_LIMIT = 300
SEARCH_VECTOR = literal_column("jobs.search_vector", TSVECTOR)
# Words that say "I am searching" and nothing about the job.
FILLER = {"and", "or", "the", "for", "with", "an", "in", "on", "of", "to", "me", "my", "find", "show", "search", "looking",
          "job", "jobs", "role", "roles", "position", "positions", "opening", "openings", "some", "any", "please", "are", "is"}


# A semantic match needs this share of the query's (rarity-weighted) words, unless it is very close.
MIN_EVIDENCE = 0.4
# Level words are handled by filters and say nothing about the kind of work.
LEVEL_WORDS = {"intern", "interns", "internship", "internships", "entry", "level", "junior", "senior", "fresher", "freshers", "graduate"}
# Spellings that count as the same word.
VARIANTS = (
    ("ml", "machine learning"), ("ai", "artificial intelligence"), ("frontend", "front-end", "front end"),
    ("backend", "back-end", "back end"), ("fullstack", "full-stack", "full stack"), ("js", "javascript"),
    ("bengaluru", "bangalore"), ("gurugram", "gurgaon"), ("ts", "typescript"), ("postgres", "postgresql"), ("k8s", "kubernetes"), ("developer", "engineer", "entwickler"),
)


def concepts(query: str) -> list[tuple[str, ...]]:
    """The query's meaningful words, each with its accepted spellings."""
    rest = " ".join(query.lower().split())
    found = []
    for group in VARIANTS:
        for spelling in group:
            if whole_word_match(spelling, rest):
                found.append(group)
                for other in group:
                    rest = re.sub(rf"(?<![a-z0-9]){re.escape(other)}(?![a-z0-9])", " ", rest)
                break
    found += [(term,) for term in query_terms(rest) if term not in LEVEL_WORDS]
    return found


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
    description = getattr(job, "description_text", None) or job.description or ""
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
            _phrase_matches(location, job_location) or (getattr(job, "city", None) and places.lookup(location)[0] == job.city)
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


def _contains(column, value: str):
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return column.ilike(f"%{escaped}%", escape="\\")


def _filters(stmt, *, location=None, work_mode=None, employment_type=None, experience_levels=None, company=None, source=None, date_posted=None):
    """Hard constraints. Nothing outside them is ever returned."""
    if source:
        stmt = stmt.where(Job.source_name == source)
    if work_mode:
        stmt = stmt.where(Job.work_mode == work_mode)
    if employment_type:
        stmt = stmt.where(Job.employment_type == employment_type)
    if experience_levels:
        stmt = stmt.where(Job.experience_level.in_(experience_levels))
    if company:
        stmt = stmt.where(_contains(Job.company_name, company))
    if location:
        # The text as written, plus other spellings of a recognised city or country.
        city, country = places.lookup(location)
        also = [Job.city == city] if city else [Job.country == country] if country else []
        stmt = stmt.where(or_(_contains(Job.location, location), *also))
    if date_posted:
        days = {"24h": 1, "7d": 7, "30d": 30}.get(date_posted)
        if days:
            stmt = stmt.where(Job.publication_date >= datetime.now(timezone.utc) - timedelta(days=days))
    return stmt


def query_terms(query: str) -> list[str]:
    words = (word.strip(".-") for word in re.findall(r"[a-z0-9+#.-]+", query.lower()))
    return list(dict.fromkeys(word for word in words if len(word) > 1 and word not in FILLER))[:20]


@dataclass
class Matcher:
    """What counts as a match: enough keyword terms, or an embedding that is close enough."""
    terms: list[str] = field(default_factory=list)
    min_terms: int = 1
    vector: list[float] = field(default_factory=list)
    # Set for typed queries only: semantic matches then need word evidence (see `semantic_clause`).
    evidence: list[tuple[str, ...]] | None = None
    weights: list[float] = field(default_factory=list)

    @classmethod
    def for_query(cls, query: str) -> "Matcher":
        terms = query_terms(query)
        # Short queries need every term; longer ones need most of them.
        needed = len(terms) if len(terms) <= 2 else math.ceil(0.6 * len(terms))
        return cls(terms, needed, _embed(query) if query.strip() else [], concepts(query))

    @classmethod
    def for_profile(cls, profile: CandidateProfile) -> "Matcher":
        phrases = [p.strip().lower() for p in (profile.technical_skills or []) + (profile.preferred_roles or []) if p.strip()]
        # A profile lists alternatives, so any one of them is a keyword match.
        return cls(list(dict.fromkeys(phrases))[:30], 1, _embed(" ".join(phrases)) if phrases else [])

    def keyword_clause(self):
        conditions = [SEARCH_VECTOR.op("@@")(func.phraseto_tsquery("simple", term)) for term in self.terms]
        matched = sum((case((condition, 1), else_=0) for condition in conditions), literal(0))
        return and_(or_(*conditions), matched >= self.min_terms), matched, conditions

    def distance(self):
        return Job.embedding_vector.cosine_distance(self.vector)

    def weigh(self, db: Session) -> None:
        """Weight each concept by rarity across active jobs, so a shared common word counts for little."""
        if not self.vector or self.evidence is None:
            return
        if IS_POSTGRES:
            columns = [func.count()] + [func.count().filter(_concept_clause(c)) for c in self.evidence]
            total, *found = db.execute(select(*columns).select_from(Job).where(Job.active.is_(True))).one()
        else:
            texts = [_corpus(job) for job in db.scalars(select(Job).where(Job.active.is_(True)))]
            total, found = len(texts), [sum(_has(c, text) for text in texts) for c in self.evidence]
        self.weights = [math.log((total + 1) / (count + 1)) + 0.1 for count in found]

    def semantic_clause(self):
        floor = self.distance() <= 1 - settings.search_min_similarity
        if not self.weights:
            return floor
        covered = sum((case((_concept_clause(c), w), else_=0.0) for c, w in zip(self.evidence, self.weights)), literal(0.0))
        return and_(floor, or_(self.distance() <= 1 - settings.search_strong_similarity, covered >= MIN_EVIDENCE * sum(self.weights)))

    def semantic_match(self, similarity: float, text: str) -> bool:
        if similarity < settings.search_min_similarity:
            return False
        if not self.weights or similarity >= settings.search_strong_similarity:
            return True
        covered = sum(w for c, w in zip(self.evidence, self.weights) if _has(c, text))
        return covered >= MIN_EVIDENCE * sum(self.weights)


def _concept_clause(spellings: tuple[str, ...]):
    return or_(*(SEARCH_VECTOR.op("@@")(func.phraseto_tsquery("simple", spelling)) for spelling in spellings))


def _has(spellings: tuple[str, ...], text: str) -> bool:
    return any(whole_word_match(spelling, text) for spelling in spellings)


def _corpus(job: Job) -> str:
    return " ".join([job.title, job.company_name, job.description_text or job.description, *(job.required_skills or []), job.location or ""])


def _embed(text: str) -> list[float]:
    try:
        return embed_text(text)
    except Exception:
        logger.exception("query embedding failed; using keyword matching only")
        return []


def _rankings(db: Session, matcher: Matcher, base_stmt, limit: int | None) -> tuple[list[int], list[int]]:
    """Keyword and semantic rankings, best first, each cut at `limit`."""
    keyword: list[int] = []
    semantic: list[int] = []
    if IS_POSTGRES:
        if matcher.terms:
            clause, matched, _ = matcher.keyword_clause()
            any_term = func.phraseto_tsquery("simple", matcher.terms[0])
            for term in matcher.terms[1:]:
                any_term = any_term.op("||")(func.phraseto_tsquery("simple", term))
            stmt = base_stmt.where(clause).order_by(matched.desc(), func.ts_rank_cd(SEARCH_VECTOR, any_term).desc(), Job.id)
            keyword = list(db.scalars(stmt.with_only_columns(Job.id).limit(limit)))
        if matcher.vector:
            # "+ 0" keeps PostgreSQL off the HNSW index: an exact scan honours every filter,
            # whereas the index returns only about hnsw.ef_search rows before filtering.
            stmt = base_stmt.where(Job.embedding_vector.is_not(None), matcher.semantic_clause()).order_by(matcher.distance() + 0)
            semantic = list(db.scalars(stmt.with_only_columns(Job.id).limit(limit)))
        return keyword, semantic
    scored_terms, scored_vectors = [], []
    for job in db.scalars(base_stmt):
        corpus = _corpus(job)
        hits = sum(whole_word_match(term, corpus) for term in matcher.terms)
        if matcher.terms and hits >= matcher.min_terms:
            scored_terms.append((-hits, job.id))
        if matcher.vector and job.embedding_vector:
            similarity = cosine_similarity(job.embedding_vector, matcher.vector)
            if matcher.semantic_match(similarity, corpus):
                scored_vectors.append((-similarity, job.id))
    return ([i for _, i in sorted(scored_terms)][:limit], [i for _, i in sorted(scored_vectors)][:limit])


@dataclass
class SearchResult:
    items: list[tuple[Job, float | None, str | None]]
    total: int
    # True when more jobs matched than relevance ranking considers.
    capped: bool = False
    # Experience levels taken from the profile (not asked for explicitly).
    profile_levels: list[str] | None = None


def _latest(db: Session, stmt, page: int, page_size: int) -> tuple[list[Job], int]:
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    ordered = stmt.order_by(Job.publication_date.is_(None), Job.publication_date.desc(), Job.id.desc())
    return list(db.scalars(ordered.offset((page - 1) * page_size).limit(page_size))), total


def search(db: Session, *, query: str = "", skills: list[str] | None = None, location: str | None = None, work_mode: str | None = None, employment_type: str | None = None, experience_level: str | None = None, experience_levels: list[str] | None = None, company: str | None = None, source: str | None = None, date_posted: str | None = None, sort: str = "relevance", page: int = 1, page_size: int = 12, profile: CandidateProfile | None = None) -> SearchResult:
    """Search active jobs.

    relevance    jobs matching the query, best first (without a query: newest first)
    latest       every job matching the query and filters, newest first
    recommended  jobs matching the profile, at experience levels that suit it
    """
    text = " ".join([query, *(skills or [])]).replace("\x00", "").strip()
    levels = experience_levels or ([experience_level] if experience_level else None)
    derived = None
    if sort == "recommended" and not levels:
        derived = levels = profile_levels(profile)
    base_stmt = _filters(select(Job).where(Job.active.is_(True)), location=location, work_mode=work_mode, employment_type=employment_type, experience_levels=levels, company=company, source=source, date_posted=date_posted)

    matcher = None
    if text:
        matcher = Matcher.for_query(text)
    elif sort == "recommended" and profile:
        matcher = Matcher.for_profile(profile)
    if matcher and not matcher.terms and not matcher.vector:
        # Only filler words ("show me jobs") browses; an empty profile has nothing to recommend from.
        matcher = None

    if matcher:
        matcher.weigh(db)

    def score(job: Job) -> tuple[float | None, str | None]:
        return score_job(job, query, skills, profile) if matcher else (None, None)

    if matcher is None:
        jobs, total = _latest(db, base_stmt, page, page_size)
        return SearchResult([(job, None, None) for job in jobs], total, profile_levels=derived)

    if sort == "latest":
        clauses = []
        if IS_POSTGRES:
            if matcher.terms:
                clauses.append(matcher.keyword_clause()[0])
            if matcher.vector:
                clauses.append(matcher.semantic_clause())
            stmt = base_stmt.where(or_(false(), *clauses))
        else:
            ids = set().union(*_rankings(db, matcher, base_stmt, None))
            stmt = base_stmt.where(Job.id.in_(ids))
        jobs, total = _latest(db, stmt, page, page_size)
        return SearchResult([(job, *score(job)) for job in jobs], total, profile_levels=derived)

    keyword_ids, semantic_ids = _rankings(db, matcher, base_stmt, CANDIDATE_LIMIT)
    fused = reciprocal_rank_fusion(semantic_ids, keyword_ids)
    top = max(fused.values(), default=1.0)
    ranked = []
    for job in db.scalars(select(Job).where(Job.id.in_(list(fused)))):
        lexical, explanation = score_job(job, query, skills, profile)
        ranked.append((job, round(min(0.99, 0.62 * fused[job.id] / top + 0.38 * lexical), 3), explanation))
    ranked.sort(key=lambda item: (item[1], _date_key(item[0]), item[0].id), reverse=True)
    start = (page - 1) * page_size
    capped = CANDIDATE_LIMIT in (len(keyword_ids), len(semantic_ids))
    return SearchResult(ranked[start:start + page_size], len(ranked), capped, derived)


def search_jobs(db: Session, **kwargs) -> tuple[list[tuple[Job, float | None, str | None]], int]:
    result = search(db, **kwargs)
    return result.items, result.total
