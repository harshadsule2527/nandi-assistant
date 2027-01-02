"""Supervised, session-scoped workflows. Only typed built-in operations can run."""

from datetime import date
import sqlite3

from . import workflow_plan
from .base import Tool, ToolResult
from .document_summary import Sources


_CHANGED = 'The workflow changed. Say "show my workflow" to review it.'
_RESUME = 'Say "resume workflow" to try this step again or "cancel workflow" to stop.'
_UNCERTAIN = ('A step is running or its result is unverified. I will not repeat it. '
              'Check the result before cancelling the remaining workflow.')
_STORAGE = "I couldn't verify workflow progress. Check the result and say \"show my workflow\"."
_PLAN = {"show", "schedule", "resources", "start"}
_DOCS = {"index", "list_docs", "summary", "search", "meeting"}


def _outline(steps):
    return " ".join(f'{i}. {step["label"]}.' for i, step in enumerate(steps, 1))


def _status(state):
    if not state:
        return "No workflow in this session."
    if "completed" in state:
        return f'Workflow complete. All {state["completed"]} steps finished.'
    index, steps = state["index"], state["steps"]
    hint = _UNCERTAIN if state.get("running") else 'Say "resume workflow" to continue.'
    return f'{index} of {len(steps)} steps complete. Next is step {index + 1}. {_outline(steps)} {hint}'


def _operation(step, state, voice):
    """Construct fresh, narrow arguments. Never dispatch a string or a stored tool call."""
    kind = step["kind"]
    if kind in _PLAN:
        return "task_plan", dict(op=kind)
    if kind == "calendar":
        return "calendar_read", dict(window=step["day"], conflicts=step["conflicts"])
    if kind == "list_alerts":
        return "reminders", dict(op="list")
    if kind == "alert":
        return "reminders", dict(op="create", task=step["task"], when="fixed", confirmed_clock=step["due"])
    if kind == "list_docs":
        return "documents", dict(op="list")
    if kind == "index":
        return "documents", dict(op="index", value=step["file"])
    if kind == "search":
        return "documents", dict(op="search", value=step["query"])
    if kind == "summary":
        return "documents", dict(op="summary", source=step["source"], topic=step["topic"], plan=step["plan"],
                                 name=step["name"], save=step["save"], notepad=False, voice_summary=voice)
    if kind == "meeting":
        return "documents", dict(op="meeting", action="prepare", day=step["day"], clock=step["clock"],
                                 topic=step["topic"], docs=step["docs"], lead=None, voice_summary=voice)
    if kind == "notepad":
        ref = state["draft"]
        args = dict(op="app", action="draft", app="notepad", draft=ref["name"], draft_id=ref["id"])
        if "sources" in ref:
            revision, names, plan = ref["sources"]
            args["summary_sources"] = Sources(revision, tuple(names), plan)
        if "meeting" in ref:
            args["meeting"] = ref["meeting"]
        return "desktop_workspace", args
    raise ValueError("Unsupported operation")


def _record(state, step, request, result):
    state["index"] += 1
    state.pop("draft", None)
    if step["kind"] == "index":
        state["documents"] = request["revision"] + 1
    if state["index"] < len(state["steps"]) and state["steps"][state["index"]]["kind"] == "notepad":
        ref = dict(name=request["name"].casefold(), id=result.data["draft_id"])
        if sources := request.get("sources"):
            ref["sources"] = [sources.revision, list(sources.names), sources.plan_version]
        if step["kind"] == "meeting":
            ref["meeting"] = dict(starts=request["starts"], calendar_key=request["calendar_key"])
        state["draft"] = ref


class WorkflowTool(Tool):
    name = "workflow"
    description = "Plan and review a sequence of local actions."
    answers_directly = True

    def __init__(self, config, memory, tools):
        self.config = config
        self.memory = memory
        self.tools = {t.name: t for t in tools if t.name in {
            "task_plan", "documents", "desktop_workspace", "calendar_read", "reminders"}}

    def match(self, text):
        return workflow_plan.match(text)

    def confirm_action_for(self, args):
        if args["op"] in {"create", "cancel"} or args.get("write"):
            return "workflow_change"
        return None

    def describe(self, args):
        if args["op"] == "create":
            return (f'save this {len(args["steps"])}-step workflow locally and begin in order? '
                    f'{_outline(args["steps"])} I will ask separately before each change. Start')
        state = args["state"]
        if args["op"] == "cancel":
            extra = " A running step may still finish." if state.get("running") else ""
            return f'clear this workflow and stop remaining steps? Completed actions stay in place.{extra} Clear it'
        detail = self.tools[args["tool"]].describe(args["request"])
        return f'run step {state["index"] + 1} of {len(state["steps"])} and {detail}'

    def validate(self, args):
        if not self.config.get("privacy", "local_only", default=True):
            return ToolResult(False, "Workflows require local-only mode.")
        if args["op"] == "invalid":
            number = f'I couldn\'t plan step {args["number"]}. ' if "number" in args else ""
            return ToolResult(False, number + workflow_plan.HELP)
        try:
            return self._prepare(args)
        except (KeyError, TypeError, ValueError, OSError, sqlite3.Error):
            return ToolResult(False, _STORAGE)

    def _prepare(self, args):
        session, op = args["session"], args["op"]
        revision, state = self.memory.workflow(session)
        if args.setdefault("revision", revision) != revision or args.setdefault("state", state) != state:
            return ToolResult(False, _CHANGED)
        if op == "status":
            return None
        if op == "create":
            if state and "completed" not in state:
                return ToolResult(False, 'A workflow is unfinished. Say "resume workflow" or "cancel workflow".')
            if args["day"] != date.today().isoformat():
                return ToolResult(False, "The day changed. Please request a new workflow.")
            if any(s["kind"] in _DOCS for s in args["steps"]):
                rev, approved = self.memory.document_access(session)
                if args.setdefault("documents", rev) != rev:
                    return ToolResult(False, "Document approvals changed. Please request a fresh workflow.")
                args["steps"] = workflow_plan.prerequisites(args["steps"], approved)
                if len(args["steps"]) > 6:
                    return ToolResult(False, "Including document approvals, this needs more than six steps.")
            if any(s["kind"] in _PLAN or s.get("plan") for s in args["steps"]):
                version, active, projects = self.memory.project_state(session)
                if not projects.get(active, {}).get("plan"):
                    return ToolResult(False, "Choose an active plan before creating this workflow.")
                if args.setdefault("project", version) != version:
                    return ToolResult(False, "The active plan changed. Please ask again.")
            return None
        if not state:
            return ToolResult(False, _status(state))
        if op == "cancel":
            return None
        if "completed" in state:
            return ToolResult(False, _status(state))
        if state.get("running"):
            return ToolResult(False, _UNCERTAIN)
        step = state["steps"][state["index"]]
        kind = step["kind"]
        if kind in {"calendar", "meeting"} and state["day"] != date.today().isoformat():
            return ToolResult(False, "The day changed. Cancel this workflow and request fresh dates.")
        if kind in _PLAN or step.get("plan"):
            if self.memory.project_state(session)[0] != state["project"]:
                return ToolResult(False, "The active plan changed. Cancel this workflow and review a new one.")
        if kind in _DOCS and "documents" in state and self.memory.document_access(session)[0] != state["documents"]:
            return ToolResult(False, "Document approvals changed. Cancel and review a new workflow.")
        if "request" not in args:
            name, request = _operation(step, state, args.get("voice", False))
            request["session"] = session
            args.update(tool=name, request=request)
        tool, request = self.tools[args["tool"]], args["request"]
        if problem := tool.validate(request):
            return ToolResult(False, f'Step {state["index"] + 1} paused. {problem.message} {_RESUME}')
        if kind in _PLAN and request["version"][1] != state["project"]:
            return ToolResult(False, _CHANGED)
        if step.get("plan") and request["sources"].plan_version != state["project"]:
            return ToolResult(False, _CHANGED)
        args["write"] = kind == "alert" or bool(tool.confirm_action_for(request))
        if kind in _DOCS and "documents" in state and request.get("revision", state["documents"]) != state["documents"]:
            return ToolResult(False, _CHANGED)
        return None

    def run(self, args, *, cancelled=lambda: False):
        try:
            if problem := self.validate(args):
                return problem
            session, revision, state = args["session"], args["revision"], args["state"]
            if args["op"] == "status":
                return ToolResult(True, _status(state))
            if cancelled():
                return ToolResult(False, "Workflow interrupted.")
            if args["op"] == "cancel":
                if not self.memory.save_workflow(session, revision, {}):
                    return ToolResult(False, _CHANGED)
                return ToolResult(True, "Workflow cleared. Completed actions are unchanged.")
            if args["op"] == "create":
                state = dict(steps=args["steps"], day=args["day"], index=0, project=args.get("project"))
                if "documents" in args:
                    state["documents"] = args["documents"]
                message = "Workflow saved."
            else:
                step = state["steps"][state["index"]]
                tool, request = self.tools[args["tool"]], args["request"]
                # Claim before any side effect. A crash between the effect and checkpoint
                # leaves a visible, non-replayable step. Read-only steps can safely rerun.
                if args["write"]:
                    if not self.memory.save_workflow(session, revision, dict(state, running=True)):
                        return ToolResult(False, _CHANGED)
                    revision += 1
                if cancelled():
                    result = ToolResult(False, "Interrupted before execution.")
                elif tool.name == "desktop_workspace":
                    result = tool.run(request, cancelled=cancelled)
                else:
                    result = tool.run(request)
                if not result.ok:
                    if result.data and result.data.get("unverified"):
                        return ToolResult(False, f"{result.message} {_UNCERTAIN}")
                    if args["write"] and not self.memory.save_workflow(session, revision, state):
                        return ToolResult(False, _CHANGED)
                    return ToolResult(False, f'Step {state["index"] + 1} paused. {result.message} {_RESUME}')
                _record(state, step, request, result)
                message = f'Step {state["index"]} complete. {result.message}'
            # Discard task text, document names and reminder details once the last step succeeds.
            complete = state["index"] == len(state["steps"])
            checkpoint = {"completed": state["index"]} if complete else state
            if not self.memory.save_workflow(session, revision, checkpoint):
                return ToolResult(False, _STORAGE)
            if complete:
                return ToolResult(True, f"{message} Workflow complete.")
            return ToolResult(True, message, {"advance": revision + 1})
        except Exception:
            # Private child errors may contain filenames or reminder text.
            return ToolResult(False, _STORAGE)
