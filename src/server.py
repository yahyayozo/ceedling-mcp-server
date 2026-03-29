"""
Ceedling MCP Server

An MCP server that bridges LLMs to the Ceedling C unit testing framework.
Exposes tools for running tests, targeted module testing, and scaffolding
new modules — with intelligent output filtering for high-density results.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from . import parser as ceedling_parser

# ---------------------------------------------------------------------------
# Server instance
# ---------------------------------------------------------------------------

mcp = FastMCP(
    "ceedling-mcp",
    instructions=(
        "This server provides tools to interact with the Ceedling C unit "
        "testing framework. Use `run_all_tests` to execute the full test "
        "suite, `run_module_tests` to test a specific module, and "
        "`create_module` to scaffold new source/header/test files."
    ),
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_CEEDLING_NOT_FOUND = (
    "❌ Ceedling executable not found on PATH.\n\n"
    "To install Ceedling, run:\n"
    "  gem install ceedling\n\n"
    "Or, if using Bundler in the project:\n"
    "  bundle exec ceedling <command>\n\n"
    "Ensure Ruby and RubyGems are installed first.\n"
    "More info: https://github.com/ThrowTheSwitch/Ceedling"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _find_ceedling() -> str | None:
    """Locate the ceedling executable on PATH."""
    return shutil.which("ceedling")


def _validate_project_path(project_path: str) -> Path:
    """Validate the project path exists and contains a project.yml."""
    p = Path(project_path).resolve()
    if not p.is_dir():
        raise ValueError(f"Project path does not exist: {p}")
    if not (p / "project.yml").is_file():
        raise ValueError(
            f"No project.yml found in {p}. "
            "Ensure this is a valid Ceedling project directory."
        )
    return p


async def _run_ceedling(args: list[str], cwd: Path) -> tuple[str, int]:
    """
    Run a ceedling command asynchronously and return (combined_output, return_code).
    """
    ceedling = _find_ceedling()
    if ceedling is None:
        return _CEEDLING_NOT_FOUND, 1

    env = os.environ.copy()
    # Force non-interactive, disable ANSI colors for clean parsing
    env["CEEDLING_MAIN_PROJECT_FILE"] = str(cwd / "project.yml")

    try:
        process = await asyncio.create_subprocess_exec(
            ceedling, *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(cwd),
            env=env,
        )
        stdout_bytes, stderr_bytes = await process.communicate()
    except FileNotFoundError:
        return _CEEDLING_NOT_FOUND, 1
    except Exception as exc:
        return f"❌ Failed to execute Ceedling: {exc}", 1

    # Combine stdout + stderr (Ceedling mixes channels)
    stdout = stdout_bytes.decode("utf-8", errors="replace")
    stderr = stderr_bytes.decode("utf-8", errors="replace")
    combined = stdout
    if stderr:
        combined += "\n" + stderr

    return combined, process.returncode or 0


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool()
async def run_all_tests(project_path: str) -> str:
    """
    Run the complete Ceedling test suite (`ceedling test:all`).

    Args:
        project_path: Absolute path to the Ceedling project directory
                      (must contain a project.yml file).

    Returns:
        A structured summary — compact for successes, detailed for failures.
    """
    try:
        cwd = _validate_project_path(project_path)
    except ValueError as e:
        return f"❌ {e}"

    raw_output, _ = await _run_ceedling(["test:all"], cwd)

    # Check if ceedling was not found
    if raw_output == _CEEDLING_NOT_FOUND:
        return raw_output

    result = ceedling_parser.parse_test_output(raw_output)
    return result.format()


@mcp.tool()
async def run_module_tests(project_path: str, module_name: str) -> str:
    """
    Run tests for a specific module (`ceedling test:<module_name>`).

    Args:
        project_path: Absolute path to the Ceedling project directory
                      (must contain a project.yml file).
        module_name:  Name of the module to test (e.g. "Foo").
                      Ceedling will look for test/test_Foo.c automatically.

    Returns:
        A structured summary — compact for successes, detailed for failures.
    """
    try:
        cwd = _validate_project_path(project_path)
    except ValueError as e:
        return f"❌ {e}"

    # Sanitize: strip .c extension and test_ prefix if user provides them
    name = module_name.strip()
    name = name.removesuffix(".c")
    if name.startswith("test_"):
        name = name[5:]

    raw_output, _ = await _run_ceedling([f"test:{name}"], cwd)

    if raw_output == _CEEDLING_NOT_FOUND:
        return raw_output

    result = ceedling_parser.parse_test_output(raw_output)
    return result.format()


@mcp.tool()
async def create_module(project_path: str, module_name: str) -> str:
    """
    Scaffold a new module using Ceedling's module generator.

    Creates the source file, header file, and test file triplet:
      - src/<module_name>.c
      - src/<module_name>.h
      - test/test_<module_name>.c

    Args:
        project_path: Absolute path to the Ceedling project directory
                      (must contain a project.yml file).
        module_name:  Name for the new module (e.g. "TemperatureSensor").

    Returns:
        Confirmation of created files, or error details.
    """
    try:
        cwd = _validate_project_path(project_path)
    except ValueError as e:
        return f"❌ {e}"

    raw_output, return_code = await _run_ceedling(
        [f"module:create[{module_name}]"], cwd
    )

    if raw_output == _CEEDLING_NOT_FOUND:
        return raw_output

    result = ceedling_parser.parse_module_creation_output(raw_output, return_code)
    return result.format()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    """Entry point for the ceedling-mcp command."""
    mcp.run()


if __name__ == "__main__":
    main()
