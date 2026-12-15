"""Making Nandi's speech recogniser your own: tuning Parakeet to your voice.

Phase 1, the test set: ``nandi stt record`` has you read prompts, in sessions of about 50, and
saves each take with what you said into ``data/bench/speech/<session>/``, where ``nandi bench``
(and so self-improvement) scores every recogniser against them. ``nandi stt status`` shows how
far the set has come. Test clips are never trained on.

Then the training takes (``nandi stt record --train``), "Hey Nandi" said on its own
(``--wake``, ``wake.py``), your reviewed conversation turns (``turns.py``), and the tuning
itself (``nandi stt train``, ``train.py``).
"""
