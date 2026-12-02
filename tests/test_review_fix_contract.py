from __future__ import annotations

import pytest

from app.services.review_fix_orchestrator import ReviewFixError, _v2_fix_contract
from app.services.task_contract import validate_task_contract


def test_v2_review_fix_contract_is_valid_and_keeps_path_bounded():
    original = {"title": "Update kiosk offline sync"}
    review = {"id": 42, "reviewed_commit": "abc123"}

    title, prompt = _v2_fix_contract(original, review, ["feature.py"])

    assert validate_task_contract({"title": title, "implementation_prompt": prompt})["ready"] is True
    assert "`./feature.py`" in prompt
    assert "Out of scope are unrelated files" in prompt
    assert "approved FeatureSpec" in prompt
    assert "pytest -q" in prompt


def test_v2_review_fix_contract_refuses_to_guess_missing_scope():
    with pytest.raises(ReviewFixError, match="explicit path"):
        _v2_fix_contract({"title": "Repair issue"}, {"id": 43}, [])
