from decimal import Decimal

import pytest

from paper_observer.market.quantity import quantize_to_step, quantity_from_quote


def test_quantize_to_step_rounds_down():
    assert quantize_to_step(Decimal("1.239"), Decimal("0.01")) == Decimal("1.23")


def test_quantity_from_quote_uses_step_and_min():
    qty = quantity_from_quote(
        quote_usdt=Decimal("100"),
        price=Decimal("50"),
        step_size=Decimal("0.1"),
        min_qty=Decimal("0.1"),
    )
    assert qty == Decimal("2.0")


def test_quantity_below_min_raises():
    with pytest.raises(ValueError, match="minimum"):
        quantity_from_quote(
            quote_usdt=Decimal("1"),
            price=Decimal("100"),
            step_size=Decimal("1"),
            min_qty=Decimal("1"),
        )
