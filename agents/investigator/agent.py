"""Compatibility entry point for existing Investigator commands."""
from pathlib import Path
import sys

AGENTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(AGENTS), str(AGENTS / "decision-reviewer"), str(AGENTS / "llm-judge")]

from orchestrator.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
