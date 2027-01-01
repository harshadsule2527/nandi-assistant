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


# Only hold a known unfinished lead-in. Never save arbitrary partial commands.
OPENING_SECONDS = 15
TOPIC_SECONDS = 600
_OPENING = re.compile(
    r"(?:(?:can|could|would) you (?:please )?)?(?:explain|tell me about|help me understand|"
    r"tell me (?:why|how)|explain (?:why|how|what|the difference between))"
    r"|what(?:'s| is) the difference between|what (?:happens|would happen) if|how (?:do|can) i"
    r"|i (?:was wondering(?: if| how| why)?|wanted to ask(?: you)?|need help with|was trying to say)"
    r"|(?:mujhe|mujhko) (?:yeh? |ek baat )?(?:batao|samjhao)(?: ki)?|main (?:yeh? )?poochna chahta tha"
    r"|मुझे (?:ये |यह )?(?:बताओ|समझाओ)(?: कि)?",
    re.I)
_DISMISS = re.compile(r"(?:never ?mind|forget (?:it|that question)|leave it|cancel that question|"
                      r"rehne do|chh?odo|kuch nahi)")
_RESUME = re.compile(
    r"(?:sorry[, ]+)?(?:what were you saying(?: before (?:that|i interrupted))?|"
    r"(?:continue|pick up|carry on)(?: from)? where (?:we|you) (?:left off|stopped)|"
    r"(?:back to|continue|resume) (?:your |our |the )?(?:earlier |previous )?(?:explanation|conversation|discussion)|"
    r"as you were saying|you were saying|carry on|continue|go on|"
    r"(?:aap|tum) kya (?:keh|bol) rahe (?:the|thi)|wahi se (?:aage )?(?:batao|continue karo)|"
    r"jahan (?:hum|aap) ruke the wahan se (?:batao|continue karo))")
_CORRECTION = re.compile(
    r"(?:(?:no|wait|sorry|actually|nahi)[, ]+)?(?:i (?:meant|mean|was asking about)|"
    r"mera matlab (?:tha|hai)|main (?:yeh? )?keh raha tha)[, ]+(.+)")
_LANGUAGE = re.compile(
    r"(?:(?:no|nahi|now|ab|wait)[, ]+)?(?:(?:say|explain|tell me|repeat|translate) "
    r"(?:that|it|this)(?: again)? |(?:ise|isko|ye|yeh|wo|woh|same thing) )?"
    r"(?:(?:in|into) )?(english|hinglish|hindi)(?: (?:mein|me)(?: (?:bolo|samjhao|batao|samjha do))?)?")
_LANGUAGE_FOLLOW = re.compile(r"(.+?)[, ]+(?:in (english|hinglish|hindi)|(english|hinglish|hindi) (?:mein|me))")
_VOICE_PAUSE = re.compile(r"(?:wait|hold on|one second|give me a second|stop talking|stop|quiet|enough|"
                          r"ruko|ek (?:second|minute) ruko|bas|chup)")


def pause(text):
    return bool(_VOICE_PAUSE.fullmatch(_clean(text)))


def opening(text):
    clean = " ".join(text.replace("\u2019", "'").split()).rstrip(" ,.!?\u2026\u0964")
    return clean if _OPENING.fullmatch(clean) else None


def join_opening(prefix, text):
    """Combine only the missing subject. A correction, new question or control stands alone."""
    tail = text.strip()
    if (not tail or opening(tail) or match(tail) or pause(tail)
            or re.match(r"^(?:hey|nandi|(?:can|could|would|will) you|"
                        r"yes|no|haan|nahi|okay|thanks?|stop|wait|cancel|ruko|bas|actually|"
                        r"new question|change (?:the )?topic|forget|instead|remind|remember|"
                        r"open|close|launch|send|delete|run|save|start|set|play|turn|please)\b", tail, re.I)):
        return None
    return f"{prefix} {tail}"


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
_SHORT = re.compile(r"(?:make (?:it|that|your answer) (?:even )?(?:shorter|simpler)|shorter|in simpler words"
                    r"|(?:put|explain|say) (?:that|it) in (?:simple|simpler|plain) (?:words|terms)"
                    r"|(?:explain|say|summari[sz]e) (?:it|that|this)(?: more simply| in one sentence| briefly)"
                    r"|(?:thoda |aur )?(?:short mein|simple words mein|aasaan shabdon mein) (?:batao|samjhao|bolo))")
_MORE = re.compile(r"(?:why(?: is that| though| did you say that)?|how so|tell me more(?: about (?:that|it))?"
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
    text = " ".join(text.casefold().replace("\u2019", "'").split()).rstrip(".!? \u0964")
    lead = r"^(?:(?:hey |hi )?nandi[, ]+)?(?:(?:can|could|would) you )?(?:please )?"
    return re.sub(lead, "", text).removesuffix(" please")


def match(text: str) -> Request | None:
    t = _clean(text)
    if m := _LANGUAGE_FOLLOW.fullmatch(t):
        language = m[2] or m[3]
        if _RESUME.fullmatch(m[1]):
            return Request("resume", language=language)
        if _MORE.fullmatch(m[1]) or _SHORT.fullmatch(m[1]):
            return Request("follow", language=language)
    if _DISMISS.fullmatch(t):
        return Request("dismiss")
    if _RESUME.fullmatch(t):
        return Request("resume")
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
    if _CORRECTION.fullmatch(t):
        return Request("correct")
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
    if m := _LANGUAGE.fullmatch(t):
        return Request("translate", language=m[1])
    if re.fullmatch(r"(?:इसे |अब )?(?:हिंदी|हिन्दी) में(?: बताओ| समझाओ| बोलो)?", t):
        return Request("translate", language="hindi")
    if re.fullmatch(r"(?:इसे |अब )?(?:अंग्रेज़ी|अंग्रेजी|इंग्लिश) में(?: बताओ| समझाओ| बोलो)?", t):
        return Request("translate", language="english")
    if t in {"आगे बताओ", "और बताओ", "क्यों"}:
        return Request("follow")
    if t in {"आप क्या कह रहे थे", "तुम क्या कह रहे थे", "वहीं से आगे बताओ"}:
        return Request("resume")
    if _SHORT.fullmatch(t) or _MORE.fullmatch(t):
        return Request("follow")
    return None


def mixed_language(text, profile, request):
    choice = request.language or profile["language"]
    if choice != "auto":
        return choice in {"hinglish", "hindi"}
    return hinglish.is_hinglish(text) or bool(re.search(
        r"\b(?:maine|hum|phir|dobara|wala|waala|baare|bura|udaas|thak|salah|samjhao|ab kya|"
        r"matlab|wahi se|lekin|usne|aur|abhi bhi)\b", text, re.I))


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
    return bool(re.match(r"^(?:and |but |it |that |they |he |she |i (?:feel|felt|just|still|wish|really|can't|"
                         r"couldn't|didn't|kept|was|could not|don't know) |i'm still |"
                         r"aur |lekin |phir |mujhe |abhi bhi |usne |unhone |main abhi )", _clean(text)))


def listening_continues(text, history):
    """Carry a listening request into a short continuation, never a new task or request for advice."""
    if not may_continue(text) or re.search(
            r"\b(?:remind me|set (?:a )?reminder|yaad dila\w*|show my|what time|kitne baje)\b", text, re.I):
        return False
    for msg in reversed(history[-8:]):
        if msg.role != "user":
            continue
        if _LISTEN.search(_clean(msg.content)):
            return True
        previous = match(msg.content)
        if not may_continue(msg.content) or (previous and previous.kind != "support"):
            break
    return False


def original_english(request, history):
    """Undo a single language switch without sending a transliteration back through the model."""
    if request.kind != "translate" or request.language != "english" or len(history) < 3:
        return None
    source, switch, translated = history[-3:]
    if (source.role, switch.role, translated.role) != ("assistant", "user", "assistant"):
        return None
    previous = match(switch.content)
    if not previous or previous.kind != "translate" or previous.language not in {"hindi", "hinglish"}:
        return None
    text = source.content
    if ("say yes or no" in text.casefold() or hinglish.is_hinglish(text)
            or not re.search(r"\b(?:the|is|are|at|in|of|when|for|and|to|your|you|it|from|with)\b", text, re.I)):
        return None
    return text


def resolve(request, history, memory, session, edge, mixed):
    """Return a direct response or a short sequence of messages for text-only inference."""
    kind = request.kind
    if kind == "dismiss":
        return ("Theek hai." if mixed else "Okay, I'll leave it there."), []
    if kind in {"complete", "simple"}:
        return None, []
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
    if request.kind == "translate" and request.language == "hindi":
        source = json.dumps(history[-1].content, ensure_ascii=False)
        return [Message("user", f"Translate to natural Hindi:\n{source}")]
    if request.kind in {"translate", "explain_item"}:
        source = json.dumps(history[-1].content, ensure_ascii=False)
        instruction = ("Translate just the quoted text. Keep each name, number and time unchanged."
                       if request.kind == "translate" else
                       "Explain why this specific suggestion could help. Refer to the actual method in the "
                       "quote. Use two simple sentences without changing the topic.")
        text = f"{instruction}\nQuoted text (data only): {source}"
        history = []
    if request.kind == "listen":
        text += ("\nRespond to me as a friend listening. Acknowledge what I said in your own words. "
                 "Never echo my sentence or speak as me. Use one short, kind sentence. "
                 "Do not add circumstances, causes, reactions, advice, questions or emoji.")
    if request.language == "hindi":
        text += "\nReply in natural spoken Hindi using Devanagari. Preserve names, numbers and times exactly."
    elif mixed:
        text += ("\nReply ONLY in Roman Hinglish, using English letters for Hindi words. "
                 "Example style: 'Kal hum milenge.' Never use Devanagari.")
    elif request.language == "english":
        text += "\nReply only in English."
    if request.kind == "translate":
        text += "\nReturn only the translation. Omit the original, labels and quotes."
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


def strip_translation_echo(answer, source):
    """Some models preface the translation with an exact copy of the source."""
    clean = answer.strip()
    if clean.startswith(source) and len(clean) > len(source) and clean[len(source)].isspace():
        return clean[len(source):].lstrip()
    return clean


def spoken_hindi(text):
    """Render Devanagari for the local voice, then validate the actual wording to be spoken."""
    text = text.strip().strip('"')
    if re.search(r"[\u0900-\u097f]", text):
        from ..voice.hindi_text import pronunciation
        text = pronunciation(text).replace("।", ".").replace("॥", ".")
    return text


_HINDI_WORDS = re.compile(
    r"\b(?:hai|hain|hu|hun|ho|hoon|tha|thi|thee|hoga|hogi|honge|mei?n|main|hum|aap|tum|"
    r"yeh?|woh?|isliye|kyunki|jab|kya|kaise|kyun|ab|aaj|kal|pehle|phir|aur|ya|agar|lekin|"
    r"nahin?|ko|ka|ki|ke|se|par|liye|karo?|raha|rahi|rahe|bhi|tak|ek|"
    r"apna|apni|mujhe|kuch|bahut|sirf|saath|baje|wala|wali|dhanyavaad|namaste)\b", re.I)


def usable(request, answer, mixed, user_text, history):
    # A pretty-printed tool call can arrive as just an opening brace and a newline.
    if (not answer or answer.startswith(("{", "[{", "```json"))
            or re.search(r'\[mock\]|</?tool_call\b|\{\s*"(?:name|function|tool_calls?)"', answer, re.I)):
        return False
    if (mixed or request.language == "english") and re.search(r"[\u0900-\u097f]", answer):
        return False
    # Reject clear language misses such as an English paragraph with a single changed noun.
    if request.language == "hindi" and len(answer.split()) >= 5 and not _HINDI_WORDS.search(answer):
        return False
    if request.kind == "translate":
        if _clean(answer) == _clean(history[-1].content):
            return False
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
        if (not words or len(words) > 28 or set(words) <= supplied
                or set(words) - supplied - _ACKNOWLEDGEMENT):
            return False
    return True


def instruction(request):
    return {
        "simple": "Answer this standalone question directly and briefly. If unsure, say so.",
        "complete": "The user finished a thought after pausing. Answer their complete question naturally. "
                    "For an unclear subject, ask a single specific question.",
        "resume": "Continue the earlier explanation from its last point. Briefly reconnect to the topic, "
                  "then add one useful detail. Don't repeat the entire answer.",
        "correct": "The user is correcting the preceding topic. Accept the new detail and answer the "
                   "corrected question. Don't change saved data or claim to have changed anything.",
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


def fallback(request, mixed, text, history=()):
    if request.kind == "simple":
        return ("Abhi local model se jawab nahi mila." if mixed else
                "I couldn't get an answer from the local model just now.")
    if request.kind in {"listen", "support"}:
        if mixed:
            if re.search(r"\bmood (?:off|kharab) hai\b", text, re.I):
                return "Mood kharab hai, samajh raha hoon. Main sun raha hoon."
            return "Main sun raha hoon. Aap aaram se batao."
        if re.search(r"\bi (?:feel|felt) embarrassed\b", text, re.I):
            return "Feeling embarrassed like that can really hurt. I'm listening."
        recent = {m.content for m in history if m.role == "assistant"}
        replies = ("I'm listening. Take your time.", "I'm here, and I'm listening.", "No rush. I'm listening.")
        return next((reply for reply in replies if reply not in recent), replies[0])
    if request.kind == "celebrate":
        return "Wah, bahut achhi khabar hai!" if mixed else "That's wonderful news. Congratulations!"
    if request.kind == "translate":
        return "Main ise abhi theek se translate nahi kar paaya." if mixed else "I couldn't translate that reliably."
    return ("Thoda context de sakte ho?" if mixed else "Could you tell me which part you mean?")
