"""The voice loop that stays on this Mac.

  turn      has the user finished the sentence, or only paused?
  ears      microphone blocks in; "started", "partial" and "final" sentences out
  phrases   short replies made once and kept, and the small sounds
  session   puts it together behind the same interface as a Gemini Live session,
            so every tool, panel and setting in main.py works with either
"""
