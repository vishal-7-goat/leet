from __future__ import annotations

import ast
import logging
import os
import subprocess
import sys
import tempfile
import textwrap
import time
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class TestResult:
    label: str
    passed: bool
    actual: str = ""
    error: str = ""


@dataclass
class RunResult:
    all_passed: bool
    test_results: list = field(default_factory=list)
    runtime_ms: float = 0.0
    memory_mb: float = 0.0
    error: str = ""
    stdout: str = ""
    stderr: str = ""


def _build_assert_script(solution_code: str, assert_stmts: list) -> str:
    lines = ["import sys", textwrap.dedent(solution_code), ""]
    for i, stmt in enumerate(assert_stmts):
        lines += [
            "try:",
            f"    {stmt}",
            f"    print('ASSERT_{i + 1}:PASS')",
            "except AssertionError as e:",
            f"    print('ASSERT_{i + 1}:FAIL:' + str(e))",
            "except Exception as e:",
            f"    print('ASSERT_{i + 1}:ERROR:' + str(e))",
        ]
    return "\n".join(lines)


class TestRunner:

    def __init__(
        self,
        cpu_limit_sec: int = 10,
        memory_limit_mb: int = 256,
        wall_time_limit_sec: float = 15.0,
    ):
        self.cpu_limit_sec = cpu_limit_sec
        self.memory_limit_mb = memory_limit_mb
        self.wall_time_limit_sec = wall_time_limit_sec

    def _run_subprocess(self, script: str):
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, encoding="utf-8"
        ) as f:
            f.write(script)
            script_path = f.name

        # Resource limits only work on Linux/Mac — skipped safely on Windows
        preexec = None
        if os.name != "nt":
            try:
                import resource
                mem_bytes = self.memory_limit_mb * 1024 * 1024
                cpu = self.cpu_limit_sec

                def _set_limits():
                    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
                    resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))

                preexec = _set_limits
            except ImportError:
                pass

        start = time.perf_counter()
        try:
            proc = subprocess.run(
                [sys.executable, script_path],
                capture_output=True,
                text=True,
                timeout=self.wall_time_limit_sec,
                preexec_fn=preexec,
            )
            elapsed_ms = (time.perf_counter() - start) * 1000
            return proc.stdout, proc.stderr, elapsed_ms, False
        except subprocess.TimeoutExpired:
            return "", "TimeoutExpired", self.wall_time_limit_sec * 1000, True
        finally:
            try:
                os.unlink(script_path)
            except OSError:
                pass

    def syntax_check(self, code: str):
        try:
            ast.parse(code)
            return True, ""
        except SyntaxError as e:
            return False, f"SyntaxError line {e.lineno}: {e.msg}"

    def run_unit_tests(self, solution_code: str, assert_stmts: list) -> RunResult:
        if not assert_stmts:
            return RunResult(all_passed=True, error="No unit tests provided.")

        ok, err = self.syntax_check(solution_code)
        if not ok:
            return RunResult(all_passed=False, error=err)

        script = _build_assert_script(solution_code, assert_stmts)
        stdout, stderr, runtime_ms, timed_out = self._run_subprocess(script)

        if timed_out:
            return RunResult(
                all_passed=False, error="TimeoutExpired", runtime_ms=runtime_ms
            )

        test_results = []
        all_passed = True
        for line in stdout.splitlines():
            if line.startswith("ASSERT_"):
                parts = line.split(":", 2)
                status = parts[1] if len(parts) > 1 else "UNKNOWN"
                detail = parts[2] if len(parts) > 2 else ""
                passed = status == "PASS"
                if not passed:
                    all_passed = False
                test_results.append(
                    TestResult(
                        label=parts[0],
                        passed=passed,
                        actual=detail,
                        error=detail if not passed else "",
                    )
                )

        return RunResult(
            all_passed=all_passed,
            test_results=test_results,
            runtime_ms=runtime_ms,
            stdout=stdout,
            stderr=stderr,
        )