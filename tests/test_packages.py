import importlib

import pytest


@pytest.mark.parametrize("name", ["shop", "rootcase", "evals"])
def test_package_can_be_imported(name):
    importlib.import_module(name)
