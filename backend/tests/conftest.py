"""Integration tests need a real PostgreSQL/TimescaleDB and Redis: they run in Docker via
`docker compose --profile test run --rm backend-test`. Without TEST_DATABASE_URL they are skipped."""

import os

import pytest


def pytest_collection_modifyitems(config, items):
    if os.environ.get("TEST_DATABASE_URL"):
        return
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL not set (run in Docker: backend-test service)")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def strategies():
    """All 15 strategies built from the rulebook YAML files."""
    from app.strategies.registry import build_strategies

    return build_strategies()
