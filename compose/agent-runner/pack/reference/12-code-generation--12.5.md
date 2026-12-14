<!-- Excerpt of docs/design/12-code-generation.md section 12.5, verbatim; the source document is authoritative. -->

## 12.5 AST gate (validation against the manifest)

| Check              | Rule                                                                                                                                                                                                                                                                                                                     |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| AST_SYNTAX         | `ast.parse()` succeeds for every file                                                                                                                                                                                                                                                                                  |
| AST_SKELETON       | Non-slot regions are AST-identical to the freshly rendered skeleton                                                                                                                                                                                                                                                      |
| AST_CONFORMANCE    | Tools named as`action_tool` and `fixed_check_tool` exist and are registered; parameters match `contracts.input_schema` (names, annotations); outputs match `contracts.output_schema`; the check tool returns every identifier used by `success_gate`/`escalation_condition` that is not an input/state/bound |
| AST_DECOUPLING     | `check_tool.py` does not import `action_tool.py` (or vice versa) and does not call the action; shared code only via `models.py`/`state.py`                                                                                                                                                                       |
| AST_NO_MANUAL_LOOP | No`while` loops and no retry decorators/loops in tool bodies (iteration is declarative) *(bounded `for` over data collections allowed)*                                                                                                                                                                            |
| AST_HANDOFF        | The action path calls`state_handoff.append(...)` with every `required_fields` key; no UPDATE/DELETE against the handoff table (SQL string scan)                                                                                                                                                                      |
| AST_IMPORTS        | Imports ⊆ template base imports ∪ registry-resolved`libraries`. Forbidden: `eval`, `exec`, `compile`, `__import__`, `os.system`, `subprocess` (unless declared), `pickle`, `marshal`, `ctypes`                                                                                                     |
| AST_SQL_SAFETY     | SQL is parameterised only (no f-string/concatenated SQL)                                                                                                                                                                                                                                                                 |

The gate re-reads the stored bundle and checks it against the hashes `assemble` recorded before it
looks at any code, and never imports or runs it. Its verdicts are `gate_results` rows, one per gate
and build stage key, each carrying the `code_attempt_id` and the `bundle_sha256` it judged; a row
about another attempt or another bundle is refused, never reused, and a retry reads the rows it
already wrote. A failed check raises `GateFailed` (the correction loop, §12.4). A bundle that no
longer matches its recorded hashes (`BUNDLE_TAMPERED`), or a gate handed inputs that are not the
attempt's (`AST_GATE_INPUT_MISMATCH`), is a platform defect: the Sub-Skill goes to `BUILD_ERROR` and
a notification names the cause (E31, E32).

