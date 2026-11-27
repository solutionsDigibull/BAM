"""#1217: the optional folder path on each file of an upload request (follow-up to BUG-10)."""

from typing import Any

import pytest
from pydantic import ValidationError
from sbam_contracts.documents import UPLOAD_PATH_MAX, UploadFile, UploadRequest

NAME = "01-process-description.md"


def _file(path: Any = None, name: str = NAME) -> dict[str, Any]:
    body: dict[str, Any] = {"name": name, "size": 10, "mime": "text/markdown"}
    if path is not None:
        body["path"] = path
    return body


def test_1217_t01_a_relative_folder_path_is_kept() -> None:
    f = UploadFile.model_validate(_file(f"project/marketing/{NAME}"))
    assert f.path == f"project/marketing/{NAME}"


def test_1217_t01_a_file_without_a_path_is_unchanged() -> None:
    f = UploadFile.model_validate(_file())
    assert f.path is None
    assert UploadRequest.model_validate({"files": [_file()]}).files[0].path is None


def test_1217_t01_a_path_that_is_just_the_name_keeps_no_path() -> None:
    assert UploadFile.model_validate(_file(NAME)).path is None


def test_1217_t01_a_path_at_the_cap_is_accepted() -> None:
    folder = "/".join(["a" * 200] * 20)[: UPLOAD_PATH_MAX - len(NAME) - 1].rstrip("/")
    path = f"{folder}/{NAME}"
    assert len(path) <= UPLOAD_PATH_MAX
    assert UploadFile.model_validate(_file(path)).path == path


@pytest.mark.parametrize(
    "path",
    [
        f"/etc/{NAME}",  # absolute
        f"../{NAME}",  # traversal
        f"a/../{NAME}",
        f"./a/{NAME}",  # a "." segment
        f"a//{NAME}",  # an empty segment
        "a" + chr(92) + NAME,  # a backslash
        "a" + chr(92) + "b/" + NAME,
        f"C:/x/{NAME}",  # a drive letter
        f"c:{NAME}",
        "a" + chr(0) + f"/{NAME}",  # control characters
        "a" + chr(10) + f"/{NAME}",
        "a" + chr(0x7F) + f"/{NAME}",
        "a" + chr(0x85) + f"/{NAME}",
        "a" * UPLOAD_PATH_MAX + f"/{NAME}",  # too long
        "a" * 256 + f"/{NAME}",  # one segment over 255
        "marketing/other.md",  # does not end in the file's name
        f"marketing/{NAME}/",
        "",
    ],
)
def test_1217_t02_a_bad_path_is_refused(path: str) -> None:
    with pytest.raises(ValidationError) as caught:
        UploadFile.model_validate(_file(path))
    # The message never echoes the untrusted path.
    if path:
        assert all(path not in str(e["msg"]) for e in caught.value.errors(include_input=False))


def test_1217_t02_the_path_must_be_a_string() -> None:
    with pytest.raises(ValidationError):
        UploadFile.model_validate(_file(["a", NAME]))
