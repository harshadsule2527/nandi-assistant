"""Self-improvement (Phase 6): Nandi tries changes to itself, keeps what is proven better.

The loop, once a day while nobody is talking to Nandi (``cycle``):

1. **Candidates** (``candidates``): package updates the research agent found, models
   already pulled in Ollama, settings you listed to explore, and (level 2) code fixes for
   failures Nandi found in its own use.
2. **Trial** (``trial``): the change is tried away from the Nandi you use: packages in
   their own venv, a setting through a one-off config overlay, code in a copy of the tree.
   Tests run, and the benchmark (``bench``) measures before and after, back to back.
3. **Decision** (``policy``): adopted only when nothing got worse and the change is within
   the autonomy level you chose (``[improve] level``); otherwise proposed to you with the
   numbers, or rejected.
4. **Switchover** (``adopt``): applied only while Nandi is stopped (the supervisor does it
   between runs), after a snapshot and with a full undo record.
5. **Probation** (``watch``): live errors and speed are compared with before; if they get
   worse, the change is undone automatically.

It also learns from its own use (``cases``): requests you corrected become test cases
(after you review them) that every later trial is measured against.
"""
