"""Explicit, local project notes. Stored words are data, never tool calls."""

import re
import unicodedata

from ..redact import has_secret
from .base import Tool, ToolResult


_READ = {
    "plan": r"help me plan (?:my |this |the )?project|suggest a next step for my project|"
            r"project ka plan banao",
    "list": r"(?:list|show) (?:my )?projects|mere projects dikhao",
    "summary": r"(?:resume|show|summari[sz]e) (?:my |the )?(?:current |active )?project|"
               r"project (?:status|summary)|what(?:'s| is) my current project|"
               r"where did we leave off (?:on|with) (?:my |the |this )?project|project ka status(?: batao)?",
    "tasks": r"(?:show|list|read) (?:my )?project tasks|project tasks dikhao",
    "next": r"what(?:'s| is) (?:my )?next (?:project task|for (?:my |this )?project)|"
            r"what should i work on next|next project task|project (?:mein|me) ab kya karna hai",
}
_WRITE = {
    "create": r"(?:start|create) (?:a |a new |new )?project(?: called| named)?",
    "switch": r"(?:switch to|activate|resume) project",
    "delete": r"(?:delete|forget) project",
    "goal": r"(?:set|update|change) (?:my |the )?project goal(?: to)?",
    "progress": r"(?:save|record|update) (?:my |the )?project progress(?: to)?|project update",
    "add": r"add (?:a )?project task|project task (?:add karo|jodo)",
}
_CHANGED = "The project list changed while I was waiting. Nothing was saved. Please ask again."
_EMPTY = 'No active project. Say "start project" and its name, or "list my projects".'
_NUMBER = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
           "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def _key(name: str) -> str:
    return unicodedata.normalize("NFKC", name).casefold()


def _next(project: dict) -> str:
    for i, task in enumerate(project["tasks"], 1):
        if not task["done"]:
            return f'Task {i} is next. {task["text"]}'
    return "All tasks complete." if project["tasks"] else 'No tasks yet. Say "add project task" and the task.'


def _summary(project: dict) -> str:
    parts = [f'Project {project["name"]}.']
    if project["goal"]:
        parts.append(f'Your goal is to {project["goal"].removeprefix("to ")}.')
    if project["progress"]:
        parts.append(f'Your last update was "{project["progress"]}".')
    return " ".join([*parts, _next(project)])


class ProjectsTool(Tool):
    name = "projects"
    description = "Keep goals, progress and ordered tasks for named projects in this session."
    answers_directly = True

    def __init__(self, memory):
        self.memory = memory

    def match(self, text: str) -> dict | None:
        t = " ".join(text.split()).rstrip(".!?").strip()
        for op, pattern in _READ.items():
            if re.fullmatch(pattern, t, re.I):
                return {"op": op}
        named = re.fullmatch(r"(?:show project|where did we leave off (?:on|with) project) (.+)", t, re.I)
        if named:
            return {"op": "summary", "value": named[1]}
        for op, pattern in _WRITE.items():
            m = re.fullmatch(rf"(?:{pattern})(?:[,: ]+(.+))?", t, re.I)
            if m:
                return {"op": op, "value": (m[1] or "").strip()}
        task = re.fullmatch(r"(complete|reopen|mark|edit) project task(?: number)? "
                            r"(\d{1,6}|[a-z]+)(?: (.+))?", t, re.I)
        if task:
            verb, number = task[1].lower(), task[2].lower()
            end = task[3] or ""
            if verb == "edit" and end.lower().startswith("to "):
                return {"op": "edit", "number": number, "value": end[3:].strip()}
            if (verb == "mark" and end.lower() in {"done", "complete"}) or (
                    verb in {"complete", "reopen"} and not end):
                return {"op": "reopen" if verb == "reopen" else "complete", "number": number}
            return {"op": "invalid"}
        return None

    def confirm_action_for(self, args: dict) -> str | None:
        return None if args["op"] in _READ else "project_change"

    def validate(self, args: dict) -> ToolResult | None:
        op = args["op"]
        value = args.get("value", "")
        if op == "invalid":
            return ToolResult(False, 'Say "complete project task one" or "edit project task one to" and the change.')
        if has_secret(value):
            return ToolResult(False, "Please leave passwords, keys and codes out of projects.")
        if "value" in args:
            limit = 64 if op in {"create", "switch", "delete", "summary"} else 400
            if not value or len(value) > limit:
                return ToolResult(False, f"Give me between 1 and {limit} characters for that.")

        revision, active, projects = self.memory.project_state(args["session"])
        if args.setdefault("revision", revision) != revision:
            return ToolResult(False, _CHANGED)
        if op in _READ and not value:
            return None
        if op == "create":
            if _key(value) in projects:
                return ToolResult(False, f'Project {value} exists. Say "switch to project {value}".')
            return None
        key = _key(value) if op in {"switch", "delete", "summary"} else active
        if key not in projects:
            return ToolResult(False, _EMPTY if key is None else 'No exact match. Say "list my projects".')
        project = projects[key]
        args["name"] = project["name"]
        if "number" in args:
            n = args["number"]
            index = (int(n) if n.isdecimal() else _NUMBER.get(n, 0)) - 1
            if not 0 <= index < len(project["tasks"]):
                return ToolResult(False, 'No such task. Say "list project tasks" for the numbers.')
            task = project["tasks"][index]
            if op == "complete" and project.get("plan") and any(not t["done"] for t in project["tasks"][:index]):
                return ToolResult(False, "Finish the earlier plan steps first.")
            if op != "edit" and task["done"] == (op == "complete"):
                return ToolResult(False, "That task is already complete." if task["done"] else
                                  "That task is already open.")
            args.update(index=index, task=task["text"])
        return None

    def describe(self, args: dict) -> str:
        op, value = args["op"], args.get("value")
        if op == "create":
            return f'create project "{value}" and make it active'
        name = args["name"]
        if op == "delete":
            return f'delete project "{name}" and all its saved tasks, goal and progress'
        if op == "switch":
            return f'switch to project "{name}"'
        if op in {"goal", "progress"}:
            return f'set the {op} for "{name}" to "{value}"'
        if op == "add":
            return f'add "{value}" to project "{name}"'
        change = f'{op} task {args["index"] + 1}, "{args["task"]}", in "{name}"'
        return change + (f' to "{value}"' if op == "edit" else "")

    def run(self, args: dict) -> ToolResult:
        session, op, value = args["session"], args["op"], args.get("value", "")
        revision, active, projects = self.memory.project_state(session)
        if revision != args["revision"]:
            return ToolResult(False, _CHANGED)
        if op == "list":
            names = [p["name"] + (" (active)" if k == active else "") for k, p in projects.items()]
            return ToolResult(True, "Your projects. " + ", ".join(names) + "." if names else _EMPTY)
        if op in _READ:
            project = projects.get(_key(value) if value else active)
            if not project:
                return ToolResult(True, _EMPTY)
            if op in {"summary", "plan"}:
                return ToolResult(True, _summary(project))
            if op == "tasks" and project["tasks"]:
                items = [f'{i}. {"Done" if task["done"] else "Open"}. {task["text"]}.'
                         for i, task in enumerate(project["tasks"], 1)]
                return ToolResult(True, f'{project["name"]}. ' + " ".join(items))
            return ToolResult(True, f'{project["name"]}. ' + _next(project))

        if op == "create":
            active = _key(value)
            projects[active] = {"name": value, "goal": "", "progress": "", "tasks": []}
            reply = f'Project {value} is active. Say "set project goal" to give it a goal.'
        elif op == "switch":
            active = _key(value)
            reply = _summary(projects[active])
        elif op == "delete":
            del projects[_key(value)]
            if active == _key(value):
                active = None
            reply = f'Deleted project {args["name"]}.'
        else:
            project = projects[active]
            if op in {"goal", "progress"}:
                project[op] = value
                reply = f'Saved the {op} for {project["name"]}.'
            elif op == "add":
                project["tasks"].append({"text": value, "done": False})
                reply = f'Added task {len(project["tasks"])} to {project["name"]}.'
            else:
                task = project["tasks"][args["index"]]
                if op == "edit":
                    task["text"] = value
                else:
                    task["done"] = op == "complete"
                reply = f'Task {args["index"] + 1} updated. ' + _next(project)
        if not self.memory.save_projects(session, revision, active, projects):
            return ToolResult(False, _CHANGED)
        return ToolResult(True, reply)
