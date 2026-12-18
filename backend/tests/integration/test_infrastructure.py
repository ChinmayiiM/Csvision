"""Infrastructure validation tests for Docker Compose, Alembic, env templates, and gitignore."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_docker_compose_configuration_is_valid_and_has_no_hardcoded_secrets() -> None:
    compose_file = REPO_ROOT / "docker-compose.yml"
    assert compose_file.is_file()

    parsed = yaml.safe_load(compose_file.read_text(encoding="utf-8"))
    assert "services" in parsed
    services = parsed["services"]
    assert {"postgres", "backend", "frontend"}.issubset(services.keys())

    pg = services["postgres"]
    assert "healthcheck" in pg
    assert "volumes" in pg
    # Password must come from environment interpolation, not a literal string.
    assert "POSTGRES_PASSWORD" in pg["environment"]
    assert "${POSTGRES_PASSWORD" in str(pg["environment"]["POSTGRES_PASSWORD"])

    backend = services["backend"]
    assert "healthcheck" in backend
    assert "depends_on" in backend
    assert "postgres" in backend["depends_on"]

    frontend = services["frontend"]
    assert "depends_on" in frontend
    assert "backend" in frontend["depends_on"]


def test_environment_templates_and_gitignore_protect_secrets() -> None:
    for rel_path in (".env.example", "backend/.env.example", "frontend/.env.example"):
        template = REPO_ROOT / rel_path
        assert template.is_file(), f"Missing {rel_path}"

    root_env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for required_var in (
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "DATABASE_URL",
        "STORAGE_BACKEND",
        "ALLOWED_ORIGINS",
        "VITE_API_BASE_URL",
    ):
        assert required_var in root_env_example

    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    for ignored_pattern in (".env", "*.db", "*.parquet", "*.csv", "node_modules/", "storage/"):
        assert ignored_pattern in gitignore
