import html
import json
import os
import re
import requests

from datetime import datetime, timedelta, timezone

from tracker import (
    get_active_companies,
    get_existing_fingerprints,
    init_db,
    make_fingerprint,
    normalize_company,
    save_job,
    archive_stale_jobs
)
from sources import fetch_all_jobs

from urllib.parse import urlparse

if os.environ.get("CONFIG_JSON", "").strip():
    CONFIG = json.loads(os.environ["CONFIG_JSON"])
else:
    with open("config.json", "r", encoding="utf-8") as f:
        CONFIG = json.load(f)



def clean_description(raw_text):
    text = html.unescape(raw_text)
    text = re.split(r"Please mention the word", text, flags=re.IGNORECASE)[0]
    text = re.sub(r"<.*?>", " ", text)
    return re.sub(r"\s+", " ", text).strip()

NTFY_TOPIC = CONFIG.get("ntfy_topic", "")

def send_phone_alert(new_count, top_matches):
    if new_count <= 0:
        return
    top_lines = "\n".join(
        f"• {job['position']} @ {job['company']} (Score: {job['score']})"
        for job in top_matches[:3]
    )
    message = f"Found {new_count} new job match(es)!\n\nTop picks:\n{top_lines}"
    try:
        requests.post(
            "".join(["https://", "ntfy.sh/", NTFY_TOPIC]),
            data=message.encode("utf-8"),
            headers={"Title": "Job Bot Alert", "Tags": "briefcase"},
            timeout=10
        )
    except Exception as e:
        print(f"Phone alert failed: {e}")


def exceeds_max_office_days(full_text):
    if MAX_OFFICE_DAYS is None:
        return False

    office_day_matches = re.findall(
        r"\b([1-5])\s*(?:-\s*[1-5]\s*)?(?:days?|x|times)\s*(?:a\s+|per\s+|/\s*)?(?:week|wk|in[\s-]office|on[\s-]?site|onsite)?",
        full_text
    )
    for num_str in office_day_matches:
        if int(num_str) > MAX_OFFICE_DAYS:
            return True

    word_map = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
    for word, count in word_map.items():
        if count > MAX_OFFICE_DAYS and re.search(rf"\b{word}\s+days?\b", full_text):
            return True

    if MAX_OFFICE_DAYS <= 2:
        if re.search(r"\b(?:1|one)\s+days?\s*(?:a\s+|per\s+|/\s*)?(?:week\s+)?(?:remote|from home|wfh)\b", full_text):
            return True

    return any(phrase in full_text for phrase in TOO_MANY_OFFICE_DAYS)


def has_confirmed_allowed_hybrid_days(full_text):
    if MAX_OFFICE_DAYS is None:
        return True
    allowed_nums = [str(n) for n in range(1, MAX_OFFICE_DAYS + 1)]
    word_map = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}
    allowed_words = [word_map[n] for n in range(1, MAX_OFFICE_DAYS + 1) if n in word_map]

    num_pattern = r"\b(?:" + "|".join(allowed_nums) + r")\s*(?:days?|x|times)\s*(?:a\s+|per\s+|/\s*)?(?:week|wk|in[\s-]office|on[\s-]?site|onsite)"
    word_pattern = r"\b(?:" + "|".join(allowed_words) + r")\s+days?\s*(?:a\s+|per\s+|/\s*)?(?:week|wk|in[\s-]office|on[\s-]?site|onsite)"
    return bool(re.search(num_pattern, full_text) or re.search(word_pattern, full_text))


def evaluate_experience_penalty(description_lower):
    if not MAX_REQUIRED_YEARS or MAX_REQUIRED_YEARS <= 0:
        return False, 0

    # Match patterns like:
    # - "8+ years of experience", "15+ yrs in software engineering"
    # - "minimum 8 years building...", "at least 10-12 years working..."
    # - "8 to 10 years of proven track record..."
    pattern = re.compile(
        r"(?:minimum(?:\s+of)?|at\s+least|requires?|with|having|bring)?\s*"
        r"(\d{1,2})\s*(?:\+|or\s+more|to\s*\d{1,2}|[-–—]\s*\d{1,2})?\s*"
        r"(?:years?|yrs?)\s+"
        r"(?:of\s+|in\s+|building\s+|developing\s+|leading\s+|managing\s+|architecting\s+)?"
        r"(?:[\w/,&+-]+\s+){0,8}?"
        r"(?:experience|exp\b|developing|development|engineering|software|working|background|track\s+record|leadership)",
        re.IGNORECASE
    )

    preferred_markers = (
        "preferred", "nice to have", "nice-to-have", "bonus",
        "plus", "ideally", "desired", "a plus"
    )
    company_history_markers = (
        "in business", "history", "founded", "serving clients",
        "industry leader", "for over", "celebrating", "established"
    )

    penalty = 0
    for match in pattern.finditer(description_lower):
        years = int(match.group(1))
        if years <= MAX_REQUIRED_YEARS or years > 25:
            continue

        start = max(0, match.start() - 90)
        end = min(len(description_lower), match.end() + 90)
        context = description_lower[start:end]

        if any(marker in context for marker in company_history_markers):
            continue

        over_by = years - MAX_REQUIRED_YEARS
        if any(marker in context for marker in preferred_markers):
            if over_by > MAX_PREFERRED_YEARS_OVER:
                return True, 0
            penalty = max(penalty, over_by)
        else:
            return True, 0

    return False, penalty


def is_non_us_remote(job, title, location, clean_desc):
    full_lower = f"{title} {location} {clean_desc}".lower()
    raw_combined = f"{job.get('title', '')} {job.get('location', '')} {clean_desc}"
    urls = f"{job.get('url', '')} {job.get('apply_url', '')}".lower()

    # 1. Non-US currency symbols or currency codes tied to compensation
    if any(sym in raw_combined for sym in ("€", "£", "₹", "¥", "zł", "R$")):
        return True
    if re.search(
        r"\b(?:EUR|GBP|CAD|AUD|NZD|CHF|SEK|NOK|DKK|PLN|INR|SGD|HKD|JPY|BRL|MXN)\b",
        raw_combined,
    ):
        return True

    # 2. Non-US timezones (word-bounded so normal words don't trigger false positives)
    if re.search(
        r"\b(?:CET|CEST|GMT|BST|EET|EEST|WET|WEST|IST|AEST|AEDT|ACST|AWST|JST|KST|SGT|HKT|BRT|ART|SAST)\b",
        raw_combined,
    ):
        return True
    if re.search(r"\b(?:UTC|GMT)\s*[+-]\s*(?:[0123]|1[012])\b", raw_combined, re.IGNORECASE):
        return True

    # 3. Non-US country/region strings & work-authorization phrases
    if any(region in full_lower for region in DISQUALIFIED_REGIONS):
        return True
    if any(loc in location for loc in DISQUALIFIED_LOCATIONS):
        return True

    non_us_auth_patterns = (
        r"\b(?:right|eligible|authorized|eligible to work)\s+(?:to\s+work\s+)?in\s+(?:the\s+)?(?:uk|u\.k\.|eu|europe|canada|australia|india|germany|france|ireland|netherlands|spain|poland|brazil|mexico|singapore)\b",
        r"\b(?:based|located|residing|reside|living|live)\s+in\s+(?:the\s+)?(?:uk|u\.k\.|eu|europe|canada|australia|india|germany|france|ireland|netherlands|spain|poland|latam|emea|apac)\b",
        r"\b(?:uk|eu|europe|canada|australia|latam|emea|apac)\s+(?:only|residents?|based|citizens?)\b",
        r"\bremote\s*[-–—(/]\s*(?:uk|u\.k\.|eu|europe|canada|can|aus|australia|india|germany|france|ireland|latam|emea|apac)\b",
    )
    if any(re.search(pat, full_lower) for pat in non_us_auth_patterns):
        return True

    # 4. Non-US country-code apply URLs
    if re.search(r"\.(?:co\.uk|uk|de|nl|fr|es|it|pl|se|ch|ca|com\.au|au|in|sg|br|mx)(?:/|$)", urls):
        return True

    return False

def is_stale_posting(posted_at, max_age_days=14):
    if not posted_at:
        return False
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max_age_days)
    try:
        if isinstance(posted_at, (int, float)):
            ts = posted_at / 1000.0 if posted_at > 1e11 else float(posted_at)
            dt = datetime.fromtimestamp(ts, tz=timezone.utc)
            return dt < cutoff
        s = str(posted_at).strip()
        if s.isdigit():
            val = int(s)
            ts = val / 1000.0 if val > 1e11 else float(val)
            dt = datetime.fromtimestamp(ts, tz=timezone.utc)
            return dt < cutoff
        s_iso = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(s_iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt < cutoff
    except Exception:
        return False

def is_non_target_role(title_lower, description_lower):
    exclusions = ROLE_EXCLUSIONS

    # 1. Hard-block mobile & compliance titles (word-boundary safe for short terms like 'ios')
    for kw in exclusions.get("blocked_title_keywords", []):
        if re.search(rf"\b{re.escape(kw.lower())}\b", title_lower):
            return True

    # 2. Hard-block explicit mobile-app-building or non-coding liaison phrases
    for phrase in exclusions.get("blocked_description_phrases", []):
        if phrase.lower() in description_lower:
            return True

    # 3. Catch disguised non-coding regulatory/compliance roles lacking hands-on dev signals
    compliance_hits = len(re.findall(
        r"\b(regulatory|compliance|audit|examiner|liaison|governance|policy|finra|sec|occ|fdic)\b",
        description_lower
    ))
    coding_keywords = exclusions.get("require_coding_keywords", [])
    has_coding_signal = any(
        re.search(rf"\b{re.escape(ck.lower())}\b", description_lower) for ck in coding_keywords
    )

    if compliance_hits >= 4 and not has_coding_signal:
        return True

    return False

def fails_education_or_student_filter(title: str, description: str, config: dict) -> bool:
    """
    Returns True if the job should be blocked because:
    1. It is a student internship, co-op, or fellowship requiring current enrollment.
    2. config['require_no_degree'] is True and the description mandates a college degree
       without an 'or equivalent experience' allowance.
    """
    title_lower = (title or "").lower()
    desc_lower = (description or "").lower()
    combined = f"{title_lower}\n{desc_lower}"

    # 1. Block student internships, co-ops, and enrollment-locked roles
    student_title_patterns = [
        r"\bintern\b",
        r"\binternship\b",
        r"\bco-?op\b",
        r"\bstudent\b",
        r"\bapprentice(ship)?\b",
    ]
    if any(re.search(pat, title_lower) for pat in student_title_patterns):
        return True

    enrollment_patterns = [
        r"currently enrolled in (a |an )?(bachelor|master|undergraduate|graduate|degree)",
        r"pursuing (a |an )?(bachelor|master|bs|ba|ms|degree)",
        r"must be returning to school",
        r"expected graduation date",
    ]
    if any(re.search(pat, desc_lower) for pat in enrollment_patterns):
        return True

    # 2. Block hard degree requirements (when enabled in config.json)
    if not REQUIRE_NO_DEGREE:
        return False

    # Look for explicit degree requirement phrases
    degree_patterns = [
        r"\b(bachelor'?s?|master'?s?|b\.?s\.?|b\.?a\.?|m\.?s\.?|ph\.?d\.?)\s+(degree|in\s+[a-z\s]+)\s+(is\s+)?required",
        r"\brequires?\s+(a\s+)?(bachelor'?s?|master'?s?|b\.?s\.?|b\.?a\.?|m\.?s\.?|college|university|four[- ]year|4[- ]year)\s+degree",
        r"\bmust\s+have\s+(a\s+)?(bachelor'?s?|master'?s?|b\.?s\.?|b\.?a\.?|m\.?s\.?|college|university|4[- ]year)\s+degree",
        r"\bminimum\s+(education|qualification)s?:?\s*(bachelor'?s?|master'?s?|b\.?s\.?|b\.?a\.?)",
        r"\b(bachelor'?s?|master'?s?|b\.?s\.?|b\.?a\.?)\s+degree\s+or\s+higher\s+required",
    ]

    has_hard_degree_req = any(re.search(pat, combined) for pat in degree_patterns)
    if not has_hard_degree_req:
        return False

    # Allow if the posting explicitly accepts equivalent work experience
    equivalent_exp_patterns = [
        r"or\s+equivalent\s+(work\s+|practical\s+|professional\s+|industry\s+)?experience",
        r"equivalent\s+combination\s+of\s+education\s+and\s+experience",
        r"experience\s+in\s+lieu\s+of\s+(a\s+)?degree",
        r"degree\s+preferred",
    ]
    if any(re.search(pat, combined) for pat in equivalent_exp_patterns):
        return False

    return True

def is_unusable_apply_url(job):
    apply_url = (job.get("apply_url") or job.get("url") or "").strip()
    if not apply_url:
        return True

    parsed = urlparse(apply_url)
    host = parsed.netloc.lower()
    path = parsed.path.rstrip("/").lower()

    # 1. Block We Work Remotely internal resume-builder funnel links
    if "weworkremotely.com" in host:
        return True

    # 2. Block generic career cover pages with no specific job slug or query ID
    generic_paths = {"", "/careers", "/career", "/jobs", "/job", "/openings", "/positions"}
    if path in generic_paths and not parsed.query:
        return True

    # 3. Block Airbnb cover pages that lack a specific numeric job ID
    if "airbnb.com" in host and not re.search(r"/jobs/\d+", path):
        return True

    return False


def has_non_local_office_requirement(location_lower, description_lower):
    combined = f"{location_lower}\n{description_lower}"

    # Check if any local WNY city is mentioned
    has_local_city = any(city.lower() in combined for city in LOCAL_CITIES)
    if has_local_city:
        return False

    # Patterns indicating a physical office commitment tied to a city/office
    office_patterns = [
        r"\b(?:hybrid|on[\s-]?site|onsite|in[\s-]?office)\b[^.:\n]{0,60}\b(?:in|at|based in|located in|office in|hub in)\s+[a-z][a-z\s,.-]{2,40}",
        r"\b(?:based|located|headquartered|office|hub)\s+in\s+[a-z][a-z\s,.-]{2,40}[^.:\n]{0,60}\b(?:hybrid|on[\s-]?site|onsite|in[\s-]?office)\b",
        r"\bmust\s+(?:live|reside|be\s+based|be\s+located)\s+(?:in|within|near)\s+(?!the\s+united\s+states|the\s+u\.s\.|us\b|usa\b)[a-z][a-z\s,.-]{2,40}",
        r"\b(?:relocation|relocate)\s+to\s+[a-z][a-z\s,.-]{2,40}\s+(?:is\s+)?required\b",
    ]

    return any(re.search(pat, combined) for pat in office_patterns)

def score_job(job):
    company_norm = normalize_company(job.get("company", ""))
    if company_norm and any(ex in company_norm for ex in EXCLUDED_COMPANIES_NORM):
        return None

    if is_stale_posting(job.get("posted_at"), max_age_days=14):
        return None

    tags = job.get("tags", [])
    title = job.get("title", "").lower()
    location = job.get("location", "").lower()
    clean_desc = clean_description(job.get("description", ""))
    description = clean_desc.lower()
    full_text = f"{title} {location} {description}"
       
    if is_unusable_apply_url(job):
        return None

    if has_non_local_office_requirement(location, description):
        return None


    if is_non_us_remote(job, title, location, clean_desc):
        return None

    allowed_locations = ["remote", "anywhere", "worldwide", "usa", "united states", "buffalo", "hamburg"]
    if location and not any(allowed in location for allowed in allowed_locations):
        return None

    if exceeds_max_office_days(full_text):
        return None

    salary_max = job.get("salary_max") or 0
    if isinstance(salary_max, (int, float)) and 0 < salary_max < MIN_SALARY:
        return None

    if any(keyword in title for keyword in bad_title_keywords):
        return None
    if is_non_target_role(title, description):
        return None
    if fails_education_or_student_filter(title, description, CONFIG):
        return None
    if any(phrase in description for phrase in CUSTOMER_FACING_PHRASES):
        return None


    if any(phrase in full_text for phrase in NON_FULLTIME_PHRASES):
        return None

    should_block_exp, exp_penalty = evaluate_experience_penalty(description)
    if should_block_exp:
        return None

    match_found = False
    bad_match = False
    score = -exp_penalty

    is_local = any(city in full_text for city in LOCAL_CITIES)
    is_hybrid = "hybrid" in full_text
    is_remote = "remote" in full_text or location == ""

    if is_hybrid:
        if not is_local and not is_remote:
            return None
        if REQUIRE_CONFIRMED_HYBRID_DAYS and not is_remote and not has_confirmed_allowed_hybrid_days(full_text):
            return None
        score += HYBRID_BONUS
    elif is_remote:
        score += REMOTE_BONUS
    else:
        return None

    for keyword in good_title_keywords:
        if keyword in title:
            match_found = True
            score += good_title_keywords[keyword]

    for skill, points in resume_skills.items():
        if skill in description:
            score += points

    for phrase, points in builder_keywords.items():
        if phrase in description:
            score += points

    for tag in tags:
        if tag.lower() in bad_tags:
            bad_match = True
            score += bad_tags[tag.lower()]

        if tag.lower() in good_tags:
            match_found = True
            score += good_tags[tag.lower()]

    if match_found and not bad_match:
        return {
            "source": job.get("source", "unknown"),
            "score": score,
            "company": job.get("company"),
            "position": job.get("title"),
            "location": job.get("location"),
            "url": job.get("url"),
            "apply_url": job.get("apply_url"),
            "description": clean_desc,
            "tags": tags
        }

    return None

good_tags = {
    "backend": 10,
    "python": 8,
    "engineer": 5,
    "cloud": 4,
    "sys admin": 3,
    "ops": 2
}

bad_tags = {
    "marketing": -10,
    "recruiter": -10,
    "sales": -8,
    "customer support": -5,
    "customer service": -5,
    "accounting": -10
}

good_title_keywords = CONFIG.get("good_title_keywords", {})
bad_title_keywords = CONFIG.get("bad_title_keywords", {})
ROLE_EXCLUSIONS = CONFIG.get("role_exclusions", {})
resume_skills = CONFIG.get("resume_skills", {})
builder_keywords = CONFIG.get("builder_keywords", {})

TOP_MATCH_SCORE = CONFIG.get("top_match_score", 20)
MIN_SAVE_SCORE = CONFIG.get("min_save_score", 15)
MIN_SALARY = CONFIG.get("min_salary", 85000)
MAX_OFFICE_DAYS = CONFIG.get("max_office_days", 2)
REQUIRE_CONFIRMED_HYBRID_DAYS = CONFIG.get("require_confirmed_hybrid_days", True)
MAX_REQUIRED_YEARS = CONFIG.get("max_required_years_experience", 6)
MAX_PREFERRED_YEARS_OVER = CONFIG.get("max_preferred_years_over", 3)
HIDE_ACTIVE_COMPANIES = CONFIG.get("hide_companies_with_active_applications", True)
REQUIRE_NO_DEGREE = CONFIG.get("require_no_degree", True)
EXCLUDED_COMPANIES_NORM = [
    normalize_company(c) for c in CONFIG.get("excluded_companies", []) if normalize_company(c)
]

REMOTE_BONUS = 20
HYBRID_BONUS = 10
ONSITE_PENALTY = -25

LOCAL_CITIES = CONFIG.get("local_cities", [])

DISQUALIFIED_REGIONS = [
    "emea", "latam", "apac", "europe only", "european time zones",
    "based in the eu", "uk only", "canada only", "philippines",
    "outside the united states", "outside the us", "germany", "mexico",
    "berlin", "london", "warsaw", "estonia", "colombia", "brazil",
    "ireland", "seoul", "southeast asia", "singapore", "india", "latin america",
    "united kingdom", "u.k.", "asia-pacific", "asia pacific", "european union",
    "schengen", "australian", "canadian"
]

DISQUALIFIED_LOCATIONS = [
    "canada", "toronto", "vancouver", "montreal", "china", "europe",
    "uk", "united kingdom", "london", "dublin", "berlin", "australia",
    "sydney", "new zealand", "france", "spain", "poland", "netherlands",
    "sweden", "japan", "tokyo", "taiwan", "singapore", "india",
    "bengaluru", "argentina", "chile", "mexico", "brazil"
]

TOO_MANY_OFFICE_DAYS = [
    "3 days", "three days", "4 days", "four days", "5 days", "five days",
    "100% onsite", "100% on-site", "fully onsite", "fully on-site",
    "in-office 4", "in office 4", "in-office 3", "in office 3",
    "majority in office", "majority in-office"
]

CUSTOMER_FACING_PHRASES = [
    "customer-facing", "customer facing", "client-facing", "client facing",
    "outbound calls", "inbound calls", "cold calling", "customer calls",
    "manage client relationships", "own the commercial relationship",
    "frontline customer support", "handle customer inquiries"
]

NON_FULLTIME_PHRASES = [
    "task based", "task-based", "paid per task",
    "1099", "independent contractor", "contractor only",
    "freelance", "part-time", "part time",
    "commission only", "uncapped commission", "per task", "10 hours"
]

def run_search():
    jobs = fetch_all_jobs()
    print(f"Retrieved {len(jobs)} total records across all sources\n")

    init_db()
    archived_count = archive_stale_jobs(21)
    if archived_count:
        print(f"Auto-archived {archived_count} unapplied listing(s) older than 21 days.")
    existing_fps = get_existing_fingerprints()
    active_companies = get_active_companies() if HIDE_ACTIVE_COMPANIES else set()
    results = []

    for job in jobs:
        fp = make_fingerprint(job.get("company"), job.get("title"))
        if fp in existing_fps:
            continue
        existing_fps.add(fp)

        scored = score_job(job)
        if scored:
            results.append(scored)

    results.sort(key=lambda x: x["score"], reverse=True)

    top_matches = []
    strong_matches = []

    strong_matches_count = len(results)

    for result in results:
        if result["score"] >= TOP_MATCH_SCORE:
            top_matches.append(result)
        else:
            strong_matches.append(result)

    print()
    print(f"Strong matches found: {strong_matches_count}")
    print()

    print("TOP MATCHES")
    print("-----------")
    print()

    for result in top_matches:
        print("------------------")
        print(f"Score: {result['score']}")
        print(f"Company: {result['company']}")
        print(f"Position: {result['position']}")
        print(f"Location: {result['location'] or 'Remote'}")
        print(f"Apply URL: {result['apply_url']}")
        print()
        print(result["description"][:1000])
        print()
        print(f"Tags: {', '.join(result['tags'])}")
        print()

    print("OTHER STRONG MATCHES")
    print("--------------------")
    print()

    for result in strong_matches:
        if result["score"] < 15:
            continue

        print("------------------")
        print(f"Score: {result['score']}")
        print(f"Company: {result['company']}")
        print(f"Position: {result['position']}")
        print(f"Location: {result['location'] or 'Remote'}")
        print(f"Apply URL: {result['apply_url']}")
        print()
        print(result["description"][:1000])
        print()
        print(f"Tags: {', '.join(result['tags'])}")
        print()

    new_saved = 0
    alertable_jobs = []
    for result in results:
        if result["score"] >= MIN_SAVE_SCORE:
            save_job(result, source=result.get("source", "unknown"))
            new_saved += 1
            if normalize_company(result.get("company", "")) not in active_companies:
                alertable_jobs.append(result)

    print(f"Saved {new_saved} new matches to jobs.db.")
    send_phone_alert(len(alertable_jobs), alertable_jobs)
    return len(alertable_jobs)


if __name__ == "__main__":
    print("Job Bot Started")
    run_search()
