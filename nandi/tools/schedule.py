"""Read-only time arithmetic for two stated commitments and local calendar events."""

import re
from datetime import datetime, timedelta

from .base import Tool, ToolResult


def say_time(when: datetime) -> str:
    hour = when.hour % 12 or 12
    suffix = "am" if when.hour < 12 else "pm"
    return f"{hour} {suffix}" if when.minute == 0 else f"{hour}:{when.minute:02d} {suffix}"


def first_conflict(events: list[dict], *, after: datetime | None = None) -> str | None:
    """First overlapping pair in start order. Ignore dates without times and empty intervals."""
    previous = None
    for event in events:
        start, end = event["start"], event["end"]
        if event["all_day"] or end <= start or (after and end <= after):
            continue
        if previous and start < previous["end"]:
            seconds = (min(previous["end"], end) - start).total_seconds()
            minutes = int(seconds // 60)
            duration = ("less than a minute" if not minutes else
                        f"{minutes} minute{'s' if minutes != 1 else ''}")
            a = previous.get("summary") or "An event"
            b = event.get("summary") or "another event"
            return f"Calendar conflict. {a} and {b} overlap for {duration}."
        previous = event
    return None


# Explicit same-day times only. Avoid inferring dates, zones or the end of the second event.
_CLOCK = r"(?:(?:0?[1-9]|1[0-2])(?::[0-5]\d)?\s*[ap]m|(?:[01]?\d|2[0-3]):[0-5]\d)"
_EVENT = r"(?:(?:my|the|a|an|next|first|second|another|team|design|project|client|video) )*" \
         r"(?:review|meeting|call|appointment|interview|event|session|class|demo|standup|workshop)"
_PAIR = re.compile(
    rf"(?:check (?:for )?(?:a )?(?:conflict|overlap)[:, ]+)?{_EVENT} "
    rf"(?:starts? |is )?at (?P<first>{_CLOCK})[, ]+(?:(?:and )?(?:lasts?|runs?) )?"
    rf"(?:for )?(?P<duration>[1-9]\d{{0,2}}) ?(?P<unit>minutes?|mins?|hours?|hrs?)"
    rf"[,;. ]+(?:and |then )?{_EVENT} (?:starts? |is )?at (?P<second>{_CLOCK})"
    r"(?:[, ]+(?:(?:and )?(?:lasts?|runs?) )?(?:for )?(?P<length>[1-9]\d{0,2}) ?minutes?)?[.?!, ]*"
    r"(?P<ask>(?:(?:do |is |will |any |spot |check |does |can |how |what |suggest |"
    r"are |conflict|overlap)[^0-9]{0,130})?)", re.I)

# Only accept an explicit total and a list of minute costs. Reject mixed units,
# parallel tasks, fractions and extra numbers instead of silently skipping terms.
_MIN = r"([1-9]\d{0,3}) ?(?:minutes?|mins?)"
_COST = rf"(?:[a-z]+ ){{0,4}}{_MIN}(?: [a-z]+){{0,4}}"
_BUDGET = re.compile(
    rf"(?:i have |mere paas ){_MIN}(?: available| hain| hai)?[,. ]+"
    rf"(?P<costs>[^?.!]{{1,150}}?)(?: ke baad)?[?.!, ]+"
    r"(?:how many minutes (?:are left|remain)|kitne minute[s]? (?:bachenge|bache|bache hain))"
    r"[?.! ]*(?P<only>(?:give |just |only )*(?:the )?number|sirf number (?:batao|bolo))?[?.! ]*")


def _budget(t: str) -> dict | None:
    match = _BUDGET.fullmatch(t)
    if not match:
        return None
    costs = match["costs"]
    if re.search(r"\b(?:hours?|hrs?|seconds?|ghante|parallel|while|during|overlap|not|or|skip|"
                 r"simultaneously|twice|each|half|saved|extra|plus|instead|nahi|bina|ya)\b", costs):
        return None
    terms = re.split(r", *(?:(?:then|and|aur) )?| (?:and|aur|then) ", costs)
    parts = [re.fullmatch(_COST, term) for term in terms]
    if not all(parts):
        return None
    return {"remaining": int(match[1]) - sum(int(m[1]) for m in parts),
            "only": bool(match["only"]), "mixed": t.startswith("mere paas")}


def _minutes(value: str) -> int:
    t = value.replace(" ", "").lower()
    hour, _, minute = t.rstrip("apm").partition(":")
    h = int(hour)
    if t.endswith("m"):
        h = h % 12 + (12 if t.endswith("pm") else 0)
    return h * 60 + int(minute or 0)


class ScheduleTool(Tool):
    name = "schedule_check"
    description = "Check for a time conflict or calculate remaining minutes."
    answers_directly = True

    def match(self, text: str) -> dict | None:
        t = " ".join(text.lower().split())
        if t.startswith(("i have ", "mere paas ")):
            return _budget(t)
        if not re.search(r"\b(?:conflicts?|overlaps?|clash|double booked)\b", t):
            return None
        match = _PAIR.fullmatch(t)
        if not match:
            return None
        duration = int(match["duration"]) * (60 if match["unit"].startswith("h") else 1)
        return {"first": _minutes(match["first"]), "duration": duration,
                "second": _minutes(match["second"]),
                "length": int(match["length"]) if match["length"] else None,
                "only": bool(re.search(r"(?:just|only) (?:the )?number", match["ask"])),
                "suggest": bool(re.search(r"\b(?:suggest|option|solution|resolve|fix)\b", match["ask"])
                                and not re.search(r"\b(?:no|don't|do not) suggest", match["ask"]))}

    def run(self, args: dict) -> ToolResult:
        if "remaining" in args:
            left = args["remaining"]
            if args["only"]:
                return ToolResult(True, str(left))
            if args["mixed"]:
                return ToolResult(True, f"{left} minute bache hain." if left >= 0
                                  else f"{-left} minute aur chahiye.")
            unit = "minute" if abs(left) == 1 else "minutes"
            return ToolResult(True, f"{left} {unit} left." if left >= 0 else f"You're {-left} {unit} over.")
        end = args["first"] + args["duration"]
        if args["second"] < args["first"] or end >= 1440:
            return ToolResult(False, "Which day does each event start on? I need that to compare them.")
        finish = say_time(datetime(2000, 1, 1) + timedelta(minutes=end))
        gap = end - args["second"]
        if args["only"] and (args["length"] or gap <= 0):
            return ToolResult(True, str(max(0, min(gap, args["length"] or 0))))
        if gap <= 0:
            return ToolResult(True, f"No overlap. The first event ends at {finish}.")
        message = f"There's a conflict. The second event starts {gap} minute{'s' if gap != 1 else ''} " \
                  f"before the first ends at {finish}."
        if args["length"]:
            overlap = min(gap, args["length"])
            message = f"The events overlap for {overlap} minute{'s' if overlap != 1 else ''}."
        if args["suggest"]:
            message += f" You could move the second start to {finish} if everyone is free."
        return ToolResult(True, message)
