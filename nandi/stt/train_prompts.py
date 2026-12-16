"""What you read aloud to *train* the speech recogniser (``nandi stt record --train``).

Thousands of prompts, made from templates and word lists so they vary as real requests do,
in the same eight kinds as the test set. None is a test prompt, and the training app
commands avoid the apps the test set asks for, so the test still measures speech the model
never trained on.

Order matters more than size: you'll record the first few hundred, so the order mixes the
kinds by weight, most of what session 1 of the test set showed Parakeet getting wrong
("Hey Nandi", app names, Hinglish), and about a third of other prompts start by calling Nandi,
the phrase every wake depends on. Numbers are written as words, the way Parakeet writes
them, so training doesn't change how it spells numbers.
"""

from __future__ import annotations

import hashlib
import itertools

from .prompts import Prompt, prompt_set

# How often each kind comes up, from where session 1 (2026-12-11) went wrong: calling Nandi
# 73% words wrong, apps 34%, Hinglish 100%; questions 12%, files 9%, numbers 0%.
WEIGHTS = {"nandi": 3.0, "hinglish": 3.0, "apps": 2.5, "questions": 2.0, "conversation": 2.0,
           "reminders": 1.5, "files": 1.5, "numbers": 1.0}
PER_KIND = 400          # most prompts made of each kind (more than anyone will read)
WAKE_SHARE = 3          # one in this many non-Nandi prompts starts by calling Nandi
WAKES = ["Hey Nandi, ", "Nandi, ", "Okay Nandi, ", "Hi Nandi, ", "Hello Nandi, "]


def words(n: int, to: str = "cardinal") -> str:
    """A number as Parakeet writes it: "twenty five", "two thousand four hundred"."""
    from num2words import num2words

    return num2words(n, to=to).replace("-", " ").replace(",", "")


def _h(text: str) -> str:
    # The salt keeps the project's first name on purpose: prompt ids and wake-word choice
    # hang off it, so changing it would orphan every take already recorded.
    return hashlib.sha1(f"leo-stt-train:{text}".encode()).hexdigest()


# -- word lists -------------------------------------------------------------------------------

TASKS = ["call the dentist", "pay the rent", "buy milk", "send the invoice", "take my vitamins",
         "book a cab", "water the plants", "check the mail", "feed the cat", "call my brother",
         "submit the assignment", "back up the laptop", "renew my passport", "pick up the laundry",
         "order the gas cylinder", "transfer money to Rahul", "charge the power bank",
         "reply to Priya's email", "pack my bag", "go for a run", "start the washing machine",
         "check the train timings", "recharge my phone", "take out the trash", "call the plumber",
         "print the boarding pass", "update my resume", "buy a birthday gift", "clean my desk",
         "meditate for ten minutes", "drink a glass of water", "stretch my back"]
TIMES = ["at seven", "at half past six", "at quarter to nine", "at eight thirty", "at noon",
         "tomorrow morning", "on Monday", "next Friday evening", "in ten minutes", "in an hour",
         "tonight at nine", "after lunch", "this evening", "on Sunday afternoon",
         "in fifteen minutes", "at six in the morning", "the day after tomorrow", "before bed",
         "at ten past five", "in two hours", "on the first of next month", "every Saturday"]
FOLDERS = ["downloads", "documents", "desktop", "pictures", "music", "videos", "projects",
           "screenshots", "college", "office"]
FILES = ["the budget spreadsheet", "my resume", "the tax receipts", "the meeting notes",
         "the wedding photos", "last month's invoice", "the presentation", "the rent agreement",
         "my marksheet", "the insurance policy", "the project report", "the holiday itinerary",
         "the electricity bill", "my cover letter", "the salary slip"]
FOODS = ["milk", "eggs", "bread", "tomatoes", "onions", "rice", "dal", "paneer", "apples",
         "bananas", "curd", "coffee", "sugar", "potatoes", "spinach", "biscuits", "butter"]
FACTS = ["the car service is due next week", "Amit owes me five hundred rupees",
         "the wifi password changed", "the meeting moved to Thursday",
         "the parcel is with the neighbours", "I lent my charger to Neha",
         "the landlord visits on Saturday", "my blood test is on Monday",
         "the gym is closed on Sundays", "the spare key is in the drawer"]
CITIES = ["Mumbai", "Pune", "Delhi", "Bangalore", "Chennai", "Hyderabad", "Kolkata", "Nagpur",
          "Goa", "Jaipur", "London", "Dubai", "Singapore", "New York", "Tokyo"]
DAYS = ["today", "tomorrow", "this weekend", "on Friday", "tonight", "next week"]
TOPICS = ["the monsoon", "the stock market", "electric cars", "the Indian cricket team",
          "the budget", "space missions", "the new metro line", "artificial intelligence",
          "petrol prices", "the football league"]
SEARCHES = ["cheap flights to Goa", "a good laptop under fifty thousand", "dal makhani recipe",
            "the best running shoes", "how to fix a slow laptop", "hotels near the airport",
            "a good book on history", "noise cancelling headphones", "yoga for beginners",
            "the nearest pharmacy"]
HOWTOS = ["reset my router", "clear the browser cache", "take a screenshot", "make cold coffee",
          "change my wallpaper", "speed up Windows", "connect my phone to the laptop",
          "remove a stain from a shirt", "update the drivers", "save a webpage as PDF"]
WORDS = ["serendipity", "ubiquitous", "melancholy", "pragmatic", "ambiguous", "resilient",
         "nostalgia", "meticulous", "eloquent", "frugal"]
SPORTS = ["cricket", "football", "kabaddi", "tennis", "hockey", "badminton"]
UNITS = [("kilometres", "miles"), ("dollars", "rupees"), ("kilograms", "pounds"),
         ("litres", "gallons"), ("euros", "rupees"), ("feet", "metres")]
OPENERS = ["Honestly,", "By the way,", "Before I forget,", "Okay so", "Actually,",
           "You know what,", "Listen,", "So basically,", "One more thing,", "Right,"]
CLAUSES = [
    "I was thinking we could clean up the downloads folder this weekend.",
    "the meeting went much longer than I expected today.",
    "I need to start waking up earlier, so help me stick to it.",
    "my laptop has been running hot all afternoon.",
    "I'd like a quick summary of everything on my plate tomorrow.",
    "I'm going to be busy for the next hour, so keep it quiet.",
    "can you keep track of how much I'm spending on food this month?",
    "the presentation needs to be ready by Thursday evening.",
    "I forgot to tell you, my cousin is coming to stay for a week.",
    "let's not do that right now, maybe later tonight.",
    "I think the earlier version of the letter sounded better.",
    "remind me what I asked you to remember yesterday.",
    "I want to read more this year, so suggest something short.",
    "that answer was too long, just give me the main point.",
    "I'm heading to the market, tell me what's on the list.",
    "if it doesn't rain I'll go cycling in the morning.",
    "the internet keeps dropping every few minutes.",
    "I don't need the details, just tell me if it worked.",
    "I've finished the first part, let's move on to the next one.",
    "I'm feeling a bit tired, so play something relaxing.",
    "write that down before I forget about it again.",
    "my mother called and asked about the trip next month.",
    "I'll be working late tonight, so don't remind me about dinner.",
    "check whether I already have a reminder for the bill.",
]
NANDI_LINES = [
    "Hey Nandi.", "Hey Nandi, are you listening?", "Nandi, wait.", "Nandi, stop talking.",
    "Okay Nandi, that's enough.", "Nandi, go to sleep now.", "Hi Nandi, good morning.", "Nandi, you there?",
    "Hello Nandi, quick question.", "Nandi, cancel that please.", "Nandi, hold on a second.",
    "Hey Nandi, good night.", "Nandi, never mind.", "Nandi, pause.", "Nandi, keep going.",
    "Nandi, say that again.", "Hey Nandi, wake up.", "Nandi, no, the other one.", "Okay Nandi, thanks.",
    "Nandi, that's wrong.", "Nandi, be quiet for a minute.", "Hey Nandi, I'm back.", "Nandi, louder please.",
    "Nandi, slow down.", "Nandi, start over.", "Nandi, what did you just say?", "Hey Nandi, help me out.",
    "Nandi, stop listening.", "Nandi, I'm leaving now.", "Nandi, are you still awake?",
]
NANDI_ASKS = ["what's the time?", "what's on today?", "open notepad.", "play some music.",
            "set a timer.", "how's the weather?", "read my reminders.", "take a note.",
            "what's the news?", "turn the volume down.", "open my downloads.", "what day is it?"]
HINGLISH_FIXED = [
    "Nandi, idhar aao.", "Suno Nandi.", "Kya haal hai?", "Gaana band karo.", "Awaaz badhao.",
    "Awaaz thodi kam karo.", "Abhi nahi, baad mein.", "Ek minute ruko.", "Haan, ye wala.",
    "Nahi, wo wala.", "Phir se bolo.", "Dheere bolo.", "Kuch accha sunao.", "Aaj kya date hai?",
    "Kal ka plan kya hai?", "Mera phone kahan hai?", "Light band kar do.", "Bas ho gaya.",
    "Theek hai, chalo.", "Kya bola tumne?", "Mujhe neend aa rahi hai.", "Khana kya banaun?",
    "Aaj bahut kaam hai.", "Thoda help karo.", "Meri list padho.", "Sab reminders dikhao.",
    "Ye galat hai.", "Ye sahi hai.", "Kitna time laga?", "Office ke liye nikalna hai.",
    "Baarish hogi kya aaj?", "Chai bana leta hoon.", "Mummy ka phone aaya tha.",
    "Paise transfer karne hain.", "Kal subah jaldi uthna hai.", "Nandi, chup ho jao.",
    "Nandi, so jao.", "Nandi, utho.", "Nandi, sun rahe ho?", "Kya kar rahe ho, Nandi?",
    # Answers to "Should I ...?" (the orchestrator's _yes_no): an English model hears
    # "kar do" as "Cardew" and "bilkul" as "Bill Cole" until it has learnt them.
    "Haan, kar do.", "Haan ji.", "Haan, theek hai.", "Bilkul, kar do.", "Zaroor.",
    "Nahi, mat karo.", "Rehne do.", "Nahi yaar, cancel karo.", "Ho, kar.", "Nako.",
]
HINGLISH_TEMPLATES = ["{app} khol do.", "{app} band karo.", "{app} chalu karo.", "Zara {app} kholna."]
HINGLISH_TIMES = ["subah saat baje", "shaam paanch baje", "raat nau baje", "kal subah",
                  "dus minute baad", "aadhe ghante mein", "dopahar ko", "Somvaar ko"]
HINGLISH_TASKS = ["dawai lena", "bill bharna", "doodh lana", "gym jaana", "papa ko call karna",
                  "kapde uthana", "paudhon ko pani dena", "report bhejna"]


# -- making the prompts -------------------------------------------------------------------------

def _sayable(app_names: list[str], test_apps: set[str], longest: int = 30) -> list[str]:
    """App names as written on the Start menu: not the test set's, not the lowercase
    nicknames ("vs code" reads oddly in a prompt; its app is there under its own name)."""
    return sorted({n for n in app_names if n and 2 <= len(n) <= longest and n not in test_apps
                   and n != n.lower()})


def _apps(app_names: list[str], test_apps: set[str]) -> list[str]:
    names = _sayable(app_names, test_apps)
    templates = ["Open {app}.", "Launch {app}.", "Can you open {app} for me?", "Start {app}.",
                 "Open {app}, please.", "I need {app} open.", "Bring up {app}.",
                 "Close {app}.", "Switch to {app}.", "Could you launch {app}?"]
    return [t.format(app=a) for a in names for t in templates]


def _numbers() -> list[str]:
    out = [f"Set a timer for {words(n)} minutes." for n in (3, 7, 12, 15, 20, 35, 40, 45, 50, 90)]
    out += [f"What's {words(a)} times {words(b)}?" for a, b in
            itertools.product((6, 7, 8, 9, 12, 13, 14), (4, 7, 9, 11, 16))]
    out += [f"What's {words(p)} percent of {words(n)}?" for p, n in
            itertools.product((5, 10, 12, 15, 25, 30), (800, 1500, 3600, 12000))]
    out += [f"Convert {words(n)} {a} to {b}." for n in (5, 12, 26, 100, 250) for a, b in UNITS]
    out += [f"Add {words(n)} rupees to my expenses for {f}." for n in (60, 120, 340, 1250, 4500)
            for f in ("groceries", "petrol", "dinner", "the electricity bill")]
    out += [f"Turn the volume to {words(p)} percent." for p in (10, 25, 35, 50, 65, 80, 100)]
    out += [f"How many days until the {words(d, 'ordinal')} of {m}?" for d in (2, 9, 14, 21, 28)
            for m in ("March", "August", "October", "December")]
    out += [f"My PIN code is {' '.join(words(int(c)) for c in code)}." for code in
            ("411001", "400076", "560034", "110016", "440010")]
    out += [f"Divide {words(a)} by {words(b)}." for a, b in itertools.product((96, 450, 1200), (3, 4, 6, 8))]
    return out


def _by_kind(app_names: list[str], test_apps: set[str]) -> dict[str, list[str]]:
    reminders = [t.format(task=task, time=time) for task in TASKS for time in TIMES for t in
                 ("Remind me to {task} {time}.", "Set a reminder to {task} {time}.",
                  "Don't let me forget to {task} {time}.")]
    files = ([f"Open the {f} folder." for f in FOLDERS]
             + [f"Find {x}." for x in FILES] + [f"Open {x}." for x in FILES]
             + [f"{verb} {x} to the {f} folder." for verb in ("Move", "Copy") for x in FILES for f in FOLDERS]
             + [f"Make a note that {fact}." for fact in FACTS]
             + [f"Add {a} and {b} to the shopping list." for a, b in itertools.permutations(FOODS, 2)])
    questions = ([f"What's the weather in {c} {d}?" for c in CITIES for d in DAYS]
                 + [f"How far is {a} from {b}?" for a, b in itertools.permutations(CITIES[:10], 2)]
                 + [f"What's the latest news about {t}?" for t in TOPICS]
                 + [f"Search the web for {s}." for s in SEARCHES]
                 + [f"Who won the {s} match {d}?" for s in SPORTS for d in ("yesterday", "last night", "on Sunday")]
                 + [f"What does {w} mean?" for w in WORDS]
                 + [f"How do I {h}?" for h in HOWTOS]
                 + [f"What time is it in {c}?" for c in CITIES])
    conversation = [f"{o} {c}" for o in OPENERS for c in CLAUSES]
    nandi = NANDI_LINES + [f"{w}{a}" for w in WAKES for a in NANDI_ASKS]
    hinglish = (HINGLISH_FIXED
                + [t.format(app=a) for a in _sayable(app_names, test_apps, longest=20)[:40]
                   for t in HINGLISH_TEMPLATES]
                + [f"{w.capitalize()} {t} yaad dila dena." for w in HINGLISH_TIMES for t in HINGLISH_TASKS])
    return {"apps": _apps(app_names, test_apps), "reminders": reminders, "files": files,
            "questions": questions, "conversation": conversation, "hinglish": hinglish,
            "nandi": nandi, "numbers": _numbers()}


def _with_wake(kind: str, text: str) -> str:
    """About a third of the non-Nandi prompts start by calling Nandi, as you often would."""
    if kind in ("nandi", "hinglish") or int(_h(text)[:6], 16) % WAKE_SHARE:
        return text
    wake = WAKES[int(_h(text)[6:10], 16) % len(WAKES)]
    return wake + text[0].lower() + text[1:] if not text.startswith(("I ", "I'")) else wake + text


def training_prompts(app_names: list[str], test: list[Prompt] | None = None) -> list[Prompt]:
    """Every training prompt, best first: kinds mixed by ``WEIGHTS``. None is in ``test``
    (the test set as it stands, recorded prompts included), nor names one of its apps."""
    test = prompt_set(app_names) if test is None else test
    test_texts = {p.text.lower() for p in test}
    test_apps = {a for a in app_names
                 if any(a in p.text for p in test if p.kind == "apps")}
    pools: dict[str, list[Prompt]] = {}
    for kind, texts in _by_kind(app_names, test_apps).items():
        chosen = sorted(set(texts), key=_h)[:PER_KIND]
        pools[kind] = []
        for text in chosen:
            text = _with_wake(kind, text)
            if text.lower() not in test_texts:
                pools[kind].append(Prompt(f"train-{kind}-{_h(text)[:8]}", kind, text))
    # smooth weighted round robin: the mix is right in every stretch, not just overall
    order, credit = [], {k: 0.0 for k in pools}
    total = sum(WEIGHTS[k] for k in pools if pools[k])
    while any(pools.values()):
        for k in pools:
            if pools[k]:
                credit[k] += WEIGHTS[k]
        k = max((k for k in pools if pools[k]), key=lambda k: credit[k])
        credit[k] -= total
        order.append(pools[k].pop(0))
        total = sum(WEIGHTS[k] for k in pools if pools[k])
    return order
