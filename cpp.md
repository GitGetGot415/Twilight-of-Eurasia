# C++

Should some of this game's Python code be rewritten in C++? **Not now.** Slow parts can still be fixed in Python for less work. C++ becomes worth it only if one self-contained calculation stays slow after that.

The same question was asked for [Greater Diplomacy 5](https://github.com/GitGetGot415/Greater-Diplomacy-5) (GD5), with the same answer but partly different reasons. See [Compared with GD5](#compared-with-gd5).

Most of this document is about moving single calculations to a C++ library that Python calls. For a rewrite of the whole game, see [A full rewrite](#a-full-rewrite).

The times below were measured on one fast PC (Ryzen 7 9800X3D) in January 2027. Slower PCs and the web version take longer.

## Pros

- **Large calculations get much faster.** A distance search over the whole map (8,834 provinces) takes 5.5 ms in Python and 0.5 ms in C++.
- **The map stays smooth while a day runs.** A day runs on its own thread, but Python runs only one thread at a time, so the day and the drawing slow each other down. C++ code called through `ctypes` does not block Python:

  | Running beside a test frame | Frame time |
  |---|---|
  | Nothing | 15 ms |
  | Python work | 31 ms |
  | C++ work | 15 ms |

  The web version has no threads, so it does not get this benefit.
- **The method is already in use.** [soloud.py](soloud.py) loads the sound library with `ctypes`, and a new library could be loaded the same way.

## Cons

- **The time is not in one place.** A day is AI choices, entry rules, wars, construction and many other small steps. These read and change Python dictionaries, which C++ cannot use directly.
- **Converting the data costs time.** The 0.5 ms search above takes 2.2 ms once the map is turned into number arrays and the result is turned back. For small calls, C++ can be slower than Python.
- **Rules can end up written twice.** The day, the AI, the player's orders and the UI share rules such as which land a unit can enter. A C++ copy must always match the Python one, or every caller must use C++.
- **Every platform needs its own library.** Windows, macOS (Intel and Apple chips) and web each need a separate build. Web is the hardest, because the library must match the Python version that runs in the browser.
- **Changes get slower.** A Python change only needs a restart. A C++ change needs a compiler and a new library for every platform, and a mistake can crash the game without a Python error message.

## What to fix first

The largest cost found was not a slow language but repeated work. In a late save with 22 countries at war, one day of front orders took about 320 ms, and about 250 ms of it was route searches. Two small Python changes brought it down to about 150 ms:

- **The unit route search checked the same entry rules again and again.** A province has about six neighbors, so a search asked several times if the unit could enter it. Each search now remembers the answer.
- **The fronts repeated searches that had already failed.** When every land route to a front went through enemy land, a second search found the same land routes and rejected them again. That second search is now skipped.

The orders and routes were identical before and after in the three saves compared. Days without many divisions looking for a new route take as long as before.

Look for this kind of repeated work before C++ is considered for any other slow part.

**Code:** [movement.py](data/queries/movement.py) (`find_unit_move_paths_to_destinations`, `_can_unit_enter`), [fronts.py](map_logic/system32/fronts.py) (`_hold`).

## If air and supply are added

The game has neither now. Both can be fast in Python if they are designed for it.

- **Supply:** the distance from every province to its nearest supply city takes 5.5 ms with one search for the whole world, and 9 to 18 ms with one search per country. C++ would save about 3 ms a day on the first. This test did not include supply limits or the UI. The old supply system was removed in December 2026, and the clock's stop at the end of a day went from about 390 ms to 160 ms.
- **Air:** fights between wings in air zones are a small calculation. The AI that chooses where to send them is the larger cost, and it is the kind of code that is hard to move to C++.

## Compared with GD5

| | Twilight of Eurasia | GD5 |
|---|---|---|
| Time | Real time: 24 hours a day, then a short stop for the day's work | Turns: one long calculation after everyone has given orders |
| What slow code feels like | The clock stops again and again, and frames slow down | One wait per turn |
| Typical time | About 120 ms for a quiet day, and several times that in large wars | 1.5 to 2.2 s for an average turn on the large maps |
| Where the time goes | AI, fronts and route searches, industry | About 70% is AI and diplomacy; combat and movement are about 3% |
| More processor cores | One process, with the day on a thread | On desktop, separate worker processes plan construction and unit orders |
| Air and supply | Not in the game | Both in the game |
| Code in `map_logic` and `data` | About 16,500 lines | About 70,000 lines |
| Mods | None | Can change Python functions, but could not change C++ code |
| Builds | Windows, macOS, web | Windows, Windows 7, macOS, Linux, web, Android |

**Where C++ fits better here:**

- Days follow each other without a break, so a few milliseconds saved each day are noticed more than the same saving in a turn.
- GD5 also draws the map while a turn runs on a thread, but there it happens once per turn and worker processes take some of the load. Here it happens every day.
- There is less code to move, there are fewer platforms, and there are no mods to break.

**Where the answer is the same:**

- In both games the time is spread over many functions that share rules with the UI and the AI.
- In both games, repeated work in Python was the better target. In GD5, one fix to a repeated list in the air phase made turns about 10% faster with identical results.
- GD5 shows what to expect from air: its AI's air orders took 17% to 24% of the measured turn time.

**GD5 code:** [turn_manager.py](https://github.com/GitGetGot415/Greater-Diplomacy-5/blob/main/map_logic/system32/turn_manager.py) (the turn's thread), [ai_order_workers.py](https://github.com/GitGetGot415/Greater-Diplomacy-5/blob/main/map_logic/ai/ai_order_workers.py) (worker processes), [air_processor.py](https://github.com/GitGetGot415/Greater-Diplomacy-5/blob/main/map_logic/system32/air_processor.py) (air).

## A full rewrite

Rewriting the whole game in C++ would give the most speed, but it is **not recommended**. It would replace about 53,000 lines of working code, and most of them have little to do with how long a day takes:

| Part | Lines | Share |
|---|---|---|
| UI, screens and map editor | About 35,700 | 67% |
| Game rules, AI and data | About 16,500 | 31% |
| Other | About 1,200 | 2% |

No rewrite was tested, so the gains below are expectations, not measurements.

**Benefits:**

- **Much faster days.** Provinces and units would be C++ data, with nothing to convert and no rules written twice. A quiet day could go from about 120 ms to less than 10 ms.
- **More processor cores.** The day would not slow down the drawing, and AI countries could plan at the same time.
- **Room to grow.** Air, supply and many more units would need less careful design to stay fast.
- **A better web version.** It would start faster and run days much faster.
- **Earlier error checks.** The compiler finds wrong types and missing names before the game starts.

**Costs:**

- **Rules can change by accident.** There are no automated tests, so a small difference in order, rounding or random numbers could change battles and AI choices without an error.
- **New features stop, or are written twice,** until the rewrite is finished.
- **Drawing gains less than the rules.** pygame and NumPy already do much of the heavy drawing work in C.
- **Every later change is slower,** because it needs a compile, and a memory mistake can crash the game without a clear message.
- **Python code can no longer be copied between this game and GD5.**

The scenarios, images and JSON files could stay the same.

**It makes sense only if** the game needs several times more provinces or units, the web version must run as well as the desktop one, or days are still too slow after the Python fixes with the time spread over the whole day. Even then, compare it with a game engine such as Godot first: an engine already has UI, sound and builds for each platform, and the UI is the largest part of this code.

## When to ask again

Moving a single calculation to C++ is worth another look when **all** of these are true:

1. One calculation takes more than about 50 ms of a normal day.
2. Python fixes have already been tried on it.
3. It works on plain numbers, such as distances or totals, and reads few game rules.
4. One call does a lot of work, so converting the data costs little in comparison.

New map calculations are easier to move later if they are separate functions that take and return simple numbers.
