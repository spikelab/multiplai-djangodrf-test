"""Money and percentage code in `invoicing` and `payments` never uses `float`."""

import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

FLOAT = re.compile(r"\bfloat\b")


def test_money_module_exists():
    assert (BASE_DIR / "invoicing" / "money.py").is_file(), "Implement invoicing/money.py"


def test_payment_services_module_exists():
    assert (BASE_DIR / "payments" / "services.py").is_file(), "Implement payments/services.py"


def test_no_float_token_in_invoicing_or_payments_code():
    offenders = [
        f"{path.relative_to(BASE_DIR)}:{number}: {line.strip()}"
        for root in (BASE_DIR / "invoicing", BASE_DIR / "payments")
        for path in sorted(root.rglob("*.py"))
        if "migrations" not in path.relative_to(root).parts
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if FLOAT.search(line)
    ]
    assert offenders == []
