"""Limited checks on uncertain, already addressed speech. Never decode a wake or a yes."""
from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

from .. import hinglish
from .asr import to_float
from .hindi_text import name_key

_MODEL = "indicconformer-hi-ctc.w8.onnx"
_VOCAB = "indicconformer-hi.vocab"
_FAMILY = tuple("मम्मी पापा भाई दीदी माँ माता बाबा दादी नानी अंकल आंटी मम्मा डैडी मामा".split())
RETRY_HINTS = (*_FAMILY, *(name + " को" for name in _FAMILY),
               "लियो", "लीओ", "नंदी", "सुनो", "उठो", "उठ जाओ", "कॉल करना",
               "फोन करना", "याद दिलाना", "याद दिला देना", "काम है")


@dataclass(frozen=True)
class Clarification:
    """Spoken directly, never sent to the agent or recorded as a user command."""
    message: str


def ctc_path(config) -> Path | None:
    folder = config.get("voice", "stt", "hinglish_ctc", default="")
    if folder:
        path = config.resolve_path(folder)
        if all((path / name).is_file() for name in (_MODEL, _VOCAB)):
            return path
    return None


class HindiCTC:
    """Unprompted CPU check. The local ONNX export accepts 16 kHz mono audio."""

    def __init__(self, folder: Path, threads: int):
        import onnxruntime as ort

        self.pieces = (folder / _VOCAB).read_text(encoding="utf-8").splitlines()
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(folder / _MODEL), sess_options=options,
                                            providers=["CPUExecutionProvider"])

    def transcribe(self, audio: bytes) -> str:
        scores = self.session.run(None, {"audio": to_float(audio)})[0]
        blank = len(self.pieces)
        if scores.ndim != 2 or scores.shape[1] != blank + 1:
            raise ValueError("Hindi CTC vocabulary and model disagree")
        tokens = (self.pieces[k] for k, _ in groupby(scores.argmax(axis=1)) if k != blank)
        return "".join(tokens).replace("▁", " ").strip()


def water_conflict(swift: str, hindi: str, independent: str = "") -> Clarification | None:
    # Never resolve a possible "nahin" by majority vote. Do not infer a repeat
    # interval, or change pilana (give water) to peena (drink).
    if not hinglish.negated_action(swift) or hinglish.negated_action(hindi):
        return None
    if not all(re.search(r"\bpa+ni\b.*\byaad\b", hinglish.normalized(t)) for t in (swift, hindi)):
        return None
    topic = "Paani"
    for verb, spelling in (("pila+ne", "pilane"), ("p(?:ee|i)ne", "peene")):
        if all(re.search(rf"\bpa+ni {verb}\b", hinglish.normalized(t)) for t in (swift, independent)):
            topic += " " + spelling
            break
    return Clarification(f"{topic} ka reminder clear nahi tha. Please repeat the task and time in Hindi or English.")


def family_call(hindi: str, retry: str, independent: str) -> str:
    """Reconcile a truncated call with an independently heard reminder.

    A name hint alone is never enough. Accept only an untimed family call.
    A clipped pronoun can support a tentative reading with the same initial,
    but a different name, extra task, number, time or negative rules it out.
    """
    task = r"(call|phone) karna(?: hai)?"
    ending = r"(?: ya| yaad(?: dila(?: dena)?)?| yaad dilana)"
    first = re.fullmatch(r"(?:(\S+) ko )?" + task + ending, hinglish.normalized(hindi))
    second = re.fullmatch(r"(\S+) ko " + task + ending, hinglish.normalized(retry))
    # CTC can double a vowel sign across a blank. Normalize for comparison only.
    clean = re.sub(r"([ा-ौ])\1+", r"\1", independent)
    check = re.fullmatch(r"(\S+) ko (call|phone|कैल) karna(?: hai)? yaad (?:dila dena|dilana)",
                         hinglish.normalized(clean))
    if not (first and second and check):
        return ""
    name = retry.split()[0]
    if name not in _FAMILY or first[2] != second[2] or (first[1] and first[1] != second[1]):
        return ""
    if check[2] != second[2] and not (check[2] == "कैल" and second[2] == "call"):
        return ""
    if name_key(check[1]) != name_key(name):
        # Never reinterpret a clear "mere ko call" as a relative's name.
        if check[1] != "mere" or check[2] != "कैल" or not name_key(name).startswith("m"):
            return ""
    # Only a proposal. The standard mixed voice flow reads back the full
    # recipient and action and requires a fresh, explicit confirmation.
    return f"{hinglish.normalized(name).capitalize()} ko {second[2]} karna hai yaad dila dena"
