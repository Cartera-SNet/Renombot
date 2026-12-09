"""
Registro (log) en JSON, listo para diagnosticar en Railway. Portable: no depende del resto del proyecto.

Una línea JSON por evento en stdout, con `level` (info | warn | error) y `message`.
Railway colorea y filtra por `level` y deja buscar por cualquier campo (por ejemplo @requestId:abc123).

Qué hay aquí:
  · FormatoJSON ............. convierte cada registro en una línea JSON (y oculta secretos)
  · configurar() ............ deja TODO (app, gunicorn, werkzeug, avisos de Python) en ese formato
  · ocultar() ............... quita contraseñas, claves y tokens de cualquier texto
  · registrar_secreto() ..... para que un valor concreto (p. ej. una variable de entorno) nunca salga
  · causa_real() / pista() .. causa más profunda del error y «qué revisar»
  · registrar_error() ....... error con causa, pista y stack
  · aviso_config() .......... aviso de configuración (nivel warn, con pista)
  · fallo_arranque() ........ «ARRANQUE FALLIDO», con causa y pista; termina el proceso
  · instalar_ganchos() ...... errores sin capturar (hilo principal y otros hilos) → log y salida con error
"""
from __future__ import annotations

import datetime as _dt
import errno
import json
import logging
import os
import re
import sys
import threading
import traceback
from typing import Any, Dict, Optional

WORKER_BOOT_ERROR = 3        # gunicorn: si un worker sale con 3, el proceso principal también se detiene

_NIVELES = {"DEBUG": "debug", "INFO": "info", "WARNING": "warn", "ERROR": "error", "CRITICAL": "error"}
_STD = set(logging.LogRecord("x", 0, "x", 0, "", (), None).__dict__) | {"message", "asctime", "taskName"}

# ── secretos ────────────────────────────────────────────────────────────────
_secretos: set = set()
_NOMBRE_SECRETO = re.compile(r"(PASSWORD|SECRET|TOKEN|KEY|DATABASE_URL)", re.I)
_PATRONES = [
    (re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{6,}"), r"\1 ***"),
    (re.compile(r"(?i)\b([\w.-]*(?:password|passwd|pwd|clave|secret|token|api[_-]?key|apikey|authorization|app[_-]?key)[\w.-]*)(\"?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&\"'}]+)"), r"\1\2***"),
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)([^\s@/]+)(@)", re.I), r"\1***\3"),      # usuario:clave@host
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), "sk-***"),
]


def registrar_secreto(valor: Optional[str]) -> None:
    """Pide que este valor nunca aparezca en el log."""
    if valor and len(valor) >= 4:
        _secretos.add(valor)


def registrar_secretos_del_entorno() -> None:
    for nombre, valor in os.environ.items():
        if _NOMBRE_SECRETO.search(nombre):
            registrar_secreto(valor)


def ocultar(texto: Any) -> str:
    s = texto if isinstance(texto, str) else str(texto)
    for v in sorted(_secretos, key=len, reverse=True):
        s = s.replace(v, "***")
    for pat, rep in _PATRONES:
        s = pat.sub(rep, s)
    return s


# ── formato ─────────────────────────────────────────────────────────────────
class FormatoJSON(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        try:
            mensaje = record.getMessage()
        except Exception:  # noqa: BLE001
            mensaje = str(record.msg)
        d: Dict[str, Any] = {
            "timestamp": _dt.datetime.fromtimestamp(record.created, _dt.timezone.utc).isoformat(timespec="milliseconds"),
            "level": _NIVELES.get(record.levelname, "info"),
            "message": ocultar(mensaje),
            "logger": record.name,
        }
        for k, v in record.__dict__.items():
            if k in _STD or k.startswith("_") or v is None:
                continue
            d[k] = ocultar(v) if isinstance(v, str) else (v if isinstance(v, (int, float, bool)) else ocultar(repr(v)))
        if record.exc_info and record.exc_info[1] is not None and "stack" not in d:
            exc = record.exc_info[1]
            d["cause"] = ocultar(causa_real(exc))
            d.setdefault("hint", pista(exc))
            d["stack"] = ocultar("".join(traceback.format_exception(*record.exc_info)))
        return json.dumps(d, ensure_ascii=False, default=str)


def configuracion_logging(nivel: Optional[str] = None) -> dict:
    """Para gunicorn (logconfig_dict): mismo formato JSON también en sus mensajes."""
    nivel = (nivel or os.environ.get("LOG_LEVEL") or "INFO").upper()
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"json": {"()": "logjson.FormatoJSON"}},
        "handlers": {"stdout": {"class": "logging.StreamHandler", "stream": "ext://sys.stdout", "formatter": "json"}},
        "root": {"level": nivel, "handlers": ["stdout"]},
        "loggers": {
            "gunicorn.error": {"level": nivel, "handlers": [], "propagate": True, "qualname": "gunicorn.error"},
            "gunicorn.access": {"level": "WARNING", "handlers": [], "propagate": True, "qualname": "gunicorn.access"},
        },
    }


def configurar(nivel: Optional[str] = None) -> None:
    """Deja el registro de la raíz en stdout con formato JSON (idempotente)."""
    registrar_secretos_del_entorno()
    nivel = (nivel or os.environ.get("LOG_LEVEL") or "INFO").upper()
    raiz = logging.getLogger()
    ya = any(isinstance(h.formatter, FormatoJSON) for h in raiz.handlers)      # p. ej. gunicorn ya lo puso (logconfig_dict)
    if not ya:
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(FormatoJSON())
        raiz.addHandler(h)
    raiz.setLevel(nivel)
    for nombre in ("werkzeug", "gunicorn.error", "gunicorn.access"):
        lg = logging.getLogger(nombre)
        for hh in list(lg.handlers):
            lg.removeHandler(hh)
        lg.propagate = True
    logging.getLogger("gunicorn.access").setLevel(logging.WARNING)
    logging.captureWarnings(True)


# ── causa y pista ───────────────────────────────────────────────────────────
def causa_real(exc: BaseException) -> str:
    """Tipo y mensaje del error más profundo de la cadena (__cause__ / __context__)."""
    visto, e = set(), exc
    while True:
        sig = e.__cause__ or (None if e.__suppress_context__ else e.__context__)
        if sig is None or id(sig) in visto:
            break
        visto.add(id(e)); e = sig
    return f"{type(e).__name__}: {e}"[:600]


def clasificar_integracion(exc: BaseException) -> Dict[str, Any]:
    """Distingue clave rechazada, recurso inexistente, límite, caída del proveedor y red (boto3/botocore y similares)."""
    raiz = exc
    while raiz.__cause__ is not None:
        raiz = raiz.__cause__
    nombre = type(raiz).__name__
    resp = getattr(exc, "response", None) or getattr(raiz, "response", None) or {}
    err = resp.get("Error", {}) if isinstance(resp, dict) else {}
    codigo = str(err.get("Code", ""))
    status = (resp.get("ResponseMetadata", {}) or {}).get("HTTPStatusCode") if isinstance(resp, dict) else None
    if codigo in ("InvalidAccessKeyId", "SignatureDoesNotMatch", "AccessDenied", "InvalidToken", "Unauthorized") or status in (401, 403):
        tipo, hint = "clave_rechazada", "Backblaze rechazó la clave: revisa B2_KEY_ID y B2_APP_KEY (¿la clave tiene permiso sobre el bucket?)."
    elif codigo in ("NoSuchBucket", "NoSuchKey", "NotFound") or status == 404:
        tipo, hint = "no_existe", "No existe el bucket: revisa B2_BUCKET_NAME y B2_ENDPOINT."
    elif codigo in ("SlowDown", "TooManyRequests", "RequestLimitExceeded") or status == 429:
        tipo, hint = "limite", "Backblaze pide ir más despacio (límite de peticiones): espera unos minutos."
    elif codigo in ("InsufficientStorage", "QuotaExceeded", "AccountProblem") or status == 507:
        tipo, hint = "sin_saldo", "La cuenta de Backblaze llegó a su límite o tiene un problema de cuenta: revisa el panel de Backblaze."
    elif status and status >= 500:
        tipo, hint = "proveedor_caido", "Backblaze está fallando (error 5xx de su lado): reintenta más tarde."
    elif nombre in ("EndpointConnectionError", "ConnectTimeoutError", "ReadTimeoutError", "ConnectionError", "NewConnectionError",
                    "SSLError", "ProxyConnectionError", "gaierror", "timeout", "TimeoutError", "ConnectionRefusedError", "MaxRetryError") \
            or isinstance(raiz, (OSError, TimeoutError)):
        tipo, hint = "sin_red", "No se pudo llegar a Backblaze (sin red, DNS o tiempo agotado): revisa B2_ENDPOINT y la salida a internet del servidor."
    else:
        tipo, hint = "otro", "Revisa `cause` y `stack`."
    return {"tipo": tipo, "hint": hint, "status": status, "code": codigo or None}


def pista(exc: BaseException) -> str:
    raiz = exc
    while raiz.__cause__ is not None:
        raiz = raiz.__cause__
    if isinstance(raiz, MemoryError):
        return "Se acabó la memoria del servidor: sube menos archivos a la vez o aumenta la memoria del servicio."
    if isinstance(raiz, OSError) and getattr(raiz, "errno", None) == errno.ENOSPC:
        return "Se llenó el disco del servidor: baja JOB_TTL_SEC / MAX_JOB_MB o reinicia el servicio para liberar lo temporal."
    if isinstance(raiz, PermissionError):
        return "Sin permiso para escribir: revisa JOBS_DIR (debe ser una carpeta escribible por el usuario `app`)."
    if isinstance(raiz, FileNotFoundError):
        return "Falta un archivo o carpeta: probablemente el trabajo venció (30 min sin uso) o se reinició el servidor."
    if isinstance(raiz, (KeyError, AttributeError, TypeError, ValueError, IndexError)):
        return "Es un error del programa (no de configuración): copia la línea completa, con `requestId` y `stack`, y avisa a soporte."
    if type(raiz).__name__ in ("BadZipFile", "BadGzipFile"):
        return "Un ZIP está dañado: vuelve a bajarlo de su origen."
    return "Revisa `cause` y `stack`; si no es claro, copia la línea completa con `requestId` y avisa a soporte."


# ── registrar ───────────────────────────────────────────────────────────────
def registrar_error(log: logging.Logger, mensaje: str, exc: Optional[BaseException] = None, nivel: int = logging.ERROR, **campos: Any) -> None:
    extra: Dict[str, Any] = {k: v for k, v in campos.items() if v is not None}
    if exc is not None:
        extra.setdefault("cause", causa_real(exc))
        extra.setdefault("hint", pista(exc))
        extra["stack"] = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    log.log(nivel, mensaje, extra=extra)


def aviso_config(log: logging.Logger, mensaje: str, hint: str, **campos: Any) -> None:
    log.warning(mensaje, extra={"hint": hint, **campos})


def fallo_arranque(mensaje: str, causa: str, hint: str, log: Optional[logging.Logger] = None, **campos: Any) -> "None":
    (log or logging.getLogger("renombot")).error(f"ARRANQUE FALLIDO: {mensaje}", extra={"cause": causa, "hint": hint, **campos})
    sys.stdout.flush()
    raise SystemExit(WORKER_BOOT_ERROR)


def instalar_ganchos(log: Optional[logging.Logger] = None) -> None:
    """Errores sin capturar (hilo principal y otros hilos): se registran y el proceso termina con código distinto de 0."""
    lg = log or logging.getLogger("renombot")

    def _principal(tipo, valor, tb):
        if issubclass(tipo, (KeyboardInterrupt, SystemExit)):
            sys.__excepthook__(tipo, valor, tb)
            return
        registrar_error(lg, "Error sin capturar en el hilo principal", valor)
        sys.stdout.flush(); sys.stderr.flush()
        os._exit(1)

    def _hilo(args):
        if args.exc_type is SystemExit:
            return
        registrar_error(lg, f"Error sin capturar en el hilo «{getattr(args.thread, 'name', '?')}»", args.exc_value, hilo=getattr(args.thread, "name", None))
        sys.stdout.flush(); sys.stderr.flush()
        os._exit(1)

    sys.excepthook = _principal
    threading.excepthook = _hilo
