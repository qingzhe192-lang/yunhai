"""Isolate API regression tests from the user's persistent local datasets."""

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from app import main
from app.core import config
from app.db import database, seed_datasets
from app.routers import datasets, modeling


@pytest.fixture(scope="session", autouse=True)
def isolated_platform_database():
    with TemporaryDirectory(prefix="datamind-test-") as directory, pytest.MonkeyPatch.context() as patch:
        root = Path(directory)
        dataset_dir = root / "datasets"
        dataset_dir.mkdir()
        for module in (config, seed_datasets, datasets, modeling):
            patch.setattr(module, "DATASETS_DIR", dataset_dir)
        patch.setattr(config.settings, "LLM_API_KEY", "")
        old_engine = database.engine
        url = f"sqlite:///{(root / 'platform.db').as_posix()}"
        engine = database.create_engine(url, connect_args={"check_same_thread": False})
        patch.setattr(database, "engine", engine)
        patch.setattr(main, "engine", engine)
        database.SessionLocal.configure(bind=engine)
        try:
            yield
        finally:
            database.SessionLocal.configure(bind=old_engine)
            engine.dispose()
