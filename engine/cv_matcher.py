"""CV-to-job relevance scoring (0-100) with configurable weights and explanations.

Design notes
* Each component returns a value in [0, 1]; the score is the weighted sum.
* Unknown information (e.g. no experience stated) gets partial credit
  (`unknown_component_credit`) rather than full marks.
* A job cannot become a strong match from its title alone: without real skill
  evidence the score is capped below the primary threshold, and a weak title caps
  the score at "Moderate".
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from engine.skill_extractor import SkillExtractor, default_extractor
from storage.models import Job

CLOUD = {"Azure", "AWS", "GCP", "Oracle Cloud"}
CORE_CATEGORIES = {"ci_cd", "iac", "containers", "cloud", "security", "observability", "scripting", "os", "networking"}
GENERIC_SKILLS = {"CI/CD", "Git", "YAML", "Observability", "Docker", "Linux", "Microservices", "TLS/SSL",
                  "Infrastructure as Code"}
TITLE_SYNONYMS = {
    r"\bsre\b": "site reliability engineer",
    r"\bdev\s*ops\b": "devops",
    r"\bsr\.?\b": "senior",
    r"\bjr\.?\b": "junior",
    r"\bk8s\b": "kubernetes",
    r"\binfra\b": "infrastructure",
    r"\bengineers\b": "engineer",
    r"\badmin\b": "administrator",
}
SENIORITY_RANK = {"intern": 0, "trainee": 0, "junior": 1, "associate": 1, "mid": 2, "senior": 3, "lead": 4,
                  "staff": 4, "principal": 5, "architect": 4, "manager": 5, "head": 6, "director": 6}
OFF_TARGET_TITLE = re.compile(
    r"\b(sales|marketing|recruiter|hr\b|human resources|accountant|teacher|nurse|frontend|front-end|ui/ux|designer|"
    r"business analyst|data scientist|java developer|\.net developer|php developer|android|ios developer|"
    r"customer support|content writer)\b", re.I)
RESTRICTED_REMOTE = re.compile(
    r"\bremote\s*[\(\-–:,]\s*(?:us|usa|u\.s\.|uk|eu|europe|canada|americas?|latam|north america|emea)\b(?!\s*(?:or|/|,)\s*(?:india|worldwide|global|apac))|"
    r"\b(?:us|usa|u\.s\.|united states|uk|canada|eu|europe|emea|latam|americas?)\s*(?:-|–)?\s*(?:only|based|residents?|citizens?)\b|"
    r"\b(?:must|need to|should)\s+(?:be\s+)?(?:based|located|reside|live)\s+in\s+(?:the\s+)?(?!india)\w+|"
    r"\b(?:us|usa|uk|eu)\s+time\s?zones?\s+only\b|\bsecurity clearance\b|\bgreen card\b|\bus citizen",
    re.I)
ROLE_FAMILY = re.compile(
    r"\b(devops|dev ops|devsecops|sre|site reliability|reliability|cloud|platform|infrastructure|infra|kubernetes|k8s|"
    r"build|release|systems? engineer|linux|azure|aws|gcp|terraform|automation|ci/cd|operations engineer|mlops)\b", re.I)
VISA_RE = re.compile(r"\b(?:visa sponsorship|relocation (?:support|assistance|package)|we sponsor|sponsor(?:ship)? available)\b", re.I)


def normalize_title(t: str) -> str:
    t = (t or "").lower()
    for pat, rep in TITLE_SYNONYMS.items():
        t = re.sub(pat, rep, t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _strip_level(t: str) -> str:
    return re.sub(r"\b(senior|junior|lead|principal|staff|associate|mid level|mid)\b", "", t).strip()


def title_similarity(job_title: str, targets: list[str]) -> tuple[float, str | None]:
    jt = _strip_level(normalize_title(job_title))
    if not jt or OFF_TARGET_TITLE.search(job_title or ""):
        return 0.0, None
    jt_tokens = set(jt.split())
    best, best_t = 0.0, None
    for t in targets:
        nt = _strip_level(normalize_title(t))
        if not nt:
            continue
        nt_tokens = set(nt.split())
        jacc = len(jt_tokens & nt_tokens) / max(1, len(jt_tokens | nt_tokens))
        seq = SequenceMatcher(None, jt, nt).ratio()
        contain = 1.0 if (nt in jt or jt in nt) else 0.0
        s = max(jacc, seq * 0.9, contain * 0.95)
        if s > best:
            best, best_t = s, t
    return round(min(1.0, best), 3), best_t


def title_level(title: str) -> str | None:
    t = normalize_title(title)
    for word in ("head", "director", "principal", "manager", "staff", "lead", "architect", "senior", "junior",
                 "associate", "intern", "trainee"):
        if re.search(rf"\b{word}\b", t):
            return word
    return None


def experience_fit(cand_years: float, lo: float | None, hi: float | None, unknown: float) -> tuple[float, str]:
    if lo is None and hi is None:
        return unknown, "experience requirement not stated"
    lo = lo or 0.0
    if cand_years + 0.25 >= lo and (hi is None or cand_years <= hi + 0.5):
        return 1.0, f"{cand_years:g} yrs fits {lo:g}{'–' + format(hi, 'g') if hi is not None else '+'} yrs"
    if cand_years < lo:
        gap = lo - cand_years
        return max(0.0, 1 - 0.3 * gap), f"needs {lo:g}+ yrs (candidate {cand_years:g})"
    gap = cand_years - (hi or lo)
    return max(0.3, 1 - 0.12 * gap), f"role targets up to {hi:g} yrs (candidate {cand_years:g})"


class CVMatcher:
    def __init__(self, profile: dict, settings: dict | None = None, extractor: SkillExtractor | None = None):
        self.profile = profile
        self.cfg = (settings or {}).get("matching", {})
        self.weights = self.cfg.get("weights", {"title": 20, "skills": 30, "cloud": 12, "experience": 12,
                                                "seniority": 6, "location": 10, "projects": 5, "certifications": 5})
        self.unknown = self.cfg.get("unknown_component_credit", 0.5)
        self.caps = self.cfg.get("caps", {})
        self.categories = self.cfg.get("categories", [
            {"min": 90, "label": "Excellent Match"}, {"min": 80, "label": "Strong Match"},
            {"min": 70, "label": "Good Match"}, {"min": 60, "label": "Moderate Match"}, {"min": 0, "label": "Reject"}])
        self.min_primary = self.cfg.get("min_score_primary", 60)
        self.ex = extractor or default_extractor()
        self.skills = set(profile.get("skills", {}).get("all", []))
        self.clouds = set(profile.get("cloud_platforms", [])) & CLOUD
        self.certs = set(profile.get("certifications", []))
        self.years = float(profile.get("experience", {}).get("total_years") or 0)
        self.level = profile.get("experience", {}).get("seniority_level", "mid")
        roles = profile.get("target_roles", {})
        self.targets = roles.get("primary", []) + roles.get("stretch", [])
        self.project_keywords = [k.lower() for k in profile.get("project_keywords", [])]
        cand = profile.get("candidate", {})
        self.country = (cand.get("location", {}) or {}).get("country") or "India"
        self.city = (cand.get("location", {}) or {}).get("city")
        self.remote_ok = cand.get("remote_ok", True)
        self.relocation_ok = cand.get("relocation_ok", False)

    # ---------------------------------------------------------------- parts
    def _skills(self, job: Job) -> tuple[float, list[str], list[str]]:
        job_skills = [s for s in job.skills if s not in CLOUD]
        core = [s for s in job_skills if self.ex.category(s) in CORE_CATEGORIES or self.ex.category(s).endswith("_service")]
        relevant = core or job_skills
        if not relevant:
            return 0.0, [], []
        matched = [s for s in relevant if s in self.skills]
        missing = [s for s in relevant if s not in self.skills]
        # generic skills count half so "CI/CD + Docker" alone is not a strong signal
        def w(s):
            return 0.5 if s in GENERIC_SKILLS else 1.0
        total = sum(w(s) for s in relevant)
        got = sum(w(s) for s in matched)
        ratio = got / total if total else 0.0
        # breadth bonus: many specific matches is good evidence even if the list is long
        specific = len([s for s in matched if s not in GENERIC_SKILLS])
        breadth = min(1.0, specific / 6)
        return round(min(1.0, 0.65 * ratio + 0.35 * breadth), 3), matched, missing

    def _cloud(self, job: Job) -> tuple[float, list[str], list[str]]:
        jc = [s for s in job.skills if s in CLOUD]
        if not jc:
            return self.unknown, [], []
        m = [c for c in jc if c in self.clouds]
        miss = [c for c in jc if c not in self.clouds]
        return (1.0 if m else 0.0) if len(jc) == 1 else len(m) / len(jc), m, miss

    def _seniority(self, job: Job) -> tuple[float, str]:
        lvl = title_level(job.title)
        if lvl is None:
            return 0.8, "seniority not stated"
        cand = SENIORITY_RANK.get(self.level, 2)
        need = SENIORITY_RANK.get(lvl, 2)
        diff = need - cand
        if diff <= 0:
            return (1.0 if diff >= -1 else 0.6), f"{lvl} level"
        return max(0.0, 1 - 0.35 * diff), f"{lvl} level is above candidate's {self.level} level"

    def _location(self, job: Job) -> tuple[float, str]:
        loc = f"{job.location} {job.description[:1500]}"
        low = loc.lower()
        in_home = self.country.lower() in low or any(
            c.lower() in low for c in ("bengaluru", "bangalore", "pune", "hyderabad", "chennai", "gurugram", "gurgaon",
                                       "noida", "delhi", "mumbai", "jaipur", "ahmedabad", "kolkata", "indore"))
        restricted = RESTRICTED_REMOTE.search(loc)
        if job.work_mode == "remote":
            if restricted and not in_home:
                return 0.15, f"remote but restricted ({restricted.group(0).strip()})"
            return (1.0 if self.remote_ok else 0.6), "remote"
        if in_home:
            if self.city and self.city.lower() in low:
                return 1.0, f"in {self.city}"
            mode = "" if job.work_mode == "unknown" else job.work_mode + " "
            return (0.85 if self.relocation_ok else 0.6), f"{mode}in {self.country}".strip()
        if job.location in ("Not specified", "", None):
            return self.unknown, "location not stated"
        if VISA_RE.search(job.description or ""):
            return (0.65 if self.relocation_ok else 0.3), "abroad, relocation/visa support mentioned"
        return (0.35 if self.relocation_ok else 0.1), f"{job.work_mode} outside {self.country}"

    def _projects(self, job: Job) -> tuple[float, list[str]]:
        text = (job.description or "").lower()
        hits = [k for k in self.project_keywords if k in text]
        return min(1.0, len(hits) / 3), hits

    def _certs(self, job: Job) -> tuple[float, list[str], list[str]]:
        jc = job.certifications
        if not jc:
            return self.unknown + 0.2, [], []
        m = [c for c in jc if c in self.certs]
        miss = [c for c in jc if c not in self.certs]
        return (1.0 if m else 0.3), m, miss

    # ----------------------------------------------------------------- main
    def category(self, score: int) -> str:
        for c in sorted(self.categories, key=lambda c: -c["min"]):
            if score >= c["min"]:
                return c["label"]
        return "Reject"

    def score(self, job: Job) -> dict:
        w = self.weights
        t_score, t_best = title_similarity(job.title, self.targets)
        s_score, matched, missing = self._skills(job)
        # Search snippets show only ~2 lines of a post, so missing skills there mean "unknown", not "absent".
        snippet_limited = (job.evidence_type == "search_snippet"
                           and len([s for s in job.skills if s not in CLOUD]) < 3)
        if snippet_limited:
            s_score = max(s_score, self.unknown)
        c_score, c_m, c_miss = self._cloud(job)
        e_score, e_note = experience_fit(self.years, job.exp_min, job.exp_max, self.unknown)
        sn_score, sn_note = self._seniority(job)
        l_score, l_note = self._location(job)
        p_score, p_hits = self._projects(job)
        ce_score, ce_m, ce_miss = self._certs(job)
        parts = {"title": t_score, "skills": s_score, "cloud": c_score, "experience": e_score,
                 "seniority": sn_score, "location": l_score, "projects": p_score, "certifications": min(1.0, ce_score)}
        total_w = sum(w.values()) or 100
        raw = sum(parts[k] * w.get(k, 0) for k in parts) / total_w * 100

        caps_applied = []
        specific = [s for s in matched if s not in GENERIC_SKILLS]
        if snippet_limited and t_score >= 0.7:
            cap = self.caps.get("max_score_snippet_limited", 79)
            if raw > cap:
                caps_applied.append(f"capped at {cap}: only a short search snippet was readable")
                raw = cap
        elif len(specific) + len(c_m) < self.caps.get("min_matched_core_skills", 2):
            cap = self.caps.get("max_score_without_skill_evidence", 59)
            if raw > cap:
                caps_applied.append(f"capped at {cap}: fewer than {self.caps.get('min_matched_core_skills', 2)} matching core skills")
                raw = cap
        if not ROLE_FAMILY.search(job.title or ""):
            cap = self.caps.get("max_score_off_role_title", 55)
            if raw > cap:
                caps_applied.append(f"capped at {cap}: job title is outside the DevOps/cloud/platform role family")
                raw = cap
        if job.exp_min is not None and job.exp_min - self.years >= self.caps.get("max_experience_gap_years", 3):
            cap = self.caps.get("max_score_experience_gap", 59)
            if raw > cap:
                caps_applied.append(f"capped at {cap}: needs {job.exp_min:g}+ yrs, candidate has {self.years:g}")
                raw = cap
        if l_score <= 0.15:
            cap = self.caps.get("max_score_location_incompatible", 59)
            if raw > cap:
                caps_applied.append(f"capped at {cap}: location not open to the candidate ({l_note})")
                raw = cap
        if t_score < 0.45:
            cap = self.caps.get("max_score_with_weak_title", 69)
            if raw > cap:
                caps_applied.append(f"capped at {cap}: job title is not close to the candidate's target roles")
                raw = cap
        score = int(round(max(0, min(100, raw))))
        cat = self.category(score)

        why = []
        if matched or c_m:
            why.append("Skills: " + ", ".join((c_m + specific)[:8] or matched[:8]))
        if t_best and t_score >= 0.6:
            why.append(f"title close to '{t_best}'")
        why.append(e_note)
        why.append(l_note)
        if ce_m:
            why.append("certs: " + ", ".join(ce_m))
        if p_hits:
            why.append("relevant experience: " + ", ".join(p_hits[:4]))
        gaps = (c_miss + missing)[:10]
        gap_notes = []
        if gaps:
            gap_notes.append("Missing: " + ", ".join(gaps))
        if ce_miss:
            gap_notes.append("Certs asked: " + ", ".join(ce_miss))
        if e_score < 1 and job.exp_min is not None:
            gap_notes.append(e_note)
        if sn_score < 0.7:
            gap_notes.append(sn_note)
        if snippet_limited:
            gap_notes.append("full skill list not visible in the indexed post text: open the post to check")

        return {
            "score": score,
            "category": cat,
            "primary": score >= self.min_primary,
            "matched_skills": c_m + matched,
            "missing_skills": c_miss + missing,
            "matched_certifications": ce_m,
            "missing_certifications": ce_miss,
            "explanation": "; ".join(x for x in why if x),
            "gaps": "; ".join(gap_notes),
            "breakdown": {k: round(v, 3) for k, v in parts.items()},
            "caps_applied": caps_applied,
            "closest_target_role": t_best,
        }
