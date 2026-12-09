import os
import sys
import tempfile

# Variables de prueba: se fijan ANTES de importar la app.
os.environ["APP_PASSWORD"] = "clave-de-prueba"
os.environ["COOKIE_SECURE"] = "0"
os.environ["RENOMBOT_NO_THREADS"] = "1"
os.environ["JOBS_DIR"] = tempfile.mkdtemp(prefix="renombot_test_")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import app as appmod  # noqa: E402


@pytest.fixture()
def client():
    appmod.app.config["TESTING"] = True
    appmod._fails.clear()
    c = appmod.app.test_client()
    r = c.post("/login", data={"password": "clave-de-prueba"})
    assert r.status_code == 302
    return c


@pytest.fixture()
def anon():
    appmod.app.config["TESTING"] = True
    appmod._fails.clear()
    return appmod.app.test_client()
