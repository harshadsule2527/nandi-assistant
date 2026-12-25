"""Interpret everyday Hindi/English requests without changing the transcript in memory.

Only whole requests are rewritten for deterministic tool matching. Other conversation
stays in the user's language for the model. Never translate a negative into an action.
"""
from __future__ import annotations

import re
import unicodedata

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
    "प्लान": "plan", "मीटिंग": "meeting", "कैलेंडर": "calendar", "फाइल": "file", "फ़ाइल": "file",
    "फोल्डर": "folder", "ढूंढो": "dhundo", "ढूँढो": "dhundo", "खोजो": "khojo", "डाउनलोड्स": "downloads",
    "क्रोम": "chrome", "गूगल": "google", "नोटपैड": "notepad", "कैलकुलेटर": "calculator",
    "माइक्रोसॉफ्ट": "microsoft", "एज": "edge", "यूट्यूब": "youtube", "व्हाट्सएप": "whatsapp",
    "सो": "so", "जाओ": "jao", "उठो": "utho", "चुप": "chup", "रुको": "ruko",
}
_NUMBERS = dict(zip("ek do teen chaar paanch chhe saat aath nau dus gyarah barah".split(), range(1, 13)))
_NUMBERS.update(char=4, panch=5, che=6, chhah=6, sat=7, ath=8, das=10, pandrah=15, bees=20, tees=30)
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_HINDI = re.compile(r"[\u0900-\u097f]|\b(?:kya|kaise|kaisa|kaisi|kahaa?n|kidhar|mujhe|hai|hain|aaj|kal|abhi|"
                    r"karo|karna|khol\w*|chalao|chalu|dikhao|sunao|batao|baje|subah|shaam|yaad|dila|"
                    r"nahi[n]?|nai|suno|awaaz|awaz|dho?undo|khojo|ba+rish|mausam|thoda|thodi|bata|band kar|kar do|"
                    r"cha+lu+|gaana|badhao|chala do|lagao|aap|mera|meri|mere|tum|kyun|kyon|samjhao|bataiye|"
                    r"mujhko|bahut|chahiye|accha|nandi suno|ruko|so jao|uth jao|chup ho jao|"
                    r"baad|ghant[ae]|shaam|sham ko|raat|dopahar|yad|dilana|dilate|dikhana|kar de|"
                    r"namaste|namaskar|kaise|theek|thik|hinglish|samjha do|samjhaao|bata do)\b", re.I)


def is_hinglish(text: str) -> bool:
    return bool(_HINDI.search(text))


def _tokens(text: str) -> tuple[list[str], list[str]]:
    raw = re.sub(r"[,!?।]+", " ", text.strip().rstrip(".")).split()
    words = [unicodedata.normalize("NFC", w.lower().translate(_DIGITS)) for w in raw]
    return raw, [_WORDS.get(w, w) for w in words]


def normalized(text: str) -> str:
    return " ".join(_tokens(text)[1])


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


def _number(word: str) -> int | None:
    return int(word) if word.isdecimal() and len(word) <= 3 else _NUMBERS.get(word)


def time_prefix(words: list[str]) -> tuple[str, int]:
    """A time at the start of a reminder, and how many words it used."""
    if len(words) >= 3 and words[0] == "har" and words[2] in ("minute", "minutes", "ghante", "hours"):
        n = _number(words[1])
        if n:
            return f"every {n} {'minutes' if words[2].startswith('min') else 'hours'}", 3
    if len(words) >= 3 and words[2] in ("baad", "mein", "me"):
        unit = words[1]
        n = _number(words[0])
        if unit in ("ghante", "ghanta", "hour", "hours") and words[0] in ("aadhe", "aadha", "adhe"):
            return "in 30 minutes", 3
        if n and unit in ("min", "minute", "minutes", "ghante", "ghanta", "hours", "hour"):
            return f"in {n} {'minutes' if unit.startswith('min') else 'hours'}", 3
    i, day, period = 0, "", ""
    if words and words[0] in ("aaj", "kal"):
        day, i = ("today" if words[0] == "aaj" else "tomorrow"), 1
    elif words and words[0] in ("roz", "roj", "rozana", "daily"):
        day, i = "every day", 1
    elif words[:2] == ["har", "din"]:
        day, i = "every day", 2
    if i < len(words) and words[i] in ("subah", "shaam", "sham", "raat", "dopahar"):
        period = {"subah": "morning", "raat": "night", "dopahar": "afternoon"}.get(words[i], "evening")
        i += 1
        i += int(words[i:i+1] in (["ko"], ["ke"]))
    fraction = {"saadhe": 30, "sadhe": 30, "saade": 30, "sava": 15, "sawa": 15, "paune": 45}
    minute = fraction.get(words[i], 0) if i < len(words) else 0
    if minute:
        i += 1
    if len(words) > i + 1 and words[i + 1] == "baje":
        hour, sep, mins = words[i].partition(":")
        n = _number(hour)
        if sep:
            if minute or not re.fullmatch(r"[0-5]\d", mins):
                return "", 0
            minute = int(mins)
        if not n or n > 12 or (day == "every day" and not period):
            return "", 0
        if words[i-1:i] == ["paune"]:
            n = n - 1 or 12
        am = period == "morning" or (period == "night" and n in (12, 1, 2, 3, 4))
        suffix = ("am" if am else "pm") if period else ""
        clock = f"{n}:{minute:02d}" if minute else str(n)
        return f"{day} at {clock}{suffix}".strip(), i + 2
    if minute:
        return "", 0
    if day and period and day != "every day":
        return f"{day} {period}", i
    if day and not period and day != "every day":
        return day, i + int(words[i:i+1] == ["ko"])
    return "", 0


def time_only(text: str) -> str | None:
    _, words = _tokens(text)
    when, used = time_prefix(words)
    return when if used and used == len(words) else None


_REMINDER = re.compile(r"(.+?) (?:yaad|yad|yaar|ya) (?:dila(?: dena| do| de| dijiye)?|dilana|dilate rehna)")
_UNRESOLVED = re.compile(r"\b(?:baje|mins?|minutes?|ghant[ae]|baad|subah|shaam|sham|raat|dopahar|"
                         r"roz|roj|rozana|daily|har|kal|aaj)\b")


def clarification(text: str) -> str | None:
    """Don't turn a missed number into an unscheduled note, or a time into its task."""
    if not is_hinglish(text):
        return None
    t = re.sub(r"^(?:(?:nandi|please|zara|jara|mujhe|mera|mere|meri) )+", "", normalized(text))
    match = _REMINDER.fullmatch(t)
    if not match:
        return None
    words = match[1].split()
    when, used = time_prefix(words)
    task = words[used:]
    if not task or all(w in ("mujhe", "ki") for w in task):
        return "Kis cheez ki yaad dilani hai? Please repeat the reminder with the task."
    if t.endswith("dilate rehna") and not when.startswith("every "):
        return "Kitni baar? Please repeat with a schedule, like har do ghante."
    if _UNRESOLVED.search(" ".join(task)):
        return "Kitne baje? Please repeat the reminder with the time first."
    if when:
        from .tools.reminders import parse_when
        parsed = parse_when("task " + when)
        if not parsed.due or parsed.text != "task" or (when.startswith("every ") and not parsed.rrule):
            return "Time clear nahi hai. Please repeat with a future time."
    return None


def _reminder(raw: list[str], words: list[str]) -> str | None:
    m = _REMINDER.fullmatch(" ".join(words))
    if not m:
        return None
    end = len(m[1].split())
    when, used = time_prefix(words[:end])
    if used < end and words[used] == "mujhe":
        used += 1
    if words[end-1] == "ki":
        end -= 1
    body = " ".join(raw[used:end])
    if not body or _UNRESOLVED.search(" ".join(words[used:end])):
        return None
    return f"remind me to {body} {when}".strip()


def command(text: str) -> str | None:
    """Return a tool phrase, keeping the original payload intact for names and reminders."""
    if not is_hinglish(text) or negated_action(text):
        return None
    raw, words = _tokens(text)
    while words and words[0] in ("nandi", "please", "zara", "jara", "mujhe", "mera", "mere", "meri"):
        words.pop(0)
        raw.pop(0)
    t = " ".join(words)
    if "yaad" in words or "dila" in words or "dilana" in words or "dilate" in words:
        return None if clarification(text) else _reminder(raw, words)
    if re.fullmatch(r"(?:abhi )?(?:kitne baje(?: hai| hain)?|(?:kya )?time (?:kya |kitna )?"
                    r"(?:ho raha |hua )?(?:hai|hain)|time batao)", t):
        return "what time is it"
    if re.fullmatch(r"(?:aaj )?(?:ki )?(?:kya )?(?:date|tareekh|tarikh) (?:kya hai|hai|batao)", t):
        return "what is the date"
    if re.fullmatch(r"(?:(?:sab|saare|sare) )?(?:reminders?|list) (?:dikhao|batao|padho|sunao)", t):
        return "list reminders"
    if re.fullmatch(r"(?:aaj (?:ki )?)?(?:latest )?(?:news|khabar|khabrein) (?:sunao|batao|dikhao)", t):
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
    if t in ("gaana band karo", "music band karo", "music rok do", "gaana roko", "music pause karo"):
        return "pause music"
    if t in ("gaana chala do", "music chala do", "music chalao", "music play karo"):
        return "play music"
    m = re.fullmatch(r"(?:thod[ai] )?(volume|awaaz|awaz|brightness) (?:thod[ai] )?"
                     r"(kam|badha|badhao|badhaao|ghatao)(?: kar do| karo| do)?", t)
    if m:
        return ("brightness" if m[1] == "brightness" else "volume") + (
            " down" if m[2] in ("kam", "ghatao") else " up")
    m = re.fullmatch(r"(volume|brightness) (\d{1,3})(?:%| percent)? (?:pe |par )?(?:set )?(?:karo|kar do)", t)
    if m:
        return f"set {m[1]} to {m[2]}"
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
