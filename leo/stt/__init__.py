"""Making Leo's speech recogniser your own: tuning Parakeet to your voice.

Phase 1, the test set: ``leo stt record`` has you read prompts, in sessions of about 50, and
saves each take with what you said into ``data/bench/speech/<session>/``, where ``leo bench``
(and so self-improvement) scores every recogniser against them. ``leo stt status`` shows how
far the set has come. Test clips are never trained on.
"""
