import pytest

from app.caller import assert_assessment_destination
from app.config import ASSESSMENT_NUMBER


def test_assessment_number_allowed() -> None:
    assert_assessment_destination(ASSESSMENT_NUMBER)


def test_any_other_number_is_blocked() -> None:
    with pytest.raises(ValueError, match="Safety guard blocked"):
        assert_assessment_destination("+12125550123")
