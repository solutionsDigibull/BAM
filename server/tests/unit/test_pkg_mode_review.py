"""Agent package mode: the reviewer is told the platform writes the handoff and outside effects.

The review prompt 1.1.0 explains the code-package split, and `review_context` adds the
`package_mode` data block only when the bundle holds the agent's `pkg_action_main.py`.
"""

from sbam_workers.build.review import PACKAGE_MODE_NOTE, review_context
from sbam_workers.llm.registry import PromptRegistry

SKELETON = {"action_tool.py": "x = 1\n"}


def test_pkg_review_t01_package_bundle_gets_the_package_mode_block() -> None:
    files = {
        "action_tool.py": "x = 2\n",
        "pkg_action_main.py": "def run() -> dict:\n    return {}\n",
    }
    context = review_context({"skill": "s"}, SKELETON, files)
    assert context["package_mode"] == PACKAGE_MODE_NOTE
    assert set(context) == {"spec", "diff", "package_mode"}


def test_pkg_review_t04_platform_glue_is_left_out_of_the_diff_in_package_mode() -> None:
    files = {
        "action_tool.py": "x = 2\n",
        "check_tool.py": "y = 2\n",
        "pkg_action_main.py": "def run() -> dict:\n    return {}\n",
    }
    diff = review_context({"skill": "s"}, SKELETON, files)["diff"]
    assert "pkg_action_main.py" in diff
    assert "action_tool.py" not in diff and "check_tool.py" not in diff
    classic = review_context({"skill": "s"}, SKELETON, {"action_tool.py": "x = 2\n"})["diff"]
    assert "action_tool.py" in classic  # a classic build still shows its tool bodies


def test_pkg_review_t02_classic_bundle_has_no_package_mode_block() -> None:
    context = review_context({"skill": "s"}, SKELETON, {"action_tool.py": "x = 2\n"})
    assert set(context) == {"spec", "diff"}


def test_pkg_review_t03_latest_review_prompt_explains_the_package_split() -> None:
    prompt = PromptRegistry().get("review-diff")
    assert prompt.version in ("1.1.0", "1.2.0", "1.3.0")  # later ones keep the package split
    assert "package_mode" in prompt.text and "do not report a handoff field as missing" in (
        prompt.text.lower().replace("\n", " ").replace("  ", " ")
    )
    assert PromptRegistry().get("review-diff", "1.0.0").version == "1.0.0"  # released: untouched


def test_pkg_rv_t05_package_review_carries_the_approved_sow_when_given() -> None:
    files = {"pkg_action_main.py": "x = 1\n"}
    plain = review_context({}, {}, files)
    assert "approved_sow" not in plain
    given = review_context({}, {}, files, "# SOW\n- points: 10")
    assert given["approved_sow"].startswith("# SOW")
    classic = review_context({}, {}, {"main.py": "x = 1\n"}, "# SOW")
    assert "approved_sow" not in classic  # only a code package gets it


def test_pkg_rv_t06_reviewer_prompt_separates_sow_values_from_new_rules() -> None:
    prompt = PromptRegistry().get("review-diff")
    assert prompt.version == "1.3.0" and "approved_sow" in prompt.text
    assert "not a finding" in prompt.text and "may belong to another Sub-Skill" in prompt.text


def test_pkg_rv_t07_package_review_carries_documents_and_earlier_findings() -> None:
    files = {"pkg_action_main.py": "x = 1\n"}
    given = review_context({}, {}, files, "# SOW", "## docs/a.md\nrep list", '[{"pass": 0}]')
    assert given["source_documents"].startswith("## docs/a.md")
    assert given["earlier_findings"] == '[{"pass": 0}]'
    bare = review_context({}, {}, files, "# SOW")
    assert "source_documents" not in bare and "earlier_findings" not in bare
    classic = review_context({}, {}, {"main.py": "x = 1\n"}, "# SOW", "docs", "[1]")
    assert "source_documents" not in classic and "earlier_findings" not in classic


def test_pkg_rv_t08_reviewer_prompt_has_tracing_and_consistency_rules() -> None:
    text = PromptRegistry().get("review-diff").text
    assert "Trace every value" in text and "Consistency" in text
    assert "opposite of an earlier one" in text
