"""Punto de entrada para gunicorn:  gunicorn wsgi:app -c gunicorn.conf.py

Prepara la app (comprueba la configuración ANTES de tocar nada) y convierte cualquier fallo de arranque en
salida con código 3 (WORKER_BOOT_ERROR): así gunicorn también se detiene y Railway reinicia o marca el despliegue como fallido,
en lugar de reiniciar el worker en bucle."""
import logging
import sys

try:
    from app import app, arrancar
    arrancar()
except SystemExit:
    sys.exit(3)
except Exception as exc:  # noqa: BLE001
    import logjson
    logjson.registrar_error(logging.getLogger("renombot"), "ARRANQUE FALLIDO: error inesperado al iniciar", exc,
                            hint="Mira `cause` y `stack`: casi siempre es una variable de entorno mal escrita o un archivo que falta.")
    sys.stdout.flush()
    sys.exit(3)

__all__ = ["app"]
