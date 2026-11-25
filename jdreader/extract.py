"""页面探测、字段抽取与 Markdown 渲染。"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from typing import Any, Iterable

from . import selectors

_SELECTOR_MAP = {
    "detail": selectors.JOB_DETAIL,
    "title": list(selectors.JOB_TITLE),
    "salary": list(selectors.JOB_SALARY),
    "city": list(selectors.JOB_CITY),
    "experience": list(selectors.JOB_EXPERIENCE),
    "education": list(selectors.JOB_EDUCATION),
    "keywords": selectors.JOB_KEYWORDS,
    "welfare": selectors.JOB_WELFARE,
    "companyBlock": selectors.JOB_COMPANY_BLOCK,
    "bossBlock": selectors.JOB_BOSS_BLOCK,
    "address": list(selectors.JOB_ADDRESS),
}

_SELECTORS_JS = json.dumps(_SELECTOR_MAP, ensure_ascii=False)

PROBE_JS = r"""
(() => {
    const SEL = __SEL__;
    const jd = document.querySelector(SEL.detail);
    return JSON.stringify({ hasJd: !!jd, href: location.href, state: document.readyState });
})()
""".replace("__SEL__", _SELECTORS_JS)

EXTRACT_JS = r"""
(() => {
    const SEL = __SEL__;
    // 选择器按顺序尝试，跳过空文本，命中第一个有内容的。
    const pick = (sels) => {
        for (const sel of sels) {
            const el = document.querySelector(sel);
            const text = el?.textContent?.trim() || '';
            if (text) return text;
        }
        return '';
    };
    // BOSS 会在文本中间插入随机 class 的 span 做反爬，去掉噪声词。
    const NOISE = /BOSS直聘|直聘|boss|来自|看准网?|kanzhun/gi;
    const clean = (s) => String(s || '').replace(NOISE, '').replace(/\s+/g, ' ').trim();
    const pickAllText = (sel) => Array.from(document.querySelectorAll(sel))
        .map((el) => clean(el.textContent)).filter(Boolean);
    const blockText = (sel) => document.querySelector(sel)?.innerText || '';
    const info = {};
    info.title = pick(SEL.title);
    info.salary = pick(SEL.salary);
    info.city = pick(SEL.city);
    info.experience = pick(SEL.experience);
    info.education = pick(SEL.education);
    info.labels = pickAllText(SEL.keywords);
    info.welfare = pickAllText(SEL.welfare);
    info.siderCompany = blockText(SEL.companyBlock);
    info.bossInfo = blockText(SEL.bossBlock);
    info.address = pick(SEL.address);
    info.jd = document.querySelector(SEL.detail)?.innerText?.trim() || '';
    info.url = location.href;
    info.diagnostics = (document.body?.innerText || '').slice(0, 3000);
    return JSON.stringify(info);
})()
""".replace("__SEL__", _SELECTORS_JS)

STAGE_RE = re.compile(r"轮|未融资|不需要融资|已上市|融资")
SIZE_RE = re.compile(r"(\d+\s*[-~—]\s*\d+\s*人|\d+\s*人以上|少于\s*\d+\s*人|\d+\s*人以下)")
ACTIVE_RE = re.compile(r"活跃|在线|刚刚|今日|本周|本月|\d+\s*天[内前]|\d+\s*小时[内前]|\d+\s*分钟前")
HR_TITLE_RE = re.compile(r"招聘者|HR|人事|经理|总监|主管|猎头|老板|创始人|CEO", re.IGNORECASE)
_COMPAT_RANGES = ((0x2E80, 0x2FDF), (0xF900, 0xFAFF))


def normalize_cjk(text: str) -> str:
    """把康熙部首等兼容字符还原成正常汉字（BOSS 的字形混淆）。"""
    chars = []
    for char in str(text or ""):
        code = ord(char)
        if any(start <= code <= end for start, end in _COMPAT_RANGES):
            chars.append(unicodedata.normalize("NFKC", char))
        else:
            chars.append(char)
    return "".join(chars)


def dedupe(items: Iterable[str]) -> list[str]:
    seen: list[str] = []
    for item in items:
        value = str(item or "").strip()
        if value and value not in seen:
            seen.append(value)
    return seen


def parse_company_block(text: str) -> dict[str, str]:
    lines = [line.strip() for line in str(text or "").split("\n") if line.strip()]
    lines = [line for line in lines if line not in {"公司基本信息", "查看全部职位", "公司介绍"}]
    result = {"company": "", "stage": "", "size": "", "industry": ""}
    for line in lines:
        if not result["company"] and not STAGE_RE.search(line) and not SIZE_RE.search(line):
            result["company"] = line
        elif not result["stage"] and STAGE_RE.search(line):
            result["stage"] = line
        elif not result["size"] and SIZE_RE.search(line):
            result["size"] = line
        elif not result["industry"]:
            result["industry"] = line
    return result


def parse_hr_block(text: str) -> dict[str, str]:
    lines = [line.strip() for line in str(text or "").split("\n") if line.strip() and line.strip() != "·"]
    result = {"hr_name": "", "hr_title": "", "hr_active": ""}
    for line in lines:
        if not result["hr_name"] and not ACTIVE_RE.search(line) and not HR_TITLE_RE.search(line):
            result["hr_name"] = line
        elif not result["hr_active"] and ACTIVE_RE.search(line):
            result["hr_active"] = line
        elif not result["hr_title"] and HR_TITLE_RE.search(line):
            result["hr_title"] = line
    return result


def build_job(data: dict[str, Any], url: str) -> dict[str, Any]:
    company = parse_company_block(str(data.get("siderCompany") or ""))
    hr = parse_hr_block(str(data.get("bossInfo") or ""))
    final_url = str(data.get("url") or url)
    match = re.search(r"/job_detail/([^.]+)\.html", final_url)
    return {
        "job_id": match.group(1) if match else "",
        "title": normalize_cjk(str(data.get("title") or "")).strip(),
        "salary": normalize_cjk(str(data.get("salary") or "")).strip(),
        "city": normalize_cjk(str(data.get("city") or "")).strip(),
        "experience": normalize_cjk(str(data.get("experience") or "")).strip(),
        "education": normalize_cjk(str(data.get("education") or "")).strip(),
        "company": normalize_cjk(company["company"]).strip(),
        "company_stage": normalize_cjk(company["stage"]).strip(),
        "company_size": normalize_cjk(company["size"]).strip(),
        "company_industry": normalize_cjk(company["industry"]).strip(),
        "hr_name": normalize_cjk(hr["hr_name"]).strip(),
        "hr_title": normalize_cjk(hr["hr_title"]).strip(),
        "hr_active": normalize_cjk(hr["hr_active"]).strip(),
        "address": normalize_cjk(str(data.get("address") or "")).strip(),
        "labels": dedupe(normalize_cjk(item) for item in data.get("labels") or []),
        "welfare": dedupe(normalize_cjk(item) for item in data.get("welfare") or []),
        "jd": normalize_cjk(str(data.get("jd") or "")).strip(),
        "url": final_url,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def to_markdown(job: dict[str, Any]) -> str:
    lines = [f"# {job.get('title') or '未知岗位'}", ""]
    hr_name = job.get("hr_name") or ""
    hr_extra = " · ".join(x for x in (job.get("hr_title"), job.get("hr_active")) if x)
    hr_text = f"{hr_name}（{hr_extra}）" if hr_name and hr_extra else (hr_name or hr_extra)
    rows = [
        ("薪资", job.get("salary")),
        ("城市", job.get("city")),
        ("经验", job.get("experience")),
        ("学历", job.get("education")),
        ("公司", job.get("company")),
        ("融资阶段", job.get("company_stage")),
        ("公司规模", job.get("company_size")),
        ("行业", job.get("company_industry")),
        ("招聘者", hr_text),
        ("工作地址", job.get("address")),
        ("关键词", "、".join(job.get("labels") or [])),
        ("福利", "、".join(job.get("welfare") or [])),
        ("链接", job.get("url")),
        ("抓取时间", job.get("fetched_at")),
    ]
    lines += [f"- **{name}**：{value}" for name, value in rows if value]
    lines += ["", "## 职位描述", "", job.get("jd") or "", ""]
    return "\n".join(lines)


def parse_probe(raw: Any) -> dict[str, Any]:
    try:
        return json.loads(raw) if isinstance(raw, str) else {}
    except json.JSONDecodeError:
        return {}
