
from types import SimpleNamespace

from backend.app.retrieval.search import (
    score_job,
    whole_word_match,
    tokens,
)


def test_whole_word_matching_avoids_substrings():
    assert whole_word_match("java", "Java developer")
    assert not whole_word_match("java", "javascript developer")


def test_tokens_are_lowercase_and_token_aware():
    assert "fastapi" in tokens("Python + FastAPI")
    assert "the" not in tokens("the role")


def test_matching_entry_level_role_scores_higher_than_unrelated_senior_role():
    profile = SimpleNamespace(
        technical_skills=["Python", "FastAPI"],
        preferred_roles=["AI Engineer"],
        preferred_experience_levels=["entry"],
        preferred_locations=["Bengaluru"],
        remote_preference="remote",
    )

    suitable_job = SimpleNamespace(
        title="Junior AI Engineer",
        company_name="Acme",
        description="Build AI applications using Python and FastAPI",
        required_skills=["Python", "FastAPI"],
        location="Bengaluru",
        experience_level="entry",
        work_mode="remote",
    )

    unsuitable_job = SimpleNamespace(
        title="Senior Sales Manager",
        company_name="Example",
        description="Manage enterprise sales teams",
        required_skills=["Sales"],
        location="London",
        experience_level="senior",
        work_mode="on-site",
    )

    suitable_score, suitable_reason = score_job(
        suitable_job, profile=profile
    )
    unsuitable_score, unsuitable_reason = score_job(
        unsuitable_job, profile=profile
    )

    assert suitable_score > unsuitable_score
    assert "Strong match" in suitable_reason
    assert "Limited profile overlap" in unsuitable_reason


def test_skill_match_improves_recommendation_score():
    profile = SimpleNamespace(
        technical_skills=["Python", "FastAPI"],
        preferred_roles=[],
        preferred_experience_levels=[],
        preferred_locations=[],
        remote_preference="any",
    )

    matching_job = SimpleNamespace(
        title="Python Developer",
        company_name="Acme",
        description="Python FastAPI development",
        required_skills=["Python", "FastAPI"],
        location="Unknown",
        experience_level="unknown",
        work_mode="unknown",
    )

    unrelated_job = SimpleNamespace(
        title="Marketing Manager",
        company_name="Example",
        description="Marketing campaigns",
        required_skills=["Marketing"],
        location="Unknown",
        experience_level="unknown",
        work_mode="unknown",
    )

    matching_score, _ = score_job(matching_job, profile=profile)
    unrelated_score, _ = score_job(unrelated_job, profile=profile)

    assert matching_score > unrelated_score
