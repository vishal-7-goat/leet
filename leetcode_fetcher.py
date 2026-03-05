from __future__ import annotations

import time
import logging
import requests
from dataclasses import dataclass, field
from typing import Optional
from urllib.robotparser import RobotFileParser

logger = logging.getLogger(__name__)

GRAPHQL_URL = "https://leetcode.com/graphql"

HEADERS = {
    "Content-Type": "application/json",
    "Referer": "https://leetcode.com",
    "User-Agent": "LeetCode-Agent/1.0 (private, non-commercial automation)",
}


@dataclass
class ProblemMeta:
    problem_id: int
    title: str
    title_slug: str
    difficulty: str
    is_paid_only: bool
    tags: list = field(default_factory=list)
    url: str = ""


@dataclass
class ProblemDetail:
    meta: ProblemMeta
    description: str
    constraints: str
    sample_inputs: list = field(default_factory=list)
    sample_outputs: list = field(default_factory=list)
    code_stub: str = ""
    raw_html: str = ""


def _check_robots_allowed(url: str) -> bool:
    rp = RobotFileParser()
    rp.set_url("https://leetcode.com/robots.txt")
    try:
        rp.read()
        return rp.can_fetch("*", url)
    except Exception:
        logger.warning("Could not read robots.txt; proceeding cautiously.")
        return True


class LeetCodeFetcher:

    def __init__(
        self,
        session_cookie: str = "",
        rate_limit_delay: float = 2.0,
        max_retries: int = 3,
        backoff_factor: float = 2.0,
        timeout: int = 30,
        skip_premium: bool = True,
    ):
        self.session_cookie = session_cookie
        self.rate_limit_delay = rate_limit_delay
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor
        self.timeout = timeout
        self.skip_premium = skip_premium
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        if session_cookie:
            self.session.cookies.set("LEETCODE_SESSION", session_cookie)

    def _post_graphql(self, query: str, variables: dict) -> dict:
        payload = {"query": query, "variables": variables}
        delay = self.rate_limit_delay

        for attempt in range(1, self.max_retries + 1):
            try:
                time.sleep(delay)
                resp = self.session.post(
                    GRAPHQL_URL, json=payload, timeout=self.timeout
                )
                resp.raise_for_status()
                return resp.json()
            except requests.HTTPError as e:
                if resp.status_code == 429:
                    logger.warning(
                        "Rate limited (429). Attempt %d/%d - backing off %.1fs",
                        attempt, self.max_retries, delay,
                    )
                    delay *= self.backoff_factor
                elif resp.status_code in (403, 401):
                    logger.error("Access denied (%d). Check session cookie.", resp.status_code)
                    raise
                else:
                    logger.error("HTTP error %s on attempt %d", e, attempt)
            except requests.RequestException as e:
                logger.error("Request error on attempt %d: %s", attempt, e)
                delay *= self.backoff_factor

        raise RuntimeError(f"GraphQL query failed after {self.max_retries} attempts.")

    def fetch_solved_problem_slugs(self, username: str) -> list:
        query = """
        query userSolvedProblems($username: String!) {
          matchedUser(username: $username) {
            submitStats {
              acSubmissionNum {
                difficulty
                count
              }
            }
          }
        }
        """
        data = self._post_graphql(query, {"username": username})
        matched = data.get("data", {}).get("matchedUser")
        if not matched:
            raise ValueError(f"User '{username}' not found or profile is private.")
        logger.info("Solved counts: %s", matched["submitStats"]["acSubmissionNum"])
        if not self.session_cookie:
            logger.warning(
                "No session cookie - cannot retrieve individual slugs. "
                "Falling back to full problem list."
            )
            return []
        return self._fetch_accepted_slugs_with_session(username)

    def _fetch_accepted_slugs_with_session(self, username: str) -> list:
        query = """
        query recentAcSubmissions($username: String!, $limit: Int!) {
          recentAcSubmissionList(username: $username, limit: $limit) {
            titleSlug
          }
        }
        """
        data = self._post_graphql(query, {"username": username, "limit": 20})
        submissions = data.get("data", {}).get("recentAcSubmissionList") or []
        all_slugs = list({s["titleSlug"] for s in submissions})
        logger.info("Fetched %d accepted slugs.", len(all_slugs))
        return all_slugs

    def fetch_all_problems(self) -> list:
        query = """
        query problemsetQuestionList($categorySlug: String, $limit: Int, $skip: Int, $filters: QuestionListFilterInput) {
          problemsetQuestionList: questionList(
            categorySlug: $categorySlug
            limit: $limit
            skip: $skip
            filters: $filters
          ) {
            total: totalNum
            questions: data {
              questionFrontendId
              title
              titleSlug
              difficulty
              isPaidOnly
              topicTags { name }
            }
          }
        }
        """
        all_problems = []
        skip = 0
        limit = 100

        while True:
            variables = {
                "categorySlug": "",
                "skip": skip,
                "limit": limit,
                "filters": {},
            }
            data = self._post_graphql(query, variables)
            ql = data.get("data", {}).get("problemsetQuestionList") or {}
            questions = ql.get("questions") or []
            total = ql.get("total", 0)

            for q in questions:
                if self.skip_premium and q["isPaidOnly"]:
                    logger.debug("Skipping premium: %s", q["titleSlug"])
                    continue
                all_problems.append(
                    ProblemMeta(
                        problem_id=int(q["questionFrontendId"]),
                        title=q["title"],
                        title_slug=q["titleSlug"],
                        difficulty=q["difficulty"],
                        is_paid_only=q["isPaidOnly"],
                        tags=[t["name"] for t in q.get("topicTags") or []],
                        url=f"https://leetcode.com/problems/{q['titleSlug']}/",
                    )
                )

            skip += limit
            logger.info("Fetched %d / %d problems...", min(skip, total), total)
            if skip >= total:
                break

        logger.info("Total problems fetched: %d", len(all_problems))
        return all_problems

    def fetch_problem_detail(self, title_slug: str) -> Optional[ProblemDetail]:
        query = """
        query questionDetail($titleSlug: String!) {
          question(titleSlug: $titleSlug) {
            questionFrontendId
            title
            titleSlug
            difficulty
            isPaidOnly
            content
            topicTags { name }
            codeSnippets {
              lang
              langSlug
              code
            }
            exampleTestcaseList
            metaData
          }
        }
        """
        data = self._post_graphql(query, {"titleSlug": title_slug})
        q = data.get("data", {}).get("question")

        if not q:
            logger.warning("Problem '%s' returned no data.", title_slug)
            return None

        if q.get("isPaidOnly") and not self.session_cookie:
            logger.warning("Skipping premium problem: %s", title_slug)
            return None

        code_stub = ""
        for snippet in q.get("codeSnippets") or []:
            if snippet["langSlug"] == "python3":
                code_stub = snippet["code"]
                break

        from fetcher.parser import extract_samples_from_html, extract_constraints_from_html
        raw_html = q.get("content") or ""
        samples_in, samples_out = extract_samples_from_html(raw_html)
        constraints = extract_constraints_from_html(raw_html)

        meta = ProblemMeta(
            problem_id=int(q["questionFrontendId"]),
            title=q["title"],
            title_slug=q["titleSlug"],
            difficulty=q["difficulty"],
            is_paid_only=q["isPaidOnly"],
            tags=[t["name"] for t in q.get("topicTags") or []],
            url=f"https://leetcode.com/problems/{q['titleSlug']}/",
        )

        return ProblemDetail(
            meta=meta,
            description=raw_html,
            constraints=constraints,
            sample_inputs=samples_in,
            sample_outputs=samples_out,
            code_stub=code_stub,
            raw_html=raw_html,
        )

    def fetch_discuss_hints(self, title_slug: str, limit: int = 3) -> list:
        query = """
        query discussPosts($questionSlug: String!, $first: Int!) {
          questionTopicsList(
            questionSlug: $questionSlug
            first: $first
            orderBy: most_votes
            query: ""
          ) {
            edges {
              node {
                title
                post { content }
              }
            }
          }
        }
        """
        try:
            data = self._post_graphql(query, {"questionSlug": title_slug, "first": limit})
            topics = data.get("data", {}).get("questionTopicsList") or {}
            edges = topics.get("edges") or []
            hints = []
            for edge in edges:
                node = edge.get("node") or {}
                title = node.get("title", "")
                post = node.get("post") or {}
                content = post.get("content", "")[:300]
                if title:
                    hints.append(f"[{title}] {content}...")
            logger.info("Fetched %d Discuss hints for '%s'.", len(hints), title_slug)
            return hints
        except Exception as e:
            logger.warning("Discuss hints unavailable for '%s': %s", title_slug, e)
            return []