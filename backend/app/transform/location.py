"""Deterministic location parsing. Anything not in these tables stays unknown."""
from __future__ import annotations

import re

COUNTRIES = {
    "IN": ["india"], "DE": ["germany", "deutschland"], "US": ["united states", "united states of america", "usa", "u.s.", "u.s.a."],
    "GB": ["united kingdom", "great britain", "england", "scotland", "wales"], "CA": ["canada"], "AU": ["australia"],
    "AT": ["austria", "österreich"], "CH": ["switzerland", "schweiz"], "NL": ["netherlands", "the netherlands"],
    "FR": ["france"], "ES": ["spain"], "IT": ["italy"], "PT": ["portugal"], "PL": ["poland"], "IE": ["ireland"],
    "SE": ["sweden"], "DK": ["denmark"], "NO": ["norway"], "FI": ["finland"], "BE": ["belgium"], "CZ": ["czech republic", "czechia"],
    "RO": ["romania"], "SG": ["singapore"], "JP": ["japan"], "BR": ["brazil"], "MX": ["mexico"], "AR": ["argentina"],
    "AE": ["united arab emirates", "uae"], "IL": ["israel"], "ZA": ["south africa"], "NZ": ["new zealand"],
    "PH": ["philippines"], "PK": ["pakistan"], "BD": ["bangladesh"], "LK": ["sri lanka"], "LU": ["luxembourg"],
    "EE": ["estonia"], "LT": ["lithuania"], "LV": ["latvia"], "HU": ["hungary"], "GR": ["greece"], "TR": ["turkey"],
}
# Abbreviations that are only unambiguous when written in capitals.
_CAPITAL_CODES = {"US": "US", "UK": "GB", "USA": "US", "UAE": "AE"}

# city: (country, region, other spellings). Names shared by several well-known places are left out.
CITIES = {
    "Bengaluru": ("IN", "Karnataka", ["bangalore"]), "Mumbai": ("IN", "Maharashtra", ["bombay"]),
    "Pune": ("IN", "Maharashtra", []), "Hyderabad": ("IN", "Telangana", []), "Chennai": ("IN", "Tamil Nadu", ["madras"]),
    "Gurugram": ("IN", "Haryana", ["gurgaon"]), "Noida": ("IN", "Uttar Pradesh", []), "Delhi": ("IN", "Delhi", ["new delhi"]),
    "Kolkata": ("IN", "West Bengal", ["calcutta"]), "Ahmedabad": ("IN", "Gujarat", []), "Jaipur": ("IN", "Rajasthan", []),
    "Kochi": ("IN", "Kerala", ["cochin"]), "Coimbatore": ("IN", "Tamil Nadu", []), "Indore": ("IN", "Madhya Pradesh", []),
    "Berlin": ("DE", "Berlin", []), "Munich": ("DE", "Bavaria", ["münchen", "muenchen"]), "Hamburg": ("DE", "Hamburg", []),
    "Cologne": ("DE", "North Rhine-Westphalia", ["köln", "koeln"]), "Frankfurt": ("DE", "Hesse", ["frankfurt am main"]),
    "Stuttgart": ("DE", "Baden-Württemberg", []), "Düsseldorf": ("DE", "North Rhine-Westphalia", ["dusseldorf", "duesseldorf"]),
    "Leipzig": ("DE", "Saxony", []), "Dresden": ("DE", "Saxony", []), "Nuremberg": ("DE", "Bavaria", ["nürnberg", "nuernberg"]),
    "Hanover": ("DE", "Lower Saxony", ["hannover"]), "Bremen": ("DE", "Bremen", []), "Essen": ("DE", "North Rhine-Westphalia", []),
    "Dortmund": ("DE", "North Rhine-Westphalia", []), "Bonn": ("DE", "North Rhine-Westphalia", []),
    "Karlsruhe": ("DE", "Baden-Württemberg", []), "Mannheim": ("DE", "Baden-Württemberg", []),
    "Vienna": ("AT", "Vienna", ["wien"]), "Zurich": ("CH", "Zurich", ["zürich"]), "London": ("GB", "England", []),
    "Manchester": ("GB", "England", []), "Dublin": ("IE", "Leinster", []), "Amsterdam": ("NL", "North Holland", []),
    "Paris": ("FR", "Île-de-France", []), "Madrid": ("ES", "Madrid", []), "Barcelona": ("ES", "Catalonia", []),
    "Lisbon": ("PT", "Lisbon", ["lisboa"]), "Warsaw": ("PL", "Masovia", ["warszawa"]), "Stockholm": ("SE", "Stockholm", []),
    "Copenhagen": ("DK", "Capital Region", []), "San Francisco": ("US", "California", []), "New York": ("US", "New York", ["new york city", "nyc"]),
    "Seattle": ("US", "Washington", []), "Austin": ("US", "Texas", []), "Boston": ("US", "Massachusetts", []),
    "Toronto": ("CA", "Ontario", []), "Vancouver": ("CA", "British Columbia", []), "Sydney": ("AU", "New South Wales", []),
}
_REGIONS = {"karnataka": "IN", "maharashtra": "IN", "telangana": "IN", "tamil nadu": "IN", "haryana": "IN", "kerala": "IN",
            "bavaria": "DE", "bayern": "DE", "hesse": "DE", "hessen": "DE", "nordrhein-westfalen": "DE", "california": "US",
            "texas": "US", "ontario": "CA"}
_AREAS = {"worldwide": "worldwide", "anywhere": "worldwide", "global": "worldwide", "europe": "europe", "eu": "europe",
          "european union": "europe", "emea": "emea", "apac": "apac", "asia": "asia", "latam": "latam",
          "latin america": "latam", "north america": "north america", "americas": "americas", "africa": "africa"}

_COUNTRY_BY_NAME = {name: code for code, names in COUNTRIES.items() for name in names}
_CITY_BY_NAME = {name: city for city, (_, _, others) in CITIES.items() for name in [city.lower(), *others]}
_NOISE = re.compile(r"\b(remote|hybrid|on-?site|only|based|office|area|greater|metro(politan)?|region)\b|[()\[\]]", re.I)


def _parts(value: str) -> list[str]:
    pieces = re.split(r"[,;/|]|\s+(?:-|–|or|and|&)\s+", value)
    return [p for p in (" ".join(_NOISE.sub(" ", piece).split()).strip(" -–.:") for piece in pieces) if p]


def lookup(name: str) -> tuple[str | None, str | None]:
    """(city, country) for one place name; used by search as well."""
    key = " ".join(name.lower().split())
    city = _CITY_BY_NAME.get(key)
    if city:
        return city, CITIES[city][0]
    return None, _COUNTRY_BY_NAME.get(key) or _CAPITAL_CODES.get(name.strip())


_US_STATE_NAMES = frozenset((
    "alabama alaska arizona arkansas california colorado connecticut delaware florida georgia hawaii idaho illinois indiana iowa "
    "kansas kentucky louisiana maine maryland massachusetts michigan minnesota mississippi missouri montana nebraska nevada ohio "
    "oklahoma oregon pennsylvania tennessee texas utah vermont virginia washington wisconsin wyoming").split()) | {
    "new hampshire", "new jersey", "new mexico", "new york state", "north carolina", "north dakota", "rhode island",
    "south carolina", "south dakota", "west virginia"}
_US_STATE_CODES = frozenset(("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
                             "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY").split())


def parse(location: str | None, *, is_eligibility: bool = False) -> dict:
    """Where the job is, and, separately, where a remote applicant may live.

    `is_eligibility` marks sources whose location field states who may apply, not an office.
    """
    value = location or ""
    cities: list[str] = []
    countries: list[str] = []
    areas: list[str] = []
    for part in _parts(value):
        city, country = lookup(part)
        key = part.lower()
        if city:
            cities.append(city)
        elif country:
            countries.append(country)
        elif key in _REGIONS:
            countries.append(_REGIONS[key])
        elif key in _AREAS:
            areas.append(_AREAS[key])
    cities = list(dict.fromkeys(cities))
    # "Vienna, Virginia" is not Vienna. State codes clash with Indian ones ("Chennai, TN"), so skip those cities.
    elsewhere = False
    if cities and not countries and CITIES[cities[0]][0] != "US":
        india = CITIES[cities[0]][0] == "IN"
        if any(p.lower() in _US_STATE_NAMES or (p in _US_STATE_CODES and not india and p != CITIES[cities[0]][0]) for p in _parts(value) if lookup(p) == (None, None)):
            countries, cities, elsewhere = ["US"], [], True
    # An explicit country overrides a city table entry ("Hyderabad, Pakistan").
    stated = list(dict.fromkeys(countries))
    implied = list(dict.fromkeys(CITIES[c][0] for c in cities))
    all_countries = stated or implied
    city = cities[0] if len(cities) == 1 and (not stated or stated == implied) else None
    if city is None and len(cities) == 1:
        city = cities[0] if len(stated) == 1 else None
    result = {"country": None, "region": None, "city": None, "eligibility": []}
    remote_text = bool(re.search(r"\bremote\b", value, re.I))
    if is_eligibility or remote_text:
        result["eligibility"] = list(dict.fromkeys(areas + stated))
    if is_eligibility:
        return result
    result["country"] = all_countries[0] if len(all_countries) == 1 else None
    if remote_text and not cities and not elsewhere:
        result["country"] = None  # "Remote - India" limits applicants; it names no workplace
    result["city"] = city
    if city and CITIES[city][0] == result["country"]:
        result["region"] = CITIES[city][1]
    return result
