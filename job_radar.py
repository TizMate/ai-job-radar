#!/usr/bin/env python3
"""
AI Job Radar - Daily freelance & remote AI/CV job digest to Discord.
Fetches recent opportunities from 5 official public sources:
  1. Freelancer.com (official skill RSS feeds)
  2. RemoteOK (public JSON API)
  3. Himalayas (public JSON API)
  4. Remotive (public JSON API)
  5. Jobicy (public JSON API)
Zero external dependencies (Python 3 standard library only).
"""

from __future__ import annotations

import email.utils
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

USER_AGENT = "AIJobRadar/1.0 (personal daily digest)"
REQUEST_TIMEOUT = 20
MAX_AGE_HOURS = int(os.getenv("MAX_AGE_HOURS", "48"))
MAX_TOTAL_JOBS = int(os.getenv("MAX_TOTAL_JOBS", "15"))
MAX_PER_PLATFORM = int(os.getenv("MAX_PER_PLATFORM", "5"))
MIN_BUDGET_USD = int(os.getenv("MIN_BUDGET_USD", "50"))
MAX_FREELANCER_BIDS = int(os.getenv("MAX_FREELANCER_BIDS", "20"))
SEEN_FILE = Path(os.getenv("SEEN_FILE", "seen_jobs.json"))
SAVE_SEEN = os.getenv("SAVE_SEEN", "true").lower() == "true"

# Approximate FX rates to USD for filtering out low-budget Freelancer traps
FX_TO_USD = {
    "USD": 1.0,
    "EUR": 1.08,
    "GBP": 1.27,
    "AUD": 0.65,
    "CAD": 0.72,
    "NZD": 0.60,
    "SGD": 0.74,
    "INR": 0.012,
}

# Colombia timezone (UTC-5)
COT = timezone(timedelta(hours=-5))

# Freelancer.com official skill RSS feeds
FREELANCER_SKILLS = [
    "Computer-Vision",
    "Machine-Learning",
    "Deep-Learning",
    "Artificial-Intelligence",
    "Python",
]

# Keywords tailored to Mateo's AI / Computer Vision / ML profile
HIGH_PRIORITY_KEYWORDS = [
    "computer vision",
    "image segmentation",
    "object detection",
    "yolo",
    "opencv",
    "pytorch",
    "torchvision",
    "deep learning",
    "segmentation",
    "3d reconstruction",
    "mediapipe",
    "visual inspection",
    "image classification",
    "ocr",
    "multimodal",
]

CORE_AI_KEYWORDS = [
    "machine learning",
    "ai engineer",
    "ml engineer",
    "artificial intelligence",
    "generative ai",
    "llm",
    "rag",
    "langchain",
    "tensorflow",
    "hugging face",
    "huggingface",
    "fine-tuning",
    "fine tuning",
    "ai agent",
    "ai automation",
    "streamlit",
    "nlp",
    "data scientist",
    "neural network",
]

BONUS_KEYWORDS = [
    "python",
    "fastapi",
    "cuda",
    "gpu",
    "docker",
    "contract",
    "freelance",
    "part-time",
]

# Reject unrelated roles when these appear in the job title
EXCLUDED_TITLE_KEYWORDS = [
    "sales",
    "recruiter",
    "recruiting",
    "account executive",
    "marketing",
    "customer support",
    "customer success",
    "wordpress",
    "shopify",
    "seo",
    "copywriter",
    "content writer",
    "graphic designer",
    "video editor",
    "data entry",
    "virtual assistant",
    "tutor",
    "teacher",
    "human resources",
    "product manager",
    "project manager",
    "scrum master",
    "react",
    "frontend",
    "front-end",
    "angular",
    "vue",
    "php",
    "laravel",
    "ruby on rails",
    "ios developer",
    "android developer",
    "bookkeeper",
    "accountant",
    "social media",
]

# Location filtering for remote boards (exclude strictly US/UK/EU-only roles)
GLOBAL_OR_LATAM_HINTS = [
    "worldwide",
    "anywhere",
    "global",
    "latam",
    "latin america",
    "south america",
    "colombia",
    "americas",
    "remote",
    "all regions",
    "international",
]

RESTRICTED_REGIONS = [
    "united states",
    "usa",
    "us only",
    "u.s.",
    "united kingdom",
    "uk only",
    "canada only",
    "europe only",
    "eu only",
    "germany",
    "france",
    "australia",
    "india only",
    "japan",
    "singapore",
]

PLATFORM_COLORS = {
    "Freelancer.com": 0x29B2FE,
    "RemoteOK": 0xFF4742,
    "Himalayas": 0x7C3AED,
    "Remotive": 0x10B981,
    "Jobicy": 0xF59E0B,
}


@dataclass
class Job:
    job_id: str
    platform: str
    title: str
    company: str
    url: str
    summary: str
    compensation: str
    location: str
    published_at: datetime
    matched_keywords: list[str]
    score: int


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        return resp.read()


def clean_text(raw: str, max_len: int = 240) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def parse_iso_date(val: str | int | float | None) -> datetime | None:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        try:
            return datetime.fromtimestamp(val, tz=timezone.utc)
        except (ValueError, OSError):
            return None
    s = str(val).strip()
    # Try ISO-8601
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass
    # Try RFC-2822 (RSS pubDate)
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def is_location_compatible(location_text: str) -> bool:
    loc = (location_text or "").strip().lower()
    if not loc:
        return True
    if any(hint in loc for hint in GLOBAL_OR_LATAM_HINTS):
        return True
    if any(r in loc for r in RESTRICTED_REGIONS):
        return False
    return True


def normalize_title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def estimate_max_budget_usd(budget_text: str) -> float | None:
    """Parse Freelancer budget string (e.g. '₹1500 - ₹12500 INR' or '$250 - $750 USD') -> max USD."""
    if not budget_text:
        return None
    upper = budget_text.upper()
    # Skip hourly rates from fixed-budget floor check (hourly rates like $20/hr are fine)
    if "/HR" in upper or "PER HOUR" in upper:
        return None
    currency = "USD"
    for cur in FX_TO_USD:
        if cur in upper:
            currency = cur
            break
    if "₹" in budget_text:
        currency = "INR"
    elif "€" in budget_text:
        currency = "EUR"
    elif "£" in budget_text:
        currency = "GBP"

    nums = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", budget_text)]
    if not nums:
        return None
    return max(nums) * FX_TO_USD.get(currency, 1.0)


def match_badge(score: int) -> str:
    if score >= 9:
        return "🔥 Top Match"
    if score >= 6:
        return "⭐ Muy relevante"
    return "✅ Relevante"


def match_icon(score: int) -> str:
    if score >= 9:
        return "🔥"
    if score >= 6:
        return "⭐"
    return "✅"


def score_job(title: str, text: str) -> tuple[int, list[str]]:
    haystack = f"{title} {text}".lower()
    title_l = title.lower()
    matched: list[str] = []
    score = 0
    title_ai_hits = 0
    total_ai_hits = 0

    def contains_kw(source: str, kw: str) -> bool:
        if len(kw) <= 3:
            return re.search(rf"\b{re.escape(kw)}\b", source) is not None
        return kw in source

    for kw in HIGH_PRIORITY_KEYWORDS:
        if contains_kw(haystack, kw):
            total_ai_hits += 1
            matched.append(kw)
            if contains_kw(title_l, kw):
                title_ai_hits += 1
                score += 5
            else:
                score += 3

    for kw in CORE_AI_KEYWORDS:
        if contains_kw(haystack, kw):
            total_ai_hits += 1
            matched.append(kw)
            if contains_kw(title_l, kw):
                title_ai_hits += 1
                score += 4
            else:
                score += 2

    # Always reject clearly non-engineering roles (e.g. "Sales Partner for AI Automation")
    if any(contains_kw(title_l, bad) for bad in EXCLUDED_TITLE_KEYWORDS):
        return 0, []

    # Require either an explicit AI/CV keyword in the title OR >= 2 AI/ML matches overall
    if title_ai_hits == 0 and total_ai_hits < 2:
        return 0, []

    for kw in BONUS_KEYWORDS:
        if contains_kw(haystack, kw):
            matched.append(kw)
            score += 1

    unique_matched = list(dict.fromkeys(matched))
    return score, unique_matched[:5]


def format_salary(min_sal, max_sal, currency: str = "USD") -> str:
    cur = currency or "USD"
    try:
        lo = int(float(min_sal)) if min_sal else 0
        hi = int(float(max_sal)) if max_sal else 0
    except (TypeError, ValueError):
        return "No especificado"
    if lo and hi and lo != hi:
        return f"{cur} {lo:,} – {hi:,}"
    if lo:
        return f"{cur} {lo:,}+"
    if hi:
        return f"Hasta {cur} {hi:,}"
    return "No especificado"


# ---------------------------------------------------------------------------
# Fetchers (5 official platforms)
# ---------------------------------------------------------------------------


def fetch_freelancer_stats(project_ids: list[str]) -> dict[str, dict]:
    """Batch-fetch exact bid_count and structured budget from Freelancer public projects endpoint."""
    stats: dict[str, dict] = {}
    if not project_ids:
        return stats
    for i in range(0, len(project_ids), 50):
        chunk = project_ids[i : i + 50]
        qs = "&".join(f"projects[]={pid}" for pid in chunk)
        url = f"https://www.freelancer.com/api/projects/0.1/projects/?{qs}"
        try:
            payload = json.loads(http_get(url))
            for proj in payload.get("result", {}).get("projects", []):
                pid = str(proj.get("id") or "")
                if pid:
                    stats[pid] = proj
        except Exception as exc:
            print(f"[Freelancer:stats] Error: {exc}", file=sys.stderr)
    return stats


def fetch_freelancer(cutoff: datetime) -> list[Job]:
    candidates: dict[str, tuple[str, Job]] = {}
    for skill in FREELANCER_SKILLS:
        url = f"https://www.freelancer.com/rss/job_{skill}.xml"
        try:
            xml_bytes = http_get(url)
            root = ET.fromstring(xml_bytes)
        except Exception as exc:
            print(f"[Freelancer:{skill}] Error: {exc}", file=sys.stderr)
            continue

        for item in root.findall("./channel/item"):
            guid = (item.findtext("guid") or "").strip()
            link = (item.findtext("link") or "").strip()
            title = clean_text(item.findtext("title") or "", max_len=140)
            desc_raw = item.findtext("description") or ""
            pub_dt = parse_iso_date(item.findtext("pubDate"))
            if not pub_dt or pub_dt < cutoff:
                continue

            job_id = f"freelancer:{guid or link}"
            if job_id in candidates:
                continue

            budget_match = re.search(r"\(Budget:\s*([^)]+)\)", desc_raw, re.IGNORECASE)
            compensation = budget_match.group(1).strip() if budget_match else "Ver proyecto"
            desc_clean = re.sub(r"\(Budget:[^)]+\)", "", desc_raw, flags=re.IGNORECASE)
            summary = clean_text(desc_clean, max_len=220)

            score, kws = score_job(title, f"{skill.replace('-', ' ')} {summary}")
            if score == 0:
                continue

            pid_match = re.search(r"(\d+)$", guid)
            numeric_id = pid_match.group(1) if pid_match else ""

            candidates[job_id] = (
                numeric_id,
                Job(
                    job_id=job_id,
                    platform="Freelancer.com",
                    title=title,
                    company="Proyecto Freelance",
                    url=link,
                    summary=summary,
                    compensation=compensation,
                    location="Global / Remoto",
                    published_at=pub_dt,
                    matched_keywords=kws,
                    score=score,
                ),
            )

    # Enrich with exact bid counts & budgets from Freelancer API and filter out > MAX_FREELANCER_BIDS
    pids = [pid for pid, _ in candidates.values() if pid]
    stats_map = fetch_freelancer_stats(pids)

    filtered: list[Job] = []
    for pid, job in candidates.values():
        proj = stats_map.get(pid)
        if proj:
            bid_count = (proj.get("bid_stats") or {}).get("bid_count")
            if isinstance(bid_count, int) and bid_count > MAX_FREELANCER_BIDS:
                continue

            budget = proj.get("budget") or {}
            currency = (proj.get("currency") or {}).get("code") or "USD"
            bmin, bmax = budget.get("minimum"), budget.get("maximum")
            if bmin or bmax:
                job.compensation = format_salary(bmin, bmax, currency)
            if isinstance(bid_count, int):
                job.compensation = f"{job.compensation} · {bid_count} bids"

            max_usd = (
                float(bmax or bmin) * FX_TO_USD.get(currency, 1.0)
                if (bmax or bmin)
                else estimate_max_budget_usd(job.compensation)
            )
            if max_usd is not None and max_usd < MIN_BUDGET_USD:
                continue
        else:
            max_usd = estimate_max_budget_usd(job.compensation)
            if max_usd is not None and max_usd < MIN_BUDGET_USD:
                continue

        filtered.append(job)

    return filtered


def fetch_remoteok(cutoff: datetime) -> list[Job]:
    results: list[Job] = []
    try:
        data = json.loads(http_get("https://remoteok.com/api"))
    except Exception as exc:
        print(f"[RemoteOK] Error: {exc}", file=sys.stderr)
        return results

    for item in data[1:]:
        if not isinstance(item, dict):
            continue
        pub_dt = parse_iso_date(item.get("date") or item.get("epoch"))
        if not pub_dt or pub_dt < cutoff:
            continue

        location = str(item.get("location") or "Worldwide")
        if not is_location_compatible(location):
            continue

        title = clean_text(str(item.get("position") or ""), max_len=140)
        company = clean_text(str(item.get("company") or "Empresa remota"), max_len=80)
        tags = " ".join(item.get("tags") or [])
        summary = clean_text(str(item.get("description") or ""), max_len=220)
        score, kws = score_job(title, f"{tags} {summary}")
        if score == 0:
            continue

        url = str(item.get("url") or f"https://remoteok.com/remote-jobs/{item.get('id', '')}")
        comp = format_salary(item.get("salary_min"), item.get("salary_max"), "USD")
        results.append(
            Job(
                job_id=f"remoteok:{item.get('id') or url}",
                platform="RemoteOK",
                title=title,
                company=company,
                url=url,
                summary=summary,
                compensation=comp,
                location=location or "Worldwide",
                published_at=pub_dt,
                matched_keywords=kws,
                score=score,
            )
        )
    return results


def fetch_himalayas(cutoff: datetime) -> list[Job]:
    results: list[Job] = []
    seen_local: set[str] = set()
    endpoints = [
        "https://himalayas.app/jobs/api/search?q=machine+learning&limit=20",
        "https://himalayas.app/jobs/api/search?q=computer+vision&limit=20",
        "https://himalayas.app/jobs/api/search?q=ai+engineer&limit=20",
        "https://himalayas.app/jobs/api?limit=50",
    ]
    for endpoint in endpoints:
        try:
            payload = json.loads(http_get(endpoint))
        except Exception as exc:
            print(f"[Himalayas] Error: {exc}", file=sys.stderr)
            continue

        for item in payload.get("jobs", []):
            guid = str(item.get("guid") or item.get("applicationLink") or "")
            if not guid or guid in seen_local:
                continue
            seen_local.add(guid)

            pub_dt = parse_iso_date(item.get("pubDate"))
            if not pub_dt or pub_dt < cutoff:
                continue

            locs = item.get("locationRestrictions") or []
            location_str = ", ".join(locs) if locs else "Worldwide"
            if not is_location_compatible(location_str):
                continue

            title = clean_text(str(item.get("title") or ""), max_len=140)
            company = clean_text(str(item.get("companyName") or "Startup remota"), max_len=80)
            cats = " ".join(item.get("categories") or [])
            summary = clean_text(
                str(item.get("excerpt") or item.get("description") or ""), max_len=220
            )
            score, kws = score_job(title, f"{cats} {summary}")
            if score == 0:
                continue

            comp = format_salary(
                item.get("minSalary"), item.get("maxSalary"), item.get("currency") or "USD"
            )
            emp_type = item.get("employmentType") or ""
            loc_display = f"{location_str} ({emp_type})" if emp_type else location_str

            results.append(
                Job(
                    job_id=f"himalayas:{guid}",
                    platform="Himalayas",
                    title=title,
                    company=company,
                    url=str(item.get("applicationLink") or guid),
                    summary=summary,
                    compensation=comp,
                    location=loc_display,
                    published_at=pub_dt,
                    matched_keywords=kws,
                    score=score,
                )
            )
    return results


def fetch_remotive(cutoff: datetime) -> list[Job]:
    results: list[Job] = []
    seen_local: set[str] = set()
    endpoints = [
        "https://remotive.com/api/remote-jobs?category=data&limit=50",
        "https://remotive.com/api/remote-jobs?category=software-dev&limit=50",
    ]
    for endpoint in endpoints:
        try:
            payload = json.loads(http_get(endpoint))
        except Exception as exc:
            print(f"[Remotive] Error: {exc}", file=sys.stderr)
            continue

        for item in payload.get("jobs", []):
            jid = f"remotive:{item.get('id') or item.get('url')}"
            if jid in seen_local:
                continue
            seen_local.add(jid)

            pub_dt = parse_iso_date(item.get("publication_date"))
            if not pub_dt or pub_dt < cutoff:
                continue

            location = str(item.get("candidate_required_location") or "Worldwide")
            if not is_location_compatible(location):
                continue

            title = clean_text(str(item.get("title") or ""), max_len=140)
            company = clean_text(str(item.get("company_name") or "Empresa remota"), max_len=80)
            tags = " ".join(item.get("tags") or [])
            summary = clean_text(str(item.get("description") or ""), max_len=220)
            score, kws = score_job(title, f"{tags} {summary}")
            if score == 0:
                continue

            salary = clean_text(str(item.get("salary") or ""), max_len=60) or "No especificado"
            job_type = str(item.get("job_type") or "").replace("_", " ").title()
            loc_display = f"{location} ({job_type})" if job_type else location

            results.append(
                Job(
                    job_id=jid,
                    platform="Remotive",
                    title=title,
                    company=company,
                    url=str(item.get("url") or ""),
                    summary=summary,
                    compensation=salary,
                    location=loc_display,
                    published_at=pub_dt,
                    matched_keywords=kws,
                    score=score,
                )
            )
    return results


def fetch_jobicy(cutoff: datetime) -> list[Job]:
    results: list[Job] = []
    seen_local: set[str] = set()
    endpoints = [
        "https://jobicy.com/api/v2/remote-jobs?count=50&geo=latam",
        "https://jobicy.com/api/v2/remote-jobs?count=50&geo=anywhere&tag=ai",
        "https://jobicy.com/api/v2/remote-jobs?count=50&geo=anywhere&tag=python",
        "https://jobicy.com/api/v2/remote-jobs?count=50&tag=machine-learning",
    ]
    for endpoint in endpoints:
        try:
            payload = json.loads(http_get(endpoint))
        except Exception as exc:
            print(f"[Jobicy] Error: {exc}", file=sys.stderr)
            continue

        for item in payload.get("jobs", []):
            jid = f"jobicy:{item.get('id') or item.get('url')}"
            if jid in seen_local:
                continue
            seen_local.add(jid)

            pub_dt = parse_iso_date(item.get("pubDate"))
            if not pub_dt or pub_dt < cutoff:
                continue

            location = str(item.get("jobGeo") or "Anywhere")
            if not is_location_compatible(location):
                continue

            title = clean_text(str(item.get("jobTitle") or ""), max_len=140)
            company = clean_text(str(item.get("companyName") or "Empresa remota"), max_len=80)
            industries = " ".join(item.get("jobIndustry") or [])
            summary = clean_text(
                str(item.get("jobExcerpt") or item.get("jobDescription") or ""), max_len=220
            )
            score, kws = score_job(title, f"{industries} {summary}")
            if score == 0:
                continue

            comp = format_salary(
                item.get("salaryMin"), item.get("salaryMax"), item.get("salaryCurrency") or "USD"
            )
            jtypes = ", ".join(item.get("jobType") or [])
            loc_display = f"{location} ({jtypes})" if jtypes else location

            results.append(
                Job(
                    job_id=jid,
                    platform="Jobicy",
                    title=title,
                    company=company,
                    url=str(item.get("url") or ""),
                    summary=summary,
                    compensation=comp,
                    location=loc_display,
                    published_at=pub_dt,
                    matched_keywords=kws,
                    score=score,
                )
            )
    return results


# ---------------------------------------------------------------------------
# Persistence (avoid sending duplicate jobs)
# ---------------------------------------------------------------------------


def load_seen() -> tuple[set[str], set[str]]:
    if not SEEN_FILE.exists():
        return set(), set()
    try:
        data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        return set(data.get("seen_ids", [])), set(data.get("seen_titles", []))
    except Exception:
        return set(), set()


def save_seen(seen_ids: set[str], seen_titles: set[str]) -> None:
    # Keep last 2000 entries so the file stays tiny forever
    SEEN_FILE.write_text(
        json.dumps(
            {
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "seen_ids": sorted(seen_ids)[-2000:],
                "seen_titles": sorted(seen_titles)[-2000:],
            },
            indent=2,
        ),
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Discord Webhook delivery
# ---------------------------------------------------------------------------


def post_discord(webhook_url: str, payload: dict) -> None:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            if resp.status not in (200, 204):
                raise RuntimeError(f"Discord returned HTTP {resp.status}")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Discord HTTP {exc.code}: {err_body}") from exc


def format_age(dt: datetime, now: datetime) -> str:
    diff_hours = max(0, int((now - dt).total_seconds() // 3600))
    if diff_hours < 1:
        return "hace <1h"
    if diff_hours < 24:
        return f"hace {diff_hours}h"
    days = diff_hours // 24
    return f"hace {days}d"


def send_daily_report(webhook_url: str, jobs: list[Job], stats: dict[str, int]) -> None:
    now_utc = datetime.now(timezone.utc)
    now_cot = now_utc.astimezone(COT)
    date_str = now_cot.strftime("%d/%m/%Y %I:%M %p COT")

    if not jobs:
        post_discord(
            webhook_url,
            {
                "username": "AI Job Radar",
                "content": (
                    f"👋 **¡Ey Mateo!** Reporte diario ({date_str})\n"
                    f"Hoy no aparecieron ofertas nuevas que pasen los filtros de IA/CV en las 5 plataformas "
                    f"(Freelancer, RemoteOK, Himalayas, Remotive y Jobicy). Mañana vuelvo a revisar."
                ),
            },
        )
        return

    platform_summary = " · ".join(f"{k}: {v}" for k, v in stats.items() if v > 0)
    header = (
        f"👋 **¡Ey Mateo! Estos son los {len(jobs)} trabajos de IA/CV más recientes que encontré** ({date_str})\n"
        f"📊 Fuentes: {platform_summary}"
    )

    embeds = []
    for idx, job in enumerate(jobs, start=1):
        kws_str = ", ".join(job.matched_keywords)
        age_str = format_age(job.published_at, now_utc)
        badge = match_badge(job.score)
        embeds.append(
            {
                "title": f"{idx}. [{job.platform}] {job.title}"[:256],
                "url": job.url,
                "description": (job.summary or "Sin descripción breve.")[:320],
                "color": PLATFORM_COLORS.get(job.platform, 0x5865F2),
                "fields": [
                    {"name": "🎯 Nivel", "value": badge, "inline": True},
                    {"name": "💰 Pago / Presupuesto", "value": job.compensation[:100], "inline": True},
                    {"name": "🕒 Publicado", "value": f"{age_str} · {job.company}"[:100], "inline": True},
                    {"name": "🌍 Modalidad", "value": job.location[:100], "inline": True},
                    {"name": "🧩 Skills detectadas", "value": kws_str[:200] or "IA / ML", "inline": True},
                ],
            }
        )

    # Discord allows up to 10 embeds per message
    chunk_size = 10
    for i in range(0, len(embeds), chunk_size):
        chunk = embeds[i : i + chunk_size]
        payload = {
            "username": "AI Job Radar",
            "embeds": chunk,
        }
        if i == 0:
            payload["content"] = header
        post_discord(webhook_url, payload)

    # Quick-scan summary table/list at the end so Mateo can spot relevant jobs in 3 seconds
    lines = [
        f"📋 **Resumen rápido ({len(jobs)} ofertas) — `🔥 Top` · `⭐ Muy relevante` · `✅ Relevante`**",
        "",
    ]
    for idx, job in enumerate(jobs, start=1):
        icon = match_icon(job.score)
        comp = f" — `{job.compensation}`" if job.compensation and job.compensation != "No especificado" else ""
        lines.append(f"`{idx}.` {icon} **[{job.platform}]** [{job.title}](<{job.url}>){comp}")
    summary_msg = "\n".join(lines)
    if len(summary_msg) > 1950:
        summary_msg = summary_msg[:1947] + "…"
    post_discord(
        webhook_url,
        {
            "username": "AI Job Radar",
            "content": summary_msg,
        },
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def select_top_jobs(
    all_jobs: list[Job], seen_ids: set[str], seen_titles: set[str]
) -> list[Job]:
    fresh: list[Job] = []
    batch_titles: set[str] = set()
    for j in all_jobs:
        tkey = normalize_title_key(j.title)
        if j.job_id in seen_ids or tkey in seen_titles or tkey in batch_titles:
            continue
        batch_titles.add(tkey)
        fresh.append(j)

    fresh.sort(key=lambda j: (j.score, j.published_at), reverse=True)

    selected: list[Job] = []
    per_platform: dict[str, int] = {}
    for job in fresh:
        if len(selected) >= MAX_TOTAL_JOBS:
            break
        count = per_platform.get(job.platform, 0)
        if count >= MAX_PER_PLATFORM:
            continue
        selected.append(job)
        per_platform[job.platform] = count + 1
    return selected


def main() -> int:
    webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook_url:
        print("ERROR: Falta la variable de entorno DISCORD_WEBHOOK_URL.", file=sys.stderr)
        return 1

    cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)
    seen_ids, seen_titles = load_seen()

    fetchers = [
        ("Freelancer.com", fetch_freelancer),
        ("RemoteOK", fetch_remoteok),
        ("Himalayas", fetch_himalayas),
        ("Remotive", fetch_remotive),
        ("Jobicy", fetch_jobicy),
    ]

    all_jobs: list[Job] = []
    for name, fn in fetchers:
        found = fn(cutoff)
        print(f"[{name}] {len(found)} ofertas relevantes en las últimas {MAX_AGE_HOURS}h")
        all_jobs.extend(found)

    selected = select_top_jobs(all_jobs, seen_ids, seen_titles)
    stats: dict[str, int] = {}
    for j in selected:
        stats[j.platform] = stats.get(j.platform, 0) + 1

    print(f"Enviando {len(selected)} ofertas nuevas a Discord...")
    send_daily_report(webhook_url, selected, stats)

    if SAVE_SEEN and selected:
        seen_ids.update(j.job_id for j in selected)
        seen_titles.update(normalize_title_key(j.title) for j in selected)
        save_seen(seen_ids, seen_titles)

    print("Listo.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
