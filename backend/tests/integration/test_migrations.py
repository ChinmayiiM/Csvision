"""Integration tests verifying Alembic migrations and SQLAlchemy base conventions."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from sqlalchemy import MetaData, create_engine, inspect


def test_alembic_upgrade_and_downgrade_cycle(tmp_path: Path) -> None:
    backend_root = Path(__file__).resolve().parents[2]
    alembic_ini = backend_root / "alembic.ini"
    db_file = tmp_path / "migration_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    cfg = Config(str(alembic_ini))
    cfg.set_main_option("script_location", str(backend_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "head")

    engine = create_engine(db_url)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert {
            "alembic_version",
            "workspaces",
            "users",
            "workspace_memberships",
            "projects",
            "project_memberships",
            "datasets",
            "dataset_versions",
            "dataset_processing_jobs",
            "dataset_profiles",
            "dataset_cleaning_runs",
            "dataset_analyses",
            "dashboards",
            "dashboard_widgets",
            "dashboard_revisions",
            "dataset_lifecycle_events",
            "export_jobs",
            "dashboard_shares",
            "report_audit_events",
            "tasks",
            "task_comments",
            "task_activity_events",
            "notifications",
            "auth_sessions",
            "auth_one_time_tokens",
        }.issubset(tables)
        with engine.connect() as conn:
            versions = conn.exec_driver_sql("SELECT version_num FROM alembic_version").fetchall()
            assert versions == [("0012_auth_and_sessions",)]
        task_cols = {col["name"] for col in inspector.get_columns("tasks")}
        assert "version_number" in task_cols
        user_cols = {col["name"] for col in inspector.get_columns("users")}
        assert "password_hash" in user_cols
        assert "failed_login_attempts" in user_cols
    finally:
        engine.dispose()

    command.downgrade(cfg, "0010_task_optimistic_locking")
    engine_p10 = create_engine(db_url)
    try:
        tables_p10 = set(inspect(engine_p10).get_table_names())
        assert "notifications" not in tables_p10
        assert "tasks" in tables_p10
    finally:
        engine_p10.dispose()

    command.downgrade(cfg, "0009_team_task_management")
    engine_p9_tasks = create_engine(db_url)
    try:
        insp_p9 = inspect(engine_p9_tasks)
        assert "version_number" not in {col["name"] for col in insp_p9.get_columns("tasks")}
    finally:
        engine_p9_tasks.dispose()

    command.downgrade(cfg, "0008_reports_exports_and_sharing")
    engine_p8 = create_engine(db_url)
    try:
        tables_p8 = set(inspect(engine_p8).get_table_names())
        assert "tasks" not in tables_p8
        assert "task_comments" not in tables_p8
        assert "task_activity_events" not in tables_p8
        assert "report_audit_events" in tables_p8
    finally:
        engine_p8.dispose()

    command.downgrade(cfg, "0006_dashboards_engine")
    engine_p6 = create_engine(db_url)
    try:
        tables_p6 = set(inspect(engine_p6).get_table_names())
        assert "dataset_lifecycle_events" not in tables_p6
        assert "dashboards" in tables_p6
    finally:
        engine_p6.dispose()

    command.downgrade(cfg, "0005_analytical_engine")
    engine_p5 = create_engine(db_url)
    try:
        tables_p5 = set(inspect(engine_p5).get_table_names())
        assert "dashboards" not in tables_p5
        assert "dashboard_widgets" not in tables_p5
        assert "dashboard_revisions" not in tables_p5
        assert "dataset_analyses" in tables_p5
    finally:
        engine_p5.dispose()

    command.downgrade(cfg, "0004_profiling_quality_cleaning")
    engine_p4 = create_engine(db_url)
    try:
        tables_p4 = set(inspect(engine_p4).get_table_names())
        assert "dataset_analyses" not in tables_p4
        assert "dataset_cleaning_runs" in tables_p4
    finally:
        engine_p4.dispose()

    command.downgrade(cfg, "0003_dataset_ingestion_domain")
    engine_p3 = create_engine(db_url)
    try:
        tables_p3 = set(inspect(engine_p3).get_table_names())
        assert "dataset_profiles" not in tables_p3
        assert "dataset_cleaning_runs" not in tables_p3
        assert "datasets" in tables_p3
    finally:
        engine_p3.dispose()

    command.downgrade(cfg, "0002_workspace_project_domain")
    engine_p2 = create_engine(db_url)
    try:
        tables_p2 = set(inspect(engine_p2).get_table_names())
        assert "datasets" not in tables_p2
        assert "projects" in tables_p2
    finally:
        engine_p2.dispose()

    command.downgrade(cfg, "0001_initial_foundation")
    engine_mid = create_engine(db_url)
    try:
        tables_mid = set(inspect(engine_mid).get_table_names())
        assert "workspaces" not in tables_mid
        assert "users" not in tables_mid
    finally:
        engine_mid.dispose()

    command.downgrade(cfg, "base")

    engine_after = create_engine(db_url)
    try:
        inspector_after = inspect(engine_after)
        if "alembic_version" in inspector_after.get_table_names():
            with engine_after.connect() as conn:
                versions_after = conn.exec_driver_sql(
                    "SELECT version_num FROM alembic_version"
                ).fetchall()
                assert versions_after == []
    finally:
        engine_after.dispose()


def test_base_metadata_naming_conventions_and_mixins() -> None:
    assert isinstance(Base.metadata, MetaData)
    assert set(Base.metadata.naming_convention.keys()) == {"ix", "uq", "ck", "fk", "pk"}
    assert hasattr(UUIDPrimaryKeyMixin, "id")
    assert hasattr(TimestampMixin, "created_at")
    assert hasattr(TimestampMixin, "updated_at")


def test_upgrade_0006_to_0007_backfills_existing_versions_cleanly(tmp_path: Path) -> None:
    import uuid

    backend_root = Path(__file__).resolve().parents[2]
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic"))
    db_url = f"sqlite:///{(tmp_path / 'p6_to_p8.db').as_posix()}"
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "0006_dashboards_engine")
    engine = create_engine(db_url)
    try:
        uid = str(uuid.uuid4())
        wid = str(uuid.uuid4())
        pid = str(uuid.uuid4())
        did = str(uuid.uuid4())
        vid_ok = str(uuid.uuid4())
        vid_fail = str(uuid.uuid4())
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO users (id, email, full_name, status) VALUES (?, ?, ?, ?)",
                (uid, "mig@test.local", "Migrator", "active"),
            )
            conn.exec_driver_sql(
                "INSERT INTO workspaces (id, name, slug, status) VALUES (?, ?, ?, ?)",
                (wid, "Mig WS", "mig-ws", "active"),
            )
            conn.exec_driver_sql(
                "INSERT INTO projects (id, workspace_id, name, slug, status, created_by) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (pid, wid, "Mig Proj", "mig-proj", "active", uid),
            )
            conn.exec_driver_sql(
                "INSERT INTO datasets (id, workspace_id, project_id, name, status, created_by) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (did, wid, pid, "Mig DS", "active", uid),
            )
            conn.exec_driver_sql(
                "INSERT INTO dataset_versions (id, workspace_id, project_id, dataset_id, "
                "version_number, original_filename, raw_storage_key, analytical_storage_key, "
                "file_size, checksum_sha256, detected_encoding, detected_delimiter, has_header, "
                "processing_status, created_by) VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    vid_ok,
                    wid,
                    pid,
                    did,
                    1,
                    "ok.csv",
                    "k1",
                    "p1",
                    10,
                    "a" * 64,
                    "utf-8",
                    ",",
                    1,
                    "completed",
                    uid,
                ),
            )
            conn.exec_driver_sql(
                "INSERT INTO dataset_versions (id, workspace_id, project_id, dataset_id, "
                "version_number, original_filename, raw_storage_key, analytical_storage_key, "
                "file_size, checksum_sha256, detected_encoding, detected_delimiter, has_header, "
                "processing_status, created_by) VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    vid_fail,
                    wid,
                    pid,
                    did,
                    2,
                    "bad.csv",
                    "k2",
                    None,
                    10,
                    "b" * 64,
                    "utf-8",
                    ",",
                    1,
                    "failed",
                    uid,
                ),
            )
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")
    engine_after = create_engine(db_url)
    try:
        with engine_after.connect() as conn:
            rows = dict(
                conn.exec_driver_sql(
                    "SELECT version_number, lifecycle_status FROM dataset_versions "
                    "ORDER BY version_number"
                ).fetchall()
            )
            assert rows == {1: "READY", 2: "FAILED"}
    finally:
        engine_after.dispose()


def test_upgrade_0007_to_0008_backfills_revision_titles_cleanly(tmp_path: Path) -> None:
    import uuid

    backend_root = Path(__file__).resolve().parents[2]
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic"))
    db_file = tmp_path / "mig_0007_0008.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "0007_dataset_lifecycle")

    wid, pid, uid, dash_id, rev_id = [uuid.uuid4().hex for _ in range(5)]
    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO workspaces (id, name, slug, status) VALUES (?, ?, ?, ?)",
                (wid, "Mig9 WS", "mig9-ws", "active"),
            )
            conn.exec_driver_sql(
                "INSERT INTO users (id, email, full_name, status) VALUES (?, ?, ?, ?)",
                (uid, "mig9@test.local", "Mig9 User", "active"),
            )
            conn.exec_driver_sql(
                "INSERT INTO projects (id, workspace_id, name, slug, status, created_by) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (pid, wid, "Mig9 Proj", "mig9-proj", "active", uid),
            )
            conn.exec_driver_sql(
                "INSERT INTO dashboards (id, workspace_id, project_id, name, name_normalized, "
                "description, status, visibility, version_number, layout_config, theme_config, "
                "default_filters, metadata, created_by, updated_by) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    dash_id,
                    wid,
                    pid,
                    "Published Title V1",
                    "published title v1",
                    "Snapshot Desc V1",
                    "PUBLISHED",
                    "project_members",
                    1,
                    "{}",
                    "{}",
                    "[]",
                    "{}",
                    uid,
                    uid,
                ),
            )
            conn.exec_driver_sql(
                "INSERT INTO dashboard_revisions (id, workspace_id, project_id, dashboard_id, "
                "revision_number, change_summary, is_published_snapshot, layout_config, "
                "theme_config, default_filters, widgets_snapshot, created_by) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rev_id, wid, pid, dash_id, 1, "Initial publish", 1, "{}", "{}", "[]", "[]", uid),
            )
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")
    engine_after = create_engine(db_url)
    try:
        with engine_after.connect() as conn:
            rev_row = conn.exec_driver_sql(
                "SELECT dashboard_name, dashboard_description FROM dashboard_revisions "
                "WHERE id = ?",
                (rev_id,),
            ).fetchone()
            assert rev_row == ("Published Title V1", "Snapshot Desc V1")
    finally:
        engine_after.dispose()

    command.downgrade(cfg, "0007_dataset_lifecycle")
    engine_down = create_engine(db_url)
    try:
        tables = set(inspect(engine_down).get_table_names())
        assert "export_jobs" not in tables
        assert "dashboard_shares" not in tables
        assert "report_audit_events" not in tables
    finally:
        engine_down.dispose()


def test_all_alembic_revision_ids_fit_varchar32_and_single_head() -> None:
    """Verify every Alembic revision/down_revision fits default VARCHAR(32) cleanly."""
    from alembic.script import ScriptDirectory

    backend_root = Path(__file__).resolve().parents[2]
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic"))
    script = ScriptDirectory.from_config(cfg)

    heads = script.get_heads()
    assert heads == ["0012_auth_and_sessions"]

    revisions = list(reversed(list(script.walk_revisions())))
    assert [rev.revision for rev in revisions] == [
        "0001_initial_foundation",
        "0002_workspace_project_domain",
        "0003_dataset_ingestion_domain",
        "0004_profiling_quality_cleaning",
        "0005_analytical_engine",
        "0006_dashboards_engine",
        "0007_dataset_lifecycle",
        "0008_reports_exports_and_sharing",
        "0009_team_task_management",
        "0010_task_optimistic_locking",
        "0011_notifications",
        "0012_auth_and_sessions",
    ]
    for rev in revisions:
        assert len(rev.revision) <= 32, (
            f"Alembic revision '{rev.revision}' exceeds VARCHAR(32) limit"
        )
        if isinstance(rev.down_revision, str):
            assert len(rev.down_revision) <= 32
