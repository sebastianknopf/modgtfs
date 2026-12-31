import pytest

from modgtfs.mods.expression import Template

ROW = {"stop_name": "Main_Parent", "stop_id": "de:1:2", "stop_lat": "48.5", "empty": ""}


@pytest.mark.parametrize("value, result", [
    ('{stop_name.replace("_Parent", "")}', "Main"),
    ("{stop_name[:-5]}", "Main_P"),
    ("DE-{stop_id} ({stop_name[0]})", "DE-de:1:2 (M)"),
    ("{{stop_id}} {stop_id}", "{stop_id} de:1:2"),
    ('{stop_name.replace("}", "{")}', "Main_Parent"),
    ('{stop_id.split(":")[-1].zfill(3)}', "002"),
    ('{"-".join(stop_id.split(":"))}', "de-1-2"),
    ("{stop_name.upper() if stop_name.endswith('_Parent') else stop_name}", "MAIN_PARENT"),
    ("{empty or 'none'}", "none"),
    ("{len(stop_name) * 2}", "22"),
    ("{round(float(stop_lat) + 0.001, 6)}", "48.501"),
    ("{float(stop_lat) / 100000000}", "0.000000485"),
    ("{int(stop_id[-1]) % 2 == 0 and 'even'}", "even"),
    ("plain text", "plain text"),
])
def test_renders_values(value, result):
    assert Template(value).render(ROW) == result


@pytest.mark.parametrize("expression", [
    "__import__('os')",
    "open('file')",
    "eval('1')",
    "getattr(stop_name, 'x')",
    "stop_name.__class__",
    "stop_name.__class__.__mro__",
    "stop_name.format(1)",
    "'{0.__class__}'.format(stop_name)",
    "(lambda: 1)()",
    "[c for c in stop_name]",
    "f'{stop_name:>100}'",
    "2 ** 100",
    "(x := 1)",
    "stop_name.replace(**{})",
    "len(*stop_name)",
    "stop_name; 1",
    "",
])
def test_rejects_anything_not_allowed(expression):
    with pytest.raises(ValueError, match="invalid expression"):
        Template("{" + expression + "}")


@pytest.mark.parametrize("value", ["{stop_name", "stop_name}", "{'}'"])
def test_rejects_unbalanced_braces(value):
    with pytest.raises(ValueError, match="'[{}]'"):
        Template(value)


@pytest.mark.parametrize("expression, message", [
    ("stop_name * 1000000000", "arithmetic needs numbers"),
    ("'%1000000000d' % 1", "arithmetic needs numbers"),
    ("stop_lat + 1", "arithmetic needs numbers"),
    ("stop_name.zfill(1000000000)", "limited"),
    ("stop_name.replace('', stop_name.zfill(100000))", "limited"),
    ("round(1, -1000000000)", "limited"),
    ("int(empty.zfill(200).replace('0', '9')) * int(empty.zfill(200).replace('0', '9'))", "too large"),
    ("str([stop_name])", "str can only convert"),
    ("int(stop_name)", "invalid literal"),
    ("empty[0]", "out of range"),
    ("1 / 0", "division by zero"),
    ("stop_name.split('_')", "needs to be a text or a number"),
    ("stop_name == 'x'", "needs to be a text or a number"),
])
def test_fails_for_rows_which_cannot_be_evaluated(expression, message):
    template = Template("{" + expression + "}")

    with pytest.raises(ValueError, match=message):
        template.render(ROW)
