"""Nandi core service: a thin HTTP wrapper around the orchestrator.

Keeping the orchestrator reachable over a local socket is what lets voice I/O
(and, later, other devices) run as thin clients — the "desktop now, server
later" principle from the plan.
"""

from .server import serve

__all__ = ["serve"]
