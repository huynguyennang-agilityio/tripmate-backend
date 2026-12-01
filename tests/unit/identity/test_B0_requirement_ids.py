"""B0 Accounts contract stub, level U: case B0-4 (task B0, scope; CLAUDE.md, section "CI").

`tests/requirement-ids.txt` is read with `flowchecks.requirements.load_ids`, as the CI job
`requirements` reads it. The interface is in tests/INTERFACE.md, section "B0: Accounts contract
stub".
"""

from __future__ import annotations

from flowchecks.requirements import load_ids
from tests.support import REPO_ROOT

EPIC_01_IDS = ("AUTH-01", "AUTH-02", "AUTH-03", "AUTH-06", "AUTH-07", "FR-01")


def test_AUTH_01_B0_4_requirement_ids_file_holds_the_ids_of_epic_01() -> None:
    ids = load_ids(REPO_ROOT / "tests" / "requirement-ids.txt")

    missing = [requirement for requirement in EPIC_01_IDS if requirement not in ids]
    assert missing == [], f"tests/requirement-ids.txt lacks {missing}; it holds {ids}"
