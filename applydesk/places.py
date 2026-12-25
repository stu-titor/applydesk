"""Country and US state names, used to spot which place a question is about."""
from __future__ import annotations

import re

COUNTRIES = {
    "United States": ["united states of america", "united states", "u.s.a.", "usa", "u.s.", "us", "america"],
    "United Kingdom": ["united kingdom", "great britain", "uk", "u.k.", "england", "scotland", "wales"],
    "Canada": ["canada"], "Ireland": ["republic of ireland", "ireland"], "Germany": ["germany"], "France": ["france"],
    "Spain": ["spain"], "Italy": ["italy"], "Netherlands": ["the netherlands", "netherlands"], "Poland": ["poland"],
    "Sweden": ["sweden"], "Norway": ["norway"], "Denmark": ["denmark"], "Finland": ["finland"], "Switzerland": ["switzerland"],
    "Austria": ["austria"], "Belgium": ["belgium"], "Portugal": ["portugal"], "India": ["india"], "Japan": ["japan"],
    "Singapore": ["singapore"], "Australia": ["australia"], "New Zealand": ["new zealand"], "Mexico": ["mexico"],
    "Brazil": ["brazil"], "Israel": ["israel"], "South Korea": ["south korea", "republic of korea"], "North Korea": ["north korea", "dprk"], "Iran": ["iran"], "Cuba": ["cuba"], "Syria": ["syria"], "Russia": ["russia", "russian federation"], "Belarus": ["belarus"], "China": ["china"],
    "Hong Kong": ["hong kong"], "Taiwan": ["taiwan"], "Malta": ["malta"], "Romania": ["romania"], "Czech Republic": ["czech republic", "czechia"],
    "United Arab Emirates": ["united arab emirates", "uae"], "South Africa": ["south africa"], "Argentina": ["argentina"],
    "Colombia": ["colombia"], "Chile": ["chile"], "Philippines": ["philippines"], "Vietnam": ["vietnam"], "Indonesia": ["indonesia"],
    "Malaysia": ["malaysia"], "Thailand": ["thailand"], "Turkey": ["turkey"], "Ukraine": ["ukraine"], "Greece": ["greece"],
    "Hungary": ["hungary"], "Nigeria": ["nigeria"], "Kenya": ["kenya"], "Egypt": ["egypt"], "Pakistan": ["pakistan"], "Bangladesh": ["bangladesh"],
}
STATES = dict(zip(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split(),
    "Alabama,Alaska,Arizona,Arkansas,California,Colorado,Connecticut,Delaware,District of Columbia,Florida,Georgia,Hawaii,Idaho,Illinois,Indiana,Iowa,Kansas,Kentucky,Louisiana,Maine,Maryland,Massachusetts,Michigan,Minnesota,Mississippi,Missouri,Montana,Nebraska,Nevada,New Hampshire,New Jersey,New Mexico,New York,North Carolina,North Dakota,Ohio,Oklahoma,Oregon,Pennsylvania,Rhode Island,South Carolina,South Dakota,Tennessee,Texas,Utah,Vermont,Virginia,Washington,West Virginia,Wisconsin,Wyoming".split(","),
))
EU = set("Austria,Belgium,Bulgaria,Croatia,Cyprus,Czech Republic,Denmark,Estonia,Finland,France,Germany,Greece,Hungary,Ireland,Italy,Latvia,Lithuania,Luxembourg,Malta,Netherlands,Poland,Portugal,Romania,Slovakia,Slovenia,Spain,Sweden".split(","))
_ALIASES = sorted(((a, c) for c, al in COUNTRIES.items() for a in al), key=lambda x: -len(x[0]))


def find_countries(text: str) -> list[str]:
    """Countries named in the text. "US" must be upper case so "tell us" is not a country."""
    found: list[str] = []
    for alias, country in _ALIASES:
        flags = 0 if alias == "us" else re.I
        needle = "US" if alias == "us" else alias
        if country not in found and re.search(rf"(?<![\w.]){re.escape(needle)}(?!\w)", text, flags):
            found.append(country)
    return found


def country_name(text: str) -> str:
    c = find_countries(text.strip().upper() if len(text.strip()) <= 4 else text)
    return c[0] if c else text.strip()


def job_country(location: str) -> str:
    """Country for a job location such as "Austin, TX". Blank when unclear."""
    c = find_countries(location)
    if len(c) == 1:
        return c[0]
    if not c and any(re.search(rf",\s*({ab}|{re.escape(nm)})\b", location) for ab, nm in STATES.items()):
        return "United States"
    return ""


def state_forms(state: str) -> list[str]:
    s = state.strip()
    for ab, nm in STATES.items():
        if s.lower() in (ab.lower(), nm.lower()):
            return [nm, ab]
    return [s] if s else []
