"""Conservative whole-turn shortcuts. No execution, history, disk or model calls."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
import re

from ..tools.registry import strip_politeness


@dataclass(frozen=True)
class Route:
    kind: str
    answer: str = ""

    def reply(self, profile):
        if self.answer:
            return self.answer
        mixed = profile["language"] == "hinglish"
        direct = profile["tone"] == "direct"
        if self.kind == "thanks":
            return "Koi baat nahi." if mixed else "You're welcome."
        if self.kind == "presence" or direct:
            return "Haan, main yahin hoon." if mixed else "I'm here."
        return "Haan, bataiye. Kya chal raha hai?" if mixed else "Hi! What's on your mind?"


# Only two explicit operands. No expression interpreter, exponent syntax or guessed units.
_NUMBER = r"[+-]?(?:[0-9]{1,12}(?:\.[0-9]{1,8})?|\.[0-9]{1,8})"
_PREFIX = re.compile(r"^(?:what is|how much is|calculate|compute|convert|tell me)\s+")
_GROUPED = re.compile(r"(?<![\d,.])(?:[0-9]{1,3}(?:,[0-9]{3}){1,3}|"
                      r"[0-9]{1,2}(?:,[0-9]{2}){1,4},[0-9]{3})(?![\d,])")
_BINARY = re.compile(
    rf"({_NUMBER})\s*(plus|minus|times|multiplied by|divided by|[+*/x×÷−-])\s*({_NUMBER})")
_PERCENT = re.compile(rf"({_NUMBER})\s*(?:%|percent|per cent) (of|off) ({_NUMBER})")
_KA_PERCENT = re.compile(rf"({_NUMBER}) ka ({_NUMBER})\s*(?:%|percent|per cent)")
_RATIO = re.compile(rf"what (?:percentage|percent) (?:is )?({_NUMBER}) (?:of|out of) ({_NUMBER})")
_CONVERT = re.compile(rf"({_NUMBER})\s*([a-z]+) (?:in|to) ([a-z]+)")
_UNITS = {
    alias: (dimension, Decimal(scale), name)
    for dimension, scale, name, aliases in (
        ("length", "0.001", "mm", "mm millimeter millimeters millimetre millimetres"),
        ("length", "0.01", "cm", "cm centimeter centimeters centimetre centimetres"),
        ("length", "1", "m", "m meter meters metre metres"),
        ("length", "1000", "km", "km kilometer kilometers kilometre kilometres"),
        ("length", "0.0254", "inches", "inch inches"),
        ("length", "0.3048", "ft", "ft foot feet"),
        ("length", "1609.344", "miles", "mi mile miles"),
        ("mass", "1", "g", "g gram grams"),
        ("mass", "1000", "kg", "kg kilogram kilograms kilos"),
        ("mass", "453.59237", "lb", "lb lbs pound pounds"),
        ("time", "1", "seconds", "s sec secs second seconds"),
        ("time", "60", "minutes", "min mins minute minutes"),
        ("time", "3600", "hours", "h hr hrs hour hours"),
        ("time", "86400", "days", "day days"),
    ) for alias in aliases.split()
}


def _format(value, unit=""):
    rounded = round(value, 8)
    if not rounded and value:
        return "The result is too small to show to eight decimal places."
    number = format(rounded, "f").rstrip("0").rstrip(".") if rounded else "0"
    if abs(rounded) == 1 and unit in {" seconds", " minutes", " hours", " days", " miles", " inches"}:
        unit = unit[:-2] if unit == " inches" else unit[:-1]
    return ("About " if rounded != value else "") + number + unit


def _calculate(text):
    text = _GROUPED.sub(lambda m: m[0].replace(",", ""), text)
    text = re.sub(r" kitna (?:hai|hoga|hota hai)$", "", text)
    expr = _PREFIX.sub("", text)
    with localcontext() as ctx:
        ctx.prec = 56
        if m := _BINARY.fullmatch(expr):
            a, op, b = m.groups()
            # Bare dates, numeric ranges and phone numbers are ambiguous.
            if expr == text and op in {"-", "/"} and f" {op} " not in expr:
                return None
            a, b = Decimal(a), Decimal(b)
            if op in {"plus", "+"}:
                return _format(a + b)
            if op in {"minus", "-", "−"}:
                return _format(a - b)
            if op in {"times", "multiplied by", "x", "*", "×"}:
                return _format(a * b)
            return _format(a / b) if b else "Division by zero is undefined."
        if m := _PERCENT.fullmatch(expr):
            rate, mode, base = m.groups()
            amount = Decimal(rate) * Decimal(base) / 100
            return _format(Decimal(base) - amount if mode == "off" else amount)
        if m := _KA_PERCENT.fullmatch(expr):
            return _format(Decimal(m[1]) * Decimal(m[2]) / 100)
        if m := _RATIO.fullmatch(text):
            a, b = map(Decimal, m.groups())
            return _format(a * 100 / b, "%") if b else "A percentage needs a nonzero total."
        if m := _CONVERT.fullmatch(expr):
            source, target = _UNITS.get(m[2]), _UNITS.get(m[3])
            if source and target and source[0] == target[0]:
                return _format(Decimal(m[1]) * source[1] / target[1], " " + target[2])
    return None


_SHORT = re.compile(
    r"(?:tell me (?:a |one )(?:short |funny )?joke|"
    r"(?:define|what is the capital of|who wrote) [a-z][a-z -]{1,55}|"
    r"(?:explain|describe|define) [a-z][a-z -]{1,55} in (?:simple terms|one sentence|a sentence)|"
    r"what (?:does [a-z-]+ mean|is (?:a |an )[a-z-]+(?: [a-z-]+){0,3}))")
_CONTEXT = re.compile(
    r"\b(?:me|my|mine|your|we|our|us|you|it|that|this|these|those|earlier|previous|same|again|"
    r"above|last|first|second|next|today|now|current|latest|new|recent|live|price|weather|"
    r"file|screen|project|document|memory|reminder|calendar|email|search|browse|send|save|"
    r"open|create|write|run|delete|forget|remember|translate|and|then|also|please)\b")


def decide(text: str) -> Route | None:
    """Return None for the normal agent, including any unclear or multi-part request."""
    if not text or len(text) > 160 or not text.isprintable():
        return None
    text = " ".join(text.lower().replace("’", "'").split()).rstrip(".?!")
    if re.fullmatch(r"(?:hi|hello|hey)(?:,? nandi)?", text):
        return Route("greeting")
    if re.fullmatch(r"(?:are you (?:there|listening)|can you hear me)(?:,? nandi)?", text):
        return Route("presence")
    if re.fullmatch(r"(?:thanks|thank you)(?: so much| a lot)?(?:,? nandi)?", text):
        return Route("thanks")
    text = strip_politeness(text)
    if text.startswith("what's "):
        text = "what is " + text[7:]
    if any(c.isdigit() for c in text):
        if answer := _calculate(text):
            return Route("calculation", answer)
    if _SHORT.fullmatch(text) and (text.startswith("tell me ") or not _CONTEXT.search(text)):
        return Route("simple")
    return None
