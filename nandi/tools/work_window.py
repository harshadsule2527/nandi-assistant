"""Local timing for unfinished work. Never store a schedule, input event or task here."""

from datetime import timedelta
import sys

from .priorities import Agenda
from .routines import project_hint
from .schedule import first_conflict, say_time


REASONS = {
    "return": "there was unfinished work and PC activity resumed after a break",
    "meeting_end": "a scheduled event had just ended and there was unfinished work",
    "usual_work": "there was unfinished work around your usual project update time",
}
MIN_GAP = timedelta(minutes=20)


def _task(snap):
    return next((t for t in snap.projects.get(snap.active, {}).get("tasks", []) if not t["done"]), None)


def _linked(snap):
    return bool(snap.state and snap.state.get("project", snap.active) == snap.active)


def already_prompted(state, snap, stamp):
    return (state.get("work_version") == list(snap.version)
            and state.get("work_day", "") > (stamp.date() - timedelta(days=7)).isoformat())


class WorkWindow:
    """One scheduler's last observation. A restart or consent change invalidates the break."""

    def __init__(self, idle=None):
        if idle is None and sys.platform == "win32":
            from ..usage.tracker import input_idle_seconds
            idle = input_idle_seconds
        self.idle = idle
        self.away = None

    def reason(self, memory, session, revision, state, snap, agenda, distance):
        stamp = agenda.now
        previous, self.away = self.away, None
        if (not (_linked(snap) or _task(snap)) or snap.state.get("phase") == "active"
                or distance < MIN_GAP or agenda.ongoing() or agenda.overdue()
                or first_conflict(agenda.events, after=stamp)):
            return None
        if already_prompted(state, snap, stamp):
            return None
        if self.idle:
            try:
                seconds = self.idle()
            except OSError:
                return None
            if seconds is None or seconds < 0:
                return None
            key = stamp.date(), revision, snap.version
            if seconds >= 15 * 60:
                self.away = key, stamp
            if seconds >= 5 * 60:
                return None
            if (previous and previous[0] == key
                    and timedelta() < stamp - previous[1] <= timedelta(minutes=6)):
                return "return"
        if any(not e["all_day"] and e["start"] < e["end"] and
               timedelta() <= stamp - e["end"] <= timedelta(minutes=15) for e in agenda.events):
            return "meeting_end"
        if project_hint(memory, session, stamp, False):
            return "usual_work"
        return None


def review_window(brief, snap, mixed):
    """Recompute on demand. An earlier notification never authorizes resuming work."""
    from .work_context import work_line

    task = _task(snap)
    if _linked(snap):
        line = work_line(snap, mixed)
        if note := snap.state.get("note"):
            line += (" Aapka note, " if mixed else " Your return note, ") + note.rstrip(".") + "."
    elif task:
        project = snap.projects[snap.active]["name"]
        line = (f'{project} ka agla task hai {task["text"].rstrip(".")}.' if mixed else
                f'Next on {project}, {task["text"].rstrip(".")}.')
    else:
        return ("Abhi koi pending kaam nahi mila." if mixed else
                "No saved focus or unfinished task for the active project.")
    now = brief.now()
    agenda = Agenda.read(now, brief.settings.sections, brief.ics_path, brief.reminders, strict=True)
    timed = agenda.timed()
    if meeting := agenda.ongoing():
        end = say_time(meeting["end"])
        if meeting["end"].date() != now.date():
            end = f'{meeting["end"]:%A} {end}'
        timing = (f"Abhi meeting chal rahi hai, {end} tak." if mixed else
                  f"A scheduled event is in progress until {end}.")
    elif agenda.overdue():
        timing = ("Pehle overdue reminder dekho." if mixed else
                  'A reminder is overdue. Ask "What needs my attention?"')
    elif first_conflict(agenda.events, after=now):
        timing = ("Pehle calendar ka overlap dekho." if mixed else
                  'Two events overlap. Ask "What needs my attention?"')
    elif timed:
        when = timed[0][0]
        minutes = int((when - now).total_seconds() // 60)
        timing = (f'Agla scheduled item {say_time(when)} par hai.' if mixed else
                  f'The next known item is at {say_time(when)}.')
        if when - now >= MIN_GAP and not (agenda.calendar_error or agenda.reminder_error):
            block = min(25, minutes - 5)
            timing += (f" {block} minute kaam kar sakte hain." if mixed else
                       f" A {block}-minute focus block would leave at least five minutes before it.")
    elif agenda.calendar_error or agenda.reminder_error:
        timing = ""
    else:
        timing = ("Aaj aur koi timed item nahi dikha." if mixed else
                  "I see no later timed items today in the connected sources.")
    if agenda.calendar_error or agenda.reminder_error:
        timing += (" Schedule ki jaankari adhoori hai." if mixed else
                   " I can't verify the full schedule. " +
                   " ".join(filter(None, (agenda.calendar_error, agenda.reminder_error))))
    return f"{timing.strip()} {line}"
