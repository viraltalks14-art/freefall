"""trust.py against the cases Freefall.exe --permtest also runs."""

import base64
from pathlib import Path

import pytest

from freefall import trust

CASES = (Path(__file__).parent / "fixtures" / "trust_cases.tsv").read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("line", CASES, ids=[c.split("\t")[0] for c in CASES])
def test_case(line, tmp_path):
    _, revoked, data = line.split("\t")
    path = tmp_path / "trust.json"
    path.write_bytes(base64.b64decode(data))
    assert trust.load(path).active() is (revoked == "0")
    trust.grant(path)
    assert trust.is_active(path)
    trust.revoke(path)
    assert not trust.is_active(path)


def test_parent_is_a_file_is_revoked(tmp_path):
    (tmp_path / "file").write_text("x")
    assert not trust.is_active(tmp_path / "file" / "trust.json")
