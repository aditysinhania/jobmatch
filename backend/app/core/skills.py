
import re

# Maps common skill names and aliases to one canonical name.
SKILL_PATTERNS = {
    "Python": [r"python"],
    "Java": [r"java"],
    "JavaScript": [r"javascript", r"js"],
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

    "React": [r"react(?:\.js)?"],
    "Angular": [r"angular"],
    "HTML": [r"html"],
    "CSS": [r"css"],
}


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
