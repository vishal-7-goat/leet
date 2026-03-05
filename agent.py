from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


class LeetCodeAgent:

    def __init__(self, config):
        from fetcher.leetcode_fetcher import LeetCodeFetcher
        from fetcher.parser import extract_plain_description
        from solver.llm_solver import LLMSolver
        from runner.test_runner import TestRunner
        from storage.csv_storage import CSVStorage

        self.config = config
        self.fetcher = LeetCodeFetcher(
            session_cookie=config.LEETCODE_SESSION_COOKIE,
            rate_limit_delay=config.RATE_LIMIT_DELAY_SECONDS,
            max_retries=config.MAX_RETRIES,
            backoff_factor=config.BACKOFF_FACTOR,
            timeout=config.REQUEST_TIMEOUT,
            skip_premium=config.SKIP_PREMIUM,
        )
        self.solver = LLMSolver(
            model=config.GEMINI_MODEL,
            max_tokens=config.LLM_MAX_TOKENS,
            max_attempts=config.MAX_ATTEMPTS,
        )
        self.runner = TestRunner(
            cpu_limit_sec=config.SANDBOX_CPU_LIMIT_SECONDS,
            memory_limit_mb=config.SANDBOX_MEMORY_LIMIT_MB,
        )
        self.storage = CSVStorage(
            csv_path=config.CSV_FILE,
            solutions_dir=config.SOLUTIONS_DIR,
        )
        self.extract_plain = extract_plain_description

    def _extract_username(self, profile_url: str) -> str:
        return profile_url.rstrip("/").split("/")[-1]

    def run_on_problem(self, title_slug: str) -> dict:
        logger.info("=== Processing: %s ===", title_slug)

        detail = self.fetcher.fetch_problem_detail(title_slug)
        if not detail:
            logger.warning("Could not fetch '%s'. Skipping.", title_slug)
            return {"status": "skipped", "slug": title_slug, "notes": "fetch_failed"}

        meta = detail.meta
        description_text = self.extract_plain(detail.raw_html)

        if meta.is_paid_only:
            logger.info("Skipping premium problem: %s", title_slug)
            return {"status": "skipped", "slug": title_slug, "notes": "premium"}

        hints = []
        if self.config.ALLOW_DISCUSS_HINTS:
            hints = self.fetcher.fetch_discuss_hints(title_slug, limit=3)

        if self.config.INTERACTIVE_MODE_FOR_HARD and meta.difficulty == "Hard":
            print(f"\n[INTERACTIVE] Hard problem: {meta.title}")
            confirm = input("Proceed with solving? (y/n): ").strip().lower()
            if confirm != "y":
                return {"status": "skipped", "slug": title_slug, "notes": "user_skipped"}

        solver_output = None
        run_result = None
        last_error = ""
        attempt = 0

        for attempt in range(1, self.config.MAX_ATTEMPTS + 1):
            solver_output = self.solver.solve(
                problem_id=meta.problem_id,
                title=meta.title,
                difficulty=meta.difficulty,
                description_text=description_text,
                constraints=detail.constraints,
                sample_inputs=detail.sample_inputs,
                sample_outputs=detail.sample_outputs,
                code_stub=detail.code_stub,
                hints=hints,
                attempt_number=attempt,
                previous_error=last_error,
            )

            if not solver_output or not solver_output.code:
                last_error = "LLM returned empty code."
                continue

            ok, syntax_err = self.runner.syntax_check(solver_output.code)
            if not ok:
                last_error = syntax_err
                logger.warning("Syntax error (attempt %d): %s", attempt, syntax_err)
                continue

            run_result = self.runner.run_unit_tests(
                solver_output.code, solver_output.unit_tests
            )

            if run_result.all_passed:
                logger.info("All tests passed on attempt %d!", attempt)
                break
            else:
                last_error = run_result.stderr or run_result.error or "Tests failed."
                logger.warning("Tests failed (attempt %d): %s", attempt, last_error[:200])
                time.sleep(60)

        if solver_output and run_result and run_result.all_passed:
            status = "solved"
        elif solver_output:
            status = "attempted"
        else:
            status = "failed"

        code = solver_output.code if solver_output else ""
        approach = solver_output.approach_summary if solver_output else ""
        time_c = solver_output.time_complexity if solver_output else "Unknown"
        space_c = solver_output.space_complexity if solver_output else "Unknown"
        runtime_ms = run_result.runtime_ms if run_result else 0.0

        code_path = self.storage.save_solution(
            problem_id=meta.problem_id,
            title=meta.title,
            difficulty=meta.difficulty,
            status=status,
            code=code,
            approach=approach,
            time_complexity=time_c,
            space_complexity=space_c,
            runtime_ms=runtime_ms,
            memory_mb=0.0,
            attempts=attempt,
            notes=last_error[:200] if status != "solved" else "",
        )

        artifact = {
            "problem_id": meta.problem_id,
            "title": meta.title,
            "difficulty": meta.difficulty,
            "url": meta.url,
            "status": status,
            "approach": approach,
            "time_complexity": time_c,
            "space_complexity": space_c,
            "code_path": str(code_path),
            "unit_tests": solver_output.unit_tests if solver_output else [],
            "test_results": [
                {"label": r.label, "passed": r.passed, "error": r.error}
                for r in (run_result.test_results if run_result else [])
            ],
            "runtime_ms": runtime_ms,
            "attempts": attempt,
            "timestamp": datetime.utcnow().isoformat(),
            "hints_used": hints,
        }

        # Save prompt for reproducibility
        if solver_output:
            prompt_path = self.config.SOLUTIONS_DIR / f"{meta.problem_id:04d}_prompt.txt"
            with open(prompt_path, "w", encoding="utf-8") as f:
                f.write(solver_output.prompt_used)

        json_path = self.config.SOLUTIONS_DIR / f"{meta.problem_id:04d}_artifact.json"
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(artifact, f, indent=2)

        logger.info("Problem %d done: %s", meta.problem_id, status)
        return artifact

    def run_batch(self, slugs: list) -> list:
        results = []
        for slug in slugs:
            results.append(self.run_on_problem(slug))
        self._print_summary(results)
        return results

    def run_from_profile(self, profile_url: str, limit: int = 0) -> list:
        username = self._extract_username(profile_url)
        logger.info("Starting agent for profile: %s", username)
        all_problems = self.fetcher.fetch_all_problems()
        slugs = [p.title_slug for p in all_problems]
        if limit:
            slugs = slugs[:limit]
        return self.run_batch(slugs)

    def _print_summary(self, results: list):
        solved = sum(1 for r in results if r.get("status") == "solved")
        attempted = sum(1 for r in results if r.get("status") == "attempted")
        failed = sum(1 for r in results if r.get("status") == "failed")
        skipped = sum(1 for r in results if r.get("status") == "skipped")
        print(f"\n{'=' * 60}")
        print(f"  Run Summary: {len(results)} problems processed")
        print(f"  Solved:    {solved}")
        print(f"  Attempted: {attempted}")
        print(f"  Failed:    {failed}")
        print(f"  Skipped:   {skipped}")
        print(f"  CSV:       {self.config.CSV_FILE}")
        print(f"{'=' * 60}\n")