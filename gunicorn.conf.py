"""Configuración de gunicorn para Railway.

· Todo el registro sale en JSON (una línea por evento) con el mismo formato que la app.
· El «access log» de gunicorn se apaga: la app ya escribe una línea por petición (con requestId).
· Si PORT está mal escrito o el puerto está ocupado, el arranque falla DICIENDO por qué y termina con código 3.
IMPORTANTE: 1 solo worker (los trabajos viven en este proceso; ver MANUAL_DE_USUARIO.md).
"""
import os
import socket

import logjson

_crudo = os.environ.get("PORT", "8080").strip()
try:
    _puerto = int(_crudo)
    if not 1 <= _puerto <= 65535:
        raise ValueError("fuera de rango")
except ValueError:
    _puerto = None

bind = f"0.0.0.0:{_puerto or 8080}"
workers = 1
threads = 8
worker_class = "gthread"
timeout = 300
graceful_timeout = 30
keepalive = 75
accesslog = None
errorlog = "-"
loglevel = os.environ.get("LOG_LEVEL", "info").lower()
logconfig_dict = logjson.configuracion_logging()


def on_starting(server):
    """Antes de arrancar: puerto válido y libre. Si no, log claro y salida con código 3."""
    import logging
    log = logging.getLogger("renombot")
    if _puerto is None:
        logjson.fallo_arranque("la variable PORT no es un puerto válido", f"PORT={_crudo!r}",
                               "Railway pone PORT solo: borra la variable PORT que se creó a mano en Railway → Variables.", log=log, variable="PORT")
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", _puerto))
    except OSError as exc:
        logjson.fallo_arranque(f"el puerto {_puerto} ya está ocupado", logjson.causa_real(exc),
                               "Hay otro proceso usando ese puerto: reinicia el servicio en Railway o cambia PORT.", log=log, variable="PORT")
    finally:
        s.close()
