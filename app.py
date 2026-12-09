"""
RenomBot · SIS — Servidor v4.0
==============================
Qué cambió frente a la v3.x:
  · Clave de acceso OPCIONAL (variable APP_PASSWORD): sin ella la página abre directo.
  · Los archivos se suben en TANDAS y se guardan en disco (antes todo iba a memoria
    y una carpeta con más de ~500 archivos fallaba).
  · El ZIP se arma AL DESCARGAR y el usuario elige «con guion» o «sin guion».
    Se puede descargar varias veces y en los dos formatos.
  · Facturas distintas con el mismo número ya no se mezclan: se avisa y se separan.
  · Backblaze es opcional (apagado por defecto) y sus copias se borran solas.
  · Se quitó el SSE (conexiones largas): la pantalla consulta el avance cada segundo.

Para quien mantenga el código: reglas de nombres en naming.py, lectura de ZIP /
plan / armado en engine.py, y aquí solo rutas, clave y trabajos.
"""
from __future__ import annotations

import hmac
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from flask import (
    Flask,
    Response,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

import logjson

from engine import Entry, JobTooBig, Limits, Stage, build_zip, ingest_upload, make_plan
from naming import MODE_CON, MODE_SIN, VALID_MODES, invoice_forms, is_junk_segment

APP_VERSION = "4.2.1"

# ─── Registro (log): una línea JSON por evento; ver docs/railway.md ──────────
logjson.configurar()
log = logging.getLogger("renombot")


def _env_num(nombre: str, defecto: str, conv=int, minimo: float = 0):
    """Lee un número de una variable de entorno; si está mal escrito, el arranque falla diciendo cuál es."""
    crudo = os.environ.get(nombre, defecto)
    try:
        v = conv(str(crudo).strip())
        if v < minimo:
            raise ValueError(f"debe ser {minimo} o más")
        return v
    except ValueError as exc:
        logjson.fallo_arranque(
            f"la variable {nombre} tiene un valor no válido",
            f"{nombre}={crudo!r} → {exc}",
            f"Corrige {nombre} en Railway → Variables (debe ser un número, por ejemplo {defecto}) o bórrala para usar el valor normal.",
            log=log, variable=nombre)

# ─── Configuración (variables de entorno) ─────────────────────────────────────
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")
SECRET_KEY = os.environ.get("SECRET_KEY", "")

MAX_UPLOAD_MB = _env_num("MAX_UPLOAD_MB", "500", minimo=1)      # por archivo subido
MAX_FILE_MB = _env_num("MAX_FILE_MB", "500", minimo=1)          # por archivo dentro de un ZIP
MAX_JOB_MB = _env_num("MAX_JOB_MB", "1500", minimo=1)           # total por trabajo
MAX_ENTRIES = _env_num("MAX_ENTRIES", "20000", minimo=1)
MAX_JOBS = _env_num("MAX_JOBS", "30", minimo=1)
JOB_TTL_SEC = _env_num("JOB_TTL_SEC", "1800", minimo=10)         # 30 min sin uso
ZIP_COMPRESS = _env_num("ZIP_COMPRESS_LEVEL", "6", minimo=0)
JOBS_DIR = os.environ.get("JOBS_DIR", os.path.join(tempfile.gettempdir(), "renombot_jobs"))

B2_KEY_ID = os.environ.get("B2_KEY_ID", "").strip()
B2_APP_KEY = os.environ.get("B2_APP_KEY", "").strip()
B2_BUCKET_NAME = os.environ.get("B2_BUCKET_NAME", "renombot-sis").strip()
B2_ENDPOINT = os.environ.get("B2_ENDPOINT", "").strip()
B2_UPLOAD = os.environ.get("B2_UPLOAD", "0") == "1"              # APAGADO por defecto
B2_RETENTION_HOURS = _env_num("B2_RETENTION_HOURS", "24", conv=float, minimo=0.1)
_B2_PREFIXES = ("Renombrado_", "FURIPS_")

LIMITS = Limits(
    max_file_bytes=MAX_FILE_MB * 1024 * 1024,
    max_job_bytes=MAX_JOB_MB * 1024 * 1024,
    max_entries=MAX_ENTRIES,
)

# ─── App Flask ────────────────────────────────────────────────────────────────
app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # Railway va detrás de un proxy
# Tope de UNA tanda (el navegador manda varias tandas por trabajo).
app.config["MAX_CONTENT_LENGTH"] = (MAX_UPLOAD_MB + 100) * 1024 * 1024
app.config["MAX_FORM_PARTS"] = 5000
app.config["MAX_FORM_MEMORY_SIZE"] = 8 * 1024 * 1024
app.config["SECRET_KEY"] = SECRET_KEY or ("renombot-sesion:" + (APP_PASSWORD or "sin-clave"))
app.config["SESSION_COOKIE_NAME"] = "renombot_sesion"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("COOKIE_SECURE", "1") == "1"
app.config["PERMANENT_SESSION_LIFETIME"] = 12 * 3600
app.config["TEMPLATES_AUTO_RELOAD"] = False


def arrancar() -> None:
    """Comprueba la configuración ANTES de atender a nadie (la llama wsgi.py).
    Lo que impide funcionar termina el proceso con código 3; lo demás sale como aviso (warn)."""
    logjson.registrar_secretos_del_entorno()
    logjson.registrar_secreto(APP_PASSWORD)
    logjson.registrar_secreto(B2_APP_KEY)
    # 1) carpeta de trabajo: debe poderse escribir
    try:
        os.makedirs(JOBS_DIR, exist_ok=True)
        prueba = os.path.join(JOBS_DIR, ".prueba")
        with open(prueba, "w") as f:
            f.write("ok")
        os.remove(prueba)
    except OSError as exc:
        logjson.fallo_arranque(
            f"no se puede escribir en la carpeta de trabajo ({JOBS_DIR})", logjson.causa_real(exc),
            "Revisa la variable JOBS_DIR en Railway: debe ser una carpeta que el programa pueda escribir (por ejemplo /tmp/renombot_jobs).",
            log=log, variable="JOBS_DIR")
    # 2) avisos de configuración (no impiden funcionar)
    partes = {"B2_KEY_ID": B2_KEY_ID, "B2_APP_KEY": B2_APP_KEY, "B2_ENDPOINT": B2_ENDPOINT}
    faltan = [k for k, v in partes.items() if not v]
    if faltan and len(faltan) < 3:
        logjson.aviso_config(log, "Backblaze está a medias: faltan variables, así que las copias de respaldo no funcionan",
                             f"Agrega en Railway → Variables: {', '.join(faltan)} (o borra las otras B2_ para dejarlo apagado).", faltan=",".join(faltan))
    if B2_UPLOAD and not b2_configured():
        logjson.aviso_config(log, "B2_UPLOAD=1 pero Backblaze no está configurado: no se guardarán copias",
                             "Define B2_KEY_ID, B2_APP_KEY y B2_ENDPOINT en Railway → Variables, o pon B2_UPLOAD=0.")
    if not _auth_on():
        logjson.aviso_config(log, "Sin clave de acceso (APP_PASSWORD no está definida): cualquiera con el enlace puede usar la herramienta",
                             "Si no debe ser pública, crea la variable APP_PASSWORD en Railway → Variables.")
    elif not SECRET_KEY:
        logjson.aviso_config(log, "No hay SECRET_KEY: las sesiones se firman con una clave derivada de APP_PASSWORD",
                             "Crea SECRET_KEY en Railway → Variables con un texto largo y al azar.")
    if app.config["SESSION_COOKIE_SECURE"] is False:
        logjson.aviso_config(log, "COOKIE_SECURE=0: la cookie de sesión viaja sin cifrar", "En Railway déjala sin definir (solo se apaga en pruebas locales).")
    logjson.instalar_ganchos(log)
    log.info("RenomBot SIS v%s listo", APP_VERSION, extra={"jobs_dir": JOBS_DIR,
             "b2": "activado" if (B2_UPLOAD and b2_configured()) else ("sin copias" if b2_configured() else "apagado"),
             "clave_de_acceso": "sí" if _auth_on() else "no"})


# ═════════════════════════════════════════════════════════════════════════════
#  TRABAJOS (cada trabajo = una carga de carpetas/ZIP de un bot)
# ═════════════════════════════════════════════════════════════════════════════
_JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_jobs_lock = threading.RLock()
_jobs: Dict[str, "Job"] = {}
_build_slots = threading.Semaphore(2)    # máximo 2 ZIP armándose a la vez (cuida CPU y disco)


class Job:
    def __init__(self, kind: str):
        self.id = uuid.uuid4().hex
        self.kind = kind                                   # "renom" | "furips"
        self.stage = Stage(os.path.join(JOBS_DIR, self.id), LIMITS)
        self.created = time.time()
        self.last_active = time.time()
        self.lock = threading.RLock()
        self.logs: List[dict] = []
        self.errors = 0
        self.summary: Optional[dict] = None
        self.outputs: Dict[str, dict] = {}                 # modo → {status, progress, size, path, error}

    # --- estado ---
    def touch(self) -> None:
        self.last_active = time.time()

    def building(self) -> bool:
        with self.lock:
            return any(o.get("status") == "building" for o in self.outputs.values())

    def add_log(self, msg: str, tipo: str = "info") -> None:
        with self.lock:
            if tipo == "error":
                self.errors += 1
            if len(self.logs) >= 4000:
                del self.logs[:500]
            self.logs.append({"ts": datetime.now().strftime("%H:%M:%S"), "msg": msg, "tipo": tipo})

    def log_since(self, n: int) -> tuple[list, int]:
        with self.lock:
            return self.logs[n:], len(self.logs)

    def clear_outputs(self) -> None:
        with self.lock:
            self.outputs = {}
            self.summary = None
        shutil.rmtree(self.stage.out_dir, ignore_errors=True)
        os.makedirs(self.stage.out_dir, exist_ok=True)

    def destroy(self) -> None:
        self.stage.destroy()


def _valid_id(job_id: str) -> bool:
    return bool(job_id and _JOB_ID_RE.match(job_id))


def _get_job(job_id: str) -> Optional[Job]:
    if not _valid_id(job_id):
        return None
    with _jobs_lock:
        j = _jobs.get(job_id)
    if j:
        j.touch()
    return j


def _purge_jobs(force_oldest: bool = False) -> None:
    """Borra del disco los trabajos sin uso. Nunca toca los que se están armando."""
    now = time.time()
    with _jobs_lock:
        stale = [
            jid for jid, j in _jobs.items()
            if not j.building() and (now - j.last_active) > JOB_TTL_SEC
        ]
        if force_oldest and not stale:
            idle = sorted((j for j in _jobs.values() if not j.building()), key=lambda x: x.last_active)
            stale = [j.id for j in idle[:1]]
        removed = [_jobs.pop(jid) for jid in stale]
    for j in removed:
        log.info("Trabajo vencido borrado: %s", j.id[:8])
        j.destroy()


def _job_or_error(job_id: str):
    j = _get_job(job_id)
    if j is None:
        return None, (jsonify({
            "error": "Tu trabajo ya no está en el servidor (pasó mucho tiempo sin usarlo o el servidor se reinició). "
                     "Vuelve a cargar tus carpetas.",
            "expired": True,
        }), 410)
    return j, None


# ═════════════════════════════════════════════════════════════════════════════
#  BACKBLAZE B2 (opcional)
# ═════════════════════════════════════════════════════════════════════════════
_b2_lock = threading.Lock()
_b2_client: Optional[Any] = None


def b2_configured() -> bool:
    return bool(B2_KEY_ID and B2_APP_KEY and B2_ENDPOINT)


def _get_b2():
    global _b2_client
    if not b2_configured():
        return None
    with _b2_lock:
        if _b2_client is None:
            import boto3
            from botocore.config import Config
            _b2_client = boto3.client(
                "s3",
                endpoint_url=f"https://{B2_ENDPOINT}",
                aws_access_key_id=B2_KEY_ID,
                aws_secret_access_key=B2_APP_KEY,
                config=Config(signature_version="s3v4", connect_timeout=10, read_timeout=60,
                              retries={"max_attempts": 3, "mode": "standard"}),
            )
        return _b2_client


def _b2_backup(path: str, key: str) -> bool:
    """Sube el ZIP desde disco (sin cargarlo en memoria). Nunca rompe la descarga."""
    client = _get_b2()
    if client is None:
        return False
    try:
        client.upload_file(path, B2_BUCKET_NAME, key, ExtraArgs={"ContentType": "application/zip"})
        return True
    except Exception as exc:  # noqa: BLE001
        c = logjson.clasificar_integracion(exc)
        logjson.registrar_error(log, "No se pudo guardar la copia de respaldo en Backblaze", exc,
                                nivel=logging.WARNING if c["tipo"] == "clave_rechazada" else logging.ERROR,
                                integration="backblaze", operacion="subir", archivo=key, tipo=c["tipo"], http_proveedor=c["status"], code=c["code"], hint=c["hint"])
        return False


def _b2_list() -> List[dict]:
    client = _get_b2()
    out: List[dict] = []
    if client is None:
        return out
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=B2_BUCKET_NAME):
        for obj in page.get("Contents", []):
            if obj["Key"].startswith(_B2_PREFIXES):
                out.append(obj)
    return out


def _b2_delete_keys(keys: List[str]) -> tuple[int, List[str]]:
    client = _get_b2()
    deleted, errors = 0, []
    for i in range(0, len(keys), 500):
        chunk = [{"Key": k} for k in keys[i:i + 500]]
        resp = client.delete_objects(Bucket=B2_BUCKET_NAME, Delete={"Objects": chunk, "Quiet": False})
        deleted += len(resp.get("Deleted", []))
        errors += [f"{e.get('Key')}: {e.get('Message')}" for e in resp.get("Errors", [])]
    return deleted, errors


def _b2_sweep() -> None:
    """Borra copias con más de B2_RETENTION_HOURS horas."""
    if not b2_configured():
        return
    try:
        limit = datetime.now(timezone.utc).timestamp() - B2_RETENTION_HOURS * 3600
        old = [o["Key"] for o in _b2_list() if o["LastModified"].timestamp() < limit]
        if old:
            n, _ = _b2_delete_keys(old)
            log.info("Backblaze: %d copia(s) vencida(s) borrada(s)", n)
    except Exception as exc:  # noqa: BLE001
        c = logjson.clasificar_integracion(exc)
        logjson.registrar_error(log, "Backblaze: no se pudo limpiar copias vencidas", exc, nivel=logging.WARNING,
                                integration="backblaze", operacion="limpiar", tipo=c["tipo"], http_proveedor=c["status"], code=c["code"], hint=c["hint"])


_b2_clear_status: Dict[str, Any] = {"running": False, "last_result": None}
_b2_clear_lock = threading.Lock()


def _do_clear_b2() -> None:
    with _b2_clear_lock:
        _b2_clear_status.update(running=True, last_result=None)
    try:
        keys = [o["Key"] for o in _b2_list()]
        deleted, errors = _b2_delete_keys(keys) if keys else (0, [])
        result = {"deleted_count": deleted, "errors": errors, "ok": not errors}
    except Exception as exc:  # noqa: BLE001
        c = logjson.clasificar_integracion(exc)
        logjson.registrar_error(log, "Error borrando copias de Backblaze", exc, integration="backblaze", operacion="borrar",
                                tipo=c["tipo"], http_proveedor=c["status"], code=c["code"], hint=c["hint"])
        result = {"deleted_count": 0, "errors": [c["hint"]], "ok": False}
    with _b2_clear_lock:
        _b2_clear_status.update(running=False, last_result=result)


# ═════════════════════════════════════════════════════════════════════════════
#  LIMPIEZA AUTOMÁTICA EN SEGUNDO PLANO
# ═════════════════════════════════════════════════════════════════════════════
_bg_started = False
_bg_lock = threading.Lock()


def _background_loop() -> None:
    last_b2 = 0.0
    while True:
        time.sleep(60)
        try:
            _purge_jobs()
            if B2_UPLOAD and time.time() - last_b2 > 1800:   # solo si las copias están activadas
                last_b2 = time.time()
                _b2_sweep()
        except Exception as exc:  # noqa: BLE001
            logjson.registrar_error(log, "Error en la limpieza automática", exc)


def _start_background() -> None:
    global _bg_started
    with _bg_lock:
        if _bg_started:
            return
        _bg_started = True
    shutil.rmtree(JOBS_DIR, ignore_errors=True)   # restos de una ejecución anterior
    os.makedirs(JOBS_DIR, exist_ok=True)
    if os.environ.get("RENOMBOT_NO_THREADS") != "1":
        threading.Thread(target=_background_loop, daemon=True, name="limpieza").start()


# ═════════════════════════════════════════════════════════════════════════════
#  CLAVE DE ACCESO
# ═════════════════════════════════════════════════════════════════════════════
_PUBLIC_ENDPOINTS = {"login", "health", "static", "favicon"}
_fail_lock = threading.Lock()
_fails: Dict[str, deque] = defaultdict(deque)
_FAIL_LIMIT, _FAIL_WINDOW = 5, 300


def _client_ip() -> str:
    return request.remote_addr or "?"


def _too_many_fails(ip: str) -> bool:
    now = time.time()
    with _fail_lock:
        q = _fails[ip]
        while q and now - q[0] > _FAIL_WINDOW:
            q.popleft()
        return len(q) >= _FAIL_LIMIT


def _register_fail(ip: str) -> None:
    with _fail_lock:
        _fails[ip].append(time.time())


def _auth_on() -> bool:
    """La clave es opcional: si no se creó APP_PASSWORD, la página abre directo."""
    return bool(APP_PASSWORD)


def _is_logged_in() -> bool:
    return (not _auth_on()) or session.get("ok") is True


def _wants_json() -> bool:
    return request.method != "GET" or request.path.startswith(("/job/", "/api/", "/b2", "/clear-b2"))


def _usuario() -> str:
    if not _auth_on():
        return "sin-clave"
    return "sesion" if session.get("ok") is True else "anonimo"


def _campos_peticion() -> Dict[str, Any]:
    try:
        return {"method": request.method, "path": request.path, "requestId": getattr(g, "request_id", None), "user": _usuario()}
    except RuntimeError:       # fuera de una petición (hilos de fondo)
        return {}


def _log_error(mensaje: str, exc: BaseException, status: Optional[int] = None, **extra: Any) -> None:
    """Error de la app o de una integración (con causa real, pista y stack). Dentro de una petición agrega método, ruta, requestId y usuario."""
    campos: Dict[str, Any] = dict(_campos_peticion())
    if status is not None:
        campos["status"] = status
    campos.update(extra)
    logjson.registrar_error(log, mensaje, exc, **campos)


_RUTAS_CALADAS = ("/health", "/static/", "/favicon.ico")
_RUTAS_SONDEO = ("/b2-status", "/clear-b2/status")


@app.before_request
def _inicio_peticion():
    g.t0 = time.time()
    g.request_id = (request.headers.get("X-Request-Id") or request.headers.get("X-Railway-Request-Id") or uuid.uuid4().hex[:12])[:64]


_RUTAS_CALLADAS = ("/health", "/static/", "/favicon.ico")


@app.before_request
def _gate():
    _start_background()
    if request.endpoint in _PUBLIC_ENDPOINTS:
        return None

    if not _is_logged_in():
        if _wants_json():
            return jsonify({"error": "Tu sesión terminó. Entra de nuevo con la clave.", "login": True}), 401
        return redirect(url_for("login"))

    # Una página de otro sitio no puede mandar órdenes en nombre del usuario.
    if request.method == "POST" and request.headers.get("Sec-Fetch-Site") == "cross-site":
        return jsonify({"error": "Solicitud no permitida."}), 403
    return None


@app.route("/login", methods=["GET", "POST"])
def login():
    if not _auth_on():
        return redirect(url_for("index"))
    error = None
    if request.method == "POST":
        ip = _client_ip()
        if _too_many_fails(ip):
            error = "Demasiados intentos con clave equivocada. Espera 5 minutos e inténtalo de nuevo."
            return render_template("login.html", error=error, version=APP_VERSION), 429
        given = (request.form.get("password") or "").encode()
        if hmac.compare_digest(given, APP_PASSWORD.encode()):
            session.clear()
            session["ok"] = True
            session.permanent = True
            return redirect(url_for("index"))
        _register_fail(ip)
        error = "La clave no es correcta. Revisa mayúsculas y minúsculas."
    return render_template("login.html", error=error, version=APP_VERSION)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login") if _auth_on() else url_for("index"))


# ═════════════════════════════════════════════════════════════════════════════
#  CABECERAS DE SEGURIDAD
# ═════════════════════════════════════════════════════════════════════════════
@app.after_request
def _linea_de_peticion(resp: Response) -> Response:
    """Una línea por petición: info (2xx/3xx), warn (4xx) o error (5xx), con la referencia (requestId)."""
    rid = getattr(g, "request_id", None)
    if rid:
        resp.headers["X-Request-Id"] = rid
    ms = round((time.time() - getattr(g, "t0", time.time())) * 1000)
    st = resp.status_code
    if st >= 500:
        nivel = logging.ERROR
    elif st >= 400:
        nivel = logging.WARNING
    elif request.path.startswith(_RUTAS_CALADAS) or request.path in _RUTAS_SONDEO or "/state" in request.path:
        nivel = logging.DEBUG          # sondeos (la pantalla los repite cada ~20 s) y archivos fijos: solo con LOG_LEVEL=DEBUG
    else:
        nivel = logging.INFO
    if st >= 500 and not getattr(g, "ya_registrado", False):
        log.log(nivel, "Respuesta de error del servidor", extra={**_campos_peticion(), "status": st, "ms": ms,
                "cause": "el servidor devolvió un error 5xx sin excepción", "hint": "Busca arriba, con el mismo requestId, la línea con la causa."})
    else:
        extra = {**_campos_peticion(), "status": st, "ms": ms}
        if st == 404:
            extra["hint"] = ("Esa ruta no existe en esta versión. Si se repite desde un mismo usuario, casi siempre es una pestaña "
                             "abierta con una versión vieja de la página: pedirle que recargue con Ctrl + F5.")
        log.log(nivel, f"{request.method} {request.path} → {st}", extra=extra)
    return resp


@app.after_request
def _security_headers(resp: Response) -> Response:
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
        "frame-ancestors 'none'; form-action 'self'; base-uri 'self'",
    )
    if request.is_secure:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    if request.endpoint != "static":
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ═════════════════════════════════════════════════════════════════════════════
#  PÁGINAS
# ═════════════════════════════════════════════════════════════════════════════
@app.route("/")
def index():
    return render_template(
        "index.html",
        version=APP_VERSION,
        auth_on=_auth_on(),
        b2_configured=b2_configured(),
        b2_upload=B2_UPLOAD and b2_configured(),
        b2_hours=int(B2_RETENTION_HOURS),
        max_job_mb=MAX_JOB_MB,
        max_upload_mb=MAX_UPLOAD_MB,
    )


@app.route("/favicon.ico")
def favicon():
    return send_file(os.path.join(app.root_path, "static", "favicon.ico"), mimetype="image/x-icon")


@app.route("/health")
def health():
    """Para el chequeo de Railway. No pide clave ni muestra datos."""
    return jsonify({"ok": True, "version": APP_VERSION})


# ═════════════════════════════════════════════════════════════════════════════
#  API DE TRABAJOS
# ═════════════════════════════════════════════════════════════════════════════
@app.route("/job/new", methods=["POST"])
def job_new():
    kind = (request.get_json(silent=True) or {}).get("kind", "renom")
    if kind not in ("renom", "furips"):
        return jsonify({"error": "Tipo de bot no válido."}), 400
    _purge_jobs()
    with _jobs_lock:
        full = len(_jobs) >= MAX_JOBS
    if full:
        _purge_jobs(force_oldest=True)
        with _jobs_lock:
            if len(_jobs) >= MAX_JOBS:
                return jsonify({"error": "El servidor está muy ocupado. Intenta de nuevo en un minuto."}), 503
    job = Job(kind)
    with _jobs_lock:
        _jobs[job.id] = job
    return jsonify({"job_id": job.id})


@app.route("/job/<job_id>/add", methods=["POST"])
def job_add(job_id: str):
    """Recibe UNA tanda de archivos (campos file_N y path_N) y los guarda en disco."""
    job, err = _job_or_error(job_id)
    if err:
        return err
    if job.building():
        return jsonify({"error": "Espera: se está armando un ZIP. Cuando termine puedes agregar más."}), 409

    job.clear_outputs()   # lo cargado cambió: los ZIP armados antes ya no sirven
    start = len(job.log_since(0)[0])
    added = skipped = 0
    keys = sorted(
        (k for k in request.files if k.startswith("file_") and k[5:].isdigit()),
        key=lambda k: int(k[5:]),
    )
    try:
        for k in keys:
            idx = k[5:]
            fs = request.files[k]
            a, s = ingest_upload(
                job.stage, fs.stream, fs.filename or "", request.form.get(f"path_{idx}", fs.filename or ""),
                job.add_log,
            )
            added += a
            skipped += s
    except JobTooBig as exc:
        job.add_log(f"✗ Se llegó al límite del trabajo: {exc}. Lo ya subido se conserva.", "error")
        new, nxt = job.log_since(start)
        return jsonify({
            "error": f"Esta carga es demasiado grande ({exc}). Procesa lo que ya subiste y carga el resto en otro lote.",
            "log": new, "next": nxt, "added": added,
        }), 413
    new, nxt = job.log_since(start)
    return jsonify({"ok": True, "added": added, "skipped": skipped, "total": len(job.stage.entries),
                    "log": new, "next": nxt})


@app.route("/job/<job_id>/finish", methods=["POST"])
def job_finish(job_id: str):
    """Revisa lo subido y devuelve cómo quedaría cada carpeta, con y sin guion."""
    job, err = _job_or_error(job_id)
    if err:
        return err
    if job.building():
        return jsonify({"error": "Espera: se está armando un ZIP."}), 409
    entries = list(job.stage.entries)
    if not entries:
        return jsonify({"error": "No se encontró ningún archivo válido en lo que cargaste. Revisa el registro de abajo."}), 400
    start = len(job.log_since(0)[0])

    plan_con = make_plan(entries, job.kind, MODE_CON)
    plan_sin = make_plan(entries, job.kind, MODE_SIN)
    if not plan_con.items:
        msg = "Ningún archivo cumple lo que necesita este bot."
        if job.kind == "furips":
            msg = "No se encontró ningún archivo FURIPS1 ni FURIPS2 dentro de carpetas de facturas."
        return jsonify({"error": msg}), 400

    sin_by_key = {r["key"]: r for r in plan_sin.rows}
    rows = []
    hay_guion = False
    for r in plan_con.rows:
        rs = sin_by_key.get(r["key"], r)
        con, sin = r["final"], rs["final"]
        hay_guion = hay_guion or con != sin
        rows.append({
            "origen": r["origen"], "con": con, "sin": sin,
            "archivos": r["archivos"], "repetida": bool(r["repetida"] or rs["repetida"]),
        })

    with job.lock:
        job.summary = {"hay_guion": hay_guion}
    job.add_log(
        f"Listo para descargar: {len(plan_con.items)} archivos en {len(rows)} carpeta(s).", "head"
    )
    new, nxt = job.log_since(start)
    return jsonify({
        "log": new, "next": nxt,
        "ok": True,
        "carpetas": len(rows),
        "archivos": len(plan_con.items),
        "ignorados": plan_con.ignored,
        "bytes": job.stage.total_bytes,
        "hay_guion": hay_guion,
        "rows": rows[:3000],
        "rows_truncadas": len(rows) > 3000,
        "avisos": {MODE_CON: plan_con.warnings[:200], MODE_SIN: plan_sin.warnings[:200]},
        "errores": job.errors,
    })


@app.route("/job/<job_id>/reset", methods=["POST"])
def job_reset(job_id: str):
    job, err = _job_or_error(job_id)
    if err:
        return err
    if job.building():
        return jsonify({"error": "Espera: se está armando un ZIP."}), 409
    job.stage.reset()
    job.clear_outputs()
    with job.lock:
        job.logs = []
        job.errors = 0
    return jsonify({"ok": True})


def _download_name(job: Job, mode: str) -> str:
    base = "Renombrado" if job.kind == "renom" else "FURIPS_Renombrados"
    hay = bool((job.summary or {}).get("hay_guion"))
    if not hay:
        return f"{base}.zip"
    return f"{base}_{'con' if mode == MODE_CON else 'sin'}_guion.zip"


def _build_worker(job: Job, mode: str) -> None:
    out = job.outputs[mode]
    try:
        _build_slots.acquire()
        try:
            entries = list(job.stage.entries)
            plan = make_plan(entries, job.kind, mode)
            for w in plan.warnings[:30]:
                job.add_log(f"⚠ {w}", "warn")
            dest = os.path.join(job.stage.out_dir, f"{mode}.zip")

            def progress(i: int, total: int) -> None:
                out["progress"] = int(i * 100 / max(total, 1))

            job.add_log(f"Armando el ZIP ({'con' if mode == MODE_CON else 'sin'} guion)…", "info")
            size = build_zip(job.stage, plan, dest, ZIP_COMPRESS, progress)
        finally:
            _build_slots.release()

        out.update(status="ready", progress=100, size=size, path=dest, files=len(plan.items))
        job.add_log(f"ZIP listo: {len(plan.items)} archivos, {size / 1024 / 1024:.1f} MB.", "ok")

        if B2_UPLOAD and b2_configured():
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            prefix = "Renombrado_" if job.kind == "renom" else "FURIPS_"
            key = f"{prefix}{ts}_{job.id[:6]}_{mode}.zip"
            if _b2_backup(dest, key):
                job.add_log(f"Copia de respaldo guardada (se borra sola en {int(B2_RETENTION_HOURS)} h).", "ok")
            else:
                job.add_log("No se pudo guardar la copia de respaldo; tu descarga no se afecta.", "warn")
    except Exception as exc:  # noqa: BLE001
        logjson.registrar_error(log, "Error armando el ZIP", exc, job=job.id[:8], modo=mode, kind=job.kind)
        out.update(status="error", error="No se pudo armar el ZIP. Intenta de nuevo; si sigue igual avisa a soporte.")
        job.add_log(f"✗ Error armando el ZIP: {exc}", "error")


@app.route("/job/<job_id>/prepare", methods=["POST"])
def job_prepare(job_id: str):
    """Empieza a armar el ZIP en el formato elegido (si no estaba armado ya)."""
    job, err = _job_or_error(job_id)
    if err:
        return err
    mode = (request.get_json(silent=True) or {}).get("mode")
    if mode not in VALID_MODES:
        return jsonify({"error": "Elige «con guion» o «sin guion»."}), 400
    if not job.stage.entries:
        return jsonify({"error": "No hay archivos cargados."}), 400
    with job.lock:
        cur = job.outputs.get(mode)
        if cur and cur.get("status") in ("building", "ready") and (
            cur.get("status") == "building" or os.path.exists(cur.get("path", ""))
        ):
            return jsonify({"ok": True, "status": cur["status"]})
        job.outputs[mode] = {"status": "building", "progress": 0}
    threading.Thread(target=_build_worker, args=(job, mode), daemon=True, name=f"zip-{job.id[:6]}").start()
    return jsonify({"ok": True, "status": "building"})


@app.route("/job/<job_id>/state")
def job_state(job_id: str):
    """La pantalla consulta esto cada segundo: mensajes nuevos y avance del ZIP."""
    job, err = _job_or_error(job_id)
    if err:
        return err
    try:
        since = max(int(request.args.get("since", "0")), 0)
    except ValueError:
        since = 0
    new, nxt = job.log_since(since)
    with job.lock:
        outs = {m: {k: v for k, v in o.items() if k != "path"} for m, o in job.outputs.items()}
    return jsonify({"log": new, "next": nxt, "outputs": outs, "errores": job.errors})


@app.route("/job/<job_id>/file")
def job_file(job_id: str):
    """Descarga el ZIP armado. Se puede repetir las veces que haga falta."""
    job, err = _job_or_error(job_id)
    if err:
        return err
    mode = request.args.get("mode")
    out = job.outputs.get(mode or "")
    if mode not in VALID_MODES or not out or out.get("status") != "ready" or not os.path.exists(out.get("path", "")):
        return jsonify({"error": "El ZIP todavía no está listo. Pulsa «Descargar» otra vez."}), 404
    return send_file(
        out["path"], as_attachment=True, download_name=_download_name(job, mode),
        mimetype="application/zip", max_age=0,
    )


@app.route("/api/preview", methods=["POST"])
def api_preview():
    """
    Vista previa de nombres de carpeta ANTES de subir nada.
    Usa las mismas reglas que el procesado real, para que nunca se contradigan.
    """
    names = (request.get_json(silent=True) or {}).get("names", [])
    if not isinstance(names, list) or len(names) > 5000:
        return jsonify({"error": "Lista no válida."}), 400
    out = []
    for n in names:
        if not isinstance(n, str):
            continue
        if is_junk_segment(n):
            out.append({"origen": n, "ignorar": True})
            continue
        con, sin = invoice_forms(n)
        out.append({"origen": n, "con": con, "sin": sin, "ignorar": False})
    return jsonify({"items": out})


# ═════════════════════════════════════════════════════════════════════════════
#  ADMINISTRACIÓN DE COPIAS EN BACKBLAZE (solo si está configurado)
# ═════════════════════════════════════════════════════════════════════════════
def _error_b2(exc: BaseException, operacion: str, **extra: Any):
    """Falla de Backblaze: el log trae el motivo real; la pantalla, un mensaje útil con la referencia."""
    c = logjson.clasificar_integracion(exc)
    g.ya_registrado = True
    estado = 502 if c["tipo"] in ("sin_red", "proveedor_caido") else 500
    _log_error(f"Backblaze falló al {operacion}", exc, status=estado, integration="backblaze", operacion=operacion,
               tipo=c["tipo"], code=c["code"], http_proveedor=c["status"], hint=c["hint"])
    return jsonify({"configured": True, "error": "Backblaze: " + c["hint"], "referencia": getattr(g, "request_id", "-"), **extra}), estado


@app.route("/b2-status")
def b2_status():
    if not b2_configured():
        return jsonify({"configured": False})
    try:
        objs = _b2_list()
        total = sum(o["Size"] for o in objs)
        return jsonify({
            "configured": True,
            "upload": B2_UPLOAD,
            "file_count": len(objs),
            "total_mb": round(total / 1024 / 1024, 2),
        })
    except Exception as exc:  # noqa: BLE001
        return _error_b2(exc, "consultar")


@app.route("/b2-files")
def b2_files():
    """Lista corta de las copias guardadas (para la pestaña «Archivos» del panel de respaldo)."""
    if not b2_configured():
        return jsonify({"configured": False, "files": []})
    try:
        now = datetime.now(timezone.utc).timestamp()
        objs = sorted(_b2_list(), key=lambda o: o["LastModified"], reverse=True)[:60]
        files = [{
            "name": o["Key"],
            "mb": round(o["Size"] / 1024 / 1024, 2),
            "hours": round(max(0.0, now - o["LastModified"].timestamp()) / 3600, 1),
        } for o in objs]
        return jsonify({"configured": True, "files": files})
    except Exception as exc:  # noqa: BLE001
        return _error_b2(exc, "listar", files=[])


@app.route("/clear-b2", methods=["POST"])
def clear_b2():
    if not b2_configured():
        return jsonify({"error": "Backblaze no está configurado."}), 503
    with _b2_clear_lock:
        if _b2_clear_status["running"]:
            return jsonify({"status": "already_running"}), 202
    threading.Thread(target=_do_clear_b2, daemon=True, name="b2-clear").start()
    return jsonify({"status": "started"})


@app.route("/clear-b2/status")
def clear_b2_status():
    with _b2_clear_lock:
        return jsonify(dict(_b2_clear_status))


# ═════════════════════════════════════════════════════════════════════════════
#  ERRORES
# ═════════════════════════════════════════════════════════════════════════════
@app.errorhandler(413)
def _too_large(_e):
    return jsonify({
        "error": f"Esta tanda es demasiado grande (máximo {MAX_UPLOAD_MB + 100} MB por tanda). "
                 "Sube los archivos más grandes de a uno.",
    }), 413


@app.errorhandler(404)
def _not_found(_e):
    if request.method != "GET" or request.path.startswith(("/job/", "/api/", "/stream/")):
        return jsonify({"error": "Esta pantalla quedó desactualizada (la herramienta se actualizó mientras la tenías abierta). "
                                 "Recarga la página con Ctrl + F5 y vuelve a intentarlo; tus archivos originales no se tocaron."}), 404
    return "Página no encontrada", 404


@app.errorhandler(405)
def _bad_method(_e):
    return jsonify({"error": "Acción no permitida."}), 405


_PAGINA_ERROR = (
    "<!DOCTYPE html><html lang='es'><meta charset='utf-8'><title>Error</title>"
    "<body style='font-family:system-ui,sans-serif;max-width:560px;margin:12vh auto;padding:0 1rem;color:#0a2342'>"
    "<h2>Ocurrió un error inesperado</h2><p>No pasa nada con tus archivos originales. Recarga la página e inténtalo de nuevo.</p>"
    "<p>Si vuelve a pasar, avisa a soporte con esta referencia: <b>{rid}</b></p></body></html>"
)


def _respuesta_5xx(exc: BaseException):
    """Registra el 5xx con todos sus campos y responde con un mensaje útil y la referencia."""
    g.ya_registrado = True
    _log_error("Error 5xx no controlado", exc, status=500)
    rid = getattr(g, "request_id", "-")
    if request.method != "GET" or request.path.startswith(("/job/", "/api/", "/b2", "/clear-b2")):
        return jsonify({"error": "Ocurrió un error inesperado en el servidor. Si sigue igual avisa a soporte.", "referencia": rid}), 500
    return Response(_PAGINA_ERROR.format(rid=rid), status=500, mimetype="text/html")


@app.errorhandler(Exception)
def _error_no_controlado(exc: Exception):
    if isinstance(exc, HTTPException) and (exc.code or 500) < 500:
        return exc                      # 404, 405, 413… ya tienen su respuesta
    return _respuesta_5xx(getattr(exc, "original_exception", None) or exc)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    arrancar()
    log.info("RenomBot SIS v%s en http://localhost:%d", APP_VERSION, port)
    app.run(debug=False, threaded=True, host="0.0.0.0", port=port)
