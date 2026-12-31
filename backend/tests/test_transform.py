"""Transformation rules on realistic listing fragments."""
import pytest

from backend.app.core.skills import extract_skills, split_skills
from backend.app.services.text import to_plain_text, to_readable_text
from backend.app.transform import classify, dedup, location, salary


@pytest.mark.parametrize("raw,clean", [
    ("<p>Unclosed <b>bold<ul><li>one<li>two</ul>", "Unclosed bold\none\ntwo"),
    ("<p>We\u00e2\u20ac\u2122re hiring in M\u00c3\u00bcnchen</p>", "We\u2019re hiring in M\u00fcnchen"),
    ("<div>zero\u200bwidth\u0000 and&nbsp;&nbsp;spaces\r\n here</div>", "zerowidth and spaces here"),
    ("<<>> <p <br> broken", "<<>>"),
    ("", ""), (None, ""),
])
def test_text_is_cleaned(raw, clean):
    assert to_readable_text(raw).startswith(clean) if clean else to_readable_text(raw) == ""


def test_correct_accents_are_not_damaged():
    assert to_plain_text("Zürich café — €5") == "Zürich café — €5"


@pytest.mark.parametrize("value,country,city", [
    ("Bangalore", "IN", "Bengaluru"), ("Bengaluru, Karnataka, India", "IN", "Bengaluru"), ("München", "DE", "Munich"),
    ("Berlin (Hybrid)", "DE", "Berlin"), ("Hyderabad, Pakistan", "PK", "Hyderabad"), ("Cambridge", None, None),
    ("Springfield", None, None), ("Bengaluru; Pune", "IN", None), ("London / Berlin", None, None), ("Unknown", None, None),
    ("Remote - India", None, None),
])
def test_locations(value, country, city):
    parsed = location.parse(value)
    assert (parsed["country"], parsed["city"]) == (country, city)


def test_remote_eligibility_is_not_a_workplace():
    assert location.parse("Remote - India")["eligibility"] == ["IN"]
    parsed = location.parse("USA Only, Europe", is_eligibility=True)
    assert parsed["country"] is None and set(parsed["eligibility"]) == {"US", "europe"}
    assert location.parse("Berlin")["eligibility"] == []


@pytest.mark.parametrize("title,description,level", [
    ("Software Engineering Intern", "", "internship"), ("Praktikum Softwareentwicklung", "", "internship"),
    ("Werkstudent Data (m/w/d)", "", "entry"), ("Graduate Software Engineer", "", "entry"),
    ("Sr. Backend Engineer", "", "senior"), ("Lead Developer", "", "senior"), ("Lead Generation Specialist", "", "unknown"),
    ("Chief of Staff", "", "unknown"), ("(Senior) Data Engineer", "5+ years of experience", "unknown"),
    ("Junior/Senior Developer", "", "unknown"), ("Internal Auditor", "", "unknown"), ("Software Engineer II", "", "mid"),
    ("Developer", "You will mentor our interns.", "unknown"), ("Developer", "This is an internship position.", "internship"),
    ("Developer", "3+ years of professional experience", "mid"), ("Developer", "at least 7 years experience", "senior"),
    ("Developer", "No prior experience required.", "entry"), ("Developer", "We have 20 years in business.", "unknown"),
])
def test_levels(title, description, level):
    assert classify.level(title, description)[0] == level


@pytest.mark.parametrize("title,location_text,description,kwargs,mode", [
    ("Engineer", "Berlin", "", {}, "unknown"), ("Engineer", "Berlin", "We do not offer remote work.", {}, "unknown"),
    ("Engineer", "Berlin", "Experience with remote sensing.", {}, "unknown"), ("Engineer", "Berlin", "This is a hybrid role.", {}, "hybrid"),
    ("Engineer", "Remote - India", "", {}, "remote"), ("Engineer (no remote)", "Berlin", "", {}, "unknown"),
    ("Engineer", "Berlin", "", {"stated": "on-site"}, "on-site"), ("Engineer", "Berlin", "", {"remote_flag": True}, "remote"),
])
def test_work_modes(title, location_text, description, kwargs, mode):
    assert classify.work_mode(title, location_text, description, **kwargs)[0] == mode


@pytest.mark.parametrize("title,values,expected", [
    ("Engineer", [], "unknown"), ("Engineer", ["Full-time"], "full_time"), ("Engineer (Teilzeit)", [], "part_time"),
("Freelance Designer", [], "contract"), ("Engineer", ["full time", "part time"], "unknown"),
])
def test_employment(title, values, expected):
    assert classify.employment(title, values)[0] == expected


@pytest.mark.parametrize("text,expected", [
    ("$80,000 - $100,000", (80000, 100000, None, None)), ("USD 90k-110k per year", (90000, 110000, "USD", "year")),
    ("€60k–€75k p.a.", (60000, 75000, "EUR", "year")), ("50.000 - 60.000 € jährlich", (50000, 60000, "EUR", "year")),
    ("12-18 LPA", (1200000, 1800000, "INR", "year")), ("₹25,000 per month", (25000, 25000, "INR", "month")),
    ("£20 - £25 per hour", (20, 25, "GBP", "hour")), ("Up to £45,000", (None, 45000, "GBP", None)),
    ("from €3.500 monthly", (3500, None, "EUR", "month")),
    ("competitive", None), ("€50 voucher", None), ("10-20 people", None), ("100k users", None), (None, None),
])
def test_salary(text, expected):
    found = salary.parse(text)
    values = tuple(found[k] for k in ("salary_min", "salary_max", "salary_currency", "salary_period"))
    assert values == (expected or (None, None, None, None))


def test_description_salary_needs_pay_wording():
    assert salary.from_description("We raised €5,000,000.\nBudget: €2,000 per year for learning")["salary_min"] is None
    assert salary.from_description("Intro\nSalary: €55,000 - €65,000 per year")["salary_max"] == 65000


def test_structured_salary():
    found = salary.from_structured({"min": 1000000, "max": 1500000, "currency": "inr", "interval": "per-year-salary"})
    assert (found["salary_currency"], found["salary_period"]) == ("INR", "year")
    assert salary.from_structured({"min": 0, "max": 0})["salary_min"] is None


@pytest.mark.parametrize("text,skills", [
    ("JavaScript and MySQL", ["JavaScript", "MySQL"]), ("Node.js, Vue.js", ["Node.js", "Vue"]),
    ("We react to incidents quickly", []), ("React and ReactJS", ["React"]), ("an expressive, rusty trustee; NoSQLish", []),
    ("Java, SQL, k8s, golang, PySpark", ["Java", "SQL", "Kubernetes", "Go", "Spark"]), ("Let's go and spark joy", []),
])
def test_skills_match_whole_names(text, skills):
    assert sorted(extract_skills(text)) == sorted(skills)


def test_required_preferred_and_mentioned_skills():
    text = to_readable_text("<p>Our stack uses AWS.</p><h3>Requirements</h3><ul><li>Python and SQL</li><li>Kafka is a plus</li></ul>"
                            "<h3>Nice to have</h3><ul><li>Docker</li></ul><h3>Benefits</h3><p>Linux laptop</p>")
    found = split_skills(text)
    assert set(found["required"]) == {"Python", "SQL"} and set(found["preferred"]) == {"Kafka", "Docker"}
    assert set(found["mentioned"]) == {"AWS", "Linux"}


def test_duplicate_keys():
    assert dedup.company_key("Acme GmbH & Co. KG") == dedup.company_key("ACME")
    assert dedup.title_key("Data Engineer (m/w/d)") == dedup.title_key("data engineer")
    assert dedup.url_key("https://www.x.com/jobs/1/?utm_source=a") == dedup.url_key("https://x.com/jobs/1")
    assert dedup.url_key("https://x.com/?id=1") == "" and dedup.url_key("https://x.com/j?id=1") != dedup.url_key("https://x.com/j?id=2")


@pytest.mark.parametrize("text,low,high", [
    ("$120,000.00 - $150,000.00 per year", 120000, 150000), ("€60.000,00 - €70.000,00 per year", 60000, 70000),
    ("₹12,00,000 per year", 1200000, 1200000), ("Rs. 1,50,000 per month", 150000, 150000),
    ("Competitive salary and 401k.", None, None), ("Competitive salary and a €2,000 annual learning budget.", None, None),
    ("Salary: €50,000 plus bonus", 50000, 50000),
])
def test_salary_regressions(text, low, high):
    found = salary.from_description(text) if "alary" in text else salary.parse(text)
    assert (found["salary_min"], found["salary_max"]) == (low, high)


@pytest.mark.parametrize("title,description", [
    ("Developer", "We have over 15 years of experience in logistics."),
    ("Developer", "Our founders bring 20 years of combined industry experience."), ("Account Executive, Mid-Market", ""),
])
def test_employer_history_is_not_a_level(title, description):
    assert classify.level(title, description)[0] == "unknown"


@pytest.mark.parametrize("title", ["Hybrid Cloud Engineer", "Remote Sensing Scientist"])
def test_technical_terms_are_not_work_modes(title):
    assert classify.work_mode(title, "Berlin", "")[0] == "unknown"


@pytest.mark.parametrize("value,country,city", [
    ("Vienna, Virginia", "US", None), ("Manchester, NH", "US", None), ("Chennai, TN", "IN", "Chennai"), ("Berlin, DE", "DE", "Berlin")])
def test_us_states_override_the_city_table(value, country, city):
    parsed = location.parse(value)
    assert (parsed["country"], parsed["city"]) == (country, city)


def test_line_separators_do_not_join_words():
    assert extract_skills(to_readable_text("Python\u2028Java")) == ["Python", "Java"]


@pytest.mark.parametrize("text,found", [("Migrate our UI to React", True), ("Experience related to React and Redux", True),
                                         ("We react to incidents", False), ("You need to react quickly", False)])
def test_react_library_is_not_the_verb(text, found):
    assert ("React" in extract_skills(text)) is found


def test_permanent_contracts_do_not_state_hours():
    assert classify.employment("Engineer", ["permanent"])[0] == "unknown"
    assert classify.employment("Engineer", ["permanent", "part time"])[0] == "part_time"
