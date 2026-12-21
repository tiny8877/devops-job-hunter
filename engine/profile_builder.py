"""Build a structured candidate profile from a parsed CV.

Everything here is derived from the CV text: skills come from the taxonomy matched
against the CV, target roles are generated from the CV's own titles + skill strengths,
and experience is computed from the employment date ranges.

Two outputs:
* full profile  (contains name/contact) -> kept private, never committed or published
* public profile (no name, contact, employers or city) -> safe for a public repo
"""
from __future__ import annotations

import re
from datetime import date

from common.utils import iso, utcnow
from engine.cv_parser import ParsedCV
from engine.skill_extractor import SkillExtractor, default_extractor

SENIORITY_WORDS = r"\b(junior|jr\.?|senior|sr\.?|lead|principal|staff|associate|trainee|intern|head|chief)\b"

FOCUS_AREAS = {
    "DevOps Engineering": {"any": ["CI/CD", "Azure DevOps", "GitHub Actions", "Jenkins", "GitOps"]},
    "Cloud Infrastructure": {"any": ["Azure", "AWS", "GCP"], "also": ["Terraform", "Cloud Networking"]},
    "Azure / AWS / GCP": {"all_listed": ["Azure", "AWS", "GCP"]},
    "Kubernetes / AKS / ECS": {"all_listed": ["Kubernetes", "AKS", "ECS"]},
    "Docker": {"all_listed": ["Docker"]},
    "Terraform / Infrastructure as Code": {"all_listed": ["Terraform"], "also": ["Bicep", "ARM Templates", "CloudFormation"]},
    "Azure DevOps / GitHub Actions / Jenkins": {"all_listed": ["Azure DevOps", "GitHub Actions", "Jenkins"]},
    "DevSecOps": {"any": ["DevSecOps", "Veracode", "SonarQube", "Trivy", "Black Duck", "SAST/DAST"]},
    "Linux Administration": {"any": ["Linux"], "also_certs": ["RHCSA"]},
    "Python / Bash / PowerShell": {"all_listed": ["Python", "Bash", "PowerShell"]},
    "Cloud Networking": {"any": ["Cloud Networking", "VPN", "Private Endpoints", "Load Balancing", "Azure Firewall", "DNS"]},
    "Monitoring and Observability": {"any": ["Azure Monitor", "CloudWatch", "Grafana", "Loki", "Prometheus", "Observability"]},
}

DOMAIN_KEYWORDS = ["healthcare", "clinical", "fintech", "banking", "insurance", "e-commerce", "retail",
                   "telecom", "ai platform", "machine learning", "data platform", "saas", "iot", "gaming"]

PRACTICE_KEYWORDS = ["root-cause", "root cause", "disaster recovery", "zero trust", "hub-spoke", "gitops",
                     "blue/green", "zero-downtime", "high availability", "99.9%", "runbook", "self-hosted agents",
                     "approval gates", "private aks", "multi-cloud", "cross-cloud", "cost optimization",
                     "auto scaling", "autoscaling", "microservices", "serverless", "incident"]


def _month_index(d: date) -> int:
    return d.year * 12 + d.month - 1


def total_experience_months(cv: ParsedCV) -> int:
    """Union of employment intervals (month granularity, end month inclusive)."""
    intervals = sorted(
        (_month_index(p.start), _month_index(p.end)) for p in cv.positions if p.start and p.end and p.end >= p.start
    )
    merged: list[list[int]] = []
    for s, e in intervals:
        if merged and s <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return sum(e - s + 1 for s, e in merged)


def seniority_for_years(years: float) -> str:
    if years < 1.5:
        return "junior"
    if years < 5:
        return "mid"
    if years < 8:
        return "senior"
    return "lead"


def _strip_seniority(title: str) -> str:
    return re.sub(r"\s+", " ", re.sub(SENIORITY_WORDS, "", title, flags=re.IGNORECASE)).strip(" -|,")


def titles_from_cv_title(title: str) -> list[str]:
    """'DevOps & Cloud Infrastructure Engineer' -> ['DevOps Engineer', 'Cloud Infrastructure Engineer', ...]."""
    base = _strip_seniority(title.split("|")[0])
    m = re.match(r"^(.*?)\s+(Engineer|Developer|Administrator|Architect|Specialist|Consultant)$", base, re.I)
    if not m:
        return [base] if base else []
    head, noun = m.group(1), m.group(2).title()
    parts = [p.strip() for p in re.split(r"\s*(?:&|/|\band\b)\s*", head) if p.strip()]
    out = []
    if len(parts) > 1:
        # last part may carry a shared qualifier, e.g. "Cloud & DevOps Infrastructure"
        last_words = parts[-1].split()
        shared = " ".join(last_words[1:]) if len(last_words) > 1 else ""
        for i, part in enumerate(parts):
            if i < len(parts) - 1:
                out.append(f"{part} {noun}")
                if shared:
                    out.append(f"{part} {shared} {noun}")
            else:
                out.append(f"{part} {noun}")
                if shared:
                    out.append(f"{last_words[0]} {noun}")
    else:
        out.append(f"{head} {noun}")
    seen, result = set(), []
    for t in out:
        t = re.sub(r"\s+", " ", t).strip()
        if t.lower() not in seen:
            seen.add(t.lower())
            result.append(t)
    return result


def generate_target_roles(cv: ParsedCV, skills: list[str], certs: list[str], years: float) -> dict:
    titles: list[str] = []
    sources = ([cv.headline] if cv.headline else []) + [p.title for p in cv.positions]
    for t in sources:
        titles.extend(titles_from_cv_title(t))

    text = cv.raw_text.lower()
    s = set(skills)
    specialised = []
    if ({"Azure", "AWS", "GCP"} & s) and ({"CI/CD", "Azure DevOps", "GitHub Actions", "Jenkins"} & s):
        specialised += ["Cloud DevOps Engineer"]
    if "Azure" in s:
        specialised += ["Azure DevOps Engineer", "Azure Cloud Engineer", "Azure Infrastructure Engineer"]
    if "AWS" in s:
        specialised += ["AWS DevOps Engineer", "AWS Cloud Engineer"]
    if "GCP" in s:
        specialised += ["GCP DevOps Engineer"]
    if {"Kubernetes", "AKS", "EKS", "GKE"} & s:
        specialised += ["Kubernetes Engineer", "Platform Engineer"]
    if {"DevSecOps", "Veracode", "SonarQube", "Trivy", "Black Duck"} & s:
        specialised += ["DevSecOps Engineer"]
    if ({"Azure Monitor", "Grafana", "Prometheus", "CloudWatch"} & s) and ("root-cause" in text or "mttr" in text or "uptime" in text):
        specialised += ["Site Reliability Engineer", "SRE"]
    if {"Terraform", "Bicep", "CloudFormation"} & s:
        specialised += ["Infrastructure Engineer", "Infrastructure Automation Engineer"]
    if {"Jenkins", "Azure DevOps", "GitHub Actions"} & s:
        specialised += ["Build and Release Engineer"]

    primary, seen = [], set()
    for t in titles + specialised:
        k = t.lower()
        if k not in seen:
            seen.add(k)
            primary.append(t)

    level = seniority_for_years(years)
    stretch = []
    if level in ("mid", "senior"):
        for t in primary[:6]:
            if t != "SRE":
                stretch.append(f"Senior {t}")
    if level in ("senior", "lead"):
        stretch += [f"Lead {t}" for t in primary[:3]]
    if "AZ-305" in certs and level != "junior":
        stretch.append("Azure Cloud Architect")
    return {"primary": primary, "stretch": stretch}


def validate_focus_areas(skills: list[str], certs: list[str]) -> dict:
    s, c = set(skills), set(certs)
    out = {}
    for area, rule in FOCUS_AREAS.items():
        evidence = []
        if "all_listed" in rule:
            evidence = [x for x in rule["all_listed"] if x in s]
            present = bool(evidence)
            missing = [x for x in rule["all_listed"] if x not in s]
        else:
            evidence = [x for x in rule.get("any", []) if x in s]
            present = bool(evidence)
            missing = []
        evidence += [x for x in rule.get("also", []) if x in s]
        evidence += [x for x in rule.get("also_certs", []) if x in c]
        out[area] = {"confirmed_in_cv": present, "evidence": evidence, "not_found_in_cv": missing}
    return out


def build_profile(cv: ParsedCV, extractor: SkillExtractor | None = None, *, today: date | None = None) -> dict:
    ex = extractor or default_extractor()
    skills_text = "\n".join(cv.skills_lines.values()) or cv.sections.get("skills", "")
    skill_list = ex.extract(skills_text + "\n" + cv.summary + "\n" + cv.headline if cv.headline else skills_text + "\n" + cv.summary)
    # add skills evidenced only in experience bullets
    exp_text = "\n".join(b for p in cv.positions for b in p.bullets)
    for sk in ex.extract(exp_text):
        if sk not in skill_list:
            skill_list.append(sk)
    by_cat: dict[str, list[str]] = {}
    for sk in skill_list:
        by_cat.setdefault(ex.category(sk), []).append(sk)

    certs = ex.extract_certifications("\n".join(cv.certifications) or cv.raw_text)
    months = total_experience_months(cv)
    years = round(months / 12, 1)
    level = seniority_for_years(years)
    roles = generate_target_roles(cv, skill_list, certs, years)

    current = next((p for p in cv.positions if p.is_current), cv.positions[0] if cv.positions else None)
    previous = [p.title for p in cv.positions if p is not current]
    country = None
    if cv.location:
        country = cv.location.split(",")[-1].strip()
    prefs = [p.lower() for p in cv.location_preferences]

    projects = []
    for p in cv.positions:
        for pr in p.projects:
            projects.append({
                "name": pr["name"],
                "start": pr["start"], "end": pr["end"],
                "skills": ex.extract(pr["name"] + "\n" + "\n".join(pr["bullets"])),
            })
    lower = cv.raw_text.lower()
    project_keywords = sorted({k for k in DOMAIN_KEYWORDS + PRACTICE_KEYWORDS if k in lower})

    exp_min = max(0, int(years) - 1)
    exp_max = int(years) + 3

    return {
        "schema_version": 1,
        "generated_at": iso(utcnow()),
        "source": "cv",
        "candidate": {
            "name": cv.name,
            "headline": cv.headline,
            "current_designation": current.title if current else None,
            "previous_titles": previous,
            "location": {"raw": cv.location, "city": (cv.location.split(",")[0].strip() if cv.location else None),
                         "country": country},
            "location_preferences": cv.location_preferences,
            "remote_ok": "remote" in prefs,
            "relocation_ok": any("relocat" in p for p in prefs),
            "contact": {"emails": cv.emails, "phones": cv.phones, "linkedin": cv.linkedin},
        },
        "experience": {
            "total_months": months,
            "total_years": years,
            "seniority_level": level,
            "positions": [
                {"title": p.title, "company": p.company, "location": p.location,
                 "start": p.start.isoformat() if p.start else None,
                 "end": None if p.is_current else (p.end.isoformat() if p.end else None),
                 "current": p.is_current}
                for p in cv.positions
            ],
        },
        "skills": {"all": skill_list, "by_category": by_cat},
        "cloud_platforms": by_cat.get("cloud", []),
        "ci_cd": by_cat.get("ci_cd", []),
        "infrastructure_as_code": by_cat.get("iac", []),
        "containers": by_cat.get("containers", []),
        "scripting": by_cat.get("scripting", []),
        "security": by_cat.get("security", []),
        "observability": by_cat.get("observability", []),
        "networking": by_cat.get("networking", []),
        "operating_systems": by_cat.get("os", []),
        "certifications": certs,
        "certification_lines": cv.certifications,
        "projects": projects,
        "project_keywords": project_keywords,
        "target_roles": roles,
        "target_experience_range": {"min": exp_min, "max": exp_max},
        "validated_focus_areas": validate_focus_areas(skill_list, certs),
    }


def public_profile(profile: dict) -> dict:
    """Remove all personally identifying details so the profile can live in a public repo."""
    import copy

    p = copy.deepcopy(profile)
    cand = p["candidate"]
    cand.pop("name", None)
    cand.pop("contact", None)
    cand["location"] = {"country": cand.get("location", {}).get("country")}
    for pos in p["experience"]["positions"]:
        pos.pop("company", None)
        pos.pop("location", None)
    p["privacy"] = "Sanitised: no name, contact details, employers or city. Full profile stays private."
    return p
