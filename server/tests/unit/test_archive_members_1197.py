"""#1197 (BUG-06): an archive member that was not taken is explained in plain words on the archive's
report, with no raw error code (the workbench shows the warning as-is)."""

from pathlib import Path

import pytest
from sbam_workers.ingest.attachments import finish_attachments_for, register_attachments_for
from test_archive_members import parsed_archive, report
from test_attachments import deps, fill_project
from test_loaders_archive import make_zip
from test_parsing import Harness, root  # noqa: F401 - root: the short-path fixture

CODES = ("ARCHIVE_LIMIT", "FILE_LIMIT_REACHED", "PATH_UNSAFE", "NESTED_ARCHIVE", "UNSUPPORTED")


@pytest.fixture
def h(root: Path) -> Harness:  # noqa: F811 - the imported fixture
    return Harness(root)


def test_1197_t06_members_past_the_archive_limit_read_in_plain_words(h: Harness) -> None:
    members = {f"m{n:02}.md": f"# {n}".encode() for n in range(22)}  # 2 over the 20 per archive
    parent = parsed_archive(h, make_zip(members))
    register_attachments_for(deps(h), parent)
    finish_attachments_for(deps(h), parent)
    warnings = report(h, parent).warnings
    left = [w for w in warnings if "was not taken" in w]
    limit = "only 20 files are taken from one archive, each at most 15 MB"
    # The tester's case in small: 20 members are read, and the zip is one of the project's 20 files.
    assert sorted(left) == [
        "Member 'm19.md' was not taken: the project already holds 20 files",
        f"Member 'm20.md' was not taken: {limit}",
        f"Member 'm21.md' was not taken: {limit}",
    ]
    assert not any(code in w for w in warnings for code in CODES)


def test_1197_t07_members_past_the_project_limit_read_in_plain_words(h: Harness) -> None:
    fill_project(h, 18)  # 18 others and the archive itself make 19: one member still fits
    parent = parsed_archive(h, make_zip({"a.md": b"# a", "b.md": b"# b"}))
    register_attachments_for(deps(h), parent)
    finish_attachments_for(deps(h), parent)
    warnings = report(h, parent).warnings
    assert "Member 'b.md' was not taken: the project already holds 20 files" in warnings
    assert not any(code in w for w in warnings for code in CODES)
