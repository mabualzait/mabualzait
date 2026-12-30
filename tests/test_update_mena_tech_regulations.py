#!/usr/bin/env python3
"""Offline unit tests for scripts/update_mena_tech_regulations.py."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import update_mena_tech_regulations as reg  # noqa: E402


class TestKeywordFilterAndClassification(unittest.TestCase):
    """Verify EN + Arabic IT/AI/tech filtering and non-tech exclusions."""

    def test_keeps_ai_cyber_fintech_cloud_items_en(self) -> None:
        cases = [
            (
                "CBUAE Issues Generative AI Governance and Data Protection Guidelines for Banks",
                {"AI & Data"},
            ),
            (
                "SAMA Releases Updated Cybersecurity and Operational Resilience Framework",
                {"Cyber & Resilience"},
            ),
            (
                "Qatar Central Bank Launches Open Banking Framework and Instant Payment Rails",
                {"Digital Banking & Payments"},
            ),
            (
                "ADGM FSRA Advances Virtual Assets and Stablecoin Regulatory Framework",
                {"FinTech & Virtual Assets"},
            ),
            (
                "CBUAE Develops Sovereign Financial Cloud Services and Outsourcing Standards",
                {"Cloud, Outsourcing & Third-Party"},
            ),
            (
                "CBB Signs MoU to Deploy AI-Powered SupTech and Automated Regulatory Reporting",
                {"AI & Data", "RegTech & SupTech"},
            ),
        ]
        for title, expected_cats in cases:
            with self.subTest(title=title):
                keep, categories, keywords = reg.filter_and_classify(title)
                self.assertTrue(keep, f"Expected to keep: {title}")
                self.assertTrue(1 <= len(categories) <= 2)
                self.assertTrue(
                    expected_cats.intersection(set(categories)),
                    f"Expected overlap with {expected_cats}, got {categories}",
                )
                self.assertTrue(len(keywords) >= 1)

    def test_keeps_arabic_tech_regulations(self) -> None:
        arabic_cases = [
            (
                "البنك المركزي السعودي يصدر إطار حوكمة الذكاء الاصطناعي وحماية البيانات للبنوك",
                "AI & Data",
            ),
            (
                "مصرف الإمارات المركزي يطلق معايير الأمن السيبراني والحوسبة السحابية للقطاع المصرفي",
                "Cyber & Resilience",
            ),
            (
                "البنك المركزي الأردني يعتمد تعليمات التقنية المالية والدفع الإلكتروني والمصرفية المفتوحة",
                "Digital Banking & Payments",
            ),
        ]
        for title, expected_cat in arabic_cases:
            with self.subTest(title=title):
                keep, categories, _ = reg.filter_and_classify(title)
                self.assertTrue(keep, f"Expected to keep Arabic item: {title}")
                self.assertIn(expected_cat, categories)

    def test_drops_monetary_treasury_holiday_and_noise_items(self) -> None:
        dropped_cases = [
            "Central Bank of Egypt Issues EGP 45 Billion in Treasury Bills",
            "SAMA Maintains Repo and Reverse Repo Interest Rates Following Monetary Policy Meeting",
            "Central Bank of Jordan Announces Public Holiday for Eid Al-Fitr",
            "CBUAE Publishes Q3 Balance of Payments and Foreign Exchange Reserves Data",
            "Central Bank of Kuwait Issues Sukuk and Tawarruq Bonds Worth KD 240 Million",
            "البنك المركزي المصري يطرح أذون خزانة بقيمة 50 مليار جنيه",
            "البنك المركزي الأردني يعلن عطلة رسمية للبنوك بمناسبة عيد الفطر",
            "DFSA Imposes Fine on Unauthorised Brokerage Firm for Conduct Breach",
            "CBUAE Issues Gold and Silver Commemorative Coins to Mark the 5th Anniversary of Mohamed bin Zayed University of Artificial Intelligence",
            "ICONA DIGITAL ASSET MANAGEMENT LIMITED",
            "Pages - Eservices",
            "All News",
            "Request Rejected",
        ]
        for title in dropped_cases:
            with self.subTest(title=title):
                keep, categories, _ = reg.filter_and_classify(title)
                self.assertFalse(keep, f"Expected to drop: {title} (got {categories})")
                self.assertEqual(categories, [])

    def test_classification_caps_at_two_categories(self) -> None:
        title = (
            "SAMA Launches AI-Powered SupTech Cloud Platform with Cybersecurity, "
            "Open Banking APIs, and CBDC Sandbox Controls"
        )
        keep, categories, _ = reg.filter_and_classify(title)
        self.assertTrue(keep)
        self.assertEqual(len(categories), 2)


class TestDeduplicationAndBalancedSelection(unittest.TestCase):
    """Verify dedup by (regulator, title) and URL, merge order, and balanced README rows."""

    def _make_item(
        self,
        source_id: str,
        regulator: str,
        title: str,
        link: str,
        published_at: str,
        category: str = "AI & Data",
    ) -> reg.RegulationItem:
        return reg.RegulationItem(
            id=reg.make_item_id(source_id, reg.normalize_title(title), reg.normalize_url(link)),
            source_id=source_id,
            regulator=regulator,
            authority=regulator,
            jurisdiction="UAE",
            title=title,
            link=link,
            source_publisher=regulator,
            published_at=published_at,
            published_date=published_at[:10],
            categories=[category],
            matched_keywords=["AI"],
            summary="",
            fetched_at=published_at,
        )

    def test_deduplicates_by_regulator_title_and_url(self) -> None:
        existing = [
            self._make_item(
                "cbuae",
                "CBUAE",
                "CBUAE Issues AI Governance Framework",
                "https://centralbank.ae/news/ai-framework?utm_source=rss",
                "2026-12-20T10:00:00+00:00",
            ),
            self._make_item(
                "sama",
                "SAMA",
                "SAMA Releases Cloud Computing Rules",
                "https://sama.gov.sa/news/cloud-rules/",
                "2026-12-18T10:00:00+00:00",
                category="Cloud, Outsourcing & Third-Party",
            ),
        ]
        incoming = [
            # Same regulator + normalized title (punctuation difference), different URL
            self._make_item(
                "cbuae",
                "CBUAE",
                "CBUAE Issues AI Governance Framework!",
                "https://centralbank.ae/news/ai-framework-copy",
                "2026-12-20T12:00:00+00:00",
            ),
            # Same normalized URL (trailing slash + utm param stripped), different title
            self._make_item(
                "sama",
                "SAMA",
                "Saudi Central Bank Updates Cloud Computing Rules",
                "https://sama.gov.sa/news/cloud-rules?utm_medium=social",
                "2026-12-18T11:00:00+00:00",
                category="Cloud, Outsourcing & Third-Party",
            ),
            # Distinct new item
            self._make_item(
                "dfsa",
                "DFSA",
                "DFSA Publishes Cyber Resilience Consultation Paper",
                "https://dfsa.ae/news/cyber-resilience",
                "2026-12-25T09:00:00+00:00",
                category="Cyber & Resilience",
            ),
        ]

        merged = reg.deduplicate_and_merge(existing, incoming, max_items=200)
        self.assertEqual(len(merged), 3)
        self.assertEqual(merged[0].regulator, "DFSA")
        self.assertEqual(merged[1].regulator, "CBUAE")
        self.assertEqual(merged[2].regulator, "SAMA")

    def test_balanced_selection_max_two_per_regulator(self) -> None:
        items = [
            self._make_item("cbuae", "CBUAE", f"CBUAE AI Rule {i}", f"https://cbuae.ae/{i}", f"2026-12-{29 - i:02d}T10:00:00+00:00")
            for i in range(5)
        ] + [
            self._make_item("sama", "SAMA", f"SAMA Cyber Rule {i}", f"https://sama.gov.sa/{i}", f"2026-12-{20 - i:02d}T10:00:00+00:00")
            for i in range(4)
        ] + [
            self._make_item("dfsa", "DFSA", f"DFSA FinTech Rule {i}", f"https://dfsa.ae/{i}", f"2026-12-{15 - i:02d}T10:00:00+00:00")
            for i in range(3)
        ]

        selected = reg.select_balanced_readme_items(items, limit=6, max_per_regulator=2)
        self.assertEqual(len(selected), 6)
        counts: dict[str, int] = {}
        for item in selected:
            counts[item.source_id] = counts.get(item.source_id, 0) + 1
        self.assertEqual(counts, {"cbuae": 2, "sama": 2, "dfsa": 2})


class TestReadmeRenderingAndEscaping(unittest.TestCase):
    """Verify marker replacement preserves surrounding text and escapes Markdown tables."""

    def test_replace_readme_markers_preserves_surrounding_content(self) -> None:
        original = (
            "# Profile Header\n"
            "<!-- DEVTO-POST-LIST:START -->\n- Post 1\n<!-- DEVTO-POST-LIST:END -->\n"
            "## 🏦 MENA Banking Technology & AI Regulation Pulse\n"
            "<!-- MENA_TECH_REGULATIONS:START -->\nold stuff\n<!-- MENA_TECH_REGULATIONS:END -->\n"
            "## 🥇 Honors & Global Recognition\n"
        )
        updated = reg.replace_readme_markers(original, "NEW TABLE CONTENT")
        self.assertIn("<!-- DEVTO-POST-LIST:START -->\n- Post 1\n<!-- DEVTO-POST-LIST:END -->", updated)
        self.assertIn("## 🥇 Honors & Global Recognition", updated)
        self.assertIn("<!-- MENA_TECH_REGULATIONS:START -->\nNEW TABLE CONTENT\n<!-- MENA_TECH_REGULATIONS:END -->", updated)
        self.assertNotIn("old stuff", updated)

    def test_replace_readme_markers_fails_loudly_when_missing(self) -> None:
        with self.assertRaises(ValueError):
            reg.replace_readme_markers("# No markers here", "content")

    def test_table_and_link_escaping_and_truncation(self) -> None:
        item = reg.RegulationItem(
            id="abc123",
            source_id="cbk",
            regulator="CBK",
            authority="Central Bank of Kuwait",
            jurisdiction="Kuwait",
            title="02.02.26 | Press Release | CBK Issues [Draft] Open Banking & AI Governance Framework for Supervised Banks in Kuwait\nExtra line",
            link="https://cbk.gov.kw/news/open banking (2026)",
            source_publisher="CBK",
            published_at="2026-12-28T08:00:00+00:00",
            published_date="2026-12-28",
            categories=["AI & Data", "Digital Banking & Payments"],
            matched_keywords=["AI", "open banking"],
        )
        now_utc = datetime(2026, 12, 30, 5, 30, tzinfo=timezone.utc)
        rendered = reg.render_readme_section(
            readme_items=[item],
            total_tracked=1,
            active_feeds=10,
            total_feeds=10,
            now_utc=now_utc,
        )
        self.assertIn("2026-12-30 05:30 UTC", rendered)
        self.assertIn("2026-12-30 09:30 Asia/Dubai", rendered)
        self.assertIn("`10/10`", rendered)
        self.assertIn("data/MENA_TECH_REGULATIONS.md", rendered)
        self.assertIn("data/mena_tech_regulations.json", rendered)
        self.assertIn("https://github.com/mabualzait/CIRA", rendered)

        table_row = [line for line in rendered.splitlines() if line.startswith("| 2026-12-28")][0]
        # Unescaped pipes must be exactly 6 (5 columns -> 6 outer/inner separators)
        unescaped_pipes = len(reg.re.findall(r"(?<!\\)\|", table_row))
        self.assertEqual(unescaped_pipes, 6, f"Broken table row: {table_row}")
        self.assertIn("\\[Draft\\]", table_row)
        self.assertIn("...", table_row)
        self.assertIn("%20", table_row)
        self.assertIn("%29", table_row)

    def test_zero_items_renders_honest_message(self) -> None:
        now_utc = datetime(2026, 12, 30, 5, 30, tzinfo=timezone.utc)
        rendered = reg.render_readme_section(
            readme_items=[],
            total_tracked=0,
            active_feeds=10,
            total_feeds=10,
            now_utc=now_utc,
        )
        self.assertIn("No matching", rendered)
        self.assertIn("https://github.com/mabualzait/CIRA", rendered)


if __name__ == "__main__":
    unittest.main()
