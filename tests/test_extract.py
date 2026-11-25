"""岗位页字段抽取的单元测试（不依赖浏览器）。"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jdreader import selectors  # noqa: E402
from jdreader.extract import (  # noqa: E402
    build_job,
    dedupe,
    normalize_cjk,
    parse_company_block,
    parse_hr_block,
    parse_probe,
    to_markdown,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
URL = "https://www.zhipin.com/job_detail/abc123def.html?lid=1"


def load_raw() -> dict:
    return json.loads((FIXTURES / "job_raw.json").read_text(encoding="utf-8"))


class NormalizeTest(unittest.TestCase):
    def test_kangxi_radical_restored(self) -> None:
        self.assertEqual(normalize_cjk("\u2f08"), "人")
        self.assertEqual(normalize_cjk("正常文本"), "正常文本")

    def test_dedupe_keeps_order(self) -> None:
        self.assertEqual(dedupe(["React", " React ", "", "TypeScript", "React"]),
                         ["React", "TypeScript"])


class BlockParseTest(unittest.TestCase):
    def test_company_block(self) -> None:
        result = parse_company_block("某某科技有限公司\nB轮\n500-999人\n互联网\n公司基本信息")
        self.assertEqual(result, {
            "company": "某某科技有限公司",
            "stage": "B轮",
            "size": "500-999人",
            "industry": "互联网",
        })

    def test_hr_block(self) -> None:
        result = parse_hr_block("张女士\n·\nHRBP\n今日活跃")
        self.assertEqual(result, {
            "hr_name": "张女士",
            "hr_title": "HRBP",
            "hr_active": "今日活跃",
        })

    def test_company_block_without_extra_fields(self) -> None:
        result = parse_company_block("只有公司名")
        self.assertEqual(result["company"], "只有公司名")
        self.assertEqual(result["stage"], "")


class BuildJobTest(unittest.TestCase):
    def test_fields_from_fixture(self) -> None:
        job = build_job(load_raw(), URL)
        self.assertEqual(job["job_id"], "abc123def")
        self.assertEqual(job["title"], "高级前端工程师")
        self.assertEqual(job["salary"], "25-40K·14薪")
        self.assertEqual(job["city"], "北京·朝阳区")
        self.assertEqual(job["experience"], "3-5年")
        self.assertEqual(job["education"], "本科")
        self.assertEqual(job["company"], "某某科技有限公司")
        self.assertEqual(job["company_stage"], "B轮")
        self.assertEqual(job["company_size"], "500-999人")
        self.assertEqual(job["company_industry"], "互联网")
        self.assertEqual(job["hr_name"], "张女士")
        self.assertEqual(job["hr_title"], "HRBP")
        self.assertEqual(job["hr_active"], "今日活跃")
        self.assertEqual(job["address"], "北京市朝阳区望京 SOHO T1")
        self.assertEqual(job["labels"], ["React", "TypeScript", "性能优化"])
        self.assertEqual(job["welfare"], ["五险一金", "年终奖", "弹性工作"])
        self.assertIn("任职要求", job["jd"])
        self.assertTrue(re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", job["fetched_at"]))

    def test_unknown_job_id_falls_back_to_empty(self) -> None:
        job = build_job({"url": "https://www.zhipin.com/web/geek/chat"}, URL)
        self.assertEqual(job["job_id"], "")
        self.assertEqual(job["title"], "")


class MarkdownTest(unittest.TestCase):
    def test_full_markdown(self) -> None:
        markdown = to_markdown(build_job(load_raw(), URL))
        self.assertTrue(markdown.startswith("# 高级前端工程师"))
        self.assertIn("- **薪资**：25-40K·14薪", markdown)
        self.assertIn("- **招聘者**：张女士（HRBP · 今日活跃）", markdown)
        self.assertIn("## 职位描述", markdown)
        self.assertIn("任职要求", markdown)

    def test_empty_fields_are_hidden(self) -> None:
        markdown = to_markdown({"title": "只有标题"})
        self.assertNotIn("**城市**", markdown)
        self.assertNotIn("null", markdown)


class ProbeTest(unittest.TestCase):
    def test_valid_and_invalid(self) -> None:
        self.assertEqual(parse_probe('{"hasJd": true}'), {"hasJd": True})
        self.assertEqual(parse_probe("not json"), {})
        self.assertEqual(parse_probe(None), {})


class FixtureSelectorTest(unittest.TestCase):
    """fixture 里的 DOM 必须仍然包含集中管理的选择器标记。"""

    def test_html_contains_selector_markers(self) -> None:
        html = (FIXTURES / "job_page.html").read_text(encoding="utf-8")
        for name in (
            "job-sec-text",
            "info-primary",
            "salary",
            "text-city",
            "text-experiece",
            "text-degree",
            "job-keyword-list",
            "job-tags",
            "sider-company",
            "job-boss-info",
            "location-address",
        ):
            self.assertIn(name, html)
        self.assertEqual(selectors.JOB_DETAIL, ".job-sec-text")
        self.assertIn("React", html)


if __name__ == "__main__":
    unittest.main()
