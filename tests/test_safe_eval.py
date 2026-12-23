from __future__ import annotations

import pytest

from intakeflow.safe_eval import check_expression, safe_eval

ENV = {"header": {"a": 2, "s": "9405.21"}, "lines": [{"v": 1}, {"v": 3}], "line": {"v": 3}, "resolved": {}, "meta": {}}


@pytest.mark.parametrize("expr,want", [
    ("header.get('a') == 2 and not header.get('missing')", True),
    ("sum(l.get('v') or 0 for l in lines) == 4", True),
    ("abs(-2.5) < 3 <= max(3, 1)", True),
    ("digits(header.get('s'))[:4]", "9405"),
    ("'x' if header.get('a') > 5 else 'y'", "y"),
    ("header.get('s', '').startswith('94')", True),
    ("[l.get('v') for l in lines if l.get('v') > 1]", [3]),
])
def test_rules_people_write(expr, want):
    check_expression(expr)
    assert safe_eval(expr, ENV) == want


@pytest.mark.parametrize("expr", [
    "__import__('os').system('id')",
    "header.__class__.__mro__",
    "().__class__.__bases__[0].__subclasses__()",
    "open('/etc/passwd').read()",
    "eval('1')",
    "(lambda: 1)()",
    "getattr(header, 'x')",
    "'{0.__class__}'.format(header)",
    "header.update({'a': 1})",
    "globals()",
    "f'{header.__class__}'",
    "(x := 5)",
])
def test_nothing_else_runs(expr):
    with pytest.raises(ValueError):
        check_expression(expr)
        safe_eval(expr, ENV)


def test_huge_powers_and_repeats_are_refused():
    for expr in ("9**9**9", "'a' * 10**10"):
        with pytest.raises(ValueError):
            check_expression(expr)
            safe_eval(expr, ENV)
