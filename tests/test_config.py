"""Database URL handling, serverless pool settings and the guards that keep development runs
from touching a remote database."""

import logging
import subprocess
import sys
from pathlib import Path

import pytest

from config import engine_options, is_local_database, normalise_database_url

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    "given",
    [
        "postgres://u:p@db.example.com:5432/app?sslmode=require",
        "postgresql://u:p@db.example.com:5432/app?sslmode=require",
        "postgresql+psycopg2://u:p@db.example.com:5432/app?sslmode=require",
        "postgresql+psycopg://u:p@db.example.com:5432/app?sslmode=require",
    ],
)
def test_every_postgres_url_uses_the_installed_psycopg_driver(given):
    assert normalise_database_url(given) == "postgresql+psycopg://u:p@db.example.com:5432/app?sslmode=require"


def test_non_postgres_urls_are_unchanged():
    assert normalise_database_url("sqlite:///instance/x.db") == "sqlite:///instance/x.db"


def test_postgres_engine_options_suit_poolers_and_serverless(monkeypatch):
    options = engine_options("postgresql+psycopg://u@db.example.com/app")
    assert options["connect_args"] == {"prepare_threshold": None} and options["pool_pre_ping"] is True
    monkeypatch.setenv("VERCEL", "1")
    assert engine_options("postgresql+psycopg://u@db.example.com/app")["pool_size"] == 2
    assert engine_options("sqlite:///x.db") == {"pool_pre_ping": True}


def test_local_database_detection():
    assert is_local_database("sqlite:///x.db") and is_local_database("postgresql+psycopg://localhost/x")
    assert not is_local_database("postgresql+psycopg://u@ep-calm-db.example.com/app")


def test_development_start_never_migrates_or_seeds_a_remote_database(tmp_path, caplog):
    from app import create_app

    caplog.set_level(logging.WARNING)
    # No server exists at this address: if start-up tried to migrate or seed, it would fail to connect.
    create_app("development", {"SQLALCHEMY_DATABASE_URI": "postgresql+psycopg://u@db.example.invalid/app", "EVIDENCE_DIR": str(tmp_path)})
    assert "database is not local" in caplog.text


def test_migrate_profile_requires_an_explicit_database_url(monkeypatch):
    from app import create_app

    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        create_app("migrate")


def test_migrate_profile_creates_nothing_on_start(monkeypatch, tmp_path):
    from sqlalchemy import create_engine, inspect

    from app import create_app

    target = tmp_path / "m.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{target}")
    create_app("migrate", {"SQLALCHEMY_DATABASE_URI": f"sqlite:///{target}"})
    assert not target.exists() or inspect(create_engine(f"sqlite:///{target}")).get_table_names() == []


def test_vercel_build_installs_the_same_pins_as_requirements():
    import tomllib

    declared = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    pinned = [line.strip() for line in (ROOT / "requirements.txt").read_text().splitlines() if line.strip() and not line.startswith("#")]
    assert sorted(declared) == sorted(pinned)


def test_no_app_directory_is_named_public():
    # Vercel leaves directories named "public" out of the function bundle, so anything in one would vanish.
    assert [p for p in (ROOT / "app").rglob("public") if p.is_dir()] == []


def test_status_script_needs_a_url_and_never_echoes_it():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/db_status.py")], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"}, cwd=ROOT
    )
    assert result.returncode == 2 and "DATABASE_URL is not set" in result.stdout


def test_production_refuses_the_secret_key_from_env_example(monkeypatch):
    """Regression: the .env.example value is 32 characters long and was not in the placeholder list,
    so a production start with it copied over passed validation."""
    from config import ProductionConfig

    example = dict(
        line.split("=", 1) for line in (ROOT / ".env.example").read_text().splitlines() if "=" in line and not line.startswith("#")
    )
    monkeypatch.setattr(ProductionConfig, "IDENTITY_ENCRYPTION_KEY", "u0kG8s7Q4N4x5cQ1yq1vF1n0q3M5s7f9r2t4y6u8i0o=")
    monkeypatch.setattr(ProductionConfig, "SQLALCHEMY_DATABASE_URI", "postgresql+psycopg://u@db.example.com/app")
    monkeypatch.setattr(ProductionConfig, "RATELIMIT_STORAGE_URI", "redis://localhost:6379/1")
    monkeypatch.setattr(ProductionConfig, "SECRET_KEY", example["SECRET_KEY"])
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        ProductionConfig.validate()
    monkeypatch.setattr(ProductionConfig, "SECRET_KEY", "k3Jq9vX2mP7rT5wY8zB4nC6dF1gH0sLa")
    ProductionConfig.validate()
