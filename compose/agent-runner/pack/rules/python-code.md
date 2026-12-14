# Python code rules (extends common.md)

For the modules you write under `out/`. The build refuses a violation: `in/INTERFACE.md` sections 4 to 6 and the AST
gate (design 12.5, see `reference/`). Where this file and INTERFACE.md differ, INTERFACE.md wins.

## Allowed
- Builtins: `bool int float str bytes list dict set frozenset tuple len min max sum abs round sorted reversed range
  enumerate zip map filter any all isinstance repr divmod chr ord type callable hash slice`.
- Exceptions you may name: `Exception ValueError KeyError TypeError IndexError RuntimeError AttributeError
  ArithmeticError ZeroDivisionError LookupError NotImplementedError AssertionError StopIteration` (not
  `OverflowError`: catch `ArithmeticError` or `ValueError`).
- Syntax: functions, assignments, `if / for / with / try / raise / assert`, imports, comprehensions, lambdas,
  f-strings (never for SQL). A `for` over data is the way to iterate.
- Standard-library imports except the forbidden ones below; third-party only `pydantic`. Classes are fine for
  pydantic models and dataclasses.

## Never
- `while` loops, retry decorators or libraries, recursion (not even a helper that calls itself). Walk nested data with
  a `for` over an explicit list of items still to visit.
- `getattr setattr delattr globals locals vars dir open eval exec compile __import__ breakpoint input iter memoryview
  help exit quit`, and any name or attribute starting with `_`.
- `os sys subprocess socket pickle ctypes importlib shutil`, and any other I/O, process, thread, random or time module.
- `re.compile` or any `.compile` attribute: call `re.fullmatch(pattern, text)`, `re.search`, `re.sub` with a
  module-level pattern string.
- A literal repeat, `range` or shift past 1,000,000 items.
- `del`, `global`, `nonlocal`, `yield`, `match`, and `.execute(...)` (a package module has no connection).

## Shape
- Layout: `pkg_action_main.py` and `pkg_check_main.py`, each with `run(<every manifest input>: str) -> dict[str, Any]`;
  helpers `pkg_shared_*.py`, `pkg_action_*.py`, `pkg_check_*.py`; imports between them are relative.
- The check side never reaches the action side, directly or through another module. `pkg_shared_*` imports only
  `pkg_shared_*`, `state` and `models`. Never import `state_handoff`, `action_tool`, `check_tool` or `server`.
- `pkg_action_main.run` returns every declared output except `state_handoff_id` (the platform sets it) plus every
  `manifest.handoff.required_fields` field. `pkg_check_main.run` returns every key in `manifest.gate_outputs`.
- Python 3.12. Run the three gates in INTERFACE.md section 5 (Ruff, MyPy strict config, Black `-l 100`) on `out` until
  clean, each as one plain command.
