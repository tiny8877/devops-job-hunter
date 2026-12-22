"""Render a job alert as a PNG "post card" for ntfy attachments.

LinkedIn posts cannot be screenshotted without logging in (and LinkedIn's robots.txt
forbids automated fetching), so instead of a screenshot we render the post text we
legitimately have, plus the job details, into an image. The card says so on it.
"""
from __future__ import annotations

import io
import re
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from storage.models import Job

W = 1080
PAD = 56
FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", "/Library/Fonts", "C:/Windows/Fonts"]
COLORS = {"bg": (246, 247, 251), "card": (255, 255, 255), "text": (21, 26, 45), "muted": (93, 100, 120),
          "accent": (51, 85, 255), "good": (18, 122, 70), "goodbg": (227, 246, 235), "line": (227, 230, 239),
          "quote": (240, 243, 255)}


def _font(size: int, bold: bool = False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for d in FONT_DIRS:
        p = Path(d) / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size=size)


def _clean(text: str | None) -> str:
    text = text or ""
    text = re.sub(r"[\U00010000-\U0010FFFF]", "", text)  # emoji etc. that fonts can't draw
    text = text.replace("\u2026", "...")
    return re.sub(r"[ \t]+", " ", text).strip()


def _wrap(draw, text, font, width_px):
    lines = []
    avg = max(1, int(draw.textlength("abcdefghijklmnopqrstuvwxyz", font=font) / 26))
    for para in text.split("\n"):
        para = para.strip()
        if not para:
            continue
        lines.extend(textwrap.wrap(para, width=max(10, width_px // avg)) or [""])
    return lines


def _freelance_contact(job: Job) -> str:
    c = job.contact or {}
    email = c.get("email") or job.recruiter_email
    parts = [email] if email else []
    parts += [f"WhatsApp +{n}" for n in (c.get("whatsapp") or [])[:1]]
    if c.get("dm") or not parts:
        parts.append("LinkedIn DM")
    return " / ".join(parts)


def render_job_card(job: Job, max_post_chars: int = 900) -> bytes:
    m = job.match or {}
    f_small, f_body, f_bold = _font(26), _font(30), _font(30, True)
    f_title, f_score = _font(46, True), _font(56, True)
    scratch = ImageDraw.Draw(Image.new("RGB", (W, 10)))
    inner = W - 2 * PAD - 40

    title_lines = _wrap(scratch, _clean(job.title), f_title, inner - 200)[:3]
    facts = [
        ("Company", _clean(job.company)),
        ("Location", _clean(job.location) + ("" if job.work_mode in (job.location or "").lower() or job.work_mode == "unknown"
                                             else f" ({job.work_mode})")),
        ("Experience", _clean(job.experience_text) or "Not stated"),
        (("Contact", _freelance_contact(job)) if job.engagement == "freelance"
         else ("Recruiter email", job.recruiter_email or "-")),
        ("Skills matched", ", ".join(m.get("matched_skills", [])[:8]) or "-"),
    ]
    fact_lines = []
    for k, v in facts:
        wrapped = _wrap(scratch, v, f_body, inner - 260) or ["-"]
        fact_lines.append((k, wrapped[:2]))
    instr = _wrap(scratch, _clean(job.application_instructions), f_body, inner - 30)[:4]
    post = _clean(job.description)
    if len(post) > max_post_chars:
        post = post[:max_post_chars].rsplit(" ", 1)[0] + " ..."
    post_lines = _wrap(scratch, post, f_small, inner - 30)[:22]

    h = PAD + 70 + len(title_lines) * 58 + 30 + sum(len(v) for _, v in fact_lines) * 42 + 40
    h += 40 + len(instr) * 40 + 40 + 50 + len(post_lines) * 34 + 50 + 90 + PAD
    img = Image.new("RGB", (W, h), COLORS["bg"])
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((PAD - 20, PAD - 20, W - PAD + 20, h - PAD + 20), 28, fill=COLORS["card"], outline=COLORS["line"], width=2)

    x, y = PAD + 20, PAD + 10
    label = "FREELANCE PROJECT" if job.engagement == "freelance" else "NEW DEVOPS JOB · EMAIL CV"
    d.text((x, y), label, font=f_small, fill=COLORS["accent"])
    score = str(m.get("score", "-"))
    sw = 190
    d.rounded_rectangle((W - PAD - sw, y - 6, W - PAD, y + 104), 22, fill=COLORS["goodbg"])
    d.text((W - PAD - sw / 2, y + 36), score, font=f_score, fill=COLORS["good"], anchor="mm")
    d.text((W - PAD - sw / 2, y + 84), _clean(m.get("category", "")), font=_font(20, True), fill=COLORS["good"], anchor="mm")
    y += 60
    for line in title_lines:
        d.text((x, y), line, font=f_title, fill=COLORS["text"])
        y += 58
    y += 30
    for k, vals in fact_lines:
        d.text((x, y), k, font=f_small, fill=COLORS["muted"])
        for v in vals:
            d.text((x + 260, y - 3), v, font=f_bold if k == "Recruiter email" else f_body,
                   fill=COLORS["accent"] if k == "Recruiter email" else COLORS["text"])
            y += 42
    y += 20
    d.text((x, y), "How to apply", font=f_small, fill=COLORS["muted"])
    y += 40
    for line in instr:
        d.text((x, y), line, font=f_body, fill=COLORS["text"])
        y += 40
    y += 30
    box_top = y
    d.text((x, y), "Post text (as indexed publicly, not a screenshot)", font=f_small, fill=COLORS["muted"])
    y += 46
    d.rounded_rectangle((x - 10, y - 8, W - PAD - 10, y + len(post_lines) * 34 + 12), 14, fill=COLORS["quote"])
    for line in post_lines:
        d.text((x + 6, y), line, font=f_small, fill=COLORS["text"])
        y += 34
    y = max(y, box_top) + 40
    d.line((x, y, W - PAD - 20, y), fill=COLORS["line"], width=2)
    y += 20
    url = job.linkedin_url or job.original_url or ""
    for line in textwrap.wrap(url, 70)[:2]:
        d.text((x, y), line, font=_font(22), fill=COLORS["muted"])
        y += 30

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
