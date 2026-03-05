from __future__ import annotations

import csv
import logging
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

FIELDNAMES = [
    "id", "title", "difficulty", "status", "lang",
    "runtime_ms", "memory_mb", "time_complexity", "space_complexity",
    "approach", "code_path", "attempts", "timestamp", "notes",
]


class CSVStorage:

    def __init__(self, csv_path: Path, solutions_dir: Path):
        self.csv_path = Path(csv_path)
        self.solutions_dir = Path(solutions_dir)
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        self.solutions_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_header()

    def _ensure_header(self):
        if not self.csv_path.exists():
            with open(self.csv_path, "w", newline="", encoding="utf-8") as f:
                csv.DictWriter(f, fieldnames=FIELDNAMES).writeheader()
            logger.info("Created CSV: %s", self.csv_path)

    def save_solution(
        self,
        problem_id: int,
        title: str,
        difficulty: str,
        status: str,
        code: str,
        approach: str,
        time_complexity: str,
        space_complexity: str,
        runtime_ms: float,
        memory_mb: float,
        attempts: int,
        notes: str = "",
    ) -> Path:
        slug = title.lower().replace(" ", "_").replace("/", "_")
        code_filename = f"{problem_id:04d}_{slug}.py"
        code_path = self.solutions_dir / code_filename

        with open(code_path, "w", encoding="utf-8") as f:
            f.write(f"# Problem {problem_id}: {title}\n")
            f.write(f"# Difficulty: {difficulty}\n")
            f.write(f"# Approach: {approach}\n")
            f.write(f"# Time: {time_complexity} | Space: {space_complexity}\n\n")
            f.write(code)

        logger.info("Solution saved: %s", code_path)

        row = {
            "id": problem_id,
            "title": title,
            "difficulty": difficulty,
            "status": status,
            "lang": "Python3",
            "runtime_ms": f"{runtime_ms:.1f}",
            "memory_mb": f"{memory_mb:.1f}",
            "time_complexity": time_complexity,
            "space_complexity": space_complexity,
            "approach": approach[:120],
            "code_path": str(code_path),
            "attempts": attempts,
            "timestamp": datetime.utcnow().isoformat(),
            "notes": notes,
        }

        with open(self.csv_path, "a", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=FIELDNAMES).writerow(row)

        logger.info("CSV row appended for problem %d.", problem_id)
        return code_path

    def get_solved_ids(self) -> set:
        if not self.csv_path.exists():
            return set()
        solved = set()
        with open(self.csv_path, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("status") == "solved":
                    solved.add(int(row["id"]))
        return solved