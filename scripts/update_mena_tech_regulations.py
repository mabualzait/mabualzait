#!/usr/bin/env python3
"""
MENA Banking IT, AI & Technology Regulation Pulse Tracker.

Fetches RSS feeds from MENA central banks and financial regulators, filters
strictly for IT / AI / cybersecurity / cloud / digital banking / FinTech
technology regulatory announcements (English + Arabic), classifies each item
into 1-2 regulatory technology categories, deduplicates and merges into a
persistent JSON archive, and renders:
  - README.md section between <!-- MENA_TECH_REGULATIONS:START/END --> markers
  - data/mena_tech_regulations.json
  - data/MENA_TECH_REGULATIONS.md

Intentionally uses Python standard library only so scheduled GitHub Actions
can run without installing third-party packages.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import html
import json
from pathlib import Path
import re
import ssl
import sys
import time
from typing import Any, Optional, Sequence
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET


# ── Constants ──────────────────────────────────────────────────

USER_AGENT = (
    "Mozilla/5.0 (compatible; MABualzait-MENA-Tech-Reg-Tracker/1.0; "
    "+https://github.com/mabualzait/mabualzait)"
)

README_START_MARKER = "<!-- MENA_TECH_REGULATIONS:START -->"
README_END_MARKER = "<!-- MENA_TECH_REGULATIONS:END -->"

CIRA_REPO_URL = "https://github.com/mabualzait/CIRA"

DUBAI_TZ = timezone(timedelta(hours=4))

MAX_ARCHIVE_ITEMS = 200
DEFAULT_README_ROWS = 10
DEFAULT_MAX_PER_REGULATOR = 2
DEFAULT_TIMEOUT_SECONDS = 20
DEFAULT_REQUEST_DELAY = 2.0

GOOGLE_NEWS_TECH_QUERY = (
    '(AI OR "artificial intelligence" OR cybersecurity OR fintech OR '
    'digital OR data OR cloud OR "open banking" OR payment OR technology)'
)

GOOGLE_NEWS_SHORT_TECH_QUERY = (
    '(AI OR cybersecurity OR fintech OR "open banking" OR '
    'digital OR cloud OR payment OR data)'
)

CATEGORIES: tuple[str, ...] = (
    "AI & Data",
    "Cyber & Resilience",
    "Digital Banking & Payments",
    "FinTech & Virtual Assets",
    "Cloud, Outsourcing & Third-Party",
    "RegTech & SupTech",
)


def build_google_news_rss_url(query: str, gl: str, hl: str = "en-US") -> str:
    """Construct a Google News RSS search URL with locale parameters."""
    params = urllib.parse.urlencode(
        {
            "q": query,
            "hl": hl,
            "gl": gl,
            "ceid": f"{gl}:en",
        }
    )
    return f"https://news.google.com/rss/search?{params}"


# ── Feed Registry ──────────────────────────────────────────────

@dataclass(frozen=True)
class RegulatorFeedSource:
    """Configuration for a MENA banking / financial regulator feed."""

    id: str
    regulator: str
    authority: str
    jurisdiction: str
    feed_type: str  # "official_rss" or "google_news_rss"
    url: str
    official_portal: str
    official_domain: str
    fallback_url: Optional[str] = None
    title_aliases: tuple[str, ...] = ()
    site_restricted: bool = True


MENA_REGULATOR_FEEDS: tuple[RegulatorFeedSource, ...] = (
    RegulatorFeedSource(
        id="dfsa",
        regulator="DFSA",
        authority="Dubai Financial Services Authority",
        jurisdiction="UAE (DIFC)",
        feed_type="official_rss",
        url="https://www.dfsa.ae/rss",
        fallback_url=build_google_news_rss_url(
            f"site:dfsa.ae {GOOGLE_NEWS_TECH_QUERY}", gl="AE"
        ),
        official_portal="https://www.dfsa.ae/news",
        official_domain="dfsa.ae",
        title_aliases=("dfsa", "dubai financial services authority", "difc"),
        site_restricted=True,
    ),
    RegulatorFeedSource(
        id="cbuae",
        regulator="CBUAE",
        authority="Central Bank of the UAE",
        jurisdiction="UAE",
        feed_type="google_news_rss",
        url=build_google_news_rss_url(
            f"site:centralbank.ae {GOOGLE_NEWS_TECH_QUERY}", gl="AE"
        ),
        fallback_url=build_google_news_rss_url(
            f'"Central Bank of the UAE" {GOOGLE_NEWS_SHORT_TECH_QUERY}', gl="AE"
        ),
        official_portal="https://www.centralbank.ae/en/news-and-publications/news-and-insights/",
        official_domain="centralbank.ae",
        title_aliases=(
            "cbuae",
            "central bank of the uae",
            "uae central bank",
            "central bank of uae",
            "مصرف الإمارات المركزي",
            "المصرف المركزي الإماراتي",
        ),
        site_restricted=True,
    ),
    RegulatorFeedSource(
        id="sama",
        regulator="SAMA",
        authority="Saudi Central Bank",
        jurisdiction="Saudi Arabia",
        feed_type="google_news_rss",
        url=build_google_news_rss_url(
            f"site:sama.gov.sa {GOOGLE_NEWS_TECH_QUERY}", gl="SA"
        ),
        fallback_url=build_google_news_rss_url(
            f'"Saudi Central Bank" {GOOGLE_NEWS_SHORT_TECH_QUERY}', gl="SA"
        ),
        official_portal="https://www.sama.gov.sa/en-US/News/Pages/allnews.aspx",
        official_domain="sama.gov.sa",
        title_aliases=(
            "sama",
            "saudi central bank",
            "البنك المركزي السعودي",
            "ساما",
        ),
        site_restricted=True,
    ),
    RegulatorFeedSource(
        id="adgm_fsra",
        regulator="ADGM FSRA",
        authority="ADGM Financial Services Regulatory Authority",
        jurisdiction="UAE (ADGM)",
        feed_type="google_news_rss",
        url=build_google_news_rss_url(
            f"site:adgm.com FSRA {GOOGLE_NEWS_TECH_QUERY}", gl="AE"
        ),
        fallback_url=build_google_news_rss_url(
            f'"ADGM" FSRA {GOOGLE_NEWS_SHORT_TECH_QUERY}', gl="AE"
        ),
        official_portal="https://www.adgm.com/media/announcements",
        official_domain="adgm.com",
        title_aliases=(
            "adgm",
            "fsra",
            "abu dhabi global market",
            "financial services regulatory authority",
            "سوق أبوظبي العالمي",
        ),
        site_restricted=True,
    ),
    RegulatorFeedSource(
        id="cbb",
        regulator="CBB",
        authority="Central Bank of Bahrain",
        jurisdiction="Bahrain",
        feed_type="google_news_rss",
        url=build_google_news_rss_url(
            f"site:cbb.gov.bh {GOOGLE_NEWS_TECH_QUERY}", gl="BH"
        ),
        fallback_url=build_google_news_rss_url(
            f'"Central Bank of Bahrain" {GOOGLE_NEWS_SHORT_TECH_QUERY}', gl="BH"
        ),
        official_portal="https://www.cbb.gov.bh/media-center/",
        official_domain="cbb.gov.bh",
        title_aliases=(
            "cbb",
            "central bank of bahrain",
            "bahrain central bank",
            "مصرف البحرين المركزي",
        ),
        site_restricted=True,
    ),
    RegulatorFeedSource(
        id="qcb",
        regulator="QCB",
        authority="Qatar Central Bank",
        jurisdiction="Qatar",
        feed_type="google_news_rss",
        url=build_google_news_rss_url(
            f"site:qcb.gov.qa {GOOGLE_NEWS_TECH_QUERY}", gl="QA"
        ),
        fallback_url=build_google_news_rss_url(
            f'"Qatar Central Bank" {GOOGLE_NEWS_SHORT_TECH_QUERY}', gl="QA"
        ),
        official_portal="https://www.qcb.gov.qa/",
        official_domain="qcb.gov.qa",
        title_aliases=(
            "qcb",
            "qatar central bank",
            "مصرف قطر المركزي",
        ),
        site_restricted=True,
    ),
    RegulatorFeedSource(
        id="cbk",
        regulator="CBK",
        authority="Central Bank of Kuwait",
        jurisdiction="Kuwait",
        feed_type="google_news_rss",
        url=build_google_news_rss_url(
            f"site:cbk.gov.kw {GOOGLE_NEWS_TECH_QUERY}", gl="KW"
        ),
        fallback_url=build_google_news_rss_url(
            f'"Central Bank of Kuwait" {GOOGLE_NEWS_SHORT_TECH_QUERY}', gl="KW"
        ),
        official_portal="https://www.cbk.gov.kw/",
        official_domain="cbk.gov.kw",
        title_aliases=(
            "cbk",
            "central bank of kuwait",
            "kuwait central bank",
            "بنك الكويت المركزي",
        ),
        site_restricted=True,
    ),
    RegulatorFeedSource(
        id="cbo",
        regulator="CBO",
        authority="Central Bank of Oman",
        jurisdiction="Oman",
        feed_type="google_news_rss",
        url=build_google_news_rss_url(
            f"site:cbo.gov.om {GOOGLE_NEWS_TECH_QUERY}", gl="OM"
        ),
        fallback_url=build_google_news_rss_url(
            f'"Central Bank of Oman" {GOOGLE_NEWS_SHORT_TECH_QUERY}', gl="OM"
        ),
        official_portal="https://cbo.gov.om/",
        official_domain="cbo.gov.om",
        title_aliases=(
            "cbo",
            "central bank of oman",
            "oman central bank",
            "البنك المركزي العماني",
        ),
        site_restricted=True,
    ),
    RegulatorFeedSource(
        id="cbj",
        regulator="CBJ",
        authority="Central Bank of Jordan",
        jurisdiction="Jordan",
        feed_type="google_news_rss",
        url=build_google_news_rss_url(
            f"site:cbj.gov.jo {GOOGLE_NEWS_TECH_QUERY}", gl="JO"
        ),
        fallback_url=build_google_news_rss_url(
            f'"Central Bank of Jordan" {GOOGLE_NEWS_SHORT_TECH_QUERY}', gl="JO"
        ),
        official_portal="https://www.cbj.gov.jo/",
        official_domain="cbj.gov.jo",
        title_aliases=(
            "cbj",
            "central bank of jordan",
            "jordan central bank",
            "البنك المركزي الأردني",
            "البنك المركزي الاردني",
        ),
        site_restricted=True,
    ),
    RegulatorFeedSource(
        id="cbe",
        regulator="CBE",
        authority="Central Bank of Egypt",
        jurisdiction="Egypt",
        feed_type="google_news_rss",
        url=build_google_news_rss_url(
            f"site:cbe.org.eg {GOOGLE_NEWS_TECH_QUERY}", gl="EG"
        ),
        fallback_url=build_google_news_rss_url(
            f'"Central Bank of Egypt" {GOOGLE_NEWS_SHORT_TECH_QUERY}', gl="EG"
        ),
        official_portal="https://www.cbe.org.eg/",
        official_domain="cbe.org.eg",
        title_aliases=(
            "cbe",
            "central bank of egypt",
            "egypt central bank",
            "البنك المركزي المصري",
        ),
        site_restricted=True,
    ),
)


# ── Filtering & Classification Rules ───────────────────────────

# Phrases removed from text before positive payment/data matching so macro
# concepts like "balance of payments" or "data series" never cause false positives.
_FALSE_POSITIVE_PHRASES_RE = re.compile(
    r"\b("
    r"balance of payments|"
    r"coupon payments?|"
    r"dividend payments?|"
    r"interest payments?|"
    r"debt payments?|"
    r"debt repayments?|"
    r"loan repayments?|"
    r"installment payments?"
    r")\b",
    re.IGNORECASE,
)

# Noise / portal navigation / static page patterns
_NOISE_TITLE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^all news\b", re.IGNORECASE),
    re.compile(r"^pages\s*[-–|]", re.IGNORECASE),
    re.compile(r"^request rejected\b", re.IGNORECASE),
    re.compile(r"^results for\b", re.IGNORECASE),
    re.compile(r"^search results\b", re.IGNORECASE),
    re.compile(r"^overview of\b", re.IGNORECASE),
    re.compile(r"^(home|contact us|about us|sitemap|careers|vacancies|faq|disclaimer)\b", re.IGNORECASE),
    re.compile(r"^events (for|from)\b", re.IGNORECASE),
    re.compile(r"^regulated entities by\b", re.IGNORECASE),
    re.compile(r"^(e-?services|online services)\s*$", re.IGNORECASE),
    re.compile(r"^payment system statistics\s*$", re.IGNORECASE),
    re.compile(r"^data quality checklist\b", re.IGNORECASE),
    re.compile(r"^tenders?\s*[-–|:]", re.IGNORECASE),
    re.compile(r"^(monthly|quarterly|annual) statistical bulletin\b", re.IGNORECASE),
    re.compile(r"^economic (bulletin|review|report)\b", re.IGNORECASE),
    # Company public-register directory entries (e.g. "ICONA DIGITAL ASSET MANAGEMENT LIMITED")
    re.compile(
        r"^[A-Z0-9&.,'’\-\s]{3,80}\b(LIMITED|LTD\.?|LLC|L\.L\.C\.?|INC\.?|CORP\.?|PJSC|FZE|FZCO|BSC|W\.?L\.?L\.?)\s*$"
    ),
)

# Hard exclusions never overridden by positive keywords (e.g. commemorative coins
# celebrating an AI university anniversary).
_HARD_EXCLUSION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(commemorative coins?|gold and silver.*coins?|silver commemorative|collector coins?)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(مسكوكة تذكارية|عملات تذكارية|عملة تذكارية)"),
)

# Generic non-tech regulatory/monetary notices to exclude unless overridden
# by a strong core technology signal in the title.
_EXCLUSION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b("
        r"treasury bills?|t-bills?|treasury bonds?|government bonds?|"
        r"sukuk|islamic bonds?|"
        r"exchange rates?|foreign exchange reserves?|net international reserves?|"
        r"gold reserves?|international reserves?|"
        r"interest rates?|policy rates?|base rates?|repo rates?|discount rates?|"
        r"overnight deposit|overnight lending|corridor rates?|"
        r"monetary policy|monetary aggregates?|money supply|m2 money|"
        r"inflation rates?|consumer price index|core inflation|"
        r"gdp growth|gross domestic product|balance of payments|current account|"
        r"excess liquidity|liquidity auction|open market operations?|"
        r"bank holidays?|public holidays?|official holidays?|eid holidays?|"
        r"national day holidays?|working hours|ramadan hours|"
        r"board of directors meeting|annual general meeting|"
        r"commemorative coins?|new banknotes?|currency notes?|"
        r"private[- ]sector deposits?|remittance inflows?|"
        r"mortgage rates?|auto loans?|personal loans?"
        r")\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"("
        r"أذون الخزانة|أذون خزانة|سندات الخزانة|سندات خزانة|"
        r"سعر الصرف|أسعار الصرف|أسعار الفائدة|سعر الفائدة|"
        r"السياسة النقدية|الاحتياطي النقدي|الاحتياطيات الأجنبية|"
        r"معدل التضخم|عطلة رسمية|إجازة رسمية|إجازة البنوك|"
        r"مواعيد العمل|صكوك|ورقة نقدية|مسكوكة تذكارية|"
        r"اجتماع مجلس الإدارة|ميزان المدفوعات|السيولة الفائضة"
        r")"
    ),
)

# Each rule: (compiled_regex, canonical_label, is_strong_tech)
# Categories map to the 6 required taxonomy labels.
CategoryRule = tuple[re.Pattern[str], str, bool]

CATEGORY_RULES: dict[str, tuple[CategoryRule, ...]] = {
    "AI & Data": (
        (re.compile(r"(?<![A-Za-z])AI(?![A-Za-z])"), "AI", True),
        (re.compile(r"\bartificial intelligence\b", re.IGNORECASE), "artificial intelligence", True),
        (re.compile(r"\b(generative ai|gen\s?ai|genai|agentic ai|responsible ai|ai governance|ai framework|ai guidelines?|ai strategy|ai policy|ai ethics|ai adoption|ai risk|ai regulation|ai-powered|ai solutions?)\b", re.IGNORECASE), "AI governance/adoption", True),
        (re.compile(r"\b(machine learning|deep learning|foundation models?|large language models?)\b", re.IGNORECASE), "machine learning", True),
        (re.compile(r"(?<![A-Za-z])LLMs?(?![A-Za-z])"), "LLM", True),
        (re.compile(r"\b(algorithmic|automated decision)\b", re.IGNORECASE), "algorithmic", True),
        (re.compile(r"\b(data protection|data privacy|personal data|privacy law|privacy regulation)\b", re.IGNORECASE), "data protection", True),
        (re.compile(r"(?<![A-Za-z])PDPL(?![A-Za-z])"), "PDPL", True),
        (re.compile(r"\b(data governance|data locali[sz]ation|data residency|data sharing|cross-border data)\b", re.IGNORECASE), "data governance", True),
        (re.compile(r"(الذكاء الاصطناعي|حماية البيانات|البيانات الشخصية|حوكمة البيانات|البيانات)"), "Arabic AI/Data", True),
    ),
    "Cyber & Resilience": (
        (re.compile(r"\b(cyber\s?security|cyber\s?resilience|cyber\s?risk|cyber\s?threat|cyber\s?attack|cyber\s?defense|cyber\s?defence|cyber\s?framework|cyber\s?hygiene)\b", re.IGNORECASE), "cybersecurity", True),
        (re.compile(r"\b(information security|infosec|ransomware|zero trust|penetration testing|threat intelligence)\b", re.IGNORECASE), "information security", True),
        (re.compile(r"\b(operational resilience|digital operational|ict risk|technology risk|it risk|it security|system resilience|critical infrastructure)\b", re.IGNORECASE), "operational resilience", True),
        (re.compile(r"(?<![A-Za-z])DORA(?![A-Za-z])"), "DORA", True),
        (re.compile(r"\b(business continuity|disaster recovery)\b", re.IGNORECASE), "business continuity", False),
        (re.compile(r"\b(it governance|technology governance|technology framework|ict framework|tech regulation|technology regulation|information technology)\b", re.IGNORECASE), "IT governance", True),
        (re.compile(r"(الأمن السيبراني|المرونة التشغيلية|أمن المعلومات|تقنية المعلومات|مخاطر تقنية المعلومات)"), "Arabic Cyber/IT", True),
    ),
    "Digital Banking & Payments": (
        (re.compile(r"\b(open banking|open finance|embedded finance|banking-as-a-service|baas)\b", re.IGNORECASE), "open banking/finance", True),
        (re.compile(r"\b(digital bank(?:ing|s)?|neo-?bank(?:ing|s)?|virtual bank(?:ing|s)?|core banking|mobile banking|digital onboarding|banking apps?)\b", re.IGNORECASE), "digital banking", True),
        (re.compile(r"\b(instant payments?|fast payments?|real-time payments?|digital payments?|electronic payments?|e-payments?|cross-border payments?|qr payments?|contactless payments?|mobile wallets?|digital wallets?|e-wallets?|softpos|payment systems?|payment infrastructure|payment rails?|payment gateways?|payment services?|payment providers?|payment tokens?|payment regulations?|payment licen[cs]es?)\b", re.IGNORECASE), "payments technology", True),
        (re.compile(r"\b(iso\s?20022|aani|sarie|fawri|fawran|clik|instapay|jaywan|mpclear|wechat pay|apple pay|samsung pay|google pay)\b", re.IGNORECASE), "payment rails", True),
        (re.compile(r"\b(digital transformation|financial infrastructure transformation)\b", re.IGNORECASE), "digital transformation", False),
        (re.compile(r"(?<![A-Za-z])APIs?(?![A-Za-z])"), "API", True),
        (re.compile(r"\b(open api|e-?kyc|digital kyc|electronic kyc|digital identity|digital id|biometrics?|uae pass|nafath|e-?signature|electronic signature)\b", re.IGNORECASE), "API/eKYC/biometrics", True),
        (re.compile(r"(المصرفية المفتوحة|التمويل المفتوح|البنوك الرقمية|المصارف الرقمية|الدفع الإلكتروني|المدفوعات الرقمية|المدفوعات الفورية|التحول الرقمي|الهوية الرقمية)"), "Arabic Digital Banking/Payments", True),
    ),
    "FinTech & Virtual Assets": (
        (re.compile(r"\b(fin-?tech|financial technology|insurtech|wealthtech|proptech)\b", re.IGNORECASE), "FinTech", True),
        (re.compile(r"\b(regulatory sandbox|fintech sandbox|innovation hub|innovation testing(?:\s+licen[cs]e)?|madar hub)\b", re.IGNORECASE), "regulatory sandbox", True),
        (re.compile(r"(?<![A-Za-z])ITL(?![A-Za-z]).*\b(application|cohort|licen[cs]e|fintech|dfsa)\b|\b(dfsa|fintech)\b.*(?<![A-Za-z])ITL(?![A-Za-z])", re.IGNORECASE), "innovation testing licence", True),
        (re.compile(r"\b(virtual assets?|crypto-?assets?|cryptocurrenc(?:y|ies)|crypto\b|digital assets?|stablecoins?|fiat-referenced tokens?|tokeni[sz]ation|tokeni[sz]ed|blockchain|distributed ledger|web3|smart contracts?|defi)\b", re.IGNORECASE), "virtual assets/tokenization", True),
        (re.compile(r"(?<![A-Za-z])(CBDC|DLT|VASP|VASPs)(?![A-Za-z])"), "CBDC/DLT/VASP", True),
        (re.compile(r"\b(central bank digital currenc(?:y|ies)|digital dirham|digital riyal|digital dinar|digital currenc(?:y|ies)|mbridge|project aber)\b", re.IGNORECASE), "CBDC", True),
        (re.compile(r"(التقنية المالية|التكنولوجيا المالية|الأصول الافتراضية|الأصول الرقمية|العملة الرقمية|العملات الرقمية|الرموز الرقمية|البلوك تشين|البيئة التجريبية)"), "Arabic FinTech/Virtual Assets", True),
    ),
    "Cloud, Outsourcing & Third-Party": (
        (re.compile(r"\b(cloud computing|cloud services?|cloud adoption|cloud framework|cloud outsourcing|sovereign.*cloud|financial cloud|cloud-native|hyperscalers?|saas)\b", re.IGNORECASE), "cloud", True),
        (re.compile(r"\b(third-party risk|third party risk|ict third-party|material outsourcing|outsourcing framework|outsourcing guidelines?|outsourcing regulation|cloud outsourcing|vendor risk)\b", re.IGNORECASE), "outsourcing/third-party", True),
        (re.compile(r"(الحوسبة السحابية|السحابة|الإسناد الخارجي|الأطراف الثالثة)"), "Arabic Cloud/Outsourcing", True),
    ),
    "RegTech & SupTech": (
        (re.compile(r"\b(regtech|suptech|supervisory technology|regulatory technology)\b", re.IGNORECASE), "RegTech/SupTech", True),
        (re.compile(r"\b(automated reporting|digital reporting|regulatory reporting platform|supervisory platform|compliance technology|xbrl)\b", re.IGNORECASE), "automated regulatory reporting", True),
        (re.compile(r"(التقنية الرقابية|التقنية التنظيمية|التقارير الرقمية)"), "Arabic RegTech/SupTech", True),
    ),
}


# ── Data Models ────────────────────────────────────────────────

@dataclass
class RegulationItem:
    """Normalized MENA banking IT/AI/technology regulatory announcement."""

    id: str
    source_id: str
    regulator: str
    authority: str
    jurisdiction: str
    title: str
    link: str
    source_publisher: str
    published_at: str  # ISO 8601 UTC
    published_date: str  # YYYY-MM-DD
    categories: list[str] = field(default_factory=list)
    matched_keywords: list[str] = field(default_factory=list)
    summary: str = ""
    fetched_at: str = ""


@dataclass
class FeedStatus:
    """Per-feed fetch and filter status."""

    id: str
    regulator: str
    authority: str
    jurisdiction: str
    feed_type: str
    official_portal: str
    status: str  # "ok" or "error"
    fetched_count: int = 0
    kept_count: int = 0
    tracked_count: int = 0
    used_fallback: bool = False
    error: Optional[str] = None


# ── Normalization & Parsing Helpers ────────────────────────────

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^\w\u0600-\u06FF]+", re.UNICODE)
_TRACKING_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "oc",
    }
)


def strip_html(text: str) -> str:
    """Unescape HTML entities, strip tags, and collapse whitespace."""
    if not text:
        return ""
    unescaped = html.unescape(text)
    cleaned = _TAG_RE.sub(" ", unescaped)
    return _WS_RE.sub(" ", cleaned).strip()


def clean_google_news_title(
    title: str,
    publisher: str,
    authority: str = "",
    regulator: str = "",
) -> str:
    """Remove trailing ' - Publisher' or redundant regulator suffix from title."""
    cleaned = strip_html(title)
    candidates = [strip_html(publisher), strip_html(authority), strip_html(regulator)]
    for suffix_label in candidates:
        if not suffix_label:
            continue
        suffix = f" - {suffix_label}"
        if cleaned.lower().endswith(suffix.lower()) and len(cleaned) > len(suffix) + 10:
            cleaned = cleaned[: -len(suffix)].strip()
    return cleaned


def normalize_title(title: str) -> str:
    """Normalize a title for deduplication."""
    lowered = strip_html(title).lower()
    lowered = _NON_ALNUM_RE.sub(" ", lowered)
    return _WS_RE.sub(" ", lowered).strip()


def normalize_url(url: str) -> str:
    """Normalize a URL for deduplication (strip tracking params and trailing slash)."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlsplit(raw)
    query_pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
    ]
    query_pairs.sort()
    normalized = urllib.parse.urlunsplit(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path.rstrip("/"),
            urllib.parse.urlencode(query_pairs),
            "",
        )
    )
    return normalized


def parse_pub_date(raw_date: Optional[str], fallback_now: Optional[datetime] = None) -> tuple[str, str]:
    """Parse RSS/Atom/ISO date strings into (ISO 8601 UTC string, YYYY-MM-DD)."""
    now = fallback_now or datetime.now(timezone.utc)
    if not raw_date or not raw_date.strip():
        return now.isoformat(timespec="seconds"), now.strftime("%Y-%m-%d")

    text = raw_date.strip()
    # Try RFC 2822 (RSS pubDate)
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt_utc = dt.astimezone(timezone.utc)
        return dt_utc.isoformat(timespec="seconds"), dt_utc.strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        pass

    # Try ISO 8601 (Atom updated/published)
    try:
        iso_text = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso_text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt_utc = dt.astimezone(timezone.utc)
        return dt_utc.isoformat(timespec="seconds"), dt_utc.strftime("%Y-%m-%d")
    except ValueError:
        pass

    # Try YYYY-MM-DD prefix
    match = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if match:
        date_str = match.group(1)
        return f"{date_str}T00:00:00+00:00", date_str

    return now.isoformat(timespec="seconds"), now.strftime("%Y-%m-%d")


def is_noise_title(title: str) -> bool:
    """Reject generic portal navigation, calendar, or error pages."""
    stripped = strip_html(title)
    if len(stripped) < 12:
        return True
    return any(pattern.search(stripped) for pattern in _NOISE_TITLE_PATTERNS)


def matches_regulator_attribution(
    title: str,
    summary: str,
    publisher: str,
    source: RegulatorFeedSource,
) -> bool:
    """Verify a fallback/unrestricted news item genuinely references the target regulator."""
    haystack = f"{title} {publisher}".lower()
    if source.official_domain.lower() in haystack:
        return True
    for alias in source.title_aliases:
        alias_lower = alias.lower()
        if len(alias_lower) <= 4 and alias_lower.isascii():
            if re.search(rf"\b{re.escape(alias_lower)}\b", haystack):
                return True
        elif alias_lower in haystack:
            return True
    # Also allow exact authority name in summary only if country/jurisdiction is in title
    country = source.jurisdiction.split("(")[0].strip().lower()
    if country and country in title.lower() and source.authority.lower() in summary.lower():
        return True
    return False


def filter_and_classify(
    title: str,
    summary: str = "",
) -> tuple[bool, list[str], list[str]]:
    """
    Determine whether an announcement is IT/AI/technology-relevant and classify it
    into 1-2 categories.

    Returns:
        (is_relevant, categories, matched_keywords)
    """
    clean_title = strip_html(title)
    clean_summary = strip_html(summary)

    if is_noise_title(clean_title):
        return False, [], []

    if any(pat.search(clean_title) for pat in _HARD_EXCLUSION_PATTERNS):
        return False, [], []

    sanitized_title = _FALSE_POSITIVE_PHRASES_RE.sub(" ", clean_title)
    sanitized_summary = _FALSE_POSITIVE_PHRASES_RE.sub(" ", clean_summary)

    category_scores: dict[str, int] = {}
    matched_keywords: list[str] = []
    seen_kw: set[str] = set()
    title_strong_tech = False
    any_strong_tech = False

    for category in CATEGORIES:
        score = 0
        for pattern, label, is_strong in CATEGORY_RULES[category]:
            in_title = bool(pattern.search(sanitized_title))
            in_summary = bool(pattern.search(sanitized_summary))
            if in_title:
                score += 3 if is_strong else 2
                if is_strong:
                    title_strong_tech = True
                    any_strong_tech = True
            if in_summary and not in_title:
                score += 1
                if is_strong:
                    any_strong_tech = True
            if in_title or in_summary:
                if label not in seen_kw:
                    seen_kw.add(label)
                    matched_keywords.append(label)
        if score > 0:
            category_scores[category] = score

    # No tech signal at all
    if not category_scores or not any_strong_tech:
        return False, [], []

    # Check exclusion patterns on title (drop generic monetary/holiday/treasury notices
    # unless the title itself carries a strong tech signal).
    title_excluded = any(pat.search(clean_title) for pat in _EXCLUSION_PATTERNS)
    if title_excluded and not title_strong_tech:
        return False, [], []

    # Pick top 1-2 categories by score (deterministic tie-break by CATEGORIES order)
    ranked = sorted(
        category_scores.items(),
        key=lambda kv: (-kv[1], CATEGORIES.index(kv[0])),
    )
    selected_categories = [cat for cat, _ in ranked[:2]]
    return True, selected_categories, matched_keywords


# ── HTTP & RSS/Atom Feed Parsing ───────────────────────────────

def fetch_url_bytes(
    url: str,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    max_retries: int = 3,
) -> bytes:
    """Fetch raw bytes from a URL with retry on transient 429/5xx responses."""
    ctx = ssl.create_default_context()
    last_error: Optional[Exception] = None

    for attempt in range(max_retries + 1):
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt < max_retries:
                backoff = 5.0 * (2 ** attempt)
                time.sleep(backoff)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt < max_retries:
                time.sleep(2.5 * (attempt + 1))
                continue
            raise

    assert last_error is not None
    raise last_error


def _local_name(tag: str) -> str:
    """Strip XML namespace prefix from a tag name."""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def parse_feed_xml(xml_bytes: bytes) -> list[dict[str, str]]:
    """Parse RSS 2.0 or Atom XML bytes into a list of raw entry dicts."""
    root = ET.fromstring(xml_bytes)
    root_name = _local_name(root.tag).lower()
    entries: list[dict[str, str]] = []

    if root_name == "feed":
        # Atom feed
        for elem in root:
            if _local_name(elem.tag).lower() != "entry":
                continue
            title = ""
            link = ""
            pub_date = ""
            summary = ""
            publisher = ""
            for child in elem:
                cname = _local_name(child.tag).lower()
                if cname == "title" and child.text:
                    title = child.text
                elif cname == "link":
                    href = child.attrib.get("href", "")
                    rel = child.attrib.get("rel", "alternate")
                    if href and (not link or rel == "alternate"):
                        link = href
                elif cname in ("published", "updated") and child.text and not pub_date:
                    pub_date = child.text
                elif cname in ("summary", "content") and child.text and not summary:
                    summary = child.text
                elif cname == "source":
                    for sub in child:
                        if _local_name(sub.tag).lower() == "title" and sub.text:
                            publisher = sub.text
            if title or link:
                entries.append(
                    {
                        "title": title,
                        "link": link,
                        "published": pub_date,
                        "summary": summary,
                        "publisher": publisher,
                    }
                )
    else:
        # RSS 2.0 / RDF
        for item in root.iter():
            if _local_name(item.tag).lower() != "item":
                continue
            title = ""
            link = ""
            pub_date = ""
            summary = ""
            publisher = ""
            for child in item:
                cname = _local_name(child.tag).lower()
                if cname == "title" and child.text:
                    title = child.text
                elif cname == "link" and child.text:
                    link = child.text
                elif cname in ("pubdate", "date", "published") and child.text and not pub_date:
                    pub_date = child.text
                elif cname in ("description", "summary", "encoded") and child.text and not summary:
                    summary = child.text
                elif cname == "source" and child.text:
                    publisher = child.text
            if title or link:
                entries.append(
                    {
                        "title": title,
                        "link": link,
                        "published": pub_date,
                        "summary": summary,
                        "publisher": publisher,
                    }
                )

    return entries


def make_item_id(source_id: str, norm_title: str, norm_link: str) -> str:
    """Create a deterministic short ID for a regulation item."""
    payload = f"{source_id}|{norm_title}|{norm_link}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def process_raw_entries(
    raw_entries: Sequence[dict[str, str]],
    source: RegulatorFeedSource,
    fetched_at_iso: str,
    require_attribution: bool = False,
    now_utc: Optional[datetime] = None,
) -> list[RegulationItem]:
    """Filter, classify, and normalize raw feed entries for a regulator."""
    items: list[RegulationItem] = []

    for entry in raw_entries:
        raw_title = entry.get("title", "")
        raw_link = (entry.get("link") or "").strip()
        raw_publisher = strip_html(entry.get("publisher", ""))
        raw_summary = entry.get("summary", "")

        if not raw_title or not raw_link:
            continue

        title = clean_google_news_title(
            raw_title,
            raw_publisher,
            authority=source.authority,
            regulator=source.regulator,
        )
        # For Google News RSS, description is usually just an HTML anchor duplicating
        # the title + publisher; avoid using it to smuggle publisher words into filter.
        summary_text = "" if (source.feed_type == "google_news_rss" or "news.google.com" in raw_link) else strip_html(raw_summary)

        if require_attribution and not matches_regulator_attribution(
            title, summary_text, raw_publisher, source
        ):
            continue

        keep, categories, matched_keywords = filter_and_classify(title, summary_text)
        if not keep:
            continue

        pub_iso, pub_date = parse_pub_date(entry.get("published"), fallback_now=now_utc)
        norm_t = normalize_title(title)
        norm_l = normalize_url(raw_link)

        items.append(
            RegulationItem(
                id=make_item_id(source.id, norm_t, norm_l),
                source_id=source.id,
                regulator=source.regulator,
                authority=source.authority,
                jurisdiction=source.jurisdiction,
                title=title,
                link=raw_link,
                source_publisher=raw_publisher or source.regulator,
                published_at=pub_iso,
                published_date=pub_date,
                categories=categories,
                matched_keywords=matched_keywords,
                summary=summary_text[:320],
                fetched_at=fetched_at_iso,
            )
        )

    return items


# ── Deduplication, Archive Merge & Balanced Selection ──────────

def deduplicate_and_merge(
    existing_items: Sequence[RegulationItem],
    new_items: Sequence[RegulationItem],
    max_items: int = MAX_ARCHIVE_ITEMS,
    revalidate_existing: bool = True,
) -> list[RegulationItem]:
    """
    Merge new items into existing archive, deduplicating by normalized
    (source_id, title) and normalized URL, sorted newest first and capped.
    """
    combined: list[RegulationItem] = []

    # New items first so fresh metadata wins on exact duplicates while keeping
    # historical items intact.
    for item in new_items:
        combined.append(item)

    for item in existing_items:
        if revalidate_existing:
            keep, categories, keywords = filter_and_classify(item.title, item.summary)
            if not keep:
                continue
            item = RegulationItem(
                **{
                    **asdict(item),
                    "categories": categories,
                    "matched_keywords": keywords,
                }
            )
        combined.append(item)

    # Sort newest first before deduping so the newest publication timestamp wins
    combined.sort(
        key=lambda it: (it.published_at, it.regulator, it.title.lower()),
        reverse=True,
    )

    seen_reg_title: set[tuple[str, str]] = set()
    seen_urls: set[str] = set()
    deduped: list[RegulationItem] = []

    for item in combined:
        rt_key = (item.source_id, normalize_title(item.title))
        url_key = normalize_url(item.link)

        if rt_key in seen_reg_title:
            continue
        if url_key and url_key in seen_urls:
            continue

        seen_reg_title.add(rt_key)
        if url_key:
            seen_urls.add(url_key)
        deduped.append(item)

    return deduped[:max_items]


def select_balanced_readme_items(
    items: Sequence[RegulationItem],
    limit: int = DEFAULT_README_ROWS,
    max_per_regulator: int = DEFAULT_MAX_PER_REGULATOR,
) -> list[RegulationItem]:
    """
    Select up to `limit` newest items, capping at `max_per_regulator` per
    regulator on pass 1, then backfilling newest remaining items if needed.
    """
    selected: list[RegulationItem] = []
    selected_ids: set[str] = set()
    counts: dict[str, int] = {}

    for item in items:
        if len(selected) >= limit:
            break
        if counts.get(item.source_id, 0) < max_per_regulator:
            selected.append(item)
            selected_ids.add(item.id)
            counts[item.source_id] = counts.get(item.source_id, 0) + 1

    if len(selected) < limit:
        for item in items:
            if len(selected) >= limit:
                break
            if item.id not in selected_ids:
                selected.append(item)
                selected_ids.add(item.id)

    selected.sort(
        key=lambda it: (it.published_at, it.regulator, it.title.lower()),
        reverse=True,
    )
    return selected


# ── Markdown Rendering ─────────────────────────────────────────

def escape_markdown_cell(text: str) -> str:
    """Escape pipes and newlines for safe Markdown table cells."""
    cleaned = _WS_RE.sub(" ", (text or "").replace("\r", " ").replace("\n", " ")).strip()
    return cleaned.replace("|", "\\|")


def escape_markdown_link_text(text: str, max_len: int = 105) -> str:
    """Truncate and escape link text so Markdown tables and links never break."""
    cleaned = _WS_RE.sub(" ", (text or "").replace("\r", " ").replace("\n", " ")).strip()
    if len(cleaned) > max_len:
        truncated = cleaned[: max_len - 3].rsplit(" ", 1)[0].rstrip(" ,;:-–—")
        cleaned = f"{truncated or cleaned[: max_len - 3]}..."
    cleaned = cleaned.replace("\\", "\\\\")
    cleaned = cleaned.replace("|", "\\|")
    cleaned = cleaned.replace("[", "\\[").replace("]", "\\]")
    return cleaned


def format_sync_timestamps(now_utc: datetime) -> tuple[str, str]:
    """Return (UTC display string, Asia/Dubai display string)."""
    utc_dt = now_utc.astimezone(timezone.utc)
    dubai_dt = utc_dt.astimezone(DUBAI_TZ)
    return (
        utc_dt.strftime("%Y-%m-%d %H:%M UTC"),
        dubai_dt.strftime("%Y-%m-%d %H:%M Asia/Dubai"),
    )


def render_table_rows(items: Sequence[RegulationItem], max_title_len: int = 105) -> list[str]:
    """Render Markdown table header + rows for a list of regulation items."""
    lines = [
        "| Date | Regulator | Jurisdiction | Category | Announcement |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for item in items:
        date_cell = escape_markdown_cell(item.published_date)
        reg_cell = f"**{escape_markdown_cell(item.regulator)}**"
        jur_cell = escape_markdown_cell(item.jurisdiction)
        cat_cell = escape_markdown_cell(" / ".join(item.categories))
        title_cell = escape_markdown_link_text(item.title, max_len=max_title_len)
        link_url = item.link.replace(" ", "%20").replace(")", "%29")
        lines.append(
            f"| {date_cell} | {reg_cell} | {jur_cell} | {cat_cell} | [{title_cell}]({link_url}) |"
        )
    return lines


def render_readme_section(
    readme_items: Sequence[RegulationItem],
    total_tracked: int,
    active_feeds: int,
    total_feeds: int,
    now_utc: datetime,
) -> str:
    """Render the inner Markdown body placed between the README markers."""
    utc_str, dubai_str = format_sync_timestamps(now_utc)
    lines: list[str] = [
        (
            f"> 🕒 **Last synced:** `{utc_str}` (`{dubai_str}`) &nbsp;•&nbsp; "
            f"📡 **Active feeds:** `{active_feeds}/{total_feeds}` &nbsp;•&nbsp; "
            f"📚 **Tracked items:** `{total_tracked}`"
        ),
        "",
    ]

    if readme_items:
        lines.extend(render_table_rows(readme_items, max_title_len=105))
    else:
        lines.append(
            "_No matching MENA banking IT, AI, or technology regulatory announcements tracked yet — feeds are synced twice daily._"
        )

    lines.extend(
        [
            "",
            (
                "📂 **[Full Archive (Markdown)](data/MENA_TECH_REGULATIONS.md)** &nbsp;•&nbsp; "
                "🧾 **[Structured Archive (JSON)](data/mena_tech_regulations.json)** &nbsp;•&nbsp; "
                f"⚙️ **Inspired by [CIRA]({CIRA_REPO_URL})**"
            ),
        ]
    )
    return "\n".join(lines)


def replace_readme_markers(readme_content: str, rendered_section: str) -> str:
    """
    Replace ONLY content between MENA_TECH_REGULATIONS markers.
    Fails loudly with ValueError if markers are missing or out of order.
    """
    start_idx = readme_content.find(README_START_MARKER)
    end_idx = readme_content.find(README_END_MARKER)

    if start_idx == -1 or end_idx == -1:
        raise ValueError(
            f"Missing required README markers: {README_START_MARKER} / {README_END_MARKER}"
        )
    if end_idx < start_idx:
        raise ValueError(
            f"README markers are out of order: {README_END_MARKER} appears before {README_START_MARKER}"
        )

    before = readme_content[: start_idx + len(README_START_MARKER)]
    after = readme_content[end_idx:]
    return f"{before}\n{rendered_section}\n{after}"


def render_archive_markdown(
    archive_items: Sequence[RegulationItem],
    feed_statuses: Sequence[FeedStatus],
    now_utc: datetime,
) -> str:
    """Render data/MENA_TECH_REGULATIONS.md with full archive, sources, and filter docs."""
    utc_str, dubai_str = format_sync_timestamps(now_utc)
    active_feeds = sum(1 for fs in feed_statuses if fs.status == "ok")
    total_feeds = len(feed_statuses)

    lines: list[str] = [
        "# 🏦 MENA Banking IT, AI & Technology Regulations Archive",
        "",
        (
            f"> 🕒 **Last synced:** `{utc_str}` (`{dubai_str}`) &nbsp;•&nbsp; "
            f"📡 **Active feeds:** `{active_feeds}/{total_feeds}` &nbsp;•&nbsp; "
            f"📚 **Tracked items:** `{len(archive_items)}` (capped at {MAX_ARCHIVE_ITEMS} newest)"
        ),
        "",
        (
            "Automated archive of IT, AI, cybersecurity, cloud, open banking, digital payments, "
            "and FinTech regulatory developments from MENA central banks and financial regulators. "
            f"Built using the same automated regulatory-intelligence approach as [CIRA]({CIRA_REPO_URL})."
        ),
        "",
        "## 📋 Full Regulatory Archive",
        "",
    ]

    if archive_items:
        lines.extend(render_table_rows(archive_items, max_title_len=140))
    else:
        lines.append("_No matching announcements archived yet._")

    lines.extend(
        [
            "",
            "## 📡 Monitored MENA Regulators & Feed Status",
            "",
            "| Regulator | Authority | Jurisdiction | Feed Type | Official Portal | Status | Fetched | Kept | Tracked |",
            "| :--- | :--- | :--- | :--- | :--- | :---: | ---: | ---: | ---: |",
        ]
    )

    for fs in feed_statuses:
        status_badge = "✅ OK" if fs.status == "ok" else f"⚠️ Error"
        if fs.status == "ok" and fs.used_fallback:
            status_badge = "✅ OK (fallback)"
        feed_label = "Official RSS" if fs.feed_type == "official_rss" else "Google News RSS"
        lines.append(
            f"| **{escape_markdown_cell(fs.regulator)}** "
            f"| {escape_markdown_cell(fs.authority)} "
            f"| {escape_markdown_cell(fs.jurisdiction)} "
            f"| {feed_label} "
            f"| [Portal]({fs.official_portal}) "
            f"| {status_badge} "
            f"| {fs.fetched_count} "
            f"| {fs.kept_count} "
            f"| {fs.tracked_count} |"
        )

    lines.extend(
        [
            "",
            "## 🔍 Filtering & Classification Methodology",
            "",
            "- **Included Topics (English + Arabic):** AI / ML / generative AI, data protection / privacy / PDPL, cybersecurity, cloud computing, outsourcing & third-party risk, operational resilience, digital banking, open banking / open finance, payment systems & rails, CBDC / digital currency, virtual assets / crypto / tokenization, FinTech & sandboxes, RegTech / SupTech, APIs / eKYC / biometrics, and IT governance.",
            "- **Excluded Notices:** Generic monetary policy, interest/policy rates, treasury bills & sukuk issuances, exchange rates, FX/gold reserves, inflation/GDP releases, public holidays, routine board meetings, and general licensing without a technology angle.",
            "- **Categories (1–2 assigned per item):** " + ", ".join(f"`{cat}`" for cat in CATEGORIES) + ".",
            "- **Deduplication & Retention:** Deduplicated by normalized `(regulator, title)` and canonical URL, merged across runs, sorted newest-first, and capped at the 200 most recent announcements. The profile `README.md` displays a balanced top 10 (up to 2 per regulator when available).",
            "",
            "---",
            "",
            (
                "🧾 [View Structured JSON Archive](mena_tech_regulations.json) &nbsp;•&nbsp; "
                "⬅️ [Back to Profile README](../README.md) &nbsp;•&nbsp; "
                f"⚙️ [CIRA Repository]({CIRA_REPO_URL})"
            ),
            "",
        ]
    )

    return "\n".join(lines)


# ── Persistence ────────────────────────────────────────────────

def load_existing_archive(json_path: Path) -> list[RegulationItem]:
    """Load previously persisted regulation items from JSON archive if present."""
    if not json_path.exists():
        return []
    try:
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        raw_items = payload.get("items", [])
        loaded: list[RegulationItem] = []
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            if not entry.get("title") or not entry.get("link"):
                continue
            loaded.append(
                RegulationItem(
                    id=str(entry.get("id") or ""),
                    source_id=str(entry.get("source_id") or ""),
                    regulator=str(entry.get("regulator") or ""),
                    authority=str(entry.get("authority") or ""),
                    jurisdiction=str(entry.get("jurisdiction") or ""),
                    title=str(entry.get("title") or ""),
                    link=str(entry.get("link") or ""),
                    source_publisher=str(entry.get("source_publisher") or ""),
                    published_at=str(entry.get("published_at") or ""),
                    published_date=str(entry.get("published_date") or ""),
                    categories=list(entry.get("categories") or []),
                    matched_keywords=list(entry.get("matched_keywords") or []),
                    summary=str(entry.get("summary") or ""),
                    fetched_at=str(entry.get("fetched_at") or ""),
                )
            )
        return loaded
    except (OSError, json.JSONDecodeError) as exc:
        print(f"⚠️ Could not load existing archive ({json_path}): {exc}", file=sys.stderr)
        return []


def save_archive_json(
    json_path: Path,
    archive_items: Sequence[RegulationItem],
    feed_statuses: Sequence[FeedStatus],
    readme_count: int,
    now_utc: datetime,
) -> None:
    """Persist structured JSON archive + per-feed status metadata."""
    utc_str, dubai_str = format_sync_timestamps(now_utc)
    active_feeds = sum(1 for fs in feed_statuses if fs.status == "ok")

    payload: dict[str, Any] = {
        "updated_at": now_utc.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "updated_at_utc": utc_str,
        "updated_at_dubai": dubai_str,
        "active_feeds": active_feeds,
        "total_feeds": len(feed_statuses),
        "total_items": len(archive_items),
        "readme_items_count": readme_count,
        "feed_status": [asdict(fs) for fs in feed_statuses],
        "items": [asdict(item) for item in archive_items],
    }

    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


# ── Orchestrator ───────────────────────────────────────────────

def sync_all_feeds(
    feeds: Sequence[RegulatorFeedSource] = MENA_REGULATOR_FEEDS,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    request_delay: float = DEFAULT_REQUEST_DELAY,
    now_utc: Optional[datetime] = None,
) -> tuple[list[RegulationItem], list[FeedStatus]]:
    """Fetch, parse, filter, and classify items across all configured MENA feeds."""
    run_now = now_utc or datetime.now(timezone.utc)
    fetched_at_iso = run_now.astimezone(timezone.utc).isoformat(timespec="seconds")

    all_new_items: list[RegulationItem] = []
    statuses: list[FeedStatus] = []
    google_news_requests = 0

    for source in feeds:
        if source.feed_type == "google_news_rss" and google_news_requests > 0 and request_delay > 0:
            time.sleep(request_delay)

        status = FeedStatus(
            id=source.id,
            regulator=source.regulator,
            authority=source.authority,
            jurisdiction=source.jurisdiction,
            feed_type=source.feed_type,
            official_portal=source.official_portal,
            status="ok",
        )

        try:
            if source.feed_type == "google_news_rss":
                google_news_requests += 1
            xml_bytes = fetch_url_bytes(source.url, timeout=timeout)
            raw_entries = parse_feed_xml(xml_bytes)
            status.fetched_count = len(raw_entries)
            kept = process_raw_entries(
                raw_entries,
                source,
                fetched_at_iso=fetched_at_iso,
                require_attribution=not source.site_restricted,
                now_utc=run_now,
            )

            # If a primary feed returned very few tech-relevant items (e.g. a small
            # official RSS window or a domain that blocks Google News indexing),
            # supplement via the configured fallback URL.
            fallback_threshold = 3 if source.feed_type == "official_rss" else 1
            if len(kept) < fallback_threshold and source.fallback_url:
                if request_delay > 0 and google_news_requests > 0:
                    time.sleep(request_delay)
                google_news_requests += 1
                fb_bytes = fetch_url_bytes(source.fallback_url, timeout=timeout)
                fb_entries = parse_feed_xml(fb_bytes)
                fb_is_site_restricted = "site:" in source.fallback_url
                fb_kept = process_raw_entries(
                    fb_entries,
                    source,
                    fetched_at_iso=fetched_at_iso,
                    require_attribution=not fb_is_site_restricted,
                    now_utc=run_now,
                )
                if fb_kept:
                    status.used_fallback = True
                    status.fetched_count += len(fb_entries)
                    kept = deduplicate_and_merge(
                        existing_items=kept,
                        new_items=fb_kept,
                        max_items=MAX_ARCHIVE_ITEMS,
                        revalidate_existing=False,
                    )

            status.kept_count = len(kept)
            all_new_items.extend(kept)
            print(
                f"  ✅ {source.regulator:10s} ({source.jurisdiction:12s}) | "
                f"fetched={status.fetched_count:3d} | kept={status.kept_count:2d}"
                + (" [fallback]" if status.used_fallback else "")
            )
        except Exception as exc:
            status.status = "error"
            status.error = f"{type(exc).__name__}: {exc}"
            print(
                f"  ⚠️ {source.regulator:10s} ({source.jurisdiction:12s}) | ERROR: {status.error}",
                file=sys.stderr,
            )

        statuses.append(status)

    return all_new_items, statuses


def run_sync(
    repo_root: Path,
    readme_rows: int = DEFAULT_README_ROWS,
    max_per_regulator: int = DEFAULT_MAX_PER_REGULATOR,
    max_archive: int = MAX_ARCHIVE_ITEMS,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    request_delay: float = DEFAULT_REQUEST_DELAY,
    feeds: Sequence[RegulatorFeedSource] = MENA_REGULATOR_FEEDS,
) -> int:
    """Execute full sync pipeline and write outputs. Returns process exit code."""
    now_utc = datetime.now(timezone.utc)
    readme_path = repo_root / "README.md"
    json_path = repo_root / "data" / "mena_tech_regulations.json"
    archive_md_path = repo_root / "data" / "MENA_TECH_REGULATIONS.md"

    if not readme_path.exists():
        raise FileNotFoundError(f"README.md not found at {readme_path}")

    # Validate markers early before network calls? We check before writing so
    # missing markers always fail loudly.
    existing_readme = readme_path.read_text(encoding="utf-8")
    if README_START_MARKER not in existing_readme or README_END_MARKER not in existing_readme:
        raise ValueError(
            f"README.md is missing required markers: {README_START_MARKER} and {README_END_MARKER}"
        )

    print("🏦 Syncing MENA Banking IT / AI / Technology Regulations...")
    new_items, feed_statuses = sync_all_feeds(
        feeds=feeds,
        timeout=timeout,
        request_delay=request_delay,
        now_utc=now_utc,
    )

    active_feeds = sum(1 for fs in feed_statuses if fs.status == "ok")
    total_feeds = len(feed_statuses)
    if active_feeds == 0:
        print("❌ All regulator feeds failed; aborting without overwriting outputs.", file=sys.stderr)
        return 1

    existing_items = load_existing_archive(json_path)
    merged_archive = deduplicate_and_merge(
        existing_items=existing_items,
        new_items=new_items,
        max_items=max_archive,
        revalidate_existing=True,
    )

    # Compute tracked counts per feed
    tracked_by_source: dict[str, int] = {}
    for item in merged_archive:
        tracked_by_source[item.source_id] = tracked_by_source.get(item.source_id, 0) + 1
    for fs in feed_statuses:
        fs.tracked_count = tracked_by_source.get(fs.id, 0)

    readme_items = select_balanced_readme_items(
        merged_archive,
        limit=readme_rows,
        max_per_regulator=max_per_regulator,
    )

    rendered_readme_body = render_readme_section(
        readme_items=readme_items,
        total_tracked=len(merged_archive),
        active_feeds=active_feeds,
        total_feeds=total_feeds,
        now_utc=now_utc,
    )
    updated_readme = replace_readme_markers(existing_readme, rendered_readme_body)

    archive_md_content = render_archive_markdown(
        archive_items=merged_archive,
        feed_statuses=feed_statuses,
        now_utc=now_utc,
    )

    save_archive_json(
        json_path=json_path,
        archive_items=merged_archive,
        feed_statuses=feed_statuses,
        readme_count=len(readme_items),
        now_utc=now_utc,
    )
    archive_md_path.parent.mkdir(parents=True, exist_ok=True)
    archive_md_path.write_text(archive_md_content, encoding="utf-8")
    readme_path.write_text(updated_readme, encoding="utf-8")

    print(
        f"✅ Sync complete: active_feeds={active_feeds}/{total_feeds}, "
        f"new_kept={len(new_items)}, total_tracked={len(merged_archive)}, "
        f"readme_rows={len(readme_items)}"
    )
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sync MENA banking IT/AI/technology regulations into README.md and data/."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Path to the repository root containing README.md",
    )
    parser.add_argument(
        "--readme-rows",
        type=int,
        default=DEFAULT_README_ROWS,
        help=f"Maximum rows rendered in README.md (default: {DEFAULT_README_ROWS})",
    )
    parser.add_argument(
        "--max-per-regulator",
        type=int,
        default=DEFAULT_MAX_PER_REGULATOR,
        help=f"Soft cap per regulator in README table (default: {DEFAULT_MAX_PER_REGULATOR})",
    )
    parser.add_argument(
        "--max-archive",
        type=int,
        default=MAX_ARCHIVE_ITEMS,
        help=f"Maximum announcements retained in archive (default: {MAX_ARCHIVE_ITEMS})",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"HTTP timeout per feed in seconds (default: {DEFAULT_TIMEOUT_SECONDS})",
    )
    parser.add_argument(
        "--request-delay",
        type=float,
        default=DEFAULT_REQUEST_DELAY,
        help=f"Seconds to pause between Google News RSS requests (default: {DEFAULT_REQUEST_DELAY})",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    return run_sync(
        repo_root=args.repo_root,
        readme_rows=args.readme_rows,
        max_per_regulator=args.max_per_regulator,
        max_archive=args.max_archive,
        timeout=args.timeout,
        request_delay=args.request_delay,
    )


if __name__ == "__main__":
    sys.exit(main())
