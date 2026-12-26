"""What the README tells a stranger to type must work."""

import json
import re
import shlex

from shop_tools import ROOT

from shop.orders import Checkout


def test_the_example_checkout_is_accepted():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    [command] = re.findall(r"^curl .*$", readme, re.MULTILINE)
    words = shlex.split(command)

    checkout = Checkout.model_validate(json.loads(words[words.index("-d") + 1]))

    assert checkout.card == "test_ok"
    assert words[1].endswith("/checkout")
