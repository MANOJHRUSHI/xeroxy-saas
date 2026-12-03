import os
from pathlib import Path
import subprocess
import sys

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.security import verify_password
from app.models.enums import UserRole
from app.models.user import User
from app.scripts.create_admin import bootstrap_admin

BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_create_admin_cli_and_idempotency(
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_url = get_settings().database_url
    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": db_url,
            "ADMIN_EMAIL": "superadmin@xeroxy.com",
            "BOOTSTRAP_ADMIN_PASSWORD": "InitialAdminPassword123!",
            "APP_ENV": "development",
        }
    )

    proc1 = subprocess.run(
        [sys.executable, "-m", "app.scripts.create_admin"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc1.returncode == 0, proc1.stderr

    # Second run with a DIFFERENT password must NOT duplicate or overwrite password
    env2 = {**env, "BOOTSTRAP_ADMIN_PASSWORD": "OverwriteAttemptPassword999!"}
    proc2 = subprocess.run(
        [sys.executable, "-m", "app.scripts.create_admin"],
        cwd=str(BACKEND_DIR),
        env=env2,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc2.returncode == 0, proc2.stderr

    engine = create_engine(db_url)
    try:
        with Session(engine) as db:
            admins = db.scalars(
                select(User).where(User.role == UserRole.SUPER_ADMIN)
            ).all()
            assert len(admins) == 1
            admin = admins[0]
            assert admin.email == "superadmin@xeroxy.com"
            assert admin.is_active is True
            assert admin.email_verified is True
            assert verify_password("InitialAdminPassword123!", admin.password_hash)
            assert not verify_password("OverwriteAttemptPassword999!", admin.password_hash)
    finally:
        engine.dispose()


def test_create_admin_requires_email_and_password(
    db_session_factory: sessionmaker[Session],
) -> None:
    with db_session_factory() as db:
        with pytest.raises(ValueError, match="ADMIN_EMAIL"):
            bootstrap_admin(db, email=None, password="SomePassword123!")
        with pytest.raises(ValueError, match="BOOTSTRAP_ADMIN_PASSWORD"):
            bootstrap_admin(db, email="admin@xeroxy.com", password=None)


def test_create_admin_rejects_local_or_test_and_invalid_email_domains(
    db_session_factory: sessionmaker[Session],
) -> None:
    with db_session_factory() as db:
        for bad_email in (
            "admin@xeroxy.local",
            "admin@xeroxy.test",
            "admin@localhost",
            "not-an-email",
        ):
            with pytest.raises(ValueError, match="ADMIN_EMAIL"):
                bootstrap_admin(db, email=bad_email, password="StrongAdminPassword123!")
