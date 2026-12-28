"""Session-scoped conversational defaults. Only fixed choices can enter the prompt."""

import re

from .base import Tool, ToolResult


# First value is the fallback for missing or invalid settings.
CHOICES = {
    "tone": {
        "warm": "Sound like a warm, grounded friend. Avoid flattery.",
        "direct": "Be straightforward and matter-of-fact. Skip small talk.",
        "playful": "Use occasional gentle wit when welcome. Never joke about distress.",
    },
    "length": {
        "short": "Lead with the answer in one or two short sentences.",
        "balanced": "Give the answer and a brief reason.",
        "detailed": "The user prefers detail. Explain the reasoning with a concrete example when useful.",
    },
    "language": {
        "auto": "Match the user's language.",
        "english": "Reply in English by default, even to mixed-language questions.",
        "hinglish": "Reply in conversational Roman Hinglish.",
    },
    "suggestions": {
        "contextual": "When planning, offer at most one useful next step.",
        "requested": "Only suggest next steps or advice when explicitly requested.",
    },
}


def preferences(config, saved: dict) -> dict:
    result = {}
    for key, choices in CHOICES.items():
        default = config.get("personality", key)
        value = saved.get(key)
        result[key] = next((v for v in (value, default) if isinstance(v, str) and v in choices),
                           next(iter(choices)))
    return result


def model_text(profile: dict, text: str) -> str:
    """Reinforce language at inference only. Leave command parsing and stored text intact."""
    if re.search(r"\b(?:english|hindi|hinglish|translate|translation|only|exactly|verbatim|sirf|"
                 r"remember|remind|save|forget|yaad|repeat|quote|code|json)\b", text, re.I):
        return text
    if profile["language"] == "hinglish":
        return text + "\n\nRoman Hinglish mein jawab do. Hindi ko English letters mein likho."
    if profile["language"] == "english":
        return text + "\n\nAnswer in English."
    return text


def guidance(profile: dict, text: str) -> str:
    rules = [CHOICES[k][v] for k, v in profile.items()]
    rules.append("A specific request this turn overrides style defaults. When someone shares a "
                 "setback, acknowledge what happened before offering help. Never pretend to "
                 "have seen, done or remembered something without evidence.")
    if re.search(r"\b(?:just listen|no advice|only listen|bas suno|advice mat dena)\b", text, re.I):
        rules.append("Just listen. Acknowledge the feeling briefly without advice, questions or jokes. "
                     "Speak to the user, never repeat their request back to them.")
    if profile["language"] == "hinglish":
        rules.append("Hindi aur English mix karke Roman letters mein jawab do, even when the question "
                     "is in English. Example: 'Why is the sky blue?' -> 'Hawa mein blue light zyada "
                     "scatter hoti hai, isliye aasman neela dikhta hai.' Follow an explicit request "
                     "for a different language or a precise output format.")
    return " ".join(rules)


class ReplyPreferencesTool(Tool):
    """Direct commands only. No model function, automatic inference or free-form instructions."""

    name = "reply_preferences"
    description = "Review, change or reset how Nandi replies in this session."
    answers_directly = True

    def __init__(self, config, memory):
        self.config = config
        self.memory = memory

    def match(self, text: str) -> dict | None:
        t = " ".join(text.lower().split()).rstrip(".?!")
        if t in {"show my reply preferences", "what are my reply preferences", "how do you reply to me"}:
            return {"op": "show"}
        if t == "reset my reply preferences":
            return {"op": "reset"}
        if t in {"keep replies short", "short replies please", "jawab chhote rakho"}:
            return {"op": "set", "key": "length", "value": "short"}
        if t in {"only give advice when i ask", "only suggest things when i ask"}:
            return {"op": "set", "key": "suggestions", "value": "requested"}
        if t in {"hinglish mein baat karo", "hinglish mein bolo"}:
            return {"op": "set", "key": "language", "value": "hinglish"}
        match = re.fullmatch(r"set (?:my |your )?reply (tone|length|language|suggestions) to (.+)", t)
        if match:
            key, value = match.groups()
            return {"op": "set", "key": key, "value": value}
        return None

    def validate(self, args: dict) -> ToolResult | None:
        if args["op"] == "set" and args["value"] not in CHOICES[args["key"]]:
            return ToolResult(False, "Choose one of these options. " + ", ".join(CHOICES[args["key"]]) + ".")
        return None

    def confirm_action_for(self, args: dict) -> str | None:
        return None if args["op"] == "show" else "reply_preferences"

    def describe(self, args: dict) -> str:
        if args["op"] == "reset":
            return "reset your reply preferences to the configured defaults"
        if args["op"] == "show":
            return "read your reply preferences"
        return f"save {args['value']} as your reply {args['key']} for this session"

    def run(self, args: dict) -> ToolResult:
        session = args["session"]
        if args["op"] == "set":
            self.memory.set_reply_preference(session, args["key"], args["value"])
            return ToolResult(True, f"Saved. Reply {args['key']} is now {args['value']}.")
        if args["op"] == "reset":
            self.memory.reset_reply_preferences(session)
            return ToolResult(True, "Reply preferences reset. Your chat history is unchanged.")
        profile = preferences(self.config, self.memory.reply_preferences(session))
        return ToolResult(True, "Your reply preferences are " +
                          ", ".join(f"{k} {v}" for k, v in profile.items()) + ".")
