"""Spoken numbers in time or control slots. Never rewrite a name or task with these."""
from __future__ import annotations

import re

_NUMBERS = {}
for spellings in (
    "ek do teen chaar paanch chhe saat aath nau dus gyarah barah terah chaudah pandrah solah satrah atharah unnis bees",
    "एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस",
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty",
):
    _NUMBERS.update({word: i for i, word in enumerate(spellings.split(), 1)})
_NUMBERS.update(char=4, panch=5, che=6, chhah=6, chah=6, sat=7, ath=8, das=10, gyaarah=11,
                baarah=12, chaudha=14, pandra=15, pandara=15, pandhara=15, unnees=19,
                bis=20, pachis=25, pacchis=25, pachchees=25, tees=30, tis=30, paintis=35,
                paintees=35, chalis=40, chaalis=40, paintalis=45, paintaalis=45, pentaalis=45,
                pachas=50, pachaas=50, pachpan=55, sattar=70, assi=80,
                nabbe=90, sau=100, thirty=30, forty=40, fifty=50, sixty=60, seventy=70,
                eighty=80, ninety=90, hundred=100)
_NUMBERS.update({"पन्द्रह": 15, "पैतीस": 35, "पैतालिस": 45, "शून्य": 0, "zero": 0})
for start, devanagari, roman in (
    (21, "इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस",
     "ikkees baais teis chaubees pachchees chhabbees sattais atthais untees tees"),
    (31, "इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस",
     "iktees battees tentees chauntees paintees chhattees saintees adtees untalis chaalis"),
    (41, "इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास",
     "iktalis bayalis taintalis chawalis paintalis chhiyalis saintalis adtalis unchaas pachaas"),
    (51, "इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ",
     "ikyavan bavan tirpan chauvan pachpan chhappan sattavan atthavan unsath saath"),
    (61, "इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर",
     "iksath baasath tirsath chaunsath painsath chhiyasath sadsath adsath unhattar sattar"),
    (71, "इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्नासी अस्सी",
     "ikhattar bahattar tihattar chauhattar pachhattar chhihattar sathattar athhattar unnasi assi"),
    (81, "इक्यासी बयासी तिरासी चौरासी पचासी छियासी सतासी अट्ठासी नवासी नब्बे",
     "ikyasi bayasi tirasi chaurasi pachasi chhiyasi satasi atthasi navasi nabbe"),
    (91, "इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे सौ",
     "ikyanve baanve tiranve chauranve pachanve chhiyanve sattanve atthanve ninyanve sau"),
):
    for names in (devanagari, roman):
        _NUMBERS.update(zip(names.split(), range(start, start + 10), strict=True))
_UNITS = {"min": 1, "mins": 1, "minute": 1, "minutes": 1, "minut": 1, "minat": 1,
          "ghante": 60, "ghanta": 60, "ghantey": 60, "hour": 60, "hours": 60}
_FRACTIONS = {"saadhe": 30, "sadhe": 30, "saade": 30, "sade": 30, "sava": 15, "sawa": 15, "paune": 45}
_HALF = {"aadhe": 30, "aadha": 30, "adhe": 30, "adha": 30, "half": 30,
         "dedh": 90, "derh": 90, "डेढ़": 90, "dhai": 150, "dhaai": 150, "ढाई": 150}
_PERIODS = {"subah": "am", "subha": "am", "subeh": "am", "morning": "am", "shaam": "pm",
            "sham": "pm", "evening": "pm", "raat": "night", "dopahar": "pm",
            "dopaher": "pm", "afternoon": "pm"}


def number(words: list[str]) -> int | None:
    if len(words) == 1:
        w = words[0]
        if w.count("-") == 1:
            return number(w.split("-"))
        return int(w) if w.isdecimal() and len(w) <= 3 else _NUMBERS.get(w)
    if len(words) == 2:
        a, b = words
        if a in ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"):
            unit = _NUMBERS.get(b, 0)
            if 1 <= unit <= 9:
                return _NUMBERS[a] + unit
    return None


def _duration(words: list[str]) -> tuple[str, int]:
    repeated = words[0] in ("har", "every")
    start = int(repeated)
    for i in (start + 1, start + 2):
        if i >= len(words) or words[i] not in _UNITS:
            continue
        scale = _UNITS[words[i]]
        n = number(words[start:i])
        minutes = n * scale if n else None
        if scale == 60 and i == start + 1 and words[start] in _HALF:
            minutes = _HALF[words[start]]
        if scale == 60 and i == start + 2 and words[start] in _FRACTIONS:
            hours = number(words[start+1:i])
            if hours:
                minutes = hours * 60 + (-15 if words[start] == "paune" else _FRACTIONS[words[start]])
        if not minutes:
            continue
        end = i + 1
        if scale == 60 and end + 1 < len(words) and _UNITS.get(words[end+1]) == 1:
            extra = number(words[end:end+1])
            if not extra or extra > 59:
                return "", 0
            minutes += extra
            end += 2
        if not repeated:
            if words[end:end+2] == ["ke", "baad"]:
                end += 2
            elif end < len(words) and words[end] in ("baad", "mein", "me", "bad"):
                end += 1
            else:
                continue
        amount = f"{minutes // 60} hours" if scale == 60 and minutes % 60 == 0 else f"{minutes} minutes"
        return ("every " if repeated else "in ") + amount, end
    return "", 0


def _clock(words: list[str], period: str, daily: bool) -> tuple[str, int]:
    if not words:
        return "", 0
    i = int(words[0] in _FRACTIONS)
    if i == len(words):
        return "", 0
    fraction = _FRACTIONS.get(words[0], 0)
    first = words[i]
    i += 1
    match = re.fullmatch(r"(\d{1,2})(?::([0-5]\d))?([ap]m)?", first)
    suffix = ""
    minute = fraction
    if match:
        hour = int(match[1])
        if match[2]:
            if fraction:
                return "", 0
            minute = int(match[2])
        suffix = match[3] or ""
    elif first in ("dedh", "derh", "डेढ़", "dhai", "dhaai", "ढाई") and not fraction:
        hour, minute = divmod(_HALF[first], 60)
    else:
        hour = number([first])
    if (match and match[2] and not fraction and not suffix and not period
            and (hour == 0 or 13 <= hour <= 23)):
        suffix = "am" if hour == 0 else "pm"
        hour = hour % 12 or 12
    if not hour or hour > 12:
        return "", 0
    if words[0] == "paune":
        hour = hour - 1 or 12
    if not minute and not suffix and not (match and match[2]):
        if words[i:i+1] in (["bajkar"], ["bajke"]):
            i += 1
            stop = next((j for j in (i+1, i+2) if j < len(words) and _UNITS.get(words[j]) == 1), None)
            minute = number(words[i:stop]) if stop else None
            if not minute or minute >= 60:
                return "", 0
            i = stop + 1
            return _format(hour, minute, period, "", daily), i
        if (i + 1 < len(words) and words[i] not in ("am", "pm", "a.m", "p.m", "baje")
                and words[i+1] in ("baje", "am", "pm")):
            minute = number(words[i:i+1])
            if not minute or minute >= 60:
                return "", 0
            i += 1
    if not suffix and i < len(words) and words[i] in ("am", "pm", "a.m", "p.m"):
        suffix = words[i].replace(".", "")
        i += 1
    if words[i:i+1] == ["baje"]:
        i += 1
    elif not suffix and not (period and match and match[2]):
        return "", 0
    return _format(hour, minute, period, suffix, daily), i


def _format(hour: int, minute: int, period: str, suffix: str, daily: bool) -> str:
    if period == "night":
        period = "am" if hour in (12, 1, 2, 3, 4) else "pm"
    if (period and suffix and period != suffix) or (daily and not (period or suffix)):
        return ""
    clock = f"{hour}:{minute:02d}" if minute else str(hour)
    return f"at {clock}{suffix or period}"


def time_prefix(words: list[str]) -> tuple[str, int]:
    """Return the schedule and its original token count, or consume nothing on ambiguity."""
    if not words:
        return "", 0
    duration, used = _duration(words)
    if used:
        return duration, used
    day = {"aaj": "today", "kal": "tomorrow", "today": "today", "tomorrow": "tomorrow",
           "roz": "every day", "roj": "every day", "rozana": "every day", "daily": "every day"}.get(words[0], "")
    i = int(bool(day))
    if words[:2] == ["har", "din"]:
        day, i = "every day", 2
    period_word = words[i] if i < len(words) else ""
    period = _PERIODS.get(period_word, "")
    if period:
        i += 1
        if i < len(words) and words[i] in ("ko", "ke"):
            i += 1
    clock, used = _clock(words[i:], period, day == "every day")
    if used:
        return (f"{day} {clock}".strip(), i + used) if clock else ("", 0)
    if not day or day == "every day":
        return "", 0
    if period:
        if i < len(words) and (words[i].isdecimal() or number(words[i:i+1]) is not None):
            return "", 0  # "kal subah seven ..." may have lost its clock marker
        label = {"am": "morning", "night": "night"}.get(period, "evening")
        if period_word in ("dopahar", "dopaher", "afternoon"):
            label = "afternoon"
        return f"{day} {label}", i
    return day, i + int(words[i:i+1] == ["ko"])
