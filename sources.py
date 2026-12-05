import json
import os
import requests
import xml.etree.ElementTree as ET


def load_config():
    env_cfg = os.environ.get("CONFIG_JSON", "").strip()
    if env_cfg:
        try:
            return json.loads(env_cfg)
        except Exception:
            pass
    try:
        with open("config.json", "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


HEADERS = {
    "Accept": "application/json"
}

def fetch_remoteok():
    jobs = []
    try:
        # RemoteOK works best with default requests headers; avoid rapid back-to-back calls
        response = requests.get("https://remoteok.com/api", timeout=15)
        response.raise_for_status()
        if not response.text.strip():
            print("RemoteOK returned an empty response (likely rate-limited; wait 1-2 mins).")
            return jobs
        data = response.json()
        for raw in data[1:]:
            jobs.append({
                "source": "remoteok",
                "company": raw.get("company", ""),
                "title": raw.get("position", ""),
                "location": raw.get("location", ""),
                "salary_max": raw.get("salary_max", 0),
                "description": raw.get("description", ""),
                "tags": raw.get("tags", []),
                "url": raw.get("url", ""),
                "apply_url": raw.get("apply_url") or raw.get("url", "")
            })
    except Exception as e:
        print(f"Error fetching RemoteOK: {e}")
    return jobs

def fetch_remotive():
    jobs = []
    try:
        url = "https://remotive.com/api/remote-jobs"
        params = {"category": "software-dev", "limit": 50}
        response = requests.get(url, params=params, headers=HEADERS, timeout=15)
        response.raise_for_status()
        if not response.text.strip().startswith("{"):
            print(f"Remotive returned non-JSON (status {response.status_code}): {response.text[:120]}")
            return jobs
        data = response.json()
        for raw in data.get("jobs", []):
            jobs.append({
                "source": "remotive",
                "company": raw.get("company_name", ""),
                "title": raw.get("title", ""),
                "location": raw.get("candidate_required_location", ""),
                "salary_max": 0,
                "description": raw.get("description", ""),
                "tags": raw.get("tags", []),
                "url": raw.get("url", ""),
                "apply_url": raw.get("url", "")
            })
    except Exception as e:
        print(f"Error fetching Remotive: {e}")
    return jobs

def fetch_jobicy():
    jobs = []
    try:
        # Updated Jobicy public API endpoint
        url = "https://jobicy.com/api/jobs"
        params = {"count": 50, "industry": "engineering"}
        response = requests.get(url, params=params, headers=HEADERS, timeout=15)
        response.raise_for_status()
        if not response.text.strip().startswith("{"):
            print(f"Jobicy returned non-JSON (status {response.status_code}): {response.text[:120]}")
            return jobs
        data = response.json()
        for raw in data.get("jobs", []):
            jobs.append({
                "source": "jobicy",
                "company": raw.get("companyName", ""),
                "title": raw.get("jobTitle", ""),
                "location": raw.get("jobGeo", ""),
                "salary_max": raw.get("annualSalaryMax") or 0,
                "description": raw.get("jobDescription", ""),
                "tags": raw.get("jobIndustry", []) + raw.get("jobType", []),
                "url": raw.get("url", ""),
                "apply_url": raw.get("url", "")
            })
    except Exception as e:
        print(f"Error fetching Jobicy: {e}")
    return jobs

import re
from urllib.parse import quote_plus, urlparse


def _extract_direct_wwr_url(link: str, guid: str, description: str) -> str:
    """Return a direct non-WWR external URL if available, otherwise empty string."""
    blocked_domains = (
        "weworkremotely.com",
        "wwr-pro.s3",
        "linkedin.com",
        "twitter.com",
        "x.com",
        "facebook.com",
        "instagram.com",
        "youtube.com",
        "tiktok.com",
        "toptal.com",
    )

    def is_valid_external(url: str) -> bool:
        if not url or not url.startswith("http"):
            return False
        host = urlparse(url).netloc.lower()
        return bool(host) and not any(b in host for b in blocked_domains)

    # 1. Check RSS <link> first (WWR puts external URLs in <link>, while <guid> is internal)
    if is_valid_external(link):
        return link

    # 2. Check <guid> just in case
    if is_valid_external(guid):
        return guid

    # 3. Scan <description> HTML for external ATS / company career links
    found_urls = re.findall(r'href=["\'](https?://[^"\']+)["\']', description or "", flags=re.IGNORECASE)
    for candidate in found_urls:
        if is_valid_external(candidate):
            return candidate

    return ""


def fetch_weworkremotely(skip_gated: bool = True):
    jobs = []
    base = "".join(["https://", "weworkremotely.com", "/categories/"])
    feeds = [
        base + "remote-back-end-programming-jobs.rss",
        base + "remote-full-stack-programming-jobs.rss",
    ]
    rss_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/rss+xml, application/xml, text/xml;q=0.9,*/*;q=0.8",
    }
    non_us_regions = (
        "europe only",
        "uk only",
        "latin america only",
        "latam only",
        "asia only",
        "africa only",
        "oceania only",
        "emea only",
        "apac only",
        "canada only",
    )

    for feed_url in feeds:
        try:
            response = requests.get(feed_url, headers=rss_headers, timeout=15)
            response.raise_for_status()
            root = ET.fromstring(response.content)

            for item in root.findall("./channel/item"):
                raw_title = item.findtext("title", "")
                if ":" in raw_title:
                    company, title = [part.strip() for part in raw_title.split(":", 1)]
                else:
                    company, title = "Unknown", raw_title.strip()

                region = (item.findtext("region", "") or "Remote").strip()
                if any(bad in region.lower() for bad in non_us_regions):
                    continue

                guid = (item.findtext("guid") or "").strip()
                link = (item.findtext("link") or "").strip()
                description = item.findtext("description", "")

                direct_url = _extract_direct_wwr_url(link, guid, description)

                if not direct_url:
                    if skip_gated:
                        continue
                    query = quote_plus(f'"{company}" "{title}" careers OR apply')
                    direct_url = "".join(["https://", "www.google.com", "/search?q=", query])
                jobs.append({
                    "source": "weworkremotely",
                    "company": company,
                    "title": title,
                    "location": region,
                    "salary_max": 0,
                    "description": description,
                    "tags": ["remote"],
                    "url": direct_url,
                    "apply_url": direct_url,
                })
        except Exception as e:
            print(f"Error fetching We Work Remotely ({feed_url}): {e}")
    return jobs




def fetch_greenhouse():
    jobs = []
    try:
        config = load_config()
        companies = config.get("greenhouse_companies", [])
    except Exception:
        companies = ["stripe", "plaid", "cloudflare", "gitlab"]
    base_url = "https://" + "boards-api.greenhouse.io/v1/boards/"
    for slug in companies:
        try:
            url = f"{base_url}{slug}/jobs"
            response = requests.get(url, params={"content": "true"}, headers=HEADERS, timeout=15)
            if response.status_code != 200:
                continue
            data = response.json()
            for raw in data.get("jobs", []):
                location_obj = raw.get("location") or {}
                location_name = location_obj.get("name", "")
                jobs.append({
                    "source": f"greenhouse ({slug})",
                    "company": slug.capitalize(),
                    "title": raw.get("title", ""),
                    "location": location_name,
                    "salary_max": 0,
                    "description": raw.get("content", ""),
                    "tags": ["greenhouse"],
                    "url": raw.get("absolute_url", ""),
                    "apply_url": raw.get("absolute_url", "")
                })
        except Exception as e:
            print(f"Error fetching Greenhouse ({slug}): {e}")
    return jobs

def fetch_lever():
    jobs = []
    try:
        config = load_config()
        companies = config.get("lever_companies", [])
    except Exception:
        companies = []

    base_url = "https://" + "api.lever.co/v0/postings/"
    for slug in companies:
        try:
            url = f"{base_url}{slug}"
            response = requests.get(url, params={"mode": "json"}, headers=HEADERS, timeout=15)
            if response.status_code != 200:
                continue
            data = response.json()
            for raw in data:
                categories = raw.get("categories") or {}
                location_name = categories.get("location", "")
                workplace = raw.get("workplaceType", "")
                if workplace == "remote" and "remote" not in location_name.lower():
                    location_name = f"Remote - {location_name}" if location_name else "Remote"

                jobs.append({
                    "source": f"lever ({slug})",
                    "company": slug.capitalize(),
                    "title": raw.get("text", ""),
                    "location": location_name,
                    "salary_max": 0,
                    "description": raw.get("descriptionPlain", "") or raw.get("description", ""),
                    "tags": ["lever", categories.get("team", "")],
                    "url": raw.get("hostedUrl", ""),
                    "apply_url": raw.get("hostedUrl") or raw.get("applyUrl", ""),
                    "posted_at": raw.get("createdAt")
                     })
        except Exception as e:
            print(f"Error fetching Lever ({slug}): {e}")
    return jobs


def fetch_ashby():
    jobs = []
    try:
        config = load_config()
        companies = config.get("ashby_companies", [])
    except Exception:
        companies = []

    base_url = "https://" + "api.ashbyhq.com" + "/posting-api/job-board/"

    for slug in companies:
        try:
            url = f"{base_url}{slug}"
            response = requests.get(url, headers=HEADERS, timeout=15)
            if response.status_code != 200:
                continue
            data = response.json()
            for raw in data.get("jobs", []):
                location_name = raw.get("location", "")
                if raw.get("isRemote") and "remote" not in location_name.lower():
                    location_name = f"Remote - {location_name}" if location_name else "Remote"

                jobs.append({
                    "source": f"ashby ({slug})",
                    "company": slug.capitalize(),
                    "title": raw.get("title", ""),
                    "location": location_name,
                    "salary_max": 0,
                    "description": raw.get("descriptionPlain", "") or raw.get("descriptionHtml", ""),
                    "tags": ["ashby", raw.get("department", "")],
                    "url": raw.get("jobUrl", ""),
                    "apply_url": raw.get("applyUrl") or raw.get("jobUrl", "")
                })
        except Exception as e:
            print(f"Error fetching Ashby ({slug}): {e}")
    return jobs

def _select_jsearch_apply_url(raw: dict) -> tuple[str, str]:
    """Prefer direct ATS links from apply_options and block resume-funnel/paywall wrappers."""
    blocked_domains = (
        "weworkremotely.com",
        "theladders.com",
        "ladders.com",
        "ziprecruiter.com",
        "talent.com",
        "resume-library.com",
        "resumelibrary.com",
        "bebee.com",
        "jooble.org",
        "geebo.com",
        "adzuna.com",
        "neuvoo.com",
        "simplyhired.com",
        "snagajob.com",
        "monster.com",
        "careerbuilder.com",
    )

    def is_blocked(url: str) -> bool:
        if not url or not url.startswith("http"):
            return True
        low = url.lower()
        return any(dom in low for dom in blocked_domains)

    apply_options = raw.get("apply_options") or []
    default_publisher = raw.get("job_publisher") or "jsearch"

    # 1. Prefer options explicitly marked is_direct == True and not on a wrapper domain
    for opt in apply_options:
        link = (opt.get("apply_link") or "").strip()
        if opt.get("is_direct") and not is_blocked(link):
            return link, (opt.get("publisher") or default_publisher)

    # 2. Any non-blocked apply_options link
    for opt in apply_options:
        link = (opt.get("apply_link") or "").strip()
        if not is_blocked(link):
            return link, (opt.get("publisher") or default_publisher)

    # 3. Fallback to top-level job_apply_link if not blocked
    top_link = (raw.get("job_apply_link") or "").strip()
    if not is_blocked(top_link):
        return top_link, default_publisher

    # 4. Rewrite blocked wrapper links to a direct company careers Google search
    company = (raw.get("employer_name") or "").strip()
    title = (raw.get("job_title") or "").strip()
    query = quote_plus(f'"{company}" "{title}" careers OR apply')
    search_url = "".join(["https://", "www.google", ".com/search?q=", query])
    return search_url, f"{default_publisher} (direct search)"


def fetch_jsearch():
    jobs = []
    try:
        config = load_config()
        api_key = config.get("rapidapi_key", "")
        queries = config.get("jsearch_queries", [])
    except Exception:
        return jobs

    if not api_key or api_key == "your-rapidapi-key":
        return jobs

    host = "jsearch.p." + "rapidapi.com"
    url = "https://" + host + "/search-v2"
    headers = {
        "X-RapidAPI-Key": api_key,
        "X-RapidAPI-Host": host
    }

    for query in queries:
        try:
            params = {
                "query": query,
                "page": "1",
                "num_pages": "1",
                "date_posted": "week",
                "country": "us"
            }
            response = requests.get(url, headers=headers, params=params, timeout=20)
            if response.status_code != 200:
                print(f"JSearch error ({query}): status {response.status_code}")
                continue
            data = response.json()
            for raw in data.get("data", {}).get("jobs", []):
                city = raw.get("job_city") or ""
                state = raw.get("job_state") or ""
                country = raw.get("job_country") or ""
                loc_parts = [p for p in [city, state, country] if p]
                location_name = ", ".join(loc_parts)
                if raw.get("job_is_remote") and "remote" not in location_name.lower():
                    location_name = f"Remote - {location_name}" if location_name else "Remote"

                best_url, publisher = _select_jsearch_apply_url(raw)
                jobs.append({
                    "source": f"jsearch ({publisher})",
                    "company": raw.get("employer_name", ""),
                    "title": raw.get("job_title", ""),
                    "location": location_name,
                    "salary_max": raw.get("job_max_salary") or 0,
                    "description": raw.get("job_description", ""),
                    "tags": ["jsearch", publisher.lower()],
                    "url": best_url,
                    "apply_url": best_url
                })
        except Exception as e:
            print(f"Error fetching JSearch ({query}): {e}")
    return jobs

def fetch_himalayas():
    jobs = []
    try:
        url = "https://" + "himalayas.app/jobs/api"
        params = {"limit": 50}
        response = requests.get(url, params=params, headers=HEADERS, timeout=15)
        response.raise_for_status()
        data = response.json()
        for raw in data.get("jobs", []):
            restrictions = raw.get("locationRestrictions") or []
            location_name = ", ".join(restrictions) if restrictions else "Remote"
            if "remote" not in location_name.lower():
                location_name = f"Remote - {location_name}"
            jobs.append({
                "source": "himalayas",
                "company": raw.get("companyName", ""),
                "title": raw.get("title", ""),
                "location": location_name,
                "salary_max": raw.get("maxSalary") or 0,
                "description": raw.get("description", ""),
                "tags": ["himalayas"] + (raw.get("categories") or []),
                "url": raw.get("applicationLink") or raw.get("guid", ""),
                "apply_url": raw.get("applicationLink") or raw.get("guid", "")
            })
    except Exception as e:
        print(f"Error fetching Himalayas: {e}")
    return jobs


def fetch_workingnomads():
    jobs = []
    try:
        url = "".join(["https://", "www.workingnomads", ".com/api/exposed_jobs/"])
        response = requests.get(url, headers=HEADERS, timeout=15)
        response.raise_for_status()
        data = response.json()
        for raw in data:
            category = (raw.get("category_name") or "").lower()
            if "dev" not in category and "engineer" not in category and "sysadmin" not in category:
                continue
            location_name = (raw.get("location") or "").strip() or "Remote"
            tags = [t.strip() for t in (raw.get("tags") or "").split(",") if t.strip()]
            jobs.append({
                "source": "workingnomads",
                "company": raw.get("company_name", ""),
                "title": raw.get("title", ""),
                "location": location_name,
                "salary_max": 0,
                "description": raw.get("description", ""),
                "tags": ["workingnomads"] + tags,
                "url": raw.get("url", ""),
                "apply_url": raw.get("url", "")
            })
    except Exception as e:
        print(f"Error fetching Working Nomads: {e}")
    return jobs



def fetch_arbeitnow():
    jobs = []
    try:
        url = "".join(["https://", "www.arbeitnow", ".com/api/job-board-api"])
        response = requests.get(url, headers=HEADERS, timeout=15)
        response.raise_for_status()
        data = response.json()
        items = data if isinstance(data, list) else data.get("data", [])
        eu_markers = ("remote uk", "remote netherlands", "remote germany", "remote france", "£", "€")
        for raw in items:
            job_url = raw.get("url", "")
            desc_lower = (raw.get("description") or "").lower()
            if ".co.uk/" in job_url or ".nl/" in job_url or ".de/" in job_url:
                continue
            if any(marker in desc_lower for marker in eu_markers):
                continue
            location_name = raw.get("location", "")
            if raw.get("remote") and "remote" not in location_name.lower():
                location_name = f"Remote - {location_name}" if location_name else "Remote"
            jobs.append({
                "source": "arbeitnow",
                "company": raw.get("company_name", ""),
                "title": raw.get("title", ""),
                "location": location_name,
                "salary_max": 0,
                "description": raw.get("description", ""),
                "tags": ["arbeitnow"] + (raw.get("tags") or []),
                "url": job_url,
                "apply_url": job_url
            })
    except Exception as e:
        print(f"Error fetching Arbeitnow: {e}")
    return jobs



def fetch_workable():
    jobs = []
    try:
        config = load_config()
        companies = config.get("workable_companies", [])
    except Exception:
        companies = []
    base_url = "".join(["https://", "apply.workable", ".com/api/v3/accounts/"])
    for slug in companies:
        try:
            url = f"{base_url}{slug}/jobs"
            response = requests.post(url, json={"query": "", "location": [], "department": [], "worktype": []}, headers=HEADERS, timeout=15)
            if response.status_code != 200:
                continue
            data = response.json()
            for raw in data.get("results", []):
                shortcode = raw.get("shortcode", "")
                job_url = "".join(["https://", "apply.workable", f".com/{slug}/j/{shortcode}/"]) if shortcode else ""
                loc = raw.get("location") or {}
                city = loc.get("city") or ""
                region = loc.get("region") or ""
                country = loc.get("country") or ""
                location_name = ", ".join([p for p in [city, region, country] if p])
                if raw.get("remote") and "remote" not in location_name.lower():
                    location_name = f"Remote - {location_name}" if location_name else "Remote"
                jobs.append({
                    "source": f"workable ({slug})",
                    "company": slug.capitalize(),
                    "title": raw.get("title", ""),
                    "location": location_name,
                    "salary_max": 0,
                    "description": f"{raw.get('title', '')} - {raw.get('department', '')}",
                    "tags": ["workable", raw.get("department", "")],
                    "url": job_url,
                    "apply_url": job_url
                })
        except Exception as e:
            print(f"Error fetching Workable ({slug}): {e}")
    return jobs



def fetch_all_jobs():
    all_jobs = []
    all_jobs.extend(fetch_remoteok())
    all_jobs.extend(fetch_remotive())
    all_jobs.extend(fetch_jobicy())
    all_jobs.extend(fetch_weworkremotely())
    all_jobs.extend(fetch_greenhouse())
    all_jobs.extend(fetch_lever())
    all_jobs.extend(fetch_ashby())
    all_jobs.extend(fetch_jsearch())
    all_jobs.extend(fetch_himalayas())
    all_jobs.extend(fetch_workingnomads())
    all_jobs.extend(fetch_arbeitnow())
    all_jobs.extend(fetch_workable())
    return all_jobs




