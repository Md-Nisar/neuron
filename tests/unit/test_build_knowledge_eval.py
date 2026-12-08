"""The eval builder reads a recorded reply only for a plain document id in its folder (#726)."""

from pathlib import Path

import pytest
from scripts.build_knowledge_eval import reply_path


def test_a_plain_id_names_its_reply_inside_the_folder(tmp_path: Path) -> None:
    assert (
        reply_path(tmp_path, "nist-ai-100-1")
        == (tmp_path / "nist-ai-100-1.docling.json.gz").resolve()
    )


@pytest.mark.parametrize("doc_id", ["../secrets", "a/../../b", "/etc/passwd", "", "UPPER", "a b"])
def test_an_id_that_is_not_a_plain_slug_stops_the_build(tmp_path: Path, doc_id: str) -> None:
    with pytest.raises(SystemExit):
        reply_path(tmp_path, doc_id)
