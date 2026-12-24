"""Generate config/search_queries.json from the (public) candidate profile."""
from __future__ import annotations

from itertools import product

from common.utils import iso, utcnow

DEFAULT_PHRASE_GROUPS = [
    ['"send your cv"', '"send your resume"'],
    ['"share your resume"', '"share your cv"'],
    ['"email your resume"', '"email your cv"'],
    ['"send cv to"', '"send resume to"'],
    ['"share your profile"', '"send profile to"'],
    ['"apply via email"', '"cv at"'],
]

INDIA_HUBS = ["India", "Bengaluru", "Bangalore", "Pune", "Hyderabad", "Chennai", "Gurugram", "Gurgaon",
              "Noida", "Delhi NCR", "Mumbai", "Ahmedabad", "Jaipur", "Kolkata", "Indore", "Chandigarh"]

PRESERVED_KEYS = ("sources", "freelance_search_terms", "extra_linkedin_terms", "linkedin_search_titles", "search_phrases", "phrase_groups", "excluded_job_types", "min_match_score",
                  "search_frequency", "locations", "remote_preferences", "linkedin", "extra_job_titles",
                  "blocked_companies")


def default_sources() -> dict:
    return {
        "linkedin_posts": {
            "enabled": True,
            "description": "Public LinkedIn posts discovered through a search API (site:linkedin.com/posts). LinkedIn itself is never crawled.",
            "provider_order": ["brave", "serper", "serpapi"],
            "queries_per_run": 3,
            "results_per_query": 20,
            "freshness_days": 31,
            "min_interval_minutes": 180,
            "max_post_age_days": 30,
        },
        "linkedin_freelance": {
            "enabled": True,
            "description": "Public LinkedIn posts about freelance / part-time / project work, via the same search API. Contact by email, LinkedIn DM or WhatsApp as stated in the post.",
            "provider_order": ["brave", "serper", "serpapi"],
            "queries_per_run": 2,
            "results_per_query": 20,
            "freshness_days": 31,
            "min_interval_minutes": 360,
            "max_post_age_days": 30,
        },
        "hn_whoishiring": {
            "enabled": True,
            "description": "Hacker News monthly 'Who is hiring?' thread via the official Algolia HN API.",
            "min_interval_minutes": 180,
            "lookback_days": 35,
        },
        "remotive": {
            "enabled": True,
            "description": "Remotive public API (remote jobs). Their terms ask for at most ~4 requests a day and a link back to Remotive.",
            "min_interval_minutes": 360,
            "category": "devops",
            "search_terms": ["devops", "cloud", "kubernetes", "sre"],
        },
        "arbeitnow": {
            "enabled": True,
            "description": "Arbeitnow public job-board API.",
            "min_interval_minutes": 240,
            "pages": 3,
        },
        "remoteok": {
            "enabled": True,
            "description": "Remote OK public API (attribution required: links point back to remoteok.com).",
            "min_interval_minutes": 360,
        },
        "jobicy": {
            "enabled": True,
            "description": "Jobicy public remote-jobs API.",
            "min_interval_minutes": 360,
            "tags": ["devops", "cloud", "kubernetes"],
        },
        "himalayas": {
            "enabled": True,
            "description": "Himalayas public jobs search API.",
            "min_interval_minutes": 360,
            "search_terms": ["devops", "site reliability", "platform engineer", "cloud engineer"],
            "pages": 2,
        },
        "career_pages": {
            "enabled": True,
            "description": "Company career pages. type: greenhouse | lever | ashby | html. html pages are read via schema.org JobPosting JSON-LD and robots.txt is honoured.",
            "min_interval_minutes": 360,
            "max_links_per_page": 15,
            "companies": [],
            "_example_companies": [
                {"company": "Example Co", "type": "greenhouse", "board": "exampleco"},
                {"company": "Example Co", "type": "lever", "board": "exampleco"},
                {"company": "Example Co", "type": "ashby", "board": "exampleco"},
                {"company": "Example Co", "type": "html", "url": "https://careers.example.com/jobs"},
            ],
        },
    }


def build_linkedin_queries(titles: list[str], phrase_groups: list[list[str]], locations: list[str]) -> list[str]:
    """Broad queries: domain filter + unquoted role + ONE quoted application phrase.

    Search engines support `site:` with a domain only (not a path), so we query
    site:linkedin.com and keep /posts/ URLs in code. Narrow, fully-quoted queries
    returned nothing in practice.
    """
    phrases = [p for group in phrase_groups for p in group]
    loc_cycle = ["", "India", "remote"]
    queries = []
    for i, (phrase, title) in enumerate(product(phrases, titles)):
        loc = loc_cycle[i % len(loc_cycle)]
        q = f"site:linkedin.com hiring {title} {phrase}"
        if loc:
            q += f" {loc}"
        queries.append(q)
    return queries


DEFAULT_FREELANCE_TERMS = [
    # phrased like the posts themselves ("hiring", "looking for"), which is what returns /posts/ URLs
    "hiring freelance DevOps engineer", "looking for freelance DevOps engineer project",
    "hiring part time DevOps engineer", "looking for DevOps freelancer DM",
    "freelance Kubernetes engineer needed project", "hiring freelance Azure DevOps engineer",
    "freelance AWS DevOps engineer project hiring", "looking for freelance Terraform engineer",
    "part time DevOps project remote hiring", "freelance DevOps opportunity remote",
    "urgent requirement freelance DevOps", "hiring freelance cloud engineer project",
]


# Different wordings that recruiters use in India posts; they surface posts the title x phrase grid misses.
DEFAULT_EXTRA_LINKEDIN_TERMS = [
    "hiring DevOps engineer immediate joiners share resume", "DevOps engineer notice period 30 days send CV",
    "urgent hiring DevOps engineer mail your resume", "DevOps opening 3+ years share your CV",
    "Azure DevOps engineer 2-5 years share resume", "AWS DevOps engineer 3-6 years send resume",
    "Kubernetes engineer opening drop your resume", "Terraform engineer hiring share CV email",
    "DevOps C2H opening share resume", "DevOps contract to hire India send CV",
    "hiring DevOps Bangalore share resume at", "hiring DevOps Pune send your CV to",
    "hiring DevOps Hyderabad email resume", "hiring DevOps Noida Gurgaon share CV",
    "hiring DevOps Chennai send resume", "hiring DevOps Mumbai share profile",
    "hiring DevOps Jaipur Ahmedabad Indore share CV", "work from home DevOps engineer India send resume",
    "SRE opening India share your resume at", "cloud engineer Azure opening share CV mail",
    "GCP DevOps engineer hiring share resume", "DevSecOps engineer opening India send CV",
    "platform engineer Kubernetes India mail resume", "CI/CD engineer Jenkins hiring share resume",
    "Azure cloud engineer AKS hiring send resume", "AWS EKS engineer hiring India share CV",
    "MLOps DevOps engineer hiring send resume", "DevOps engineer walk-in drive resume",
    "we are hiring DevOps referral share resume", "#hiring #devops email your CV",
]


def build_freelance_queries(terms: list[str]) -> list[str]:
    """One plain query per term; providers adapt `site:` (Serper free plan turns it into a keyword)."""
    return [f"site:linkedin.com {t}" for t in terms]


def generate_search_config(profile: dict, existing: dict | None = None) -> dict:
    existing = existing or {}
    roles = profile.get("target_roles", {})
    titles = roles.get("primary", []) + roles.get("stretch", []) + existing.get("extra_job_titles", [])
    skills = profile.get("skills", {}).get("by_category", {})
    core = []
    for cat in ("cloud", "containers", "iac", "ci_cd", "security", "observability", "scripting", "os", "networking"):
        core.extend(skills.get(cat, []))
    exp = profile.get("target_experience_range", {"min": 0, "max": 10})
    remote_ok = profile.get("candidate", {}).get("remote_ok", True)
    relocation_ok = profile.get("candidate", {}).get("relocation_ok", False)
    country = profile.get("candidate", {}).get("location", {}).get("country") or "India"

    cfg = {
        "_comment": "Generated from the candidate CV by scripts/build_profile.py. Keys listed in _preserved_on_regenerate keep your manual edits.",
        "_preserved_on_regenerate": list(PRESERVED_KEYS),
        "generated_at": iso(utcnow()),
        "target_job_titles": titles,
        "linkedin_search_titles": [t for t in roles.get("primary", []) if t != "SRE"][:10],
        "skill_keywords": core,
        "experience_range": {"min_years": exp["min"], "max_years": exp["max"],
                             "candidate_years": profile.get("experience", {}).get("total_years")},
        "locations": INDIA_HUBS if country == "India" else [country],
        "remote_preferences": {"remote": remote_ok, "hybrid": True, "onsite": True,
                               "relocation": relocation_ok, "home_country": country},
        "search_phrases": [
            "Send your CV to", "Share your resume at", "Email your resume", "Hiring DevOps Engineer",
            "Send profile to", "CV at", "Apply via email", "We're hiring DevOps",
        ],
        "phrase_groups": DEFAULT_PHRASE_GROUPS,
        "freelance_search_terms": DEFAULT_FREELANCE_TERMS,
        "extra_linkedin_terms": DEFAULT_EXTRA_LINKEDIN_TERMS,
        "sources": default_sources(),
        "excluded_job_types": ["internship", "unpaid", "freelance-only bidding", "linkedin easy apply",
                               "linkedin-only application", "ats-only application"],
        "blocked_companies": [],
        "min_match_score": 60,
        "search_frequency": {"cron": "*/30 * * * *",
                             "note": "GitHub may delay scheduled runs; each source also has min_interval_minutes."},
    }
    for key in PRESERVED_KEYS:
        if key in existing:
            if key == "sources":
                merged = cfg["sources"]
                for name, sc in existing["sources"].items():
                    merged[name] = {**merged.get(name, {}), **sc}
                cfg["sources"] = merged
            else:
                cfg[key] = existing[key]
    cfg["linkedin_freelance_queries"] = build_freelance_queries(cfg.get("freelance_search_terms", DEFAULT_FREELANCE_TERMS))
    cfg["linkedin_queries"] = build_linkedin_queries(cfg["linkedin_search_titles"], cfg["phrase_groups"], cfg["locations"])
    cfg["linkedin_queries"] += [f"site:linkedin.com {t}" for t in cfg.get("extra_linkedin_terms", DEFAULT_EXTRA_LINKEDIN_TERMS)]
    return cfg
