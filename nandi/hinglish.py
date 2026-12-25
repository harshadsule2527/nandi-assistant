"""Interpret everyday Hindi/English requests without changing the transcript in memory.

Only whole requests are rewritten for deterministic tool matching. Other conversation
stays in the user's language for the model. Never translate a negative into an action.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .hinglish_time import number, time_prefix

# The same token positions are used to slice names, tasks and file queries out of
# the original input. Devanagari vowel signs are combining characters, not \w.
_WORDS = {
    "नंदी": "nandi", "नन्दी": "nandi", "नंदीजी": "nandi", "हे": "hey", "सुनो": "suno",
    "मुझे": "mujhe", "मेरा": "mera", "मेरे": "mere", "मेरी": "meri", "मुझको": "mujhe",
    "अभी": "abhi", "आज": "aaj", "कल": "kal", "क्या": "kya", "है": "hai", "हैं": "hain",
    "कैसा": "kaisa", "कैसी": "kaisi", "कैसे": "kaise", "हाल": "haal", "होगी": "hogi", "होगा": "hoga",
    "नमस्ते": "namaste", "नमस्कार": "namaskar", "आप": "aap", "ठीक": "theek",
    "कितने": "kitne", "कितना": "kitna", "कितनी": "kitni", "कहाँ": "kahan", "कहां": "kahan",
    "हो": "ho", "रहा": "raha", "हुआ": "hua", "तुम": "tum", "का": "ka", "की": "ki", "के": "ke",
    "को": "ko", "से": "se", "पर": "par", "पे": "pe", "में": "mein", "बाद": "baad",
    "याद": "yaad", "दिला": "dila", "दिलाना": "dilana", "देना": "dena", "दे": "de",
    "बजे": "baje", "सुबह": "subah", "शाम": "shaam", "रात": "raat", "दोपहर": "dopahar",
    "मिनट": "minute", "घंटे": "ghante", "घंटा": "ghanta", "आधे": "aadhe", "आधा": "aadha",
    "रोज": "roz", "रोज़": "roz", "हर": "har", "दिन": "din", "दिलाते": "dilate",
    "रहना": "rehna", "साढ़े": "saadhe", "सवा": "sava", "पौने": "paune",
    "बजकर": "bajkar", "बजके": "bajke", "कि": "ki", "या": "ya", "यार": "yaar",
    "रोजाना": "rozana", "प्रतिशत": "percent", "बजें": "baje", "सेट": "set",
    "एक": "ek", "दो": "do", "तीन": "teen", "चार": "chaar", "पांच": "paanch", "पाँच": "paanch",
    "छह": "chhe", "छः": "chhe", "सात": "saat", "आठ": "aath", "नौ": "nau", "दस": "dus",
    "ग्यारह": "gyarah", "बारह": "barah", "पंद्रह": "pandrah", "बीस": "bees", "तीस": "tees",
    "खोल": "khol", "खोलो": "kholo", "खोलना": "kholna", "ओपन": "open", "कर": "kar",
    "करो": "karo", "करना": "karna", "दीजिए": "dijiye", "चालू": "chalu", "बंद": "band",
    "चला": "chala", "चलाओ": "chalao", "जरा": "zara", "ज़रा": "zara", "प्लीज": "please",
    "मत": "mat", "नहीं": "nahi", "नही": "nahi", "ना": "na", "रहने": "rehne", "और": "aur",
    "डिलीट": "delete", "हटाना": "hatana", "हटाओ": "hatao", "भेजो": "bhejo", "भेजना": "bhejna",
    "थोड़ा": "thoda", "थोड़ी": "thodi", "कम": "kam", "बढ़ाओ": "badhao", "बढाओ": "badhao",
    "आवाज": "awaaz", "आवाज़": "awaaz", "वॉल्यूम": "volume", "वॉल्युम": "volume",
    "ब्राइटनेस": "brightness", "गाना": "gaana", "म्यूजिक": "music", "म्यूज़िक": "music",
    "स्क्रीन": "screen", "दिखाओ": "dikhao", "पढ़ो": "padho", "बताओ": "batao", "सुनाओ": "sunao",
    "सारे": "saare", "सभी": "sab", "सब": "sab", "रिमाइंडर": "reminder", "रिमाइंडर्स": "reminders",
    "समय": "time", "टाइम": "time", "डेट": "date", "तारीख": "date", "तारीख़": "date",
    "मौसम": "mausam", "बारिश": "baarish", "न्यूज़": "news", "न्यूज": "news", "खबरें": "news",
    "सुना": "suna", "कॉल": "call", "फोन": "phone", "मैसेज": "message", "मेसेज": "message",
    "माइक्रोसोफ्ट": "microsoft", "ऑफिस": "office", "एक्सेल": "excel", "वर्ड": "word",
    "टीम्स": "teams", "आउटलुक": "outlook", "स्पॉटिफाई": "spotify", "ज़ूम": "zoom",
    "कौन": "kaun", "ऐप्स": "apps", "प्रोग्राम": "programs", "चल": "chal", "रहे": "rahe",
    "टू": "to", "डू": "do", "कमांड": "command", "प्रॉम्प्ट": "prompt", "ड्राइव": "drive",
    "प्लान": "plan", "मीटिंग": "meeting", "कैलेंडर": "calendar", "फाइल": "file", "फ़ाइल": "file",
    "फोल्डर": "folder", "ढूंढो": "dhundo", "ढूँढो": "dhundo", "खोजो": "khojo", "डाउनलोड्स": "downloads",
    "क्रोम": "chrome", "गूगल": "google", "नोटपैड": "notepad", "कैलकुलेटर": "calculator",
    "माइक्रोसॉफ्ट": "microsoft", "एज": "edge", "यूट्यूब": "youtube", "व्हाट्सएप": "whatsapp",
    "सो": "so", "जाओ": "jao", "उठो": "utho", "चुप": "chup", "रुको": "ruko",
    "उठ": "uth", "काम": "kaam", "लियो": "leo", "लीओ": "leo", "लिए": "liye",
    "भाई": "bhai", "मम्मी": "mummy", "पानी": "paani", "पीने": "peene", "पिलाने": "pilane",
}
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_HINDI = re.compile(r"[\u0900-\u097f]|\b(?:kya|kaise|kaisa|kaisi|kahaa?n|kidhar|mujhe|hai|hain|aaj|kal|abhi|"
                    r"karo|karna|khol\w*|chalao|chalu|dikhao|sunao|batao|baje|subah|shaam|yaad|dila|"
                    r"nahi[n]?|nai|suno|awaaz|awaz|dho?undo|khojo|ba+rish|mausam|thoda|thodi|bata|band kar|kar do|"
                    r"cha+lu+|gaana|badhao|chala do|lagao|aap|mera|meri|mere|tum|kyun|kyon|samjhao|bataiye|"
                    r"mujhko|bahut|chahiye|accha|nandi suno|ruko|so jao|uth jao|utho|chup ho jao|"
                    r"baad|ghant[ae]|sham ko|raat|dopahar|yad|dilana|dilate|dikhana|kar de|bajkar|bajke|"
                    r"namaste|namaskar|kaise|theek|thik|hinglish|samjha do|samjhaao|bata do)\b", re.I)


def is_hinglish(text: str) -> bool:
    return bool(_HINDI.search(text))


def _tokens(text: str) -> tuple[list[str], list[str]]:
    raw = re.sub(r"[!?।]+|(?<!\d),|,(?!\d)", " ", text.strip().rstrip(".")).split()
    words = [unicodedata.normalize("NFC", w.lower().translate(_DIGITS)) for w in raw]
    return raw, [_WORDS.get(w, w) for w in words]


def normalized(text: str) -> str:
    return " ".join(_tokens(text)[1])


def attention_phrase(text: str) -> str | None:
    """Match an entire call to the assistant after wake, never a command prefix."""
    t = normalized(text)
    if t in ("kahaan ho tum", "kahan ho tum", "kidhar ho tum"):
        return "kahan ho"
    match = re.fullmatch(r"(?:(leo|nandi) )?(suno|uth jao|utho)(?: (leo|nandi))?(?: kaam hai)?", t)
    if match and not (match[1] and match[3]):
        return match[2]
    return None


def local_reply(text: str) -> str | None:
    """Handle standalone greetings and requests that must stop before tool dispatch."""
    if negated_action(text):
        return "Theek hai, main koi action nahi loonga."
    if not is_hinglish(text):
        return None
    t = re.sub(r"^(?:hey )?nandi | nandi$", "", normalized(text))
    if t in ("namaste", "namaskar"):
        return "Namaste! Bataiye, kya madad karun?"
    if re.fullmatch(r"(?:(?:aap|tum) )?(?:kya haal hai|kaise (?:ho|hain)|theek ho)(?: aap| tum)?", t):
        return "Main theek hoon, shukriya! Aap kaise hain?"
    return clarification(text)


def negated_action(text: str) -> bool:
    """Keep a mixed-language prohibition away from both the fast path and the agent."""
    t = normalized(text)
    if is_hinglish(t) and re.search(r"\b(?:do not|don['’]?t|never)\b", t):
        return bool(re.search(r"\b(?:khol\w*|kar\w*|chala\w*|bhej\w*|yaad|open|delete|send|chalu)\b", t))
    return bool(re.search(r"\b(?:mat|nahi|nahin|nai|na)\b", t) and re.search(
        r"\b(?:khol\w*|kar\w*|chala\w*|hatana|hatao|bhej\w*|yaad|open|launch|move|copy|save|delete|"
        r"send|remove|run|close|start|play|lock|click|band|chalu)\b", t)
        and (is_hinglish(t) or re.search(r"\b(?:mat|na) (?:kar|khol|delete|open|bhej|hata|chala)", t))
        and not (t.endswith("kar do na") and not re.search(r"\b(?:mat|nahi|nahin|nai|na)\b", t[:-3])))


def time_only(text: str) -> str | None:
    _, words = _tokens(text)
    when, used = time_prefix(words)
    return when if used and used == len(words) else None


_REMINDER = re.compile(r"\b(?:yaad|yad|yaar|ya) (?:dila(?: dena| do| de| dijiye)?|dilana|dilate rehna)\b")
_UNRESOLVED = re.compile(r"\b(?:baje|bajkar|bajke|mins?|minut[e]?s?|minat|ghant[ae]y?|hours?|baad|"
                         r"subah|subha|subeh|shaam|sham|raat|dopah[ae]r|roz|roj|rozana|daily|har|"
                         r"kal|aaj|today|tomorrow|am|pm|saadhe|sadhe|paune|sava|sawa)\b|\d:\d|\d[ap]m\b")
_NEED_TIME = "Kitne baje? Please repeat the reminder with a clear time."
_NEED_TASK = "Kis cheez ki yaad dilani hai? Please repeat the reminder with the task."


@dataclass(frozen=True)
class Reminder:
    task: str = ""
    when: str = ""
    question: str = ""

    @property
    def body(self) -> str:
        return f"{self.task} {self.when}".strip()


def reminder(text: str) -> Reminder | None:
    """Keep task words out of date parsing, including names like May and numbers like 2026."""
    if not is_hinglish(text) or negated_action(text):
        return None
    raw, words = _tokens(text)
    while words and words[0] in ("nandi", "please", "zara", "jara", "mujhe", "mujhko"):
        words.pop(0)
        raw.pop(0)
    t = " ".join(words)
    marker = _REMINDER.search(t)
    if not marker:
        return None
    left = len(t[:marker.start()].split())
    right = left + len(marker[0].split())
    if _REMINDER.search(t, marker.end()):
        return Reminder(question=_NEED_TASK)
    # A trailing form of address belongs to the request, not the task. Keep
    # "Bhai ko call karna" and "yaad dilana Bhai ko call karna" intact.
    if left and words[right:] in (["bhai"], ["yaar"], ["please"]):
        words = words[:right]
    if right < len(words):
        # "kal ... yaad dilana ki Ravi ko call karna hai"
        if left and words[left-1] == "mujhe":
            left -= 1
        when, used = time_prefix(words[:left])
        if used != left:
            return Reminder(question=_NEED_TIME)
        start = right + int(words[right] == "ki")
        end = len(words)
    else:
        end = left - int(words[left-1:left] == ["ki"])
        if words[max(0, left-2):left] == ["ke", "liye"]:
            end = left - 2
        when, start = time_prefix(words[:end])
        if not start:
            # A schedule after the task must consume the entire suffix.
            for i in range(max(1, end - 8), end):
                suffix, used = time_prefix(words[i:end])
                if used and i + used == end:
                    when, end = suffix, i
                    break
    if words[start:start+1] == ["mujhe"]:
        start += 1
    task = words[start:end]
    if not task or all(w in ("mujhe", "ki", "ko") for w in task):
        return Reminder(question=_NEED_TASK)
    if task[0] == "ko":
        return Reminder(question="Kisko? Please repeat the reminder with the name.")
    if marker[0].endswith("dilate rehna") and not when.startswith("every "):
        return Reminder(question="Kitni baar? Please repeat with a schedule, like har do ghante.")
    if _UNRESOLVED.search(" ".join(task)) or any(w in ("bje", "bajey", "bajein", "bajege") for w in task):
        return Reminder(question=_NEED_TIME)
    return Reminder(" ".join(raw[start:end]), when)


def clarification(text: str) -> str | None:
    request = reminder(text)
    if not request:
        return None
    if request.question:
        return request.question
    if request.when:
        from .tools.reminders import parse_schedule
        if parse_schedule(request.when) is None:
            return "Time clear nahi hai. Please repeat with a future time."
    return None


def command(text: str) -> str | None:
    """Return a tool phrase, keeping the original payload intact for names and reminders."""
    if not is_hinglish(text) or negated_action(text):
        return None
    raw, words = _tokens(text)
    while words and words[0] in ("nandi", "please", "zara", "jara", "mujhe", "mera", "mere", "meri"):
        words.pop(0)
        raw.pop(0)
    t = " ".join(words)
    if request := reminder(text):
        return None if request.question else "remind me to " + request.body
    if re.fullmatch(r"(?:abhi )?(?:kitne baje(?: hai| hain)?|(?:kya )?time (?:kya |kitna )?"
                    r"(?:ho raha |hua )?(?:hai|hain)|time batao)", t):
        return "what time is it"
    if re.fullmatch(r"(?:aaj )?(?:ki )?(?:kya )?(?:date|tareekh|tarikh) (?:kya hai|hai|batao)", t):
        return "what is the date"
    if re.fullmatch(r"(?:(?:sab|saare|sare) )?(?:reminders?|list) (?:dikhao|batao|padho|sunao)", t):
        return "list reminders"
    if re.fullmatch(r"(?:aaj (?:k[ie] )?)?(?:latest )?(?:news|khabar|khabrein) (?:sunao|suna|batao|dikhao)", t):
        return "latest news"
    if re.fullmatch(r"(?:aaj )?(?:(?:ka )?(?:weather|mausam) kaisa (?:hai|hoga)|"
                    r"ba{1,2}rish (?:hogi kya|hogi|kab hogi|ho rahi hai|ho gai kya|ho gayi kya))(?: aaj)?", t):
        return "what is the weather today"
    m = re.fullmatch(r"(aaj|kal)(?: ka| ki| ke)? (?:plan|meetings?|calendar|schedule) "
                     r"(?:kya ha(?:i|in)|dikhao|batao|sunao)", t)
    if m:
        return "my calendar " + ("tomorrow" if m[1] == "kal" else "today")
    if t in ("screen par kya hai", "screen pe kya hai", "screen padho"):
        return "what's on my screen"
    if re.fullmatch(r"(?:abhi )?(?:kaun |kon ){1,2}se (?:apps|programs|applications) chal rahe (?:hai|hain)", t):
        return "list running apps"
    if t in ("gaana band karo", "music band karo", "music rok do", "gaana roko", "music pause karo"):
        return "pause music"
    if t in ("gaana chala do", "music chala do", "music chalao", "music play karo"):
        return "play music"
    m = re.fullmatch(r"(?:thod[ai] )?(volume|awaaz|awaz|brightness) (?:thod[ai] )?"
                     r"(kam|badha|badhao|badhaao|ghatao)(?: kar do| karo| do)?", t)
    if m:
        return ("brightness" if m[1] == "brightness" else "volume") + (
            " down" if m[2] in ("kam", "ghatao") else " up")
    m = re.fullmatch(r"(volume|brightness) (?:ko )?(.+?)(?:%| percent)? (?:pe |par )?(?:set )?(?:karo|kar do)", t)
    if m:
        level = number(m[2].split())
        if level is not None and level <= 100:
            return f"set {m[1]} to {level}"
    if len(words) > 1 and words[-1] in ("dhundo", "dhoondo", "khojo"):
        start = int(words[0] == "file")
        end = -2 if words[-2] == "file" else -1
        query = " ".join(raw[start:end])
        return "find file " + query if query else None
    m = re.fullmatch(r"(.+?) (?:khol(?: do| de| dijiye|na|o|en)?|(?:open|launch|cha+lu+) (?:karo|kar do))", t)
    if m and not re.search(r"\b(?:aur|phir|then|and|mat|nahi)\b", m[1]):
        count = len(m[1].split())
        target = " ".join(_WORDS.get(w, w) for w in raw[:count])
        return "open " + target
    return None
