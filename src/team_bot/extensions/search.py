"""Finds open-source skills for a need described in natural language.

The skills.sh directory (the index behind ``npx skills find``) only matches
keywords, so a Chinese or long description is first turned into a few
English keyword queries by the 后台助手. Results only point at GitHub
folders; importing one still goes through the previewed GitHub import.
"""

import json
import logging
import re
from dataclasses import asdict, dataclass

import httpx

from team_bot.harness.oneshot import OneShotError, complete

log = logging.getLogger(__name__)

SEARCH_URL = "https://skills.sh/api/search"
PER_QUERY = 10
MAX_RESULTS = 15
MAX_QUERIES = 3
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SKILL_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

_KEYWORDS_PROMPT = """用户想找一个现成的开源 Agent Skill。
把下面的需求转换成 1 到 {n} 个英文搜索关键词组，每组 1 到 3 个词，
用于在 skills.sh 目录里按名称搜索（例如 "pdf"、"pr review"、"react performance"）。
只输出 JSON 数组，例如 ["pdf", "pdf form"]，不要解释，不要调用任何工具。
需求：{text}"""


class SearchError(Exception):
    """skills.sh could not be searched; the message is shown to the user."""


@dataclass
class SkillHit:
    """A skill listed on skills.sh.

    Attributes:
        source: GitHub ``owner/repo``.
        skill: Skill id within the repo.
        name: Display name.
        installs: Install count reported by skills.sh.
    """

    source: str
    skill: str
    name: str
    installs: int

    @property
    def ref(self) -> str:
        """The ``owner/repo@skill`` reference the importer accepts."""
        return f"{self.source}@{self.skill}"

    def to_dict(self) -> dict:
        """JSON form, with the import reference and web links."""
        return {
            **asdict(self),
            "ref": self.ref,
            "page_url": f"https://skills.sh/{self.source}/{self.skill}",
            "repo_url": f"https://github.com/{self.source}",
        }


async def search_skills_sh(query: str) -> list[SkillHit]:
    """Queries the skills.sh directory.

    Raises:
        SearchError: The request failed or returned something unexpected.
    """
    try:
        async with httpx.AsyncClient(timeout=15, headers={"User-Agent": "team-bot"}) as client:
            resp = await client.get(SEARCH_URL, params={"q": query, "limit": PER_QUERY})
        resp.raise_for_status()
        items = resp.json().get("skills", [])
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        raise SearchError(f"skills.sh 搜索失败：{exc}") from exc
    hits = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        source, skill = str(item.get("source") or ""), str(item.get("skillId") or "")
        if not _REPO_RE.match(source) or not _SKILL_RE.match(skill):
            continue
        installs = item.get("installs")
        hits.append(
            SkillHit(
                source=source,
                skill=skill,
                name=str(item.get("name") or skill)[:120],
                installs=installs if isinstance(installs, int) else 0,
            )
        )
    return hits


def _plain(text: str) -> bool:
    """Whether ``text`` already reads as a short English keyword query."""
    return text.isascii() and len(text.split()) <= 4


async def keyword_queries(state, text: str) -> list[str]:
    """Turns a description into skills.sh queries.

    Short English text is used as is. Otherwise the 后台助手 proposes
    queries; if it is unavailable the text itself is searched.
    """
    text = " ".join(text.split())
    if _plain(text):
        return [text]
    try:
        reply = await complete(state, _KEYWORDS_PROMPT.format(n=MAX_QUERIES, text=text))
    except OneShotError as exc:
        log.info("skill search keywords unavailable: %s", exc)
        return [text[:100]]
    match = re.search(r"\[.*\]", reply, re.S)
    try:
        data = json.loads(match.group(0)) if match else []
    except ValueError:
        data = []
    queries = []
    for q in data if isinstance(data, list) else []:
        q = " ".join(str(q).split())[:60]
        if q and q.lower() not in (x.lower() for x in queries):
            queries.append(q)
    return queries[:MAX_QUERIES] or [text[:100]]


async def find_skills(state, text: str, searcher=search_skills_sh) -> tuple[list[str], list[dict]]:
    """Searches skills.sh for ``text``.

    Returns:
        ``(queries, hits)``: the keyword queries used and the merged hits,
        most installed first.

    Raises:
        SearchError: Every query failed.
    """
    queries = await keyword_queries(state, text)
    merged: dict[str, SkillHit] = {}
    errors = []
    for q in queries:
        try:
            hits = await searcher(q)
        except SearchError as exc:
            errors.append(str(exc))
            continue
        for hit in hits:
            merged.setdefault(hit.ref, hit)
    if errors and len(errors) == len(queries):
        raise SearchError(errors[0])
    ranked = sorted(merged.values(), key=lambda h: h.installs, reverse=True)
    return queries, [h.to_dict() for h in ranked[:MAX_RESULTS]]
