import pytest
from shop_tools import new_database

from shop import database


@pytest.fixture(scope="module")
def test_database():
    """A new database with the schema applied, for one test file."""
    with new_database() as address:
        database.apply_schema(address)
        yield address
