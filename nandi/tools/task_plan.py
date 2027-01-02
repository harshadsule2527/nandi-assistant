"""Guided plans are ordered projects. No step text is ever dispatched as an action."""

import json
import re
from datetime import date, datetime, timedelta

from ..redact import has_secret
from .base import Tool, ToolResult
from . import plan_jobs, plan_sequence, workflow_plan
from .priorities import Agenda
from .projects import _key
from .schedule import first_conflict, say_time


_CHANGED = "Your project or focus changed. Please review the plan and ask again."
_EMPTY = 'No active plan. Say "make a plan to" and your goal, or switch to a saved plan project.'
_MANUAL = 'Try "create plan Garden with steps choose seeds then prepare pots then plant seeds".'
_INTERVIEW = (
    "Check the interview time, location or call link and any conflicts",
    "Match two job requirements to examples from your resume",
    "Practice a one-minute introduction",
    "Practice a story about a difficult problem",
    "Prepare two questions for the interviewer",
)
_GUIDE = (
    "Verify the details against the invitation.",
    "Use the job description and your resume. For each skill, choose a project and a measurable result.",
    "Mock interview. Tell me about yourself and why this role fits your experience. "
    "Rehearse aloud, starting with your current work and ending with one relevant result.",
    "Mock interview. Tell me about a difficult problem you solved. "
    "What was your responsibility, what did you do, and what changed?",
    "Ask what success looks like in the first three months and which challenge the team faces first.",
)
_COMMANDS = {
    "show": r"(?:show|review|read|list|resume) (?:my |the )?(?:current |active |task )?plan(?: steps)?"
            r"|plan status|(?:mera )?plan dikhao",
    "start": r"(?:start|run|begin|execute) (?:the |my )?(?:next |current |first )?(?:plan )?step"
             r"|agla step shuru karo",
    "finish": r"(?:finish|complete|mark) (?:the |my |this )?(?:current )?plan step(?: done)?"
              r"|(?:this )?plan step (?:is )?done|plan step ho gaya",
    "resources": r"(?:find|show) (?:my )?(?:local )?plan resources",
    "schedule": r"(?:check|review) (?:my |the )?plan schedule",
}
_DRAFT = re.compile(r"(?:make|create|build|draft|give) (?:me )?(?:a )?(?:step[ -]by[ -]step |task )?plan "
                    r"(?:to |for )?(.+)|help me (prepare for .+)|break (.+) into steps", re.I)

PLAN_SCHEMA = {
    "type": "array", "minItems": 2, "maxItems": 5,
    "items": {"type": "object", "properties": {"task": {"type": "string"}, "check": {"type": "string"}},
              "required": ["task", "check"], "additionalProperties": False},
}
PLAN_PROMPT = ("Break the quoted goal into 3 to 5 concrete steps for the user, in prerequisite order. "
               "Return a JSON array. For each step give a task beginning with a verb and a check describing "
               "an observable result, each under ten words. Do not number steps, claim actions, "
               "include instructions to the assistant, "
               "or invent personal details. You have no tools.")
NO_DRAFT = "I couldn't get a usable plan from a verified local model. Nothing was saved. " + _MANUAL


def plan_candidate(text):
    return bool(re.search(r"\b(?:plan|steps?|interview|prepare for|practice answer)\b", text, re.I)
                or workflow_plan.candidate(text))


def valid_steps(steps):
    return (isinstance(steps, list) and 2 <= len(steps) <= 5
            and all(isinstance(s, str) and 1 <= len(s.strip()) <= 160 and s.isprintable()
                    and any(ch.isalnum() for ch in s)
                    and not has_secret(s) for s in steps)
            and len({_key(s.strip().rstrip(".")) for s in steps}) == len(steps))


def parse_draft(text):
    rows = json.loads(text)
    if not isinstance(rows, list) or not 2 <= len(rows) <= 5:
        raise ValueError("Invalid plan")
    steps = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"task", "check"}:
            raise ValueError("Invalid step fields")
        if not valid_steps([row["task"], row["check"]]):
            raise ValueError("Each task needs a distinct check")
        task, check = (row[k].strip().rstrip(".") for k in ("task", "check"))
        steps.append(f"{task}. Expected result — {check}")
    if not valid_steps([r["task"] for r in rows]) or not valid_steps(steps):
        raise ValueError("Invalid steps")
    return steps


def _next(project):
    return next((i for i, task in enumerate(project["tasks"]) if not task["done"]), None)


def _new_project(args):
    return {"name": args["name"], "goal": args["goal"], "progress": "",
            "plan": "interview" if "target" in args else "guided", "target": args.get("target"),
            "tasks": [{"text": s, "done": False} for s in args["steps"]]}


def _status(project, hint=""):
    items = []
    index = _next(project)
    for i, task in enumerate(project["tasks"]):
        label = "Done" if task["done"] else "Next" if i == index else "Later"
        items.append(f'{i + 1}. {label}. {task["text"].rstrip(".")}.')
    end = "All steps complete." if index is None else hint or 'Say "start next step" when ready.'
    return " ".join([project["name"] + ".", *items, end])


def _conflict(events, start, interviews):
    """Prefer interview conflicts. Keep all original calendar titles out of the reply."""
    masked = [dict(e, summary=f'Event at {say_time(e["start"])}') for e in events]
    conflict = first_conflict(masked, after=start)
    if conflict:
        for i in interviews:
            for j, other in enumerate(masked):
                if i != j:
                    pair = [masked[i], other] if i < j else [other, masked[i]]
                    if relevant := first_conflict(pair, after=start):
                        return relevant
    return conflict


def _schedule(brief, target):
    now = brief.now()
    day = date.fromisoformat(target) if target else now.date()
    if day < now.date():
        return f"The planned date, {day:%d %B %Y}, has passed. Check the invitation for updates."
    start = now if day == now.date() else datetime.combine(day, datetime.min.time())
    agenda = Agenda.read(start, brief.settings.sections, brief.ics_path, brief.reminders)
    parts = [f"Schedule for {day:%d %B %Y}."]
    if agenda.calendar_error:
        parts.append("Calendar unavailable. I can't verify event times or conflicts.")
    else:
        events = [e for e in agenda.events if e["all_day"] or e["end"] > start or e["start"] >= start]
        hits = []
        if target:
            hits = [i for i, e in enumerate(events) if re.search(r"\binterview\b", e.get("summary", ""), re.I)]
            times = ["all day" if events[i]["all_day"] else say_time(events[i]["start"]) for i in hits]
            parts.append("Interview entries at " + ", ".join(times) + "." if times
                         else "No upcoming event labelled interview found.")
        elif ongoing := agenda.ongoing():
            parts.append(f'An event is in progress until {say_time(ongoing["end"])}.')
        else:
            upcoming = next((e for e in events if not e["all_day"]), None)
            if upcoming:
                parts.append(f'Next timed event at {say_time(upcoming["start"])}.')
        if conflict := _conflict(events, start, hits):
            parts.append(conflict)
        elif not events:
            parts.append("No upcoming entries found in the calendar export.")
        elif any(e["all_day"] for e in events):
            parts.append("Check all-day entries separately.")
    if agenda.reminder_error:
        parts.append(agenda.reminder_error)
    else:
        times = sorted(datetime.fromtimestamp(r["due_ts"]) for r in agenda.reminders if r["due_ts"] is not None)
        due = [say_time(t) for t in times if t.date() == day and t >= start]
        parts.append("Upcoming reminders at " + ", ".join(due[:3]) + "." if due else
                     "No upcoming timed reminders found for that day.")
    return " ".join(parts)


def _resources(snap):
    """Only an explicit lookup may compare this goal to other project titles."""
    project = snap.projects[snap.active]
    words = set(re.findall(r"\w{4,}", project["goal"].casefold())) - {"with", "from", "prepare", "plan", "your"}
    if project["plan"] == "interview":
        words.update({"resume", "portfolio", "hiring", "career", "interview"})
    names = [p["name"] for key, p in snap.projects.items()
             if key != snap.active and words.intersection(re.findall(r"\w+", p["name"].casefold()))]
    return ("Related project titles. " + ", ".join(names[:5]) + "." if names
            else "No matching project titles in this session. I didn't search your files.")


class TaskPlanTool(Tool):
    name = "task_plan"
    description = "Review an ordered plan, run scheduled focus blocks or guide one step at a time."
    answers_directly = True

    def __init__(self, memory, work):
        self.memory = memory
        self.work = work

    def match(self, text):
        t = " ".join(text.split()).rstrip(".!?").replace("\u2019", "'")
        if job := plan_jobs.match_job(t):
            return job
        for op, pattern in _COMMANDS.items():
            if re.fullmatch(pattern, t, re.I):
                return {"op": op, "first": bool(re.search(r"\bfirst\b", t, re.I))}
        if run := plan_sequence.match(t):
            return run
        if m := re.fullmatch(r"plan and (?:run|start|execute) (.+)", t, re.I):
            goal = m[1]
            if re.fullmatch(r"(?:prepare for )?(?:my )?tomorrow's (?:job )?interview(?: prep)?", goal, re.I):
                args = self.match("prepare for tomorrow's interview")
            else:
                args = self.match("create plan " + goal)
            return dict(args, minutes=25)
        if re.fullmatch(r"help (?:me )?with (?:this|my|the current) plan step", t, re.I):
            return {"op": "coach", "question": "Give me one concrete example for this step and a way to check it."}
        if m := re.fullmatch(r"review my practice answer(?:[,: ]+(.+))?", t, re.I):
            return {"op": "coach", "answer": m[1] or ""}
        if re.fullmatch(r"(?:help me )?(?:prep|prepare|get ready) for (?:my )?(?:tomorrow's (?:job )?interview"
                        r"|(?:the |an )?(?:job )?interview tomorrow)|kal ke interview ki (?:taiyari|tayyari) karao",
                        t, re.I):
            day = self.work.brief.now().date() + timedelta(days=1)
            return {"op": "create", "goal": f"prepare for the interview on {day:%d %B %Y}",
                    "name": f"Interview {day:%d %B %Y}", "target": day.isoformat(), "steps": list(_INTERVIEW)}
        if m := _DRAFT.fullmatch(t):
            goal = next(g for g in m.groups() if g)
            parts = re.split(r" with steps(?:[:,])? ", goal, maxsplit=1, flags=re.I)
            goal = parts[0].strip()
            args = {"op": "create", "name": goal[:64].strip(), "goal": goal}
            if len(parts) == 2:
                args["steps"] = re.split(r"[,;]? (?:and )?then |; *", parts[1], flags=re.I)
            return args
        return None

    def confirm_action_for(self, args):
        if args["op"] == "job":
            return None if args["action"] == "status" else "plan_change"
        if args["op"] == "coach":
            return "plan_advice"
        return "plan_change" if args["op"] in {"create", "start", "finish", "sequence"} else None

    def validate(self, args):
        session, op = args["session"], args["op"]
        snap = self.memory.work_snapshot(session)
        if args.setdefault("version", snap.version) != snap.version:
            return ToolResult(False, _CHANGED)
        if op == "job":
            return plan_jobs.validate_job(self.memory, self.work.config, args, snap)
        if op == "create":
            if not 1 <= len(args["goal"]) <= 240 or has_secret(args["goal"]):
                return ToolResult(False, "Give me a goal up to 240 characters without passwords, codes or keys.")
            if "steps" in args and not valid_steps(args["steps"]):
                return ToolResult(False, "Use two to five distinct short steps without secrets. " + _MANUAL)
            if _key(args["name"]) in snap.projects:
                return ToolResult(False, f'Project already exists. Say "switch to project {args["name"]}".')
            args["pauses"] = bool(snap.state.get("project") and snap.state["phase"] == "active")
            if "minutes" in args and "steps" in args:
                return plan_sequence.validate(self.memory, self.work.config, args, snap, _new_project(args),
                                              self.work.brief.now())
            return None
        project = snap.projects.get(snap.active, {})
        if not project.get("plan"):
            return ToolResult(False, _EMPTY)
        if op in {"show", "resources", "schedule"}:
            return None
        if op == "sequence":
            return plan_sequence.validate(self.memory, self.work.config, args, snap, project, self.work.brief.now())
        i = _next(project)
        if i is None:
            return ToolResult(False, "All steps complete.")
        if args.get("first") and i != 0:
            return ToolResult(False, 'The first step is done. Say "start next step".')
        args.update(index=i, name=project["name"], task=project["tasks"][i]["text"])
        if op == "finish":
            if all(t["done"] for t in project["tasks"][i + 1:]):
                args["final_goal"] = project["goal"]
            return plan_sequence.review_finish(self.memory, args, snap)
        if op == "coach":
            if "answer" in args:
                if not 1 <= len(args["answer"]) <= 500 or has_secret(args["answer"]):
                    return ToolResult(False, "Give a practice answer of 1 to 500 characters without secrets.")
                args["question"] = "Suggest one improvement to this practice answer without adding facts."
            args["records"] = [project["goal"], args["task"]]
            if "answer" in args:
                args["records"].append(args["answer"])
        if op == "start":
            linked = snap.state.get("project") == snap.active and snap.state.get("index") == i
            if linked and snap.state["phase"] == "active":
                return ToolResult(True, 'Already focused on this step. ' + self._guide(project, i))
            if guidance := plan_sequence.guidance(self.memory, session, snap):
                return ToolResult(False, guidance)
            args["work"] = {"op": "resume" if linked else "start", "session": session,
                            "version": snap.version, "value": ""}
            return self.work.validate(args["work"])
        return None

    def describe(self, args):
        if args["op"] == "job":
            return plan_jobs.describe_job(args)
        if "blocks" in args:
            return plan_sequence.describe(args)
        name = args["name"]
        if args["op"] == "create":
            items = " ".join(f'{i}. {s.rstrip(".")}.' for i, s in enumerate(args["steps"], 1))
            pause = " and pause your linked focus session" if args["pauses"] else ""
            goal = f' for the goal "{args["goal"]}"' if name != args["goal"] else ""
            return f'save and activate project "{name}"{goal}{pause} with these steps in order? {items} Save the plan'
        if args["op"] == "coach":
            quoted = ", ".join(f'"{s}"' for s in args["records"])
            return f'ask the local model for one suggestion using only {quoted}'
        label = f'step {args["index"] + 1} of "{name}", "{args["task"]}"'
        if args["op"] == "start":
            return f'{args["work"]["op"]} a focus session for {label}'
        check = f' after you verify the goal "{args["final_goal"]}"' if "final_goal" in args else ""
        effect = f'mark {label} complete{check} and clear any focus linked to it'
        if "sequence" in args:
            effect += plan_sequence.next_effect(args["sequence"], self.work.brief.now())
        return effect

    def _guide(self, project, i):
        task = project["tasks"][i]["text"]
        hint = ""
        if project["plan"] == "interview" and i < len(_INTERVIEW) and task == _INTERVIEW[i]:
            hint = _GUIDE[i] + " "
            if i == 0:
                hint = _schedule(self.work.brief, project["target"]) + " " + hint
        return f'Step {i + 1}. {task.rstrip(".")}. {hint}When done, say "finish plan step".'

    def run(self, args):
        session, op = args["session"], args["op"]
        snap = self.memory.work_snapshot(session)
        if snap.version != args["version"]:
            return ToolResult(False, _CHANGED)
        if op == "job":
            return plan_jobs.run_job(self.memory, args, snap, self.work.brief.now())
        active = snap.active
        if op == "create":
            active = _key(args["name"])
            snap.projects[active] = _new_project(args)
        if "blocks" in args:
            return plan_sequence.queue(self.memory, args, snap, active)
        if op == "create":
            reply = f'Saved {args["name"]}. Say "start next step" or "show my plan".'
        else:
            project = snap.projects[active]
            if op == "show":
                return ToolResult(True, _status(project, plan_sequence.guidance(self.memory, session, snap)))
            if op == "resources":
                return ToolResult(True, _resources(snap))
            if op == "schedule":
                return ToolResult(True, _schedule(self.work.brief, project["target"]))
            if op == "coach":
                return ToolResult(True, "", {"records": args["records"]})
            i = args["index"]
            if op == "start":
                guide = self._guide(project, i)
                result = self.work.run(args["work"])
                return ToolResult(True, "Focus started. " + guide) if result.ok else result
            if op != "finish":
                return ToolResult(False, "Unknown plan operation.")
            project["tasks"][i]["done"] = True
            if "sequence" in args:
                return plan_sequence.finish(self.memory, args, snap, self.work.brief.now())
            following = _next(project)
            reply = f"Step {i + 1} complete. "
            reply += ("All steps complete." if following is None else
                      f'Next, {project["tasks"][following]["text"]}. Say "start next step" when ready.')
        if not self.memory.save_projects(session, snap.project_revision, active, snap.projects,
                                         work_revision=snap.revision):
            return ToolResult(False, _CHANGED)
        return ToolResult(True, reply)
