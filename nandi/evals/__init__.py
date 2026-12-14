"""Evals: measure how well a model drives Nandi, without touching the real PC."""

from .tool_calls import load_cases, run_eval, sandbox_orchestrator

__all__ = ["load_cases", "run_eval", "sandbox_orchestrator"]
