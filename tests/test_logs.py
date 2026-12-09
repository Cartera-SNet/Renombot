"""Pruebas del registro (log) para Railway: formato JSON, errores 5xx, secretos ocultos, fallos de arranque REALES
(procesos de verdad, con su código de salida), avisos de configuración e integraciones."""
import json
import logging
import os
import socket
import subprocess
import sys
import textwrap

import pytest

import app as appmod
import logjson

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Captura(logging.Handler):
    """Guarda cada línea con el MISMO formato JSON que sale a Railway."""
    def __init__(self):
        super().__init__()
        self.setFormatter(logjson.FormatoJSON())
        self.lineas = []

    def emit(self, record):
        self.lineas.append(json.loads(self.format(record)))


@pytest.fixture()
def cap():
    h = Captura()
    lg = logging.getLogger("renombot")
    lg.addHandler(h)
    old = lg.level
    lg.setLevel(logging.DEBUG)
    yield h
    lg.removeHandler(h)
    lg.setLevel(old)


def _env(**extra):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("B2_", "APP_PASSWORD", "PORT", "MAX_", "JOBS_DIR", "SECRET_KEY"))}
    e.update(PYTHONPATH=RAIZ, PYTHONUNBUFFERED="1", COOKIE_SECURE="0")
    e.update({k: str(v) for k, v in extra.items()})
    return e


def _lineas(texto):
    out = []
    for l in texto.splitlines():
        l = l.strip()
        if l:
            out.append(json.loads(l))          # TODAS las líneas deben ser JSON válido
    return out


# ─── formato ────────────────────────────────────────────────────────────────
def test_formato_json_con_level_y_message():
    rec = logging.LogRecord("renombot", logging.WARNING, __file__, 1, "hola %s", ("mundo",), None)
    rec.hint = "mira esto"
    d = json.loads(logjson.FormatoJSON().format(rec))
    assert d["level"] == "warn" and d["message"] == "hola mundo" and d["hint"] == "mira esto" and "timestamp" in d


def test_gunicorn_tambien_sale_en_json():
    p = subprocess.run([sys.executable, "-m", "gunicorn", "wsgi:app", "-c", "gunicorn.conf.py"], cwd=RAIZ,
                       env=_env(PORT="not-a-port"), capture_output=True, text=True, timeout=30)
    assert _lineas(p.stdout + p.stderr)                      # ninguna línea suelta: todo es JSON


# ─── secretos ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("texto,secreto", [
    ("falló con password=Sup3rClave y siguió", "Sup3rClave"),
    ("postgres://admin:ClaveDeBase@host:5432/db", "ClaveDeBase"),
    ("Authorization: Bearer abc123def456ghi", "abc123def456ghi"),
    ("clave sk-ABCDEFGH12345678 expuesta", "sk-ABCDEFGH12345678"),
    ('{"B2_APP_KEY": "K0049abcdefg"}', "K0049abcdefg"),
])
def test_secretos_ocultos(texto, secreto):
    assert secreto not in logjson.ocultar(texto)


def test_valor_registrado_nunca_sale():
    logjson.registrar_secreto("valor-muy-privado-123")
    assert "valor-muy-privado-123" not in logjson.ocultar("el dato es valor-muy-privado-123 ok")


# ─── 5xx con todos sus campos ───────────────────────────────────────────────
CAMPOS_5XX = {"method", "path", "status", "requestId", "user", "cause", "hint", "stack"}


def test_5xx_no_controlado_trae_todos_los_campos_y_oculta_secretos(client, monkeypatch, cap):
    def roto(*a, **k):
        raise RuntimeError("se cayó la conexión con password=ClaveSecreta99")
    monkeypatch.setattr(appmod, "_purge_jobs", roto)
    r = client.post("/job/new?token=nadie", json={"kind": "renom"}, headers={"X-Request-Id": "ref-abc123"})
    assert r.status_code == 500
    assert r.get_json()["referencia"] == "ref-abc123" and r.headers["X-Request-Id"] == "ref-abc123"
    l = [x for x in cap.lineas if x["level"] == "error" and x.get("status") == 500]
    assert l, cap.lineas
    x = l[0]
    assert CAMPOS_5XX <= set(x)
    assert x["path"] == "/job/new" and "token" not in x["path"]            # sin query string
    assert x["requestId"] == "ref-abc123" and x["method"] == "POST" and x["user"] == "sesion"
    assert "RuntimeError" in x["cause"] and "ClaveSecreta99" not in json.dumps(x)


def test_5xx_en_pagina_muestra_referencia(client, monkeypatch):
    monkeypatch.setattr(appmod, "render_template", lambda *a, **k: (_ for _ in ()).throw(KeyError("plantilla")))
    r = client.get("/", headers={"X-Request-Id": "ref-pagina-1"})
    assert r.status_code == 500 and b"ref-pagina-1" in r.data


def test_4xx_sale_como_warn_y_sin_stack(client, cap):
    assert client.get("/job/" + "0" * 32 + "/state").status_code == 410
    x = [l for l in cap.lineas if l.get("status") == 410][0]
    assert x["level"] == "warn" and "stack" not in x


def test_ruta_vieja_404_avisa_pantalla_desactualizada(client, cap):
    """Caso real visto en Railway: una pestaña vieja llamaba a /job/reset, /stream/… y /run (ya no existen)."""
    for metodo, ruta in (("post", "/job/reset"), ("get", "/stream/abc123"), ("post", "/run")):
        r = getattr(client, metodo)(ruta)
        assert r.status_code == 404 and "Ctrl + F5" in (r.get_json() or {}).get("error", "")
    x = [l for l in cap.lineas if l.get("path") == "/run"][0]
    assert x["level"] == "warn" and "Ctrl + F5" in x["hint"]


def test_sondeos_no_llenan_el_log(client, cap):
    client.get("/b2-status"); client.get("/clear-b2/status")
    sondeos = [l for l in cap.lineas if l.get("path") in ("/b2-status", "/clear-b2/status")]
    assert sondeos and all(l["level"] == "debug" for l in sondeos)


# ─── integraciones (Backblaze) ──────────────────────────────────────────────
def _cliente_error(codigo, http):
    from botocore.exceptions import ClientError
    return ClientError({"Error": {"Code": codigo, "Message": "x"}, "ResponseMetadata": {"HTTPStatusCode": http}}, "ListObjectsV2")


@pytest.mark.parametrize("exc,tipo", [
    (_cliente_error("InvalidAccessKeyId", 403), "clave_rechazada"),
    (_cliente_error("NoSuchBucket", 404), "no_existe"),
    (_cliente_error("SlowDown", 429), "limite"),
    (_cliente_error("InternalError", 503), "proveedor_caido"),
])
def test_integracion_b2_se_distingue_el_motivo(client, monkeypatch, cap, exc, tipo):
    monkeypatch.setattr(appmod, "B2_KEY_ID", "k"); monkeypatch.setattr(appmod, "B2_APP_KEY", "s"); monkeypatch.setattr(appmod, "B2_ENDPOINT", "e")
    monkeypatch.setattr(appmod, "_b2_list", lambda: (_ for _ in ()).throw(exc))
    r = client.get("/b2-status")
    assert r.status_code in (500, 502) and r.get_json()["referencia"]
    assert "Backblaze" in r.get_json()["error"]                       # mensaje útil, no «error interno»
    x = [l for l in cap.lineas if l.get("integration") == "backblaze" and l["level"] == "error"][0]
    assert x["tipo"] == tipo and CAMPOS_5XX <= set(x) and x["integration"] == "backblaze"


def test_integracion_b2_sin_red_de_verdad(client, monkeypatch, cap):
    """Falla REAL de conexión (puerto cerrado), con boto3 de verdad."""
    s = socket.socket(); s.bind(("127.0.0.1", 0)); puerto = s.getsockname()[1]; s.close()
    monkeypatch.setattr(appmod, "B2_KEY_ID", "k"); monkeypatch.setattr(appmod, "B2_APP_KEY", "s")
    monkeypatch.setattr(appmod, "B2_ENDPOINT", f"127.0.0.1:{puerto}")
    monkeypatch.setattr(appmod, "_b2_client", None)
    r = client.get("/b2-status")
    assert r.status_code == 502
    x = [l for l in cap.lineas if l.get("integration") == "backblaze" and l["level"] == "error"][0]
    assert x["tipo"] == "sin_red" and "EndpointConnectionError" in x["cause"] or "ConnectionRefused" in x["cause"] or "Connect" in x["cause"]
    monkeypatch.setattr(appmod, "_b2_client", None)


# ─── fallos de arranque REALES (procesos de verdad) ─────────────────────────
def _gunicorn(**env):
    return subprocess.run([sys.executable, "-m", "gunicorn", "wsgi:app", "-c", "gunicorn.conf.py"], cwd=RAIZ,
                          env=_env(**env), capture_output=True, text=True, timeout=40)


def _fallo(p, variable):
    ls = _lineas(p.stdout + p.stderr)
    x = [l for l in ls if str(l.get("message", "")).startswith("ARRANQUE FALLIDO")]
    assert x, ls
    assert x[0]["level"] == "error" and x[0]["cause"] and x[0]["hint"] and x[0].get("variable") == variable
    return x[0]


def test_arranque_numero_mal_escrito_termina_con_3(tmp_path):
    p = _gunicorn(JOBS_DIR=tmp_path / "j", PORT=8199, MAX_JOB_MB="muchos")
    assert p.returncode == 3
    assert "MAX_JOB_MB" in _fallo(p, "MAX_JOB_MB")["message"]


def test_arranque_puerto_invalido_termina_con_3():
    p = _gunicorn(PORT="abc")
    assert p.returncode == 3
    _fallo(p, "PORT")


def test_arranque_puerto_ocupado_termina_con_3():
    s = socket.socket(); s.bind(("0.0.0.0", 0)); s.listen(1)
    try:
        p = _gunicorn(PORT=s.getsockname()[1])
        assert p.returncode == 3
        assert "ocupado" in _fallo(p, "PORT")["message"]
    finally:
        s.close()


def test_arranque_carpeta_de_trabajo_sin_permiso_termina_con_3():
    p = _gunicorn(JOBS_DIR="/proc/no-existe/jobs", PORT=8198)
    assert p.returncode == 3
    assert "JOBS_DIR" in _fallo(p, "JOBS_DIR")["message"] or "carpeta de trabajo" in _fallo(p, "JOBS_DIR")["message"]


def test_error_sin_capturar_en_hilo_termina_con_codigo_distinto_de_0():
    codigo = textwrap.dedent("""
        import threading, logjson, logging
        logjson.configurar(); logjson.instalar_ganchos(logging.getLogger('renombot'))
        t = threading.Thread(target=lambda: 1/0, name='trabajador'); t.start(); t.join()
        import time; time.sleep(2); print('NO DEBIO LLEGAR AQUI')
    """)
    p = subprocess.run([sys.executable, "-c", codigo], cwd=RAIZ, env=_env(), capture_output=True, text=True, timeout=30)
    assert p.returncode != 0 and "NO DEBIO" not in p.stdout
    x = [l for l in _lineas(p.stdout) if "sin capturar" in l["message"]][0]
    assert x["level"] == "error" and "ZeroDivisionError" in x["cause"] and x["hint"] and x["stack"]


def test_error_sin_capturar_en_hilo_principal():
    codigo = "import logjson, logging; logjson.configurar(); logjson.instalar_ganchos(); raise ValueError('mal')"
    p = subprocess.run([sys.executable, "-c", codigo], cwd=RAIZ, env=_env(), capture_output=True, text=True, timeout=30)
    assert p.returncode != 0
    assert any("sin capturar" in l["message"] and "ValueError" in l["cause"] for l in _lineas(p.stdout))


# ─── avisos de configuración: warn, nunca error ─────────────────────────────
def test_avisos_de_configuracion_son_warn_con_pista(tmp_path):
    codigo = "import app; app.arrancar()"
    p = subprocess.run([sys.executable, "-c", codigo], cwd=RAIZ,
                       env=_env(JOBS_DIR=tmp_path / "j", B2_UPLOAD=1, B2_KEY_ID="k", APP_PASSWORD="clave-123", COOKIE_SECURE="1"),
                       capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    ls = _lineas(p.stdout)
    avisos = [l for l in ls if l["level"] == "warn"]
    msgs = " | ".join(a["message"] for a in avisos)
    assert "a medias" in msgs and "B2_UPLOAD=1" in msgs and "SECRET_KEY" in msgs
    assert all(a.get("hint") for a in avisos)
    assert not [l for l in ls if l["level"] == "error"]
    assert "clave-123" not in p.stdout
