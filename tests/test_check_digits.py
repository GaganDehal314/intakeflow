"""Check digits, with numbers whose digits were worked out from the published rules (all fictional)."""

import pytest

from intakeflow.check_digits import KINDS, check_digit
from intakeflow.safe_eval import safe_eval

GOOD = {"ean": ["8410099001017", "5412345002109", "96385074"], "nif": ["A41903378", "ES-B48722102", "12345678Z", "X1234567L"],
        "vat_de": ["DE814429060", "DE 260 937 182"], "vat_it": ["IT 01234567897"], "gstin": ["27AAPFU0939F1ZV"], "nit": ["800.197.268-4"]}


@pytest.mark.parametrize(("kind", "number"), [(k, n) for k, v in GOOD.items() for n in v])
def test_right_numbers_pass_and_one_wrong_digit_fails(kind, number):
    assert check_digit(kind, number)
    at = [i for i, c in enumerate(number) if c.isdigit()][-3]
    for wrong in set("0123456789") - {number[at]}:
        assert not check_digit(kind, number[:at] + wrong + number[at + 1:])


def test_other_input():
    assert set(GOOD) == set(KINDS)
    for kind in KINDS:
        assert not check_digit(kind, None) and not check_digit(kind, "") and not check_digit(kind, "ABC")
    with pytest.raises(ValueError, match="known: ean"):
        check_digit("iban", "x")
    assert safe_eval("check_digit('ean', v)", {"v": "8410099001017"}) is True
