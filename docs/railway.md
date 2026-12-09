# RenomBot · SIS en Railway — Cómo leer el log

Cada cosa que pasa en el servidor sale como **una línea JSON** en Railway → tu servicio → pestaña **Deployments → View logs**
(también lo que escribe gunicorn). Railway pinta de color según `level` y deja buscar por cualquier campo.

## Campos de cada línea

| Campo | Qué es |
|---|---|
| `timestamp` | Fecha y hora (UTC). |
| `level` | `info` (todo bien), `warn` (aviso o error del usuario, p. ej. 4xx) o `error` (falló algo). |
| `message` | Qué pasó, en español. |
| `method`, `path`, `status`, `ms` | La petición: método, ruta (sin datos después del «?»), código de respuesta y milisegundos. |
| `requestId` | **Referencia** de la petición. Es la misma que ve la persona en pantalla («Referencia») y en la cabecera `X-Request-Id`. |
| `user` | `sin-clave` (la app no tiene clave), `sesion` (entró con clave) o `anonimo`. |
| `cause` | La causa real del error (tipo y mensaje). |
| `hint` | Qué revisar. |
| `stack` | Recorrido técnico del error (solo en errores). |
| `integration`, `operacion`, `tipo`, `code`, `http_proveedor` | Cuando falla Backblaze: cuál servicio, qué se intentaba, y de qué tipo fue el fallo. |

Nunca aparecen claves, contraseñas ni textos de formularios: se tapan con `***` antes de escribir.

## Cómo filtrar en Railway

| Quieres ver | Escribe en el buscador de logs |
|---|---|
| Solo errores | `@level:error` |
| Errores y avisos | `@level:error OR @level:warn` |
| Todo lo de una referencia que te pasó alguien | `@requestId:ref-abc123` |
| Solo problemas con Backblaze | `@integration:backblaze` |
| Fallos de arranque | `ARRANQUE FALLIDO` |

## Mensaje → causa → qué hacer

| Mensaje en el log | Causa probable | Qué hacer |
|---|---|---|
| `ARRANQUE FALLIDO: la variable XXX tiene un valor no válido` | Una variable numérica tiene letras o está vacía (por ejemplo `MAX_JOB_MB=abc`). | Railway → Variables: corrige `XXX` o bórrala. |
| `ARRANQUE FALLIDO: la variable PORT no es un puerto válido` | Alguien creó `PORT` a mano con un valor raro. | Borra la variable `PORT`; Railway la pone sola. |
| `ARRANQUE FALLIDO: el puerto N ya está ocupado` | Otro proceso usa ese puerto. | Reinicia el servicio. |
| `ARRANQUE FALLIDO: no se puede escribir en la carpeta de trabajo` | `JOBS_DIR` apunta a un lugar sin permiso. | Corrige `JOBS_DIR` (ej.: `/tmp/renombot_jobs`) o bórrala. |
| `Error sin capturar` | Fallo inesperado en el programa; el servicio se reinicia solo. | Copia `cause` y `stack` y envíalos a soporte. |
| `Error 5xx no controlado` | Falla inesperada al atender una petición. | Busca el `requestId` y mira `cause` y `stack`. |
| `Backblaze falló al …` con `tipo: clave_rechazada` | `B2_KEY_ID` o `B2_APP_KEY` mal escritas, vencidas o sin permiso sobre el bucket. | Crea una clave nueva en Backblaze y actualiza las variables. |
| … `tipo: no_existe` | El bucket o el endpoint no existen. | Revisa `B2_BUCKET_NAME` y `B2_ENDPOINT`. |
| … `tipo: limite` | Backblaze limitó las peticiones. | Espera unos minutos. |
| … `tipo: sin_saldo` | La cuenta de Backblaze llegó a su tope o está sin pago. | Revisa la cuenta en Backblaze. |
| … `tipo: proveedor_caido` | Backblaze tiene una caída (error 5xx de ellos). | Espera; la app sigue funcionando sin copias. |
| … `tipo: sin_red` | No hay conexión con Backblaze (red, DNS o tiempo agotado). | Revisa `B2_ENDPOINT`; si está bien, espera y reintenta. |
| `warn`: `POST /run → 404`, `GET /stream/… → 404`, `POST /job/reset → 404` | Alguien tiene abierta una pestaña con una versión **vieja** de la página (esas rutas eran de versiones anteriores). | Pídele recargar con Ctrl + F5. No es un fallo del servidor. |
| `warn`: `Backblaze está a medias` | Faltan algunas de las 3 variables B2. | Agrega las que faltan o borra las otras. |
| `warn`: `Sin clave de acceso` | No hay `APP_PASSWORD`: cualquiera con el enlace entra. | Crea `APP_PASSWORD` si no debe ser público. |
| `warn`: `No hay SECRET_KEY` | Las sesiones se firman con una clave derivada de `APP_PASSWORD`. | Opcional: crea `SECRET_KEY` larga y al azar. |

Los avisos (`warn`) **no** impiden usar la herramienta.

## Códigos de salida

| Código | Significa |
|---|---|
| `3` | Falló el arranque por configuración (variable mala, puerto, carpeta). El log dice cuál. Railway lo marca como despliegue fallido. |
| `1` | Error inesperado sin capturar; Railway reinicia el servicio. |

## Variables del log

| Variable | Para qué | Valor normal |
|---|---|---|
| `LOG_LEVEL` | `DEBUG` agrega también los sondeos (`/state`, `/health`, archivos fijos); `WARNING` deja solo avisos y errores. | `INFO` |

Para probar en tu computador: `python -m pytest -q tests/test_logs.py` provoca fallos reales de arranque, de petición y de Backblaze.
