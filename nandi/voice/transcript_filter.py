"""Telling real speech apart from what the speech recogniser made up, and real
interruptions apart from noise.

Whisper is trained on subtitled video, so on audio it can't make out (the TV, a distant
voice, Nandi's own voice leaking past echo cancellation) it often writes something anyway:
a stock subtitle line ("Thanks for watching") or one phrase looped ("Good morning. Good
morning. Good morning."). Nandi then answers words nobody said. These checks catch the two
shapes that are never real requests, plus decodes Whisper itself rates as failed.

``is_barge_in`` decides whether what you said while Nandi was talking should stop it: a
cough, an "mm" or one stray word shouldn't, "wait, stop" or "stop" should.

Pure Python (no Pipecat), so it is testable anywhere.
"""

from __future__ import annotations

import re

# Whisper's own limits for a decode it considers failed (``log_prob_threshold`` and
# ``compression_ratio_threshold`` in faster-whisper): below this average log
# probability it is guessing, and above this compression ratio the text repeats itself.
# On the recorded clips of your voice (data/bench/speech) real speech scored -0.30 to
# -0.94 and 0.82 to 1.00.
LOGPROB_FLOOR = -1.0
COMPRESSION_CEILING = 2.4

# Lines Whisper writes for non-speech because its training subtitles do: nobody says these
# to an assistant. "Thank you" is left out on purpose: people do say it to Nandi.
PHANTOM_PHRASES = frozenset({
    "thanks for watching",
    "thank you for watching",
    "thank you so much for watching",
    "thanks for watching and see you next time",
    "please subscribe",
    "please like and subscribe",
    "like and subscribe",
    "subscribe to my channel",
    "dont forget to like and subscribe",
    "see you in the next video",
    "subtitles by the amara org community",
    "subtitles by",
    "you",
})

LOOP_SENTENCES = 3    # the same sentence (of 2+ words) this many times, and nothing else
LOOP_WORDS = 4        # the same single word this many times, and nothing else

_SENTENCE_SPLIT = re.compile(r"[.!?,;]+")


def normalize(text: str) -> str:
    """Lower case, apostrophes dropped, other punctuation to spaces, single spaces:
    "Don't stop!" -> "dont stop"."""
    text = text.lower().replace("'", "").replace("’", "")
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def weak_segment(avg_logprob: float | None, compression_ratio: float | None) -> bool:
    """True for a recogniser segment Whisper itself would count as a failed decode."""
    if avg_logprob is not None and avg_logprob < LOGPROB_FLOOR:
        return True
    return compression_ratio is not None and compression_ratio > COMPRESSION_CEILING


def phantom_reason(text: str) -> str | None:
    """Why ``text`` is made up rather than heard ("subtitle line", "repetition loop"), or
    None when it may well be real speech."""
    norm = normalize(text)
    if not norm:
        return None
    if norm in PHANTOM_PHRASES:
        return "subtitle line"
    sentences = [normalize(s) for s in _SENTENCE_SPLIT.split(text)]
    sentences = [s for s in sentences if s]
    if (len(sentences) >= LOOP_SENTENCES and len(set(sentences)) == 1
            and len(sentences[0].split()) >= 2):
        return "repetition loop"
    words = norm.split()
    if len(words) >= LOOP_WORDS and len(set(words)) == 1:
        return "repetition loop"
    return None


# Words that, on their own, are someone thinking aloud or agreeing, not a request. In the
# voice logs up to 2026-12-18, 17 of about 115 voice turns were only these ("Yeah." 6 times,
# "Okay." 6, "So", "Um", "Right.", "Yeah. Okay.") and each went to the model, which answered
# them. "yes", "no", "stop", "thanks" and the like are left out: they mean something alone.
FILLER_WORDS = frozenset({
    "yeah", "yea", "yep", "yup", "okay", "ok", "okey", "so", "um", "umm", "uh", "uhh", "uhm",
    "hmm", "hm", "mm", "mmm", "mhm", "ah", "oh", "huh", "right", "alright", "well", "acha",
})


def is_filler(text: str) -> bool:
    """True when ``text`` is only filler words ("Yeah. Okay.", "Um"), nothing to act on."""
    words = normalize(text).split()
    return bool(words) and all(w in FILLER_WORDS for w in words)


def is_barge_in(text: str, min_words: int, phrases: frozenset[str] | set[str]) -> bool:
    """Whether ``text``, heard while Nandi is speaking, should interrupt it: at least
    ``min_words`` words, or one of the short ``phrases`` ("stop", "wait") on its own.
    Made-up text never interrupts."""
    norm = normalize(text)
    if not norm or phantom_reason(text):
        return False
    return len(norm.split()) >= max(1, min_words) or norm in phrases
