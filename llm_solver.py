from __future__ import annotations

import json
import re
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class SolverOutput:
    code: str
    approach_summary: str
    time_complexity: str
    space_complexity: str
    unit_tests: list = field(default_factory=list)
    prompt_used: str = ""
    model: str = ""
    attempt_number: int = 1
    hints_used: list = field(default_factory=list)


def _build_prompt(
    problem_id, title, difficulty, description_text,
    constraints, sample_inputs, sample_outputs,
    code_stub, hints, attempt_number, previous_error=""
):
    hint_block = ""
    if hints:
        hint_block = "\n\n## Discuss Hints (approach ideas only)\n"
        hint_block += "\n".join(f"- {h}" for h in hints)

    retry_block = ""
    if attempt_number > 1 and previous_error:
        retry_block = (
            f"\n\n## Previous Attempt Error (attempt {attempt_number - 1})\n"
            f"{previous_error}\nPlease fix the issue above."
        )

    sample_block = ""
    for i, (inp, out) in enumerate(zip(sample_inputs, sample_outputs), 1):
        sample_block += f"\nExample {i}:\n  Input:  {inp}\n  Output: {out}"

    return (
        f"You are an expert competitive programmer. Solve this LeetCode problem in Python3.\n\n"
        f"## Problem {problem_id}: {title} [{difficulty}]\n\n"
        f"{description_text}\n\n"
        f"### Constraints\n{constraints}\n\n"
        f"### Sample Cases\n{sample_block}\n\n"
        f"### Starter Code\n```python\n{code_stub}\n```"
        f"{hint_block}{retry_block}\n\n"
        "## Instructions\n"
        "Respond ONLY with a valid JSON object. No markdown fences, no extra text.\n"
        "{\n"
        '  "code": "<complete Python3 solution, PEP8, inline comments>",\n'
        '  "approach": "<2-3 sentence description of the algorithm>",\n'
        '  "time_complexity": "<Big-O notation>",\n'
        '  "space_complexity": "<Big-O notation>",\n'
        '  "unit_tests": ["<assert 1>", "<assert 2>", "<assert 3>"]\n'
        "}"
    )


class LLMSolver:
    """Uses Groq API — free tier, no billing, 30 RPM."""

    def __init__(
        self,
        model: str = "llama-3.3-70b-versatile",
        max_tokens: int = 4096,
        max_attempts: int = 5,
    ):
        from groq import Groq
        import config as cfg

        if not cfg.GROQ_API_KEY:
            raise ValueError(
                "GROQ_API_KEY is not set.\n"
                "Get a free key at: https://console.groq.com"
            )

        self.client = Groq(api_key=cfg.GROQ_API_KEY)
        self.model_name = model
        self.max_tokens = max_tokens
        self.max_attempts = max_attempts

    def solve(
        self,
        problem_id: int,
        title: str,
        difficulty: str,
        description_text: str,
        constraints: str,
        sample_inputs: list,
        sample_outputs: list,
        code_stub: str,
        hints: list,
        attempt_number: int = 1,
        previous_error: str = "",
    ) -> Optional[SolverOutput]:

        prompt = _build_prompt(
            problem_id, title, difficulty, description_text,
            constraints, sample_inputs, sample_outputs,
            code_stub, hints, attempt_number, previous_error,
        )

        logger.info(
            "Groq call: problem %d '%s' attempt %d/%d",
            problem_id, title, attempt_number, self.max_attempts,
        )

        try:
            response = self.client.chat.completions.create(
                model=self.model_name,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=self.max_tokens,
                temperature=0.2,
            )
            raw_text = response.choices[0].message.content.strip()

        except Exception as e:
            error_str = str(e)
            if "429" in error_str or "rate" in error_str.lower():
                logger.warning("Rate limit hit — waiting 30s...")
                time.sleep(30)
            logger.error("Groq API call failed: %s", e)
            return None

        # Strip accidental markdown fences
        raw_text = re.sub(r"^```(?:json)?\n?", "", raw_text)
        raw_text = re.sub(r"\n?```$", "", raw_text)

        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            logger.error("JSON parse failed: %s | raw: %.400s", exc, raw_text)
            return None

        return SolverOutput(
            code=parsed.get("code", ""),
            approach_summary=parsed.get("approach", ""),
            time_complexity=parsed.get("time_complexity", "Unknown"),
            space_complexity=parsed.get("space_complexity", "Unknown"),
            unit_tests=parsed.get("unit_tests", []),
            prompt_used=prompt,
            model=self.model_name,
            attempt_number=attempt_number,
            hints_used=hints,
        )