"""Nandi voice layer: wake word -> speech-to-text -> orchestrator -> text-to-speech.

Engines are pluggable and lazily imported, so importing this package never
requires the heavy audio/ML dependencies. A console (``sim``) mode lets the
whole loop run with no microphone or models, and ``auto`` mode upgrades each
stage to the real engine when its dependencies and models are available.
"""

from .base import Listener, TextToSpeech, VoiceError, WakeWord
from .factory import build_voice, voice_status
from .loop import VoiceLoop

__all__ = [
    "Listener",
    "TextToSpeech",
    "WakeWord",
    "VoiceError",
    "VoiceLoop",
    "build_voice",
    "voice_status",
]
