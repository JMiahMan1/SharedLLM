"""A model that writes a list or an object as JSON text is understood, for every tool."""
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from services.execution.schemas import BaseRequest


class Item(BaseModel):
    name: str


class Ask(BaseRequest):
    names: list[str] | None = None
    items: list[Item] | None = None
    options: dict | None = None
    item: Item | None = None
    text: str | None = None
    either: str | list[str] | None = None
    anything: Any = None


def test_a_list_or_object_in_text_is_read_as_meant():
    ask = Ask(names='["a", "b"]', items='[{"name": "x"}]', options='{"k": 1}', item='{"name": "y"}')
    assert ask.names == ["a", "b"] and ask.items[0].name == "x" and ask.options == {"k": 1} and ask.item.name == "y"
    assert Ask(names="['a', 'b']").names == ["a", "b"]


def test_a_field_that_takes_text_keeps_the_text():
    ask = Ask(text='["a"]', either='["a"]', anything='{"k": 1}')
    assert (ask.text, ask.either, ask.anything) == ('["a"]', '["a"]', '{"k": 1}')


@pytest.mark.parametrize("bad", ['["a"', '{"a": 1}', "[a, b]"])
def test_what_is_no_such_list_is_still_refused(bad):
    with pytest.raises(ValidationError):
        Ask(names=bad)
