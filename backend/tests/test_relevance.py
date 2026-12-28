"""Relevance gate and description cleaning. Similarities are set exactly, so no model is needed."""
import pytest

from backend.app.retrieval import search
from backend.app.services.text import to_plain_text
from backend.tests.test_search_api import add, client, keys  # noqa: F401


def similar(value):
    """A job vector whose cosine similarity to the test query vector is `value`."""
    vector = [0.0] * 384
    vector[0], vector[1] = value, (1 - value * value) ** 0.5
    return vector


@pytest.fixture
def corpus(db):
    add(db, "hr", title="HR Manager", description="People operations", vector=similar(0.45))
    add(db, "marketing", title="Marketing Lead", description="Campaigns and communications", vector=similar(0.55))
    for i in range(3):
        add(db, f"chef{i}", title="Chef de Projet", description="Gestion de projet", vector=similar(0.501))
    add(db, "py-backend", title="Python Developer", description="Backend services", vector=similar(0.42))
    add(db, "py-only", title="Python Developer", description="Data tooling", vector=similar(0.42))
    add(db, "intern", title="Sales Intern", description="Outreach", vector=similar(0.31))


@pytest.mark.parametrize("sort", ["relevance", "latest"])
@pytest.mark.parametrize("query", ["zzqx blorfle", "zzqx blorfle intern", "qwertyuiop"])
def test_nonsense_returns_nothing_even_when_vectors_are_fairly_close(corpus, client, sort, query):
    response = client.get("/api/jobs", params={"query": query, "sort": sort})
    assert keys(response) == [] and response.json()["total"] == 0


@pytest.mark.parametrize("sort", ["relevance", "latest"])
def test_unrelated_query_is_not_satisfied_by_one_common_shared_word(corpus, client, sort):
    assert keys(client.get("/api/jobs", params={"query": "pastry chef", "sort": sort})) == []


@pytest.mark.parametrize("sort", ["relevance", "latest"])
def test_modestly_similar_jobs_with_word_evidence_are_kept(corpus, client, sort):
    found = keys(client.get("/api/jobs", params={"query": "python backend intern", "sort": sort}))
    assert {"py-backend", "py-only"} <= set(found)
    assert not {"hr", "chef0"} & set(found)


def test_very_similar_job_needs_no_shared_words_even_if_no_listing_has_them(db, client):
    add(db, "near", title="Programmer", vector=similar(0.72))
    add(db, "weak", title="Office Manager", vector=similar(0.55))
    assert keys(client.get("/api/jobs", params={"query": "software developer"})) == ["near"]


def test_very_similar_job_needs_no_shared_words(db, client):
    add(db, "paraphrase", title="People Partner", vector=similar(0.72))
    add(db, "weak", title="Office Manager", vector=similar(0.45))
    add(db, "mention", title="Recruiter", description="Talent sourcing", vector=similar(0.1))
    assert set(keys(client.get("/api/jobs", params={"query": "talent sourcing"}))) == {"paraphrase", "mention"}


@pytest.mark.parametrize("query,title", [("ml engineer", "Machine Learning Engineer"),
                                         ("machine learning", "ML Researcher"),
                                         ("frontend developer", "Front-End Engineer")])
def test_common_variants_count_as_evidence(db, client, query, title):
    add(db, "variant", title=title, vector=similar(0.42))
    add(db, "other", title="Nurse", vector=similar(0.42))
    assert keys(client.get("/api/jobs", params={"query": query})) == ["variant"]


def test_gate_does_not_apply_to_profile_recommendations(corpus, client):
    client.put("/api/profile", json={"technical_skills": ["Python"]})
    assert client.get("/api/jobs", params={"sort": "recommended"}).json()["total"] > 0


@pytest.mark.parametrize("raw,clean", [
    ("<p>Build <strong>APIs</strong></p><ul><li>Python</li><li>SQL</li></ul>", "Build APIs Python SQL"),
    ("&lt;p&gt;Escaped &amp;amp; nested&lt;/p&gt;&lt;br/&gt;text", "Escaped & nested text"),
    ('<div class="x"><style>p{}</style><script>alert(1)</script>Safe</div>', "Safe"),
    ("Latency < 5 ms and List&lt;String&gt; in Java", "Latency < 5 ms and List<String> in Java"),
    ("R&amp;D team &nbsp; Berlin", "R&D team Berlin"),
    (None, ""),
])
def test_descriptions_become_plain_text(raw, clean):
    assert to_plain_text(raw) == clean


def test_api_returns_plain_descriptions(db, client):
    add(db, "html", description="<h2>About</h2><p>We use <b>Python</b>.</p>")
    job = client.get("/api/jobs").json()["items"][0]
    assert job["description"] == "About We use Python."
    assert client.get(f"/api/jobs/{job['id']}").json()["description"] == job["description"]
