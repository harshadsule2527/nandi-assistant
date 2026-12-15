"""``nandi improve``: what Nandi tried, adopted and proposes; approve, undo, review your cases."""

from __future__ import annotations

import sys
import time

from .adopt import mark_rollback, open_store, other_runtimes, stage, switchover
from .bench import METRICS, BenchResult, Verdict, _fmt
from .cycle import STOPPED, improve_enabled, improve_level, run_scheduled
from .store import ImproveStore

_ENABLE_HINT = ("Self-improvement is off. Turn it on with [improve] enabled = true in "
                "config/nandi.toml. Trying package updates downloads them from PyPI, and the "
                "candidates come from the research agent ([research] enabled).")

_STATUS_WORDS = {"new": "not tried yet", "trialing": "being tried", "waiting": "waiting",
                 "error": "couldn't be tried (will retry)", "rejected": "rejected",
                 "proposed": "needs your OK", "staged": "adopted, switches at next restart",
                 "adopted": "adopted, in probation", "kept": "kept",
                 "rolled_back": "undone", "stale": "to retry (Nandi changed)",
                 "dismissed": "dismissed"}


def _when(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "-"


def _confirm(prompt: str, yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        print("Not done: confirm with --yes when running non-interactively.")
        return False
    return input(f"{prompt} Type yes to go ahead: ").strip().lower() == "yes"


def improve_list(config, include_all: bool = False) -> int:
    store = open_store(config)
    try:
        rows = store.candidates() if include_all else [
            c for c in store.candidates() if c.status not in ("rejected", "dismissed", "kept",
                                                              "rolled_back")]
        last = store.last_run(None)   # daily or quiet-moment
        new_cases = len(store.cases("new"))
    finally:
        store.close()
    state = "on" if improve_enabled(config) else "off"
    stopped = bool(last and str(last["kind"]).endswith(STOPPED))
    print(f"Self-improvement is {state} (level {improve_level(config)}). Last run: "
          f"{_when(last['ts']) if last else 'never'}"
          f"{' (stopped when you started talking; it runs again at the next quiet moment)' if stopped else ''}.")
    if not improve_enabled(config):
        print(_ENABLE_HINT)
    if new_cases:
        print(f"{new_cases} request(s) you corrected are waiting for review: python -m nandi improve review")
    if not rows:
        print("\nNothing to show." + ("" if include_all else " (Everything, including rejected: --all)"))
        return 0
    print()
    for c in rows:
        print(f"#{c.id:<4} {_STATUS_WORDS.get(c.status, c.status):<34} {c.title[:70]}")
    print("\nDetails: python -m nandi improve show <id>")
    return 0


def _metric_table(before: dict | None, after: dict | None) -> list[str]:
    if not before:
        return []
    b, a = before.get("metrics", {}), (after or {}).get("metrics", {})
    lines = [f"    {'':<44} {'before':>9} {'after':>9}"]
    for name, m in METRICS.items():
        if name in b or name in a:
            lines.append(f"    {m.label:<44} {_fmt(b[name]) if name in b else '-':>9} "
                         f"{_fmt(a[name]) if name in a else '-':>9}")
    return lines


def improve_show(config, cid: int) -> int:
    store = open_store(config)
    try:
        c = store.candidate(cid)
        if c is None:
            print(f"No candidate #{cid}.")
            return 1
        trials = store.trials_for(cid)
        adoption = store.adoption_for(cid)
    finally:
        store.close()
    print(f"#{c.id} {c.title}")
    print(f"  kind: {c.kind}, from: {c.origin}, status: {_STATUS_WORDS.get(c.status, c.status)}")
    if c.owner_reason:
        print(f"  only you can adopt it: {c.owner_reason}")
    if c.note:
        print(f"  note: {c.note}")
    if trials:
        t = trials[0]
        tests = {True: "passed", False: "failed", None: "not needed"}[t.tests_ok]
        print(f"\n  last trial {_when(t.ts)} ({t.seconds:.0f} s): {t.decision}, {t.reason}")
        print(f"  tests: {tests}")
        if t.verdict:
            for line in Verdict.from_dict(t.verdict).lines():
                print(f"  {line}")
        for line in _metric_table(t.baseline, t.result):
            print(line)
        pk = t.changes.get("packages")
        if pk:
            print("  packages it changes: " + ", ".join(
                [f"{n} -> {v}" for n, v in pk.get("install", {}).items()]
                + [f"{n} removed" for n in pk.get("uninstall", [])]))
        if t.workdir:
            print(f"  trial log: {t.workdir}\\trial.log")
    if adoption is not None:
        print(f"\n  adoption: {adoption.status} (staged {_when(adoption.staged_ts)}, applied "
              f"{_when(adoption.applied_ts)}){'; ' + adoption.reason if adoption.reason else ''}")
        if adoption.status == "applied":
            print(f"  in probation until {_when(adoption.probation_until)}; undo with: "
                  f"python -m nandi improve rollback {c.id}")
    if c.status == "proposed":
        print(f"\n  To adopt it: python -m nandi improve adopt {c.id}")
    return 0


def improve_run(config) -> int:
    if not improve_enabled(config):
        print(_ENABLE_HINT)
        return 1
    print(f"Running one self-improvement cycle (level {improve_level(config)}). Each trial runs "
          "the benchmark twice and the tests, so it can take 10 minutes or more...", flush=True)
    report = run_scheduled(config, force=True)
    if report is None:
        print("Another Nandi process is running a cycle right now.")
        return 1
    print(f"{report.new_candidates} new candidate(s), {report.new_cases} new case(s) to review.")
    if not report.tried:
        print("Nothing was due for a trial.")
    for c, t in report.tried:
        print(f"  #{c.id} {c.title}: {t.decision}, {t.reason}")
    if report.adopted():
        print("\nAdopted changes switch over when Nandi isn't running: at the next start, under "
              "the supervisor when idle, or now with: python -m nandi improve switchover")
    return 0


def improve_adopt(config, cid: int, yes: bool = False) -> int:
    store = open_store(config)
    try:
        c = store.candidate(cid)
        if c is None:
            print(f"No candidate #{cid}.")
            return 1
        trials = store.trials_for(cid)
        if c.status != "proposed" or not trials or trials[0].decision != "propose":
            print(f"#{cid} isn't waiting for your OK (status: {_STATUS_WORDS.get(c.status, c.status)}).")
            return 1
        t = trials[0]
        print(f"#{cid} {c.title}\n  why it needs you: {t.reason}")
        for line in Verdict.from_dict(t.verdict or {}).lines():
            print(f"  {line}")
        if not _confirm("Nandi will switch to it when it isn't running, after a snapshot, and undo "
                        "it if real use gets worse.", yes):
            return 1
        try:
            stage(config, store, c, t, "approved by you")
        except FileNotFoundError:
            store.update_candidate(cid, status="stale", note="its trial files are gone; tried again",
                                   next_try=0)
            print("Its trial files were cleaned up, so it will be tried again in the next cycle.")
            return 1
    finally:
        store.close()
    print("Staged. It switches over when Nandi isn't running (next start, or now: "
          "python -m nandi improve switchover).")
    return 0


def improve_dismiss(config, cid: int) -> int:
    store = open_store(config)
    try:
        c = store.candidate(cid)
        if c is None:
            print(f"No candidate #{cid}.")
            return 1
        if c.status in ("staged", "adopted"):
            print(f"#{cid} is already adopted; undo it with: python -m nandi improve rollback {cid}")
            return 1
        store.update_candidate(cid, status="dismissed")
    finally:
        store.close()
    print(f"#{cid} dismissed; Nandi won't try it again.")
    return 0


def improve_rollback(config, cid: int, yes: bool = False) -> int:
    store = open_store(config)
    try:
        a = store.adoption_for(cid)
        c = store.candidate(cid)
        if c is None or a is None or a.status not in ("staged", "applied", "kept"):
            print(f"#{cid} has nothing adopted to undo.")
            return 1
        if not _confirm(f"Undo {c.title}?", yes):
            return 1
        mark_rollback(store, a, "undone by you")
        if a.status == "staged":
            print("It hadn't switched over yet; cancelled.")
            return 0
        return _switch(config, store)
    finally:
        store.close()


def _switch(config, store: ImproveStore) -> int:
    from ..scheduler.notify import deliver

    others = other_runtimes(config)
    if others:
        print(f"Nandi is running (process {', '.join(map(str, others))}). The switch happens when "
              "it restarts; stop it and run this again to do it now.")
        return 0
    result = switchover(config, store=store, notify=deliver, wait_secs=0)
    for line in result.lines() or ["Nothing was waiting."]:
        print(line)
    return 1 if result.failed else 0


def improve_switchover(config) -> int:
    store = open_store(config)
    try:
        return _switch(config, store)
    finally:
        store.close()


# -- your cases --------------------------------------------------------------------------------


def improve_cases(config) -> int:
    from .cases import mine

    store = open_store(config)
    try:
        mine(config, store)
        rows = store.cases("new")
    finally:
        store.close()
    if not rows:
        print("No corrected requests waiting for review.")
        return 0
    for case in rows:
        print(f"#{case.id:<4} {_when(case.ts)}  you: \"{case.say[:70]}\"")
        print(f"      Nandi: \"{case.did[:70]}\"   then you: \"{case.followup[:50]}\"")
    print("\nReview them: python -m nandi improve review")
    return 0


def _parse_args(pairs: list[str]) -> dict:
    out = {}
    for pair in pairs:
        if "=" in pair:
            k, v = pair.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def improve_review(config, case_id: int | None = None, tool: str | None = None,
                   args: list[str] | None = None, skip: bool = False) -> int:
    from .cases import add_case, known_tools

    store = open_store(config)
    try:
        if case_id is not None:
            case = store.case(case_id)
            if case is None:
                print(f"No case #{case_id}.")
                return 1
            if skip:
                store.set_case_status(case_id, "skipped")
                print(f"Case #{case_id} skipped.")
                return 0
            if tool is None:
                print("Say what Nandi should have done: --tool <name> (or --tool none to just "
                      "answer), with --arg key=value for what the tool should get.")
                return 2
            path = add_case(config, store, case, None if tool.lower() in ("none", "answer") else tool,
                            _parse_args(args or []))
            print(f"Added to your cases ({path}).")
            return 0
        if not sys.stdin.isatty():
            print("Review needs a terminal; or use: nandi improve review <id> --tool <name> [--arg k=v]")
            return 2
        tools = known_tools(config)
        rows = store.cases("new")
        if not rows:
            print("No corrected requests waiting for review.")
            return 0
        print("For each request, say which tool Nandi should have used: one of\n  "
              + ", ".join(tools) + "\nor 'none' (just answer), 'skip', or 'quit'.")
        for case in rows:
            print(f"\n#{case.id} you said: \"{case.say}\"\n    Nandi: \"{case.did[:200]}\"\n"
                  f"    then you: \"{case.followup}\"")
            answer = input("  should have been: ").strip()
            if answer.lower() == "quit":
                break
            if answer.lower() == "skip" or not answer:
                store.set_case_status(int(case.id), "skipped")
                continue
            if answer.lower() not in ("none", "answer") and answer not in tools:
                print(f"  '{answer}' isn't a tool Nandi has; skipped for now.")
                continue
            extra = input("  what it should get, as key=value pairs (Enter for nothing): ").split()
            add_case(config, store, case, None if answer.lower() in ("none", "answer") else answer,
                     _parse_args(extra))
            print("  added.")
    finally:
        store.close()
    return 0


# -- bench --------------------------------------------------------------------------------------


def bench_command(config, action: str, paths: list[str], suites: list[str] | None,
                  out: str | None, quiet: bool, count: int | None) -> int:
    from . import bench

    if action == "record":                 # the speech test set: see nandi/stt/record.py
        from ..stt.record import record_session

        return record_session(config, count)
    if action == "compare":
        if len(paths) != 2:
            print("usage: nandi bench compare <before.json> <after.json>")
            return 2
        return bench.main(config, compare_paths=paths)
    return bench.main(config, suites=suites, out=out, quiet=quiet)


__all__ = ["BenchResult", "bench_command", "improve_adopt", "improve_cases", "improve_dismiss",
           "improve_list", "improve_review", "improve_rollback", "improve_run", "improve_show",
           "improve_switchover"]
