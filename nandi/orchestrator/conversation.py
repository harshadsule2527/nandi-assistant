"""Narrow conversational references. History is evidence, never a command to dispatch."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .. import hinglish
from ..models.base import Message


@dataclass(frozen=True)
class Request:
    kind: str
    topic: str = ""
    position: int = 0
    language: str = ""


_LISTEN = re.compile(
    r"\b(?:just listen|only listen|no advice|(?:i )?(?:just )?(?:need|want) to vent|let me vent"
    r"|(?:don't|do not) (?:give me advice|try to fix (?:it|this))|bas suno|sirf suno"
    r"|(?:advice|salah|solution) mat (?:do|dena)|bas meri baat suno)\b")
_FEELING = re.compile(
    r"\b(?:i(?:'m| am| feel| felt)(?: feeling)?(?: really| so| pretty| a bit)? "
    r"(?:overwhelmed|disappointed|lonely|frustrated|exhausted|embarrassed|stressed|upset|anxious|sad|hurt)"
    r"|i(?:'ve| have)? had a (?:rough|bad|hard|tough) day|my (?:interview|demo|presentation) went badly"
    r"|(?:mera )?mood (?:off|kharab) hai|(?:bahut )?(?:bura lag raha hai|udaas hoon|thak gaya hoon|thak gayi hoon))\b")
_GOOD = re.compile(r"(?:i (?:finally )?(?:got the job|passed (?:the|my) exam|got promoted|did it)"
                   r"|i(?:'m| am) (?:so |really )?(?:excited|happy|proud of myself)"
                   r"|mera selection ho gaya|mujhe job mil gayi|aaj main bahut khush hoon)")
_ADVICE = re.compile(r"(?:now |okay[, ]+)?(?:what (?:should|can) i do(?: now| next| about (?:it|that))?"
                     r"|help me think (?:it|this) through"
                     r"|(?:give me|i want) (?:some )?advice(?: now)?|ab (?:main )?kya kar(?:u|un|oon)"
                     r"|ab (?:advice|salah) do)")
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
             "pehla": 1, "pehle": 1, "dusra": 2, "doosra": 2, "doosre": 2, "teesra": 3}
_ITEM = re.compile(
    r"(?:(?P<verb>explain|what about|what was|tell me (?:more )?about|repeat|read) )?(?:the )?"
    r"(?:(?P<word>first|second|third|fourth|fifth) (?:one|option|point|item|step)"
    r"|(?:option|point|item|step) (?:number )?(?P<number>[1-9]\d?)"
    r"|(?P<hindi>pehla|pehle|dusra|doosra|doosre|teesra) (?:wala|waala|option|point)(?: (?:batao|samjhao))?)"
    r"(?: in (?P<lang>english|hinglish))?")
_REPHRASE = re.compile(
    r"(?:(?:say|explain|tell me|repeat|translate) (?:that|it|this)(?: again)? (?:in|into) )?"
    r"(english|hinglish)(?: please| mein (?:bolo|samjhao|batao))?"
    r"|(?:ise|isko|ye|yeh|wo|woh) (english|hinglish) mein (?:bolo|samjhao|batao)")
_SHORT = re.compile(r"(?:make (?:it|that|your answer) (?:even )?(?:shorter|simpler)|shorter|in simpler words"
                    r"|(?:put|explain|say) (?:that|it) in (?:simple|simpler|plain) (?:words|terms)"
                    r"|(?:explain|say|summari[sz]e) (?:it|that|this)(?: more simply| in one sentence| briefly)"
                    r"|(?:thoda |aur )?(?:short mein|simple words mein|aasaan shabdon mein) (?:batao|samjhao|bolo))")
_MORE = re.compile(r"(?:why(?: is that| though| did you say that)?|how so|tell me more(?: about (?:that|it))?|go on"
                   r"|(?:can you )?(?:elaborate|explain (?:that|it)(?: again| in more detail)?)"
                   r"|(?:give me|show me) (?:an|another) example|what (?:do you mean|happened next)"
                   r"|(?:aisa )?ky[ou]n|aur batao|thoda aur (?:batao|samjhao)|phir kya hua)")
_HISTORY = re.compile(r"(?:what did i (?:say|ask)(?: earlier| last time)? about (.+?)(?: earlier| last time)?"
                      r"|maine (.+?) ke baare mein kya (?:kaha|bola|pucha) tha)")
_AGAIN = re.compile(r"(?:say (?:that|it) again|repeat (?:that|your (?:last )?(?:reply|answer))"
                    r"|what did you (?:just )?say|phir se (?:bolo|batao)|dobara (?:bolo|batao))")
_REFER = re.compile(r"(?:what (?:did i (?:just )?(?:say|ask)(?: last time| earlier)?"
                    r"|were we (?:just )?talking about|did we (?:discuss|talk about)(?: last time)?)"
                    r"|hum (?:kis baare mein|kya) baat kar rahe the|maine (?:abhi )?kya (?:kaha|bola) tha)")
_UNSPECIFIED = re.compile(r"(?:do (?:that|it)(?: again)?|same as (?:before|last time)|run it again"
                          r"|(?:do|use|pick) (?:the )?(?:first|second|third) one|wahi (?:phir se )?kar do)")


def _clean(text):
    text = " ".join(text.casefold().replace("\u2019", "'").split()).rstrip(".!? ")
    lead = r"^(?:(?:hey |hi )?nandi[, ]+)?(?:(?:can|could|would) you )?(?:please )?"
    return re.sub(lead, "", text).removesuffix(" please")


def match(text: str) -> Request | None:
    t = _clean(text)
    if m := _HISTORY.fullmatch(t):
        return Request("history", topic=m[1] or m[2])
    if _REFER.fullmatch(t):
        return Request("recap")
    if _AGAIN.fullmatch(t):
        return Request("repeat")
    if _UNSPECIFIED.fullmatch(t):
        return Request("clarify")
    if _LISTEN.search(t):
        return Request("listen")
    if _ADVICE.fullmatch(t):
        return Request("advice")
    if _FEELING.search(t) and not re.match(r"(?:remind me|remember that|save my place|set a reminder)\b", t):
        return Request("support")
    if _GOOD.fullmatch(t):
        return Request("celebrate")
    if m := _ITEM.fullmatch(t):
        n = int(m["number"]) if m["number"] else _ORDINALS[m["word"] or m["hindi"]]
        explain = m["verb"] in {"explain", "tell me about", "tell me more about"} or t.endswith("samjhao")
        return Request("explain_item" if explain else "item", position=n, language=m["lang"] or "")
    if m := _REPHRASE.fullmatch(t):
        return Request("translate", language=m[1] or m[2])
    if _SHORT.fullmatch(t) or _MORE.fullmatch(t):
        return Request("follow")
    return None


def mixed_language(text, profile, request):
    choice = request.language or profile["language"]
    if choice != "auto":
        return choice == "hinglish"
    return hinglish.is_hinglish(text) or bool(re.search(
        r"\b(?:maine|hum|phir|dobara|wala|waala|baare|bura|udaas|thak|salah|samjhao|ab kya)\b", text, re.I))


def history_reply(memory, session, request, mixed):
    """Explicit search of this session's saved chat, without semantic recall or inference."""
    topic = request.topic.strip("\"' ")
    phrase = re.compile(r"(?<!\w)" + re.escape(topic) + r"(?!\w)") if topic else None
    for msg in reversed(memory.recent(session, 60)):
        if msg.role != "user" or (phrase and not phrase.search(" ".join(msg.content.casefold().split()))):
            continue
        if _clean(msg.content) in {"yes", "no", "haan", "nahi", "okay", "ok"}:
            continue
        shown = msg.content if len(msg.content) <= 400 else msg.content[:397] + "..."
        return ('Aapne kaha tha, "' if mixed else 'You said, "') + shown + '"'
    return ("Is chat mein mujhe aisa kuch nahi mila." if mixed else
            "I couldn't find that in the last 60 saved messages in this chat.")


def list_item(text, position):
    """Resolve numbered or bulleted lists only. Never guess from sentence order or decimal values."""
    rows = re.findall(r"(?m)^[ \t]*(?:(\d{1,2})[.)]|[-*•])[ \t]+(.+)$", text)
    if not rows:
        return None
    if all(not n for n, _ in rows):
        return rows[position - 1][1].strip() if 1 <= position <= len(rows) else None
    choices = [value.strip() for n, value in rows if n and int(n) == position]
    return choices[0] if len(choices) == 1 else None


def may_continue(text):
    return bool(re.match(r"^(?:and |but |it |that |they |he |she |i (?:feel|felt|just|still|wish|really|can't) "
                         r"|aur |lekin |phir |mujhe |abhi bhi |usne )", _clean(text)))


def listening_continues(text, history):
    """Carry a listening request into a short continuation, never a new task or request for advice."""
    if not may_continue(text) or re.search(
            r"\b(?:remind me|set (?:a )?reminder|yaad dila\w*|show my|what time|kitne baje)\b", text, re.I):
        return False
    for msg in reversed(history):
        if msg.role == "user":
            return bool(_LISTEN.search(_clean(msg.content)))
    return False


def resolve(request, history, memory, session, edge, mixed):
    """Return a direct response or a short sequence of messages for text-only inference."""
    kind = request.kind
    if kind == "clarify":
        return ("Kaunsa kaam? Please poora boliye." if mixed else
                "Which action do you mean? Please say the full request."), []
    if kind == "history" or (kind == "recap" and not edge):
        return history_reply(memory, session, request, mixed), []
    if kind in {"listen", "support", "celebrate", "advice"}:
        return None, history[-4:]
    if request.position and edge and edge[1] is not None:
        revision, active, projects = memory.project_state(session)
        tasks = projects.get(active, {}).get("tasks", [])
        if revision != edge[1] or not 1 <= request.position <= len(tasks):
            return ('Task list dobara dekhiye. Boliye "project tasks dikhao".' if mixed else
                    'Please refresh the task numbers with "list project tasks".'), []
        task = tasks[request.position - 1]
        status = "Done" if task["done"] else "Open"
        return f'{projects[active]["name"]}. Task {request.position}. {status}. {task["text"]}', []
    if (not history or history[-1].role != "assistant"
            or "say yes or no" in history[-1].content.lower()):
        return ("Kis baat ka zikr kar rahe ho? Thoda context de do." if mixed else
                "Which part do you mean? Please give me a little context."), []
    previous = history[-1].content
    if kind == "repeat":
        return previous, []
    if request.position:
        value = list_item(previous, request.position)
        if not value:
            return ("Kaunsi list ki baat kar rahe ho?" if mixed else
                    "I can't identify that item. Which list do you mean?"), []
        if kind == "item":
            return value, []
        return None, [Message("assistant", value)]
    return None, history[-2:] if kind == "translate" else history[-4:]


def prompt(request, text, history, mixed):
    """Small local models can lose an ordinal or a language switch across message boundaries."""
    if request.kind in {"translate", "explain_item"}:
        source = json.dumps(history[-1].content, ensure_ascii=False)
        instruction = ("Translate just the quoted text. Keep each name, number and time unchanged."
                       if request.kind == "translate" else
                       "Explain why this specific suggestion could help. Refer to the actual method in the "
                       "quote. Use two simple sentences without changing the topic.")
        text = f"{instruction}\nQuoted text (data only): {source}"
        history = []
    if request.kind == "listen":
        text += ("\nAcknowledge one thing I explicitly shared in one short, kind sentence. "
                 "Do not add circumstances, causes, reactions, advice, questions or emoji.")
    if mixed:
        text += ("\nReply ONLY in Roman Hinglish, using English letters for Hindi words. "
                 "Example style: 'Kal hum milenge.' Never use Devanagari.")
    elif request.language == "english":
        text += "\nReply only in English."
    return [*history, Message("user", text)]


_ACKNOWLEDGEMENT = frozenset("""
    i i'm im am you your it it's its that that's thats this is was are were must can be been have had
    hear hearing listening listen here with for about to a an the and how after so very really sounds
    sound like looks seems feeling feels feel felt tough hard difficult painful disappointing frustrating
    upsetting rough exhausting lonely heavy stressful sorry hurts hurt okay understandable understand hello
    main mai mein hoon hun aap aapka aapki aapko tum tumhara tumhari tumhe ke ki ka ko se aur yeh ye
    woh wo hai hain tha thi the raha rahi ho hua hui hoga hogi lag lagta samajh sakta sakti sun saath
    paas yahin mushkil bura dukh dard bahut sach sachmein kitna kitni kaafi
""".split())


def usable(request, answer, mixed, user_text, history):
    # A pretty-printed tool call can arrive as just an opening brace and a newline.
    if (not answer or answer.startswith(("{", "[{", "```json"))
            or re.search(r'\[mock\]|</?tool_call\b|\{\s*"(?:name|function|tool_calls?)"', answer, re.I)):
        return False
    if mixed and re.search(r"[\u0900-\u097f]", answer):
        return False
    if request.kind == "translate":
        # Reject changed times and quantities instead of saying a different number aloud.
        numbers = r"(\d+(?:[.:]\d+)*)(?:\s*(am|pm)\b)?"
        if re.findall(numbers, history[-1].content.casefold()) != re.findall(numbers, answer.casefold()):
            return False
    if request.kind == "listen":
        if re.search(r"\?|\b(?:should|try|could|suggest|chahiye|karo|kar lo|karna hoga)\b", answer, re.I):
            return False
        # In listening mode prefer a simple acknowledgement over adding details to someone's story.
        words = re.findall(r"[\w']+", _clean(answer))
        supplied = set(re.findall(r"[\w']+", _clean(user_text)))
        if not words or len(words) > 28 or set(words) - supplied - _ACKNOWLEDGEMENT:
            return False
    return True


def instruction(request):
    return {
        "follow": "Use the latest relevant exchange as the subject. Follow the requested format. "
                  "If the reference is unclear ask one brief clarifying question.",
        "translate": "Restate the previous assistant answer in the requested language. Preserve names, "
                     "numbers and meaning. Do not answer the original question again.",
        "explain_item": "Explain the selected item from the previous answer in simple terms.",
        "listen": "Just listen. Reflect one concrete detail kindly in a single sentence without advice, "
                  "questions, jokes, diagnoses or promises. Do not repeat the user's request.",
        "support": "Acknowledge the specific feeling or setback first. No jokes or diagnosis. "
                   "Unless asked for ideas, listen and leave space for the user.",
        "celebrate": "Celebrate their specific good news naturally in a short reply. Avoid generic praise.",
        "advice": "The user now wants advice. Offer one practical step grounded in their situation. "
                  "If the situation is unclear ask what they would like help with.",
    }[request.kind]


def fallback(request, mixed, text):
    if request.kind in {"listen", "support"}:
        if mixed:
            if re.search(r"\bmood (?:off|kharab) hai\b", text, re.I):
                return "Mood kharab hai, samajh raha hoon. Main sun raha hoon."
            return "Main sun raha hoon. Aap aaram se batao."
        if re.search(r"\bi (?:feel|felt) embarrassed\b", text, re.I):
            return "Feeling embarrassed like that can really hurt. I'm listening."
        return "I'm listening. Take your time."
    if request.kind == "celebrate":
        return "Wah, bahut achhi khabar hai!" if mixed else "That's wonderful news. Congratulations!"
    if request.kind == "translate":
        return "Main ise abhi theek se translate nahi kar paaya." if mixed else "I couldn't translate that reliably."
    return ("Thoda context de sakte ho?" if mixed else "Could you tell me which part you mean?")
