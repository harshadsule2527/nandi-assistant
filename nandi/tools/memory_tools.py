"""Memory tools: save a fact, recall what Nandi knows, or forget a fact.

All are safe (they only touch Nandi's own long-term store). Automatic retrieval
also happens on every chat turn; these give the user direct control:
    "remember that my sister's birthday is June 3"
    "for future reference, I'm vegetarian" / "I'm vegetarian, keep that in mind"
    "what do you know about my sister"
    "forget that my car is a blue Honda"  /  "forget about my car"
"""

from __future__ import annotations

import re

from .base import Tool, ToolResult, function_spec

_REMEMBER_RE = re.compile(
    # A bare "note ..." is not claimed: speech-to-text writes "Notepad" as
    # "Note pad", and "Note pad is not open yet" is not a fact to save.
    r"^\s*(?:(?:remember|keep\s+in\s+mind)\s+(?:that\s+)?"
    r"|(?:note|note\s+down|make\s+a\s+note)\s+that\s+"
    r"|(?:note\s+down|make\s+a\s+note\s+of)\s+)(?P<fact>.+)$",
    re.IGNORECASE,
)
# The fact first or last, around a phrase that can only mean "save this": "for future reference,
# I'm vegetarian", "I'm vegetarian, for future reference", "my favourite colour is green, keep
# that in mind for later". These used to depend on the model choosing the tool, which a 7B
# stopped doing reliably as more tools were added (eval case mem-5).
_FUTURE_REF = r"for\s+(?:your\s+)?future\s+reference"
_REMEMBER_LEAD_RE = re.compile(rf"^\s*(?:just\s+)?{_FUTURE_REF}\s*[,:-]?\s+(?P<fact>.+?)\s*$", re.IGNORECASE)
_REMEMBER_TAIL_RE = re.compile(
    rf"^\s*(?P<fact>.+?)\s*[,;.-]?\s+(?:(?:please\s+|so\s+)?(?:keep\s+(?:that|this|it)\s+in\s+mind"
    rf"(?:\s+for\s+(?:later|the\s+future|next\s+time))?|{_FUTURE_REF}))\s*[.!]?\s*$",
    re.IGNORECASE,
)
_RECALL_RE = re.compile(
    r"^\s*(?:what\s+do\s+you\s+(?:know|remember)\s+about|recall|what\s+did\s+i\s+tell\s+you\s+about)"
    r"\s+(?P<topic>.+?)\s*\??\s*$",
    re.IGNORECASE,
)
# "forget it" / "forget that" on their own are conversation, not a request.
_FORGET_RE = re.compile(
    r"^\s*(?:please\s+)?forget\s+(?:what\s+i\s+(?:said|told\s+you)\s+about\s+|about\s+|that\s+)"
    r"(?P<topic>(?!(?:it|that|this)\s*[.!]?\s*$).+?)\s*[.!]?\s*$",
    re.IGNORECASE,
)


NO_SECRETS = ("I don't keep passwords, keys or codes in my memory. A password manager is the "
              "safe place for them.")


class RememberTool(Tool):
    name = "remember"
    description = "Save a fact to long-term memory."
    confirm_action = None  # safe: writes only to Nandi's own memory

    def __init__(self, ltm):
        self.ltm = ltm

    def describe(self, args: dict) -> str:
        return f'remember "{args["fact"]}"'

    def match(self, text: str) -> dict | None:
        m = _REMEMBER_RE.match(text) or _REMEMBER_LEAD_RE.match(text) or _REMEMBER_TAIL_RE.match(text)
        if not m:
            return None
        fact = m.group("fact").strip().rstrip(".!,;").strip().strip('"\'')
        return {"fact": fact} if fact else None

    def functions(self) -> list[dict]:
        return [function_spec(
            "remember",
            "Save a fact or preference about the user to long-term memory, when they ask you to "
            "remember something.",
            {"fact": {"type": "string", "description": "The fact, as a full sentence."}},
            ["fact"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        fact = str(arguments.get("fact", "")).strip()
        return {"fact": fact} if fact else None

    def validate(self, args: dict) -> ToolResult | None:
        from ..redact import has_secret
        if has_secret(args.get("fact", "")):
            return ToolResult(False, NO_SECRETS)
        return None

    def run(self, args: dict) -> ToolResult:
        invalid = self.validate(args)
        if invalid is not None:
            return invalid
        rid = self.ltm.add(args["fact"], meta={"source": "user"})
        return ToolResult(True, "Got it - I'll remember that.", {"id": rid})


class RecallTool(Tool):
    name = "recall"
    description = "Recall facts from long-term memory."
    confirm_action = None  # read-only

    def __init__(self, ltm, top_k: int = 4, min_score: float | None = None):
        self.ltm = ltm
        self.top_k = top_k
        self.min_score = min_score  # None = the embedder's own threshold

    def match(self, text: str) -> dict | None:
        m = _RECALL_RE.match(text)
        if not m:
            return None
        topic = m.group("topic").strip().strip('"\'')
        return {"topic": topic} if topic else None

    def run(self, args: dict) -> ToolResult:
        hits = self.ltm.search(args["topic"], k=self.top_k, min_score=self.min_score)
        if not hits:
            return ToolResult(True, f"I don't have anything saved about \"{args['topic']}\".")
        lines = ["Here's what I remember:"]
        lines.extend(f"  - {h.text}" for h in hits)
        return ToolResult(True, "\n".join(lines), {"count": len(hits)})


class CorrectMemoryTool(Tool):
    """Speak both versions before a correction. No model-callable function."""

    name = "correct_memory"
    description = "Correct one explicitly selected fact in long-term memory."
    confirm_action = "correct_memory"
    answers_directly = True

    def __init__(self, ltm):
        self.ltm = ltm

    def match(self, text: str) -> dict | None:
        t = " ".join(text.split()).rstrip(".!?")
        prefix = r"correct (?:my )?(?:memory|saved fact) about"
        m = re.fullmatch(prefix + r" (.+?) (?:to|with) (.+)", t, re.I)
        if m:
            return {"topic": m[1], "replacement": m[2]}
        if re.match(prefix + r"\b", t, re.I):
            return {}
        return None

    def validate(self, args: dict) -> ToolResult | None:
        from ..redact import has_secret
        if self.ltm is None:
            return ToolResult(False, "Long-term memory is turned off.")
        if not args:
            return ToolResult(False, 'Say "correct memory about", the topic, then "to" and the new fact.')
        if has_secret(args["topic"]) or has_secret(args["replacement"]):
            return ToolResult(False, NO_SECRETS)
        if len(args["replacement"]) > 400:
            return ToolResult(False, "Please shorten the new fact to 400 characters or fewer.")
        hits = self.ltm.search(args["topic"], k=1)
        if not hits:
            return ToolResult(False, "I couldn't find that memory. Nothing changed.")
        hit = hits[0]
        if args.setdefault("original", (hit.id, hit.text)) != (hit.id, hit.text):
            return ToolResult(False, "The matching memory changed. Please ask again.")
        return None

    def describe(self, args: dict) -> str:
        return f'replace the saved fact "{args["original"][1]}" with "{args["replacement"]}"'

    def run(self, args: dict) -> ToolResult:
        if not self.ltm.correct(*args["original"], args["replacement"]):
            return ToolResult(False, "That memory changed or the new fact already exists. Nothing was replaced.")
        return ToolResult(True, "Updated the saved fact. Your chat history is unchanged.")


class ForgetTool(Tool):
    name = "forget"
    description = "Delete a fact from long-term memory."
    # Only touches Nandi's own memory and says exactly what it removed. Add
    # "forget_memory" to [confirmation] require_for to be asked first.
    confirm_action = "forget_memory"

    def __init__(self, ltm):
        self.ltm = ltm

    def match(self, text: str) -> dict | None:
        m = _FORGET_RE.match(text)
        if not m:
            return None
        topic = m.group("topic").strip().strip('"\'')
        return {"topic": topic} if topic else None

    def functions(self) -> list[dict]:
        return [function_spec(
            "forget",
            "Delete a saved fact from long-term memory, when the user asks you to forget something "
            "they told you earlier.",
            {"topic": {"type": "string", "description": "The fact to forget, or what it is about."}},
            ["topic"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        topic = str(arguments.get("topic", "")).strip()
        return {"topic": topic} if topic else None

    def _find(self, topic: str):
        hits = self.ltm.search(topic, k=1)
        return hits[0] if hits else None

    def validate(self, args: dict) -> ToolResult | None:
        hit = self._find(args["topic"])
        if hit is None:
            return ToolResult(False, f"I don't have anything saved about \"{args['topic']}\".")
        if "found" in args and args["found"] != {"id": hit.id, "text": hit.text}:
            return ToolResult(False, "The matching memory changed. Please ask again before I forget anything.")
        args["found"] = {"id": hit.id, "text": hit.text}
        return None

    def describe(self, args: dict) -> str:
        found = args.get("found")
        if found:
            return f"forget \"{found['text']}\""
        hit = self._find(args["topic"])
        return f"forget \"{hit.text}\"" if hit else f"forget \"{args['topic']}\""

    def run(self, args: dict) -> ToolResult:
        found = args.get("found")
        if found is not None:
            self.ltm.delete(found["id"])
            return ToolResult(True, f"Okay, I've forgotten: \"{found['text']}\".", {"id": found["id"]})
        hit = self._find(args["topic"])
        if hit is None:
            return ToolResult(False, f"I don't have anything saved about \"{args['topic']}\".")
        self.ltm.delete(hit.id)
        return ToolResult(True, f"Okay, I've forgotten: \"{hit.text}\".", {"id": hit.id})
