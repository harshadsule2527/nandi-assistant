"""What you read aloud for the speech test set: about 200 prompts in eight kinds of speech,
so the score says *where* the recogniser slips, not just how often.

Most are fixed sentences. The app commands are made from the apps Nandi can open on this PC,
picked the same way every time, each app's wording fixed by its name alone. Every prompt has
a stable id (its kind and a hash of its text), so sessions never repeat one, and a prompt
you've recorded stays in the set for good, even if its app is uninstalled or this list
changes (``prompt_set(..., recorded)``).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

KINDS = {
    "apps": "opening apps by name",
    "reminders": "reminders, times and dates",
    "files": "files, folders and notes",
    "questions": "questions and web lookups",
    "conversation": "longer, natural sentences",
    "hinglish": "Hindi and Hindi-English mixed",
    "nandi": "calling, waking and stopping Nandi",
    "numbers": "numbers, amounts and timers",
}

FIXED: dict[str, list[str]] = {
    "reminders": [
        "Remind me to call the dentist tomorrow at four.",
        "Set a reminder to water the plants every morning at eight.",
        "Remind me to pay the electricity bill on the fifth of every month.",
        "Wake me up at six thirty tomorrow.",
        "Remind me in twenty minutes to check the oven.",
        "What do I have on Friday afternoon?",
        "Cancel my reminder about the gym.",
        "Move the meeting reminder to half past three.",
        "Remind me to take my medicine after dinner.",
        "Set a reminder for my mother's birthday on the twelfth of March.",
        "What's on my calendar for next week?",
        "Remind me on Sunday evening to plan the week.",
        "Snooze that reminder for ten minutes.",
        "Remind me to send the report before lunch on Monday.",
        "Do I have anything scheduled tonight?",
        "Remind me to buy vegetables on the way home.",
        "Set an alarm for seven fifteen on weekdays.",
        "Remind me the day after tomorrow to renew the insurance.",
        "What time is my first meeting tomorrow?",
        "Remind me every two hours to drink water.",
        "Clear all my reminders for today.",
        "Remind me at noon to call the bank.",
        "Is there anything due this weekend?",
        "Remind me to book train tickets before the end of the month.",
        "Show me my reminders for tomorrow.",
        "Remind me to switch off the geyser in fifteen minutes.",
        "Set a reminder for the parent teacher meeting on Thursday at five.",
        "Remind me tonight to charge my phone.",
    ],
    "files": [
        "Open the downloads folder.",
        "Find the budget spreadsheet I worked on yesterday.",
        "Write a note saying the meeting moved to Tuesday.",
        "Make a shopping list with milk, eggs, bread and tomatoes.",
        "Open my resume.",
        "Create a new document called project ideas.",
        "Rename the file draft to final version.",
        "Move the photos from the desktop into the pictures folder.",
        "Delete the old screenshots on the desktop.",
        "Open the latest PDF in downloads.",
        "Find all the files with invoice in the name.",
        "Write down that the plumber is coming on Saturday morning.",
        "Copy the presentation to the documents folder.",
        "Open the notes I wrote this morning.",
        "Save this as a text file on the desktop.",
        "Show me the biggest files in downloads.",
        "Open the folder where Nandi keeps its documents.",
        "Add bananas and rice to the shopping list.",
        "Write a short email to my manager saying I'll be late.",
        "Find the photo of the train ticket.",
        "Open the project folder on the G drive.",
        "Make a to do list for tomorrow with three things on it.",
        "Read me the last note I saved.",
        "Put a copy of the report on the desktop.",
    ],
    "questions": [
        "What's the weather like in Mumbai today?",
        "Who won the cricket match yesterday?",
        "What's the latest news about the elections?",
        "How long does it take to drive from Delhi to Jaipur?",
        "What does the word ephemeral mean?",
        "Search the web for cheap flights to Bangalore.",
        "What's the population of Japan?",
        "Give me the top headlines this morning.",
        "How do I reset my router?",
        "Is it going to rain this evening?",
        "What's the capital of Australia?",
        "Who is the current chief minister of Maharashtra?",
        "How many grams are there in a pound?",
        "Find a good recipe for paneer butter masala.",
        "What time does the sun set today?",
        "Explain how a solar panel works in simple words.",
        "What are the symptoms of dehydration?",
        "Look up the opening hours of the nearest post office.",
        "Which movies are releasing this Friday?",
        "What's the difference between a virus and bacteria?",
        "Tell me something interesting about octopuses.",
        "What's the score in the football match right now?",
        "Search for reviews of the new Pixel phone.",
        "How far is the moon from the earth?",
        "What happened in the stock market today?",
        "Translate thank you very much into Japanese.",
        "Who wrote the book The God of Small Things?",
        "What's a good stretch for lower back pain?",
    ],
    "conversation": [
        "I've had a really long day and I just want to relax for a bit, can you play something calm?",
        "Before you do anything else, tell me what you were working on when I left.",
        "I think the second option sounds better, but let me think about it until tomorrow.",
        "My sister is visiting next weekend, so I need to clean the house and buy some groceries.",
        "Honestly I'm not sure what I want for dinner, give me a few ideas that are quick to make.",
        "Can you summarise what we talked about this morning in two or three sentences?",
        "I keep forgetting where I put my keys, so remind me to hang them by the door.",
        "That wasn't what I asked, I wanted the folder, not the file inside it.",
        "Let's try that again, but this time make the list a little shorter.",
        "I'm going out for a walk now, so don't disturb me for the next half an hour.",
        "If it rains tomorrow I'll work from home, otherwise I'll go to the office as usual.",
        "The internet has been really slow since last night and I can't figure out why.",
        "When you get a chance, look into why the laptop fan is so loud today.",
        "I just finished the first chapter and I'd like to write down a few thoughts about it.",
        "Thanks, that's exactly what I needed, you can stop now.",
        "We should plan a trip somewhere in the mountains during the holidays.",
        "Tell me honestly whether this email sounds too rude before I send it.",
        "I'm trying to save money this month, so stop me if I start ordering food online.",
        "My phone battery drains really fast, what could be causing that?",
        "Read that last part again, a bit slower this time.",
        "I've been learning to cook and yesterday I made dal for the first time.",
        "Let me know when the download finishes, I'll be in the other room.",
    ],
    "hinglish": [
        "Nandi, suno.",
        "Kidhar ho?",
        "Music chala do.",
        "Kal subah saat baje yaad dila dena.",
        "Thoda volume kam karo.",
        "Aaj ka weather kaisa hai?",
        "Mera downloads folder khol do.",
        "Bas, ruko.",
        "Chup ho jao.",
        "Mummy ko call karna hai, yaad dila dena.",
        "Ek shopping list bana do, doodh aur bread.",
        "Aaj ki news sunao.",
        "Notepad open karo.",
        "Ye file delete mat karna.",
        "Thodi der baad baat karte hain.",
        "So jao, Nandi.",
        "Kya time ho raha hai?",
        "YouTube pe kuch accha chala do.",
        "Mujhe kal ki meeting yaad dila dena.",
        "Theek hai, aage badho.",
        "Uth jao Nandi, kaam hai.",
        "Kahan ho tum?",
        "Ek note likho ki gas ka bill bharna hai.",
        "Spotify khol ke gaane chala do.",
        "Aaj shaam ko kya plan hai?",
        "Ye wala nahi, doosra wala.",
        "Achha, ek kaam karo, reminder hata do.",
        "Pani peene ki yaad dilate rehna.",
        "Bahut badhiya, shukriya.",
        "Suniye, ek minute.",
    ],
    "nandi": [
        "Hey Nandi, are you there?",
        "Hi Nandi, what's the time?",
        "Okay Nandi, open notepad.",
        "Nandi, stop.",
        "Nandi, go to sleep.",
        "Hello Nandi, I need help with something.",
        "Wait, wait, not that one.",
        "Nandi, cancel that.",
        "Hey Nandi, what's on my calendar today?",
        "Nandi, listen.",
        "Stop listening for a while.",
        "Wake up, Nandi.",
        "Nandi, enough, that's fine.",
        "Hey Nandi, think hard about my budget for this month.",
        "Nandi, take your time and explain this error to me.",
        "Are you there, Nandi?",
        "Nandi, quiet please.",
        "Okay Nandi, that's all for now.",
    ],
    "numbers": [
        "Set a timer for twenty five minutes.",
        "What's eighteen percent of two thousand four hundred?",
        "Convert fifty dollars to rupees.",
        "Add three hundred and forty to my expenses.",
        "What's twelve times fifteen?",
        "Set a timer for one hour and thirty minutes.",
        "How many days until the twenty sixth of January?",
        "I spent four thousand five hundred rupees on groceries this month.",
        "Remind me in forty five minutes.",
        "What's the square root of one hundred and forty four?",
        "Split nine hundred rupees between three people.",
        "Turn the volume up to seventy percent.",
        "How many kilometres is twenty miles?",
        "Count down from ten.",
        "The meeting is in room four zero seven on the second floor.",
        "My order number is three five eight two nine.",
        "Set the brightness to forty percent.",
        "What year did India become independent?",
        "Divide two thousand by eight.",
        "Set a timer for ninety seconds.",
    ],
}

APP_TEMPLATES = ["Open {app}.", "Launch {app} for me.", "Can you open {app}?", "Start {app}.",
                 "Open {app}, please.", "Hey Nandi, open {app}."]
APP_PROMPTS = 30


@dataclass(frozen=True)
class Prompt:
    id: str
    kind: str
    text: str
    note: str = ""     # how to say it, shown with the text ("quickly, in passing"); not said


def _id(kind: str, text: str) -> str:
    return f"{kind}-{hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]}"


def _order(prompt_id: str) -> str:
    """A fixed shuffle: kinds come mixed, the same way on every run."""
    return hashlib.sha1(f"nandi-stt-test:{prompt_id}".encode()).hexdigest()


def _name_hash(name: str) -> str:
    return hashlib.sha1(name.lower().encode()).hexdigest()


def app_prompts(app_names: list[str], count: int = APP_PROMPTS,
                skip: frozenset[str] | set[str] = frozenset()) -> list[Prompt]:
    """``count`` app commands from the apps Nandi can open (not those in ``skip``). The same
    apps give the same commands: which apps and each one's wording depend only on its name,
    so installing or removing an app changes no other app's command. Names with nothing to
    say ("") or very long ones are skipped."""
    names = sorted({n for n in app_names if n and 2 <= len(n) <= 30 and n not in skip},
                   key=_name_hash)
    out = []
    for name in names[:max(0, count)]:
        template = APP_TEMPLATES[int(_name_hash(name)[:8], 16) % len(APP_TEMPLATES)]
        text = template.format(app=name)
        out.append(Prompt(_id("apps", text), "apps", text))
    return out


def prompt_set(app_names: list[str], recorded: list[Prompt] = ()) -> list[Prompt]:
    """Every test prompt, in the fixed order sessions take them in: the fixed sentences, the
    prompts already ``recorded`` (kept whatever has changed since), and app commands to make
    up ``APP_PROMPTS``, for apps no recorded command names."""
    prompts = {p.id: p for p in recorded}
    for kind, texts in FIXED.items():
        for text in texts:
            prompts.setdefault(_id(kind, text), Prompt(_id(kind, text), kind, text))
    recorded_apps = [p for p in prompts.values() if p.kind == "apps"]
    covered = {n for n in app_names if any(n in p.text for p in recorded_apps)}
    for p in app_prompts(app_names, APP_PROMPTS - len(recorded_apps), skip=covered):
        prompts.setdefault(p.id, p)
    return sorted(prompts.values(), key=lambda p: _order(p.id))
