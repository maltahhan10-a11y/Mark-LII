"""How fast Jarvis sees and acts on this machine.

    python tools/bench_screen.py                 what this PC does by itself
    python tools/bench_screen.py "open Notepad and type hello"
                                                 a whole task, with your API key

The first form needs no key and touches nothing. The second one really does
the task, so give it something harmless. To compare with another assistant,
give both the same task on the same machine and time them the same way.
"""
from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def bench(name: str, fn, times: int = 10) -> None:
    try:
        fn()                                         # the first one pays for imports
        took = []
        for _ in range(times):
            t = time.perf_counter()
            fn()
            took.append((time.perf_counter() - t) * 1000)
        print(f"  {name:<34}{statistics.median(took):8.1f} ms   (worst {max(took):.1f})")
    except Exception as exc:
        print(f"  {name:<34} not available: {str(exc)[:80]}")


def main() -> None:
    from actions import screen_agent, screen_processor
    if sys.platform == "win32":
        from core.win.input import make_dpi_aware
        make_dpi_aware()
    print("On this machine (median of 10):")
    bench("screenshot to JPEG", screen_processor._capture_screen)
    bench("has the screen changed?", lambda: screen_processor.thumbnail(screen_processor.watched_area()))
    bench("picture + controls, one look", screen_agent._look)
    task = " ".join(sys.argv[1:]).strip()
    if not task:
        return
    print(f"\nTask: {task}")
    t = time.perf_counter()
    print("  " + str(screen_agent.screen_agent({"action": "do", "text": task})))
    print(f"  {time.perf_counter() - t:.1f} s from start to finish")


if __name__ == "__main__":
    main()
