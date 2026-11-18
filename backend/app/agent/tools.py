from __future__ import annotations

import json
from typing import Any

from backend.app.database import db
from backend.app.database import db
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.database.db import CandidateProfile, Job, SavedJob
from backend.app.retrieval.search import search_jobs


class GroqNotConfigured(RuntimeError):
    pass


def serialize_job(job: Job, score: float | None = None, explanation: str | None = None) -> dict:
    return {"id": job.id, "source_name": job.source_name, "source_job_id": job.source_job_id, "title": job.title, "company_name": job.company_name, "description": job.description, "required_skills": job.required_skills or [], "preferred_skills": job.preferred_skills or [], "location": job.location, "work_mode": job.work_mode, "employment_type": job.employment_type, "experience_level": job.experience_level, "salary_range": job.salary_range, "application_url": job.application_url, "company_website": job.company_website, "publication_date": job.publication_date, "active": job.active, "relevance_score": score, "match_explanation": explanation}


TOOLS: list[Any] = [
    {"type": "function", "function": {"name": "search_jobs", "description": "Search active job listings with semantic and keyword hybrid retrieval.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "skills": {"type": "array", "items": {"type": "string"}}, "location": {"type": "string"}, "work_mode": {"type": "string", "enum": ["remote", "hybrid", "on-site", "unknown"]},  "experience_level": {"type": "string","enum": ["internship", "entry", "mid", "senior"],"description": "Filter by experience level when the user specifies fresher, entry-level, junior, mid-level or senior positions."},"limit": {"type": "integer", "minimum": 1, "maximum": 5}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "get_recommendations", "description": "Find the best active roles for the candidate profile.", "parameters": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 5}}}}},
    {"type": "function", "function": {"name": "compare_jobs", "description": "Compare specific job IDs using their grounded listing fields and fit signals.", "parameters": {"type": "object", "properties": {"job_ids": {"type": "array", "items": {"type": "integer"}}}, "required": ["job_ids"]}}},
    {"type": "function", "function": {"name": "list_saved_jobs", "description": "List jobs saved by this candidate session.", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "save_job", "description": "Save an active job by its database ID.", "parameters": {"type": "object", "properties": {"job_id": {"type": "integer"}}, "required": ["job_id"]}}},
]
TOOL_NAMES = {tool["function"]["name"] for tool in TOOLS}

def serialize_job_for_llm(
    job: Job,
    score: float | None = None,
    explanation: str | None = None,
) -> dict:
    data = serialize_job(job, score, explanation)

    return {
        "id": data["id"],
        "title": data["title"],
        "company_name": data["company_name"],
        "description": (data["description"] or "")[:500],
        "required_skills": data["required_skills"],
        "location": data["location"],
        "work_mode": data["work_mode"],
        "employment_type": data["employment_type"],
        "experience_level": data["experience_level"],
        "salary_range": data["salary_range"],
        "application_url": data["application_url"],
        "relevance_score": data["relevance_score"],
        "match_explanation": (data["match_explanation"] or "")[:300],
    }

def _tool_result(db: Session, session_id: str, name: str, arguments: dict[str, Any], profile: CandidateProfile) -> tuple[dict, list[dict]]:
    if name == "search_jobs":
        ranked, _ = search_jobs(
            db,
            query=str(arguments.get("query", "")),
            skills=list(arguments.get("skills") or []),
            location=arguments.get("location"),
            work_mode=arguments.get("work_mode"),
            experience_level=arguments.get("experience_level"),
            page_size=min(int(arguments.get("limit", 4)), 5),
            profile=profile,
        )

        full_jobs = [
            serialize_job(job, score, explanation)
            for job, score, explanation in ranked
        ]

        compact_jobs = [
            serialize_job_for_llm(job, score, explanation)
            for job, score, explanation in ranked
        ]

        return {"jobs": compact_jobs}, full_jobs
    if name == "get_recommendations":
        ranked, _ = search_jobs(
            db,
            page_size=min(int(arguments.get("limit", 4)), 5),
            profile=profile,
        )

        full_jobs = [
            serialize_job(job, score, explanation)
            for job, score, explanation in ranked
        ]

        compact_jobs = [
            serialize_job_for_llm(job, score, explanation)
            for job, score, explanation in ranked
        ]

        return {"jobs": compact_jobs}, full_jobs
    if name == "compare_jobs":
        ids = [int(value) for value in arguments.get("job_ids", [])][:3]
        jobs = [serialize_job(job) for job in db.scalars(select(Job).where(Job.id.in_(ids), Job.active.is_(True))).all()]
        return {
            "jobs": [serialize_job_for_llm(job) for job in jobs],
            "comparison_fields": [
                "title",
                "company_name",
                "location",
                "work_mode",
                "experience_level",
                "required_skills",
                "application_url",
            ],
        }, jobs
    if name == "list_saved_jobs":
        jobs = [
            serialize_job(item.job)
            for item in db.scalars(
                select(SavedJob)
                .where(SavedJob.session_id == session_id)
                .order_by(SavedJob.saved_at.desc())
                .limit(5)
            ).all()
        ]

        return {
            "jobs": [
                serialize_job_for_llm(
                    db.get(Job, item["id"])
                )
                for item in jobs
            ]
        }, jobs
    if name == "save_job":
        job = db.scalar(select(Job).where(Job.id == int(arguments["job_id"]), Job.active.is_(True)))
        if not job:
            return {
                "saved": True,
                "job": serialize_job_for_llm(job),
            }, [saved]
        existing = db.scalar(select(SavedJob).where(SavedJob.session_id == session_id, SavedJob.job_id == job.id))
        if not existing:
            db.add(SavedJob(session_id=session_id, job_id=job.id))
            db.commit()
        saved = serialize_job(job)
        return {"saved": True, "job": saved}, [saved]
    return {"error": f"Unknown tool: {name}"}, []


def assistant_action(db: Session, session_id: str, message: str, profile: CandidateProfile | None) -> tuple[str, list[dict], list[str]]:
    if not settings.groq_api_key:
        raise GroqNotConfigured("GROQ_API_KEY is required for the AI assistant")
    from openai import OpenAI

    profile = profile or CandidateProfile(session_id=session_id)
    client = OpenAI(api_key=settings.groq_api_key, base_url=settings.groq_base_url)
    system = (
        "You are JobMatch Agent, a grounded job-search copilot. Use tools before making factual claims about listings. "
        "Never invent jobs, companies, salary, URLs, or profile facts. Explain recommendations using retrieved fields. "
        "If a tool returns no jobs, say so clearly. Candidate profile: "
        "Use the search_jobs tool for straightforward job-search requests. "
        "Do not call multiple tools when one tool is sufficient. "
        "After receiving search results, provide a final answer directly. "
        "Do not repeat the same tool call with identical arguments. "
        + json.dumps({"technical_skills": profile.technical_skills, "preferred_roles": profile.preferred_roles, "preferred_locations": profile.preferred_locations, "remote_preference": profile.remote_preference})
    )
    messages: list[Any] = [{"role": "system", "content": system}, {"role": "user", "content": message}]
    trace: list[str] = []
    all_jobs: dict[int, dict] = {}
    for _ in range(2):
        response = client.chat.completions.create(model=settings.groq_model, messages=messages, tools=TOOLS, tool_choice="auto", temperature=0.2)
        assistant_message = response.choices[0].message
        tool_calls = assistant_message.tool_calls or []
        if not tool_calls:
            return assistant_message.content or "I could not produce a grounded answer.", list(all_jobs.values()), trace
        assistant_tool_calls = []
        for call in tool_calls:
            function = getattr(call, "function", None)
            if function is not None:
                assistant_tool_calls.append({"id": call.id, "type": "function", "function": {"name": function.name, "arguments": function.arguments}})
        messages.append({"role": "assistant", "content": assistant_message.content, "tool_calls": assistant_tool_calls})
        for call in tool_calls:
            function = getattr(call, "function", None)
            if function is None:
                continue
            name = function.name
            if name not in TOOL_NAMES:
                trace.append("unknown_tool")
                messages.append({"role": "tool", "tool_call_id": call.id, "name": name, "content": json.dumps({"error": "Unknown tool"})})
                continue
            try:
                args = json.loads(function.arguments or "{}")
            except (TypeError, json.JSONDecodeError):
                trace.append(f"{name}:invalid_arguments")
                messages.append({"role": "tool", "tool_call_id": call.id, "name": name, "content": json.dumps({"error": "Tool arguments must be valid JSON"})})
                continue
            trace.append(name)
            result, jobs = _tool_result(db, session_id, name, args, profile)
            for job in jobs:
                if job.get("id"):
                    all_jobs[int(job["id"])] = job
            messages.append({"role": "tool", "tool_call_id": call.id, "name": name, "content": json.dumps(result, default=str)})
        # Final response after the tool-calling limit is reached.
    # Prevent the model from requesting more tools.
    final_response = client.chat.completions.create(
        model=settings.groq_model,
        messages=messages,
        temperature=0.2,
    )

    final_content = final_response.choices[0].message.content

    if not final_content:
        final_content = "I found job listings, but could not generate a final summary."

    return final_content, list(all_jobs.values()), trace
