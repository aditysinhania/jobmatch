import pytest
from pydantic import ValidationError

from backend.app.core.config import Settings

GOOD = {"environment": "production", "secret_key": "k" * 40, "admin_token": "t" * 32,
        "database_url": "postgresql+psycopg://u:Zq8vN3mXe71LpA@db:5432/j", "frontend_origin": "https://jobs.example.com"}


def build(**changes):
    return Settings(_env_file=None, **{**GOOD, **changes})


def test_strong_production_settings_are_accepted():
    assert build().is_production


@pytest.mark.parametrize("changes", [
    {"secret_key": "change-me-in-production"}, {"secret_key": "short"},
    {"admin_token": "local-admin-token"}, {"admin_token": "replace-with-an-admin-token"},
    {"database_url": "postgresql+psycopg://u:change-me@db/j"}, {"frontend_origin": "*"},
    {"environment": "Prodution", "admin_token": "short"},
])
def test_weak_production_settings_are_rejected_without_leaking_values(changes):
    with pytest.raises(ValidationError) as error:
        build(**changes)
    assert GOOD["secret_key"] not in str(error.value) and "Zq8vN3mXe71LpA" not in str(error.value)


def test_development_keeps_convenient_defaults():
    assert not Settings(_env_file=None, environment="development").is_production
