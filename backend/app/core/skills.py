
import re

# Maps common skill names and aliases to one canonical name.
SKILL_PATTERNS = {
    "Python": [r"python"],
    "Java": [r"java"],
    "JavaScript": [r"javascript", r"(?<![.\-])js"],  # not the "js" of Node.js or Vue.js
    "TypeScript": [r"typescript"],
    "C++": [r"c\+\+"],
    "C#": [r"c\#"],

    "FastAPI": [r"fastapi"],
    "Django": [r"django"],
    "Flask": [r"flask"],
    "Node.js": [r"node\.?js"],
    "Express.js": [r"express\.?js"],
    "Spring Boot": [r"spring boot"],

    "PostgreSQL": [r"postgres(?:ql)?"],
    "MySQL": [r"mysql"],
    "MongoDB": [r"mongodb"],
    "Redis": [r"redis"],
    "SQL": [r"sql"],

    "AWS": [r"aws", r"amazon web services"],
    "Azure": [r"azure"],
    "Docker": [r"docker"],
    "Kubernetes": [r"kubernetes", r"k8s"],
    "Jenkins": [r"jenkins"],

    "Machine Learning": [r"machine learning"],
    "Deep Learning": [r"deep learning"],
    "TensorFlow": [r"tensorflow"],
    "PyTorch": [r"pytorch"],
    "Pandas": [r"pandas"],
    "NumPy": [r"numpy"],
    "Scikit-learn": [r"scikit.learn", r"sklearn"],

    # "we react to incidents" is a verb; "migrate to React" is the library.
    "React": [r"reactjs", r"react\.js", r"(?-i:React)(?!\s+(?:to|quickly|fast|promptly|accordingly)\b)",
              r"(?<!to )(?<!we )(?<!you )react(?!\s+(?:to|quickly|fast|promptly|accordingly)\b)"],
    "Angular": [r"angular"],
    "HTML": [r"html"],
    "CSS": [r"css"],

    "Go": [r"golang"],
    "Rust": [r"rust"],
    "Kotlin": [r"kotlin"],
    "Ruby": [r"ruby"],
    "PHP": [r"php"],
    "Vue": [r"vue(?:\.?js)?"],
    "GraphQL": [r"graphql"],
    "Kafka": [r"kafka"],
    "Spark": [r"apache spark", r"pyspark", r"spark sql"],
    "Airflow": [r"airflow"],
    "Terraform": [r"terraform"],
    "Linux": [r"linux"],
    "Git": [r"git"],
    "Snowflake": [r"snowflake"],
    "Tableau": [r"tableau"],
    "Power BI": [r"power ?bi"],
}


_REQUIRED = re.compile(r"^\W*(requirements?|qualifications?|must[- ]haves?|what (you('ll)?|we) (bring|need|expect|require|are looking for)|"
                       r"your (profile|qualifications|skills)|who you are|skills (required|and experience)|dein profil|ihr profil|anforderungen)\b", re.I)
_PREFERRED = re.compile(r"^\W*(nice[- ]to[- ]haves?|preferred( qualifications| skills)?|bonus( points)?|pluses|good to have|von vorteil|wünschenswert)\b", re.I)
_OTHER = re.compile(r"^\W*(responsibilities|what you('ll| will) do|your (tasks|role|mission)|benefits|what we offer|we offer|about( us| the (role|company))?|"
                    r"deine aufgaben|ihre aufgaben|wir bieten)\b", re.I)
_PLUS = re.compile(r"\b(is a (big )?plus|nice to have|preferred|bonus|ideally|von vorteil)\b", re.I)


def split_skills(text: str) -> dict[str, list[str]]:
    """Skills by how the listing presents them. `text` has one heading or list item per line.

    required   under a requirements heading
    preferred  under a nice-to-have heading, or called a plus
    mentioned  anywhere else: present, but not stated as a requirement
    """
    found: dict[str, list[str]] = {"required": [], "preferred": [], "mentioned": []}
    section = "mentioned"
    for line in (text or "").split("\n"):
        if len(line) <= 80:
            for name, pattern in (("required", _REQUIRED), ("preferred", _PREFERRED), ("mentioned", _OTHER)):
                if pattern.search(line):
                    section = name
                    break
        kind = "preferred" if _PLUS.search(line) else section
        found[kind] += extract_skills(line)
    required = list(dict.fromkeys(found["required"]))
    preferred = [s for s in dict.fromkeys(found["preferred"]) if s not in required]
    mentioned = [s for s in dict.fromkeys(found["mentioned"]) if s not in required and s not in preferred]
    return {"required": required, "preferred": preferred, "mentioned": mentioned}


def extract_skills(text: str) -> list[str]:
    """Extract recognized technical skill mentions from text."""
    if not text:
        return []

    found = []

    for canonical_name, aliases in SKILL_PATTERNS.items():
        for alias in aliases:
            pattern = rf"(?<![a-zA-Z0-9]){alias}(?![a-zA-Z0-9])"

            if re.search(pattern, text, flags=re.IGNORECASE):
                found.append(canonical_name)
                break

    return found
