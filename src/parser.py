"""
Intelligent parser for Ceedling test output.

Extracts structured results from raw console output, summarizing successes
and highlighting failures with precise file/line/message information.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class TestFailure:
    """A single failed test with location and error details."""
    file: str
    test_name: str
    line: int
    message: str

    def format(self) -> str:
        return f"  FAIL {self.file}:{self.line} — {self.test_name}\n        {self.message}"


@dataclass
class TestResult:
    """Aggregated result from a Ceedling test run."""
    total: int = 0
    passed: int = 0
    failed: int = 0
    ignored: int = 0
    failures: list[TestFailure] = field(default_factory=list)
    build_errors: list[str] = field(default_factory=list)
    raw_output: str = ""

    @property
    def all_passed(self) -> bool:
        return self.failed == 0 and len(self.build_errors) == 0

    def format(self) -> str:
        """Produce a compact, high-density summary for LLM consumption."""
        parts: list[str] = []

        # Build errors take priority — tests may not have run at all
        if self.build_errors:
            parts.append("🔴 BUILD ERRORS — tests did not execute\n")
            for err in self.build_errors:
                parts.append(err)
            return "\n".join(parts)

        # Summary line
        if self.all_passed:
            parts.append(f"✅ All {self.total} tests passed.")
        else:
            parts.append(
                f"❌ {self.failed} of {self.total} tests FAILED "
                f"({self.passed} passed, {self.ignored} ignored)"
            )

        # Ignored notice
        if self.ignored > 0 and self.all_passed:
            parts.append(f"   ⚠ {self.ignored} test(s) ignored.")

        # Detailed failure list
        if self.failures:
            parts.append("")
            parts.append("--- Failure Details ---")
            for f in self.failures:
                parts.append(f.format())

        return "\n".join(parts)


@dataclass
class ModuleCreationResult:
    """Result from a ceedling module:create command."""
    success: bool = False
    created_files: list[str] = field(default_factory=list)
    error: str = ""

    def format(self) -> str:
        if self.success:
            lines = ["✅ Module created successfully.", ""]
            lines.append("Files generated:")
            for fp in self.created_files:
                lines.append(f"  • {fp}")
            return "\n".join(lines)
        else:
            return f"❌ Module creation failed:\n{self.error}"


# ---------------------------------------------------------------------------
# Regex patterns
# ---------------------------------------------------------------------------

# Overall summary block
_RE_TESTED  = re.compile(r"TESTED:\s*(\d+)", re.IGNORECASE)
_RE_PASSED  = re.compile(r"PASSED:\s*(\d+)", re.IGNORECASE)
_RE_FAILED  = re.compile(r"FAILED:\s*(\d+)", re.IGNORECASE)
_RE_IGNORED = re.compile(r"IGNORED:\s*(\d+)", re.IGNORECASE)

# Failed test detail block  —  format emitted by Ceedling's pretty-print reporter:
#   [test/test_Foo.c]
#     Test: test_Foo_should_Bar
#     At line (42): "Expected 1 Was 0"
_RE_FAIL_FILE = re.compile(r"^\[(.+\.c)\]\s*$")
_RE_FAIL_TEST = re.compile(r"^\s*Test:\s*(\w+)")
_RE_FAIL_LINE = re.compile(r"^\s*At line\s*\((\d+)\):\s*\"(.+)\"")

# Build / compilation errors — gcc-style:  path:line:col: error: message
_RE_BUILD_ERROR = re.compile(r"^(.+\.\w+):(\d+):\d+:\s*error:\s*(.+)$")

# Module creation — "File Created: path/to/file.c"
_RE_FILE_CREATED = re.compile(r"(?:File Created|Generated):\s*(.+)", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_test_output(raw: str) -> TestResult:
    """Parse raw Ceedling test output into a structured TestResult."""
    result = TestResult(raw_output=raw)
    lines = raw.splitlines()

    # --- Extract summary counts ---
    for line in lines:
        m = _RE_TESTED.search(line)
        if m:
            result.total = int(m.group(1))
        m = _RE_PASSED.search(line)
        if m:
            result.passed = int(m.group(1))
        m = _RE_FAILED.search(line)
        if m:
            result.failed = int(m.group(1))
        m = _RE_IGNORED.search(line)
        if m:
            result.ignored = int(m.group(1))

    # --- Extract build errors ---
    for line in lines:
        m = _RE_BUILD_ERROR.match(line)
        if m:
            result.build_errors.append(f"{m.group(1)}:{m.group(2)}: {m.group(3)}")

    # --- Extract failed test details ---
    in_fail_section = False
    current_file: str | None = None
    current_test: str | None = None

    for line in lines:
        stripped = line.strip()

        # Detect start of the FAILED TEST SUMMARY block
        if "FAILED TEST SUMMARY" in line.upper():
            in_fail_section = True
            continue

        # Detect end of fail section (blank line or next section header)
        if in_fail_section and (
            stripped == ""
            and current_file is not None
            and current_test is not None
        ):
            # Could be a separator between entries; keep going
            pass

        if in_fail_section and stripped.startswith("---") and current_file is not None:
            # End of fail block
            in_fail_section = False
            continue

        if not in_fail_section:
            continue

        # Match file line
        m = _RE_FAIL_FILE.match(stripped)
        if m:
            current_file = m.group(1)
            current_test = None
            continue

        # Match test name
        m = _RE_FAIL_TEST.match(line)
        if m:
            current_test = m.group(1)
            continue

        # Match line + message
        m = _RE_FAIL_LINE.match(line)
        if m and current_file and current_test:
            result.failures.append(TestFailure(
                file=current_file,
                test_name=current_test,
                line=int(m.group(1)),
                message=m.group(2),
            ))
            current_test = None  # reset for next failure in same file

    return result


def parse_module_creation_output(raw: str, return_code: int) -> ModuleCreationResult:
    """Parse raw output from `ceedling module:create[...]`."""
    result = ModuleCreationResult()

    for line in raw.splitlines():
        m = _RE_FILE_CREATED.search(line)
        if m:
            result.created_files.append(m.group(1).strip())

    if return_code == 0 and result.created_files:
        result.success = True
    else:
        result.success = return_code == 0
        if return_code != 0:
            # Include last meaningful lines as the error
            meaningful = [
                ln.strip() for ln in raw.splitlines()
                if ln.strip() and not ln.strip().startswith("---")
            ]
            result.error = "\n".join(meaningful[-10:]) if meaningful else "Unknown error"

    return result
