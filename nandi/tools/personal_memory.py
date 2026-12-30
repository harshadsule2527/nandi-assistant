"""Session-local relationships and intentions. Only explicit commands can change them."""

import re
import unicodedata

from ..redact import has_secret
from .base import Tool, ToolResult


_CANDIDATE = re.compile(
    r"\b(?:personal|person|people|relationship|commitments?|promised?|catch\s+up)\b"
    r"|\b(?:my\s+(?:goals?|preference)|(?:complete|reopen|forget|delete|remove|show|list|review|read)"
    r"\s+(?:my\s+)?(?:open\s+)?goals?|remember\s+.+?\s+as|who\s+is\s+.+?\s+to\s+me)\b", re.I | re.S)
_CHANGED = "Personal memory changed while I was waiting. Please review it and ask again."
_HELP = ('Try "remember Riya as my sister", "add personal goal learn guitar", '
         '"save personal preference quiet mornings" or "add commitment for Riya to call back".')
_KINDS = {"people": "person", "goals": "goal", "preferences": "preference", "commitments": "commitment"}
_NUMBERS = dict(zip("one two three four five six seven eight nine ten".split(), range(1, 11)))
_PAGE = 5
_ADVICE_HELP = ('Choose up to five records for one answer. Try "Use personal memories 1 and 2 '
                'to plan my morning" or "Using my personal goals and preferences, where should I start?" '
                'Say "show my personal memory" to find record numbers.')
_ADVICE_LEAD = re.compile(r"^(?:(?:use|using|based on|give me advice using) (?:my )?personal "
                          r"(?=memor|records?|goals?|preferences?|people|commitments?)"
                          r"|personal advice using (?:my )?(?:personal )?)", re.I)
_ID = r"#?(?:\d{1,12}|" + "|".join(_NUMBERS) + r")\b"
_CATEGORY = r"(?:personal )?(?:goals|preferences|people|commitments)\b"
_JOIN = r"(?:, (?:and )?| and )"
RECORD_IDS = rf"{_ID}(?:{_JOIN}{_ID})*"
_SCOPE = re.compile(rf"(?:memor(?:y|ies)|records?) (?P<ids>{RECORD_IDS})"
                    rf"|(?P<categories>{_CATEGORY}(?:{_JOIN}{_CATEGORY})*)", re.I)
_QUESTION = re.compile(r"(?:[,:] +| to | (?=(?:what|how|when|where|why|which|should|can|could|help|"
                       r"give|suggest|plan)\b))(.+)", re.I)
_TIMING = re.compile(r"\b(before|after)\s+(?:(?:my|your|the|our)\s+)?(\w+)\b", re.I)


def personal_candidate(text: str) -> bool:
    """Conservative guard for dispatch and suppressing raw diagnostic text."""
    return bool(_CANDIDATE.search(text))


def _key(text):
    return unicodedata.normalize("NFKC", text).casefold()


def _number(value):
    return str(_NUMBERS.get(value.lower(), value))


def record_ids(text):
    return [_number(v.lstrip("#")) for v in re.findall(_ID, text, re.I)]


def _advice_request(text):
    """Only an explicit, bounded selection. Keep incomplete requests out of normal chat."""
    lead = _ADVICE_LEAD.match(text)
    if not lead:
        return None
    match = _SCOPE.match(text, lead.end())
    question = match and _QUESTION.fullmatch(text, match.end())
    if not question or not question[1].strip(".?! "):
        return {"op": "advice_help"}
    args = {"op": "advice", "question": question[1]}
    if match["ids"]:
        args["ids"] = record_ids(match["ids"])
    else:
        args["kinds"] = [_KINDS[v.lower().split()[-1]] for v in re.findall(_CATEGORY, match["categories"], re.I)]
    return args


def timing_conflict(records, answer):
    """Catch simple before/after inversions without interpreting a whole schedule."""
    saved = set(_TIMING.findall(" ".join(records).casefold()))
    for direction, anchor in _TIMING.findall(answer.casefold()):
        opposite = "before" if direction == "after" else "after"
        if (opposite, anchor) in saved and (direction, anchor) not in saved:
            return True
    return False


def advice_records(entries, args):
    """Build the review and model input from the same fields, without following unselected links."""
    if len(args["question"]) > 500 or has_secret(args["question"]):
        raise ValueError("Use a question of up to 500 characters without passwords, keys or codes.")
    if "ids" in args:
        ids = list(dict.fromkeys(args["ids"]))
        if any(i not in entries for i in ids):
            raise ValueError('I could not find every record. Check "show my personal memory" and try again.')
    else:
        ids = [i for i, entry in entries.items() if entry["kind"] in args["kinds"] and not entry.get("done")]
        if set(args["kinds"]) != {entries[i]["kind"] for i in ids}:
            raise ValueError("At least one selected category has no open records. Choose another selection.")
    if not 1 <= len(ids) <= 5:
        raise ValueError("Choose up to five records by number so you can review them before I answer.")
    records = []
    for i in ids:
        entry = entries[i]
        label = entry["kind"]
        if label == "person":
            label = "relationship with " + entry["name"]
        if entry.get("person") in ids:
            label += " for " + entries[entry["person"]]["name"]
        if entry.get("done"):
            label += " (completed)"
        record = f'{i}. {label}, {entry["text"]}'
        if has_secret(record):
            raise ValueError("I can't use a record that appears to contain a secret.")
        records.append(record)
    return records


def _person(entries, name):
    return next((i for i, e in entries.items()
                 if e["kind"] == "person" and _key(e["name"]) == _key(name)), None)


def _line(entries, i):
    entry = entries[i]
    label = entry["kind"]
    if label == "person":
        label = entry["name"]
    elif "person" in entry:
        label += " for " + entries[entry["person"]]["name"]
    status = " (done)" if entry.get("done") else ""
    return f'{i}. {label}, {entry["text"]}{status}.'


def personal_focus(memory, session, mixed, *, check_in_kind=None):
    """Prefer the category suggested today for a check-in follow-up. Otherwise promises first."""
    _, entries = memory.personal_state(session)
    kinds = ("goal", "commitment") if check_in_kind == "goal" else ("commitment", "goal")
    for kind in kinds:
        for number, entry in entries.items():
            if entry["kind"] == kind and not entry.get("done"):
                label = "personal goal" if kind == "goal" else "commitment"
                if "person" in entry:
                    name = entries[entry["person"]]["name"]
                    label = f"{name} ke liye commitment" if mixed else f"commitment to {name}"
                if check_in_kind:
                    detail = (f'Aapka {label} hai "{entry["text"]}".' if mixed else
                              f'Your {label} is "{entry["text"]}".')
                    if kind == "goal":
                        hint = ("Agar waqt hai, das minute ka ek chhota step lo." if mixed else
                                "If you have ten minutes, pick one small part to start.")
                    else:
                        hint = ("Agar kaam ho gaya hai, bolo" if mixed else "If it's finished, say")
                        hint += f' "Complete commitment {number}".'
                    return f"{detail} {hint}"
                return (f'Agla {label}, {entry["text"]}.' if mixed else
                        f'Consider your {label}, {entry["text"]}.')
    return ""


class PersonalMemoryTool(Tool):
    name = "personal_memory"
    description = "Review and maintain private people, commitments, goals and preferences."
    answers_directly = True

    def __init__(self, memory):
        self.memory = memory

    def match(self, text):
        text = " ".join(text.split())
        text = re.sub(r"^(?:(?:hey |hi )?nandi[ ,]+)?(?:please )?", "", text, flags=re.I)
        if advice := _advice_request(text):
            return advice
        text = text.rstrip(".!?").strip()
        if m := re.fullmatch(r"(?:show|list|review|read) (?:my )?(?:(open) )?"
                             r"(personal memory|personal memories|personal profile|(?:personal )?(?:people|goals|commitments)|"
                             r"personal preferences)(?: page (\d{1,6}))?", text, re.I):
            category = m[2].lower().removeprefix("personal ")
            return dict(op="list", kind=_KINDS.get(category), page=int(m[3] or 1), open=bool(m[1]))
        if re.fullmatch(r"meri personal memory dikhao", text, re.I):
            return dict(op="list", page=1)
        if m := re.fullmatch(r"who is (.+?) to me(?: page (\d{1,6}))?", text, re.I):
            return dict(op="person", name=m[1], page=int(m[2] or 1))
        if m := re.fullmatch(r"(?:show person|what is my relationship with|(?:help me )?catch up with|"
                             r"what did i promise|what have i promised) (.+?)(?: page (\d{1,6}))?", text, re.I):
            return dict(op="person", name=m[1], page=int(m[2] or 1))
        if re.fullmatch(r"(?:clear|erase|forget) (?:all )?(?:my )?personal memor(?:y|ies)", text, re.I):
            return dict(op="clear")
        if m := re.fullmatch(r"(?:forget|delete|remove) person (.+)", text, re.I):
            return dict(op="forget", name=m[1])
        if m := re.fullmatch(r"(edit|correct|change|rename) personal memory #?(\w+) to (.+)", text, re.I):
            return dict(op="rename" if m[1].lower() == "rename" else "edit", id=_number(m[2]), text=m[3])
        if m := re.fullmatch(r"(complete|reopen|forget|delete|remove) (?:my )?"
                             r"(personal memory|(?:personal )?(?:goal|commitment)) #?(\w+)", text, re.I):
            verb = m[1].lower()
            return dict(op=verb if verb in ("complete", "reopen") else "forget",
                        id=_number(m[3]), kind=m[2].lower().split()[-1])
        if m := re.fullmatch(r"(?:remember (?:that )?i promised|(?:save|add|remember|set) (?:a |my )?"
                             r"(?:personal )?commitment for)\b(.*)", text, re.I):
            linked = re.fullmatch(r"(.+?) to (.+)", m[1].strip(), re.I)
            if not linked:
                return dict(op="help")
            return dict(op="add", kind="commitment", name=linked[1], text=linked[2])
        if m := re.fullmatch(r"(?:add|save|remember|set) ((?:my |a )?personal (?:goal|preference)|"
                             r"my (?:goal|preference)|(?:a |my )?(?:personal )?commitment)"
                             r"(?: is to| to| for| is)? (.+)", text, re.I):
            return dict(op="add", kind=m[1].lower().split()[-1], text=m[2])
        if m := re.fullmatch(r"(?:(?:add|save|remember) (?:a )?person |remember (?!that |my |personal ))"
                             r"(.+?) as (.+)", text, re.I):
            return dict(op="add", kind="person", name=m[1], text=m[2])
        # Malformed private commands must not fall through to general memory or another action.
        if re.match(r"(?:add|edit|rename|correct|change|complete|reopen|set|save|remember|forget|delete|"
                    r"remove|clear|erase|show|review|list|read) (?:a |my |all |all my )?"
                    r"(?:personal (?:memor\w*|goals?|preferences?|profile|commitments?)|person|commitment|"
                    r"(?:that )?i promised)\b", text, re.I):
            return dict(op="help")
        return None

    def confirm_action_for(self, args):
        if args["op"] == "advice":
            return "personal_advice"
        return None if args["op"] in ("list", "person", "help", "advice_help") else "personal_change"

    def _review(self, entries, args):
        page = args["page"]
        prefix = ""
        if args["op"] == "person":
            person = _person(entries, args["name"])
            if person is None:
                return ToolResult(False, 'No exact match. Say "show my people" to check the saved name.')
            saved = entries[person]
            relationship = re.sub(r"^my\b", "your", saved["text"], flags=re.I)
            prefix = f'You saved {saved["name"]} as {relationship}. '
            ids = [i for i, e in entries.items() if e.get("person") == person and not e.get("done")]
            if not ids:
                return ToolResult(True, prefix + "No open commitments for this person.")
            if len(ids) == 1 and page == 1:
                i = ids[0]
                return ToolResult(True, prefix + f'Your open commitment is "{entries[i]["text"]}" (record {i}).')
            prefix += f"You have {len(ids)} open commitments. "
        else:
            ids = [i for i, e in entries.items() if (not args.get("kind") or args["kind"] == e["kind"])
                   and (not args.get("open") or not e.get("done"))]
            if not ids:
                return ToolResult(True, "No matching personal memories.")
        if page < 1 or (page - 1) * _PAGE >= len(ids):
            return ToolResult(False, "There is no such page.")
        lines = [_line(entries, i) for i in ids[(page - 1) * _PAGE:page * _PAGE]]
        if len(ids) > page * _PAGE:
            lines.append(f"Repeat the request with page {page + 1} for more.")
        return ToolResult(True, prefix + " ".join(lines))

    def _change(self, entries, args, revision):
        """Apply to a disposable snapshot, returning the exact change to read back."""
        op = args["op"]
        text = args.get("text", "")
        name = args.get("name", "")
        if len(text) > 300 or len(name) > 64 or (op == "rename" and len(text) > 64):
            raise ValueError("Use up to 64 characters for a name and 300 for a note.")
        if has_secret(name) or has_secret(text):
            raise ValueError("Please leave secrets out of personal memory.")
        if op == "clear":
            if not entries:
                raise ValueError("Personal memory is already empty.")
            count = len(entries)
            entries.clear()
            return f"erase all {count} personal records in this session, including people and commitments"
        if op == "add":
            entry = {"kind": args["kind"], "text": text}
            if entry["kind"] == "person":
                if _person(entries, name):
                    raise ValueError("This person already exists. Edit the record or use a distinct full name.")
                entry["name"] = name
            elif name:
                person = _person(entries, name)
                if not person:
                    raise ValueError('Save the person first, or check the exact name with "show my people".')
                entry["person"] = person
            i = str(revision + 1)
            entries[i] = entry
            change = "save personal record " + _line(entries, i)
        else:
            i = args.get("id") or _person(entries, name)
            if i not in entries or args.get("kind", "memory") not in ("memory", entries[i]["kind"]):
                raise ValueError('No matching record. Say "show my personal memory" to check the numbers.')
            entry = entries[i]
            old = _line(entries, i)
            if op == "forget":
                linked = [j for j, e in entries.items() if e.get("person") == i]
                for key in [i, *linked]:
                    del entries[key]
                extra = f" and all {len(linked)} linked commitments, including completed ones" if linked else ""
                return "forget " + old.rstrip(".") + extra
            if op in ("complete", "reopen"):
                if entry["kind"] not in ("goal", "commitment"):
                    raise ValueError("Only goals and commitments can be completed.")
                if bool(entry.get("done")) == (op == "complete"):
                    raise ValueError("That record is already in this state.")
                entry["done"] = op == "complete"
                return f"{op} {old.rstrip('.')}"
            if op == "rename":
                if entry["kind"] != "person" or _person(entries, text) not in (None, i):
                    raise ValueError("Rename a person using a distinct name.")
                entry["name"] = text
            else:
                entry["text"] = text
            change = f"change {old} to {_line(entries, i)}"
        if any(j != i and e["kind"] == entry["kind"] and e.get("person") == entry.get("person")
               and e.get("name") == entry.get("name") and _key(e["text"]) == _key(entry["text"])
               for j, e in entries.items()):
            raise ValueError("That record already exists. Review your personal memory.")
        return change.rstrip(".")

    def validate(self, args):
        if args["op"] == "advice_help":
            return ToolResult(False, _ADVICE_HELP)
        if args["op"] == "help":
            return ToolResult(False, _HELP)
        if self.confirm_action_for(args):
            revision, entries = self.memory.personal_state(args["session"])
            if args.setdefault("revision", revision) != revision:
                return ToolResult(False, _CHANGED)
            try:
                if args["op"] == "advice":
                    records = advice_records(entries, args)
                    args["review"] = (f'ask the local model to answer "{args["question"].rstrip("?.!")}" '
                                      'once using only these personal records — ' + ". ".join(records))
                else:
                    args["review"] = self._change(entries, args, revision)
            except ValueError as error:
                return ToolResult(False, str(error))
        return None

    def describe(self, args):
        return args["review"]

    def run(self, args):
        if args["op"] == "advice_help":
            return ToolResult(False, _ADVICE_HELP)
        if args["op"] == "help":
            return ToolResult(False, _HELP)
        session = args["session"]
        revision, entries = self.memory.personal_state(session)
        if not self.confirm_action_for(args):
            return self._review(entries, args)
        if revision != args.get("revision"):
            return ToolResult(False, _CHANGED)
        if args["op"] == "advice":
            return ToolResult(True, "", {"records": advice_records(entries, args)})
        self._change(entries, args, revision)
        if not self.memory.save_personal(session, revision, entries):
            return ToolResult(False, _CHANGED)
        if args["op"] == "add":
            return ToolResult(True, f"Saved personal record {revision + 1}.")
        return ToolResult(True, "Personal memory updated.")
