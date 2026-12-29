import pytest
from pydantic import ValidationError

from iota_macro._iota import _generated as wire


def test_row_round_trip():
    request = {
        "commands": [
            {"offset_us": 1, "replace": {"touch": [319, 239], "left": [-100, 100]}},
            {"replace": {}},
        ]
    }
    assert (
        wire.Sequence.model_validate(request).model_dump(mode="json", exclude_unset=True) == request
    )


@pytest.mark.parametrize(
    "row", [{}, {"replace": {}, "patch": {"press": ["A"]}}, {"replace": {"touch": [320, 0]}}]
)
def test_bad_row(row):
    with pytest.raises(ValidationError):
        wire.Sequence.model_validate({"commands": [row]})


def test_instance_guard():
    assert wire.InputGuard(instance_id="current").model_dump() == {"instance_id": "current"}
    with pytest.raises(ValidationError):
        wire.InputGuard(instance_id="")
    for model in (wire.Receipt, wire.Result, wire.Cancelled):
        assert model.model_fields["instance_id"].is_required()
