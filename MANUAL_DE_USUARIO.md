# RenomBot · SIS — Manual de usuario (v4.2.2)

> Este mismo manual (la parte de uso) está dentro de la app: botón **Cómo se usa** arriba a la derecha.
> Este archivo agrega las partes de instalación y mantenimiento.

---

## 1. ¿Qué es y para qué sirve?

Una página web (publicada en Railway) con dos herramientas. Tú cargas las carpetas o ZIP que bajas de la descarga masiva de facturas y te devuelve **un ZIP ordenado, con el número de factura bien puesto**.

| Herramienta | Úsala cuando… | Qué entrega |
|---|---|---|
| **RenomBot** | Tienes carpetas o ZIP de soportes y quieres que cada carpeta se llame solo con el número de factura. | ZIP con una carpeta por factura. `668505-34-7259802` → `7259802`. |
| **FURIPSBot** | Tienes los FURIPS 1 y FURIPS 2 y cada uno debe llevar su número de factura al inicio. | ZIP con los FURIPS sueltos: `7259802_FURIPS1760….txt`. |

---

## 2. IMPORTANTE al publicar esta versión

**La página ya NO pide clave:** abre directo en las herramientas. Esto es lo que pediste, pero ten en cuenta que **cualquiera que tenga el enlace de Railway puede subir archivos y usar la herramienta**. Comparte el enlace solo con quien deba usarlo.

Si más adelante quieres volver a pedir clave (no hace falta hacer nada más):

1. Entra a **railway.app** → tu proyecto → el servicio de RenomBot → pestaña **Variables**.
2. Crea la variable `APP_PASSWORD` y escribe la clave que usará el equipo.
3. Railway reinicia solo. Desde ese momento la página pide la clave y aparece el botón **Salir**. Para quitarla, borra la variable.

**Si en Railway ya habías creado `APP_PASSWORD` para la v4.0:** la página seguirá pidiendo clave hasta que **borres esa variable**.

**Backblaze:** ahora las copias de respaldo están **apagadas por defecto** (antes cada ZIP se guardaba 7 días en la nube, sin que nadie lo usara). Si ya tienes archivos viejos allí, entra a la página → panel oscuro **Backblaze B2** (columna izquierda) → pestaña **Archivos** → «Borrar copias» (solo funciona si Backblaze sigue configurado). Para volver a activar las copias, ver `.env.example` (`B2_UPLOAD=1`). Ojo: con las copias activas, **todo** archivo del bucket que empiece por `Renombrado_` o `FURIPS_` se borra solo cuando tenga más de 24 horas (también los viejos de la versión anterior).

---

## 3. Primer uso

1. Abre la dirección de la herramienta (si el administrador activó la clave, escríbela).
2. Arriba eliges **RenomBot** o **FURIPSBot**.
3. Carga tus carpetas o ZIP y pulsa **Renombrar y descargar ZIP** (sección 4).

---

## 4. Cómo se usa (es igual en las dos herramientas)

| Paso | Qué haces | Qué pasa |
|---|---|---|
| **1. Cargar** | Arrastra carpetas o ZIP a la zona punteada «Arrastra carpetas o ZIP aquí», o usa los botones **Carpetas** y **ZIP(s)**. Puedes cargar varias cosas, una tras otra. | Aparecen como etiquetas en «Elementos cargados» y en la **vista previa** de la derecha. Si te equivocas, quita una con ✕ o todo con **Limpiar todo**. |
| **2. Renombrar y descargar ZIP** | Pulsa el botón único **Renombrar y descargar ZIP**. | Sube lo cargado (en tandas, con barra de avance) y lo revisa. **Si hay avisos o errores, se detiene** y te los muestra para que los mires antes de bajar nada. Si todo está bien: si tus facturas traen guion se abre una ventana para elegir **Con guion** o **Sin guion**; si no traen, el ZIP baja directo. |
| **3. Guardar** | En la ventana elige una opción y pulsa el botón verde. | Se arma el ZIP y baja solo. Para bajarlo en la otra forma, repite la descarga con el enlace «Pulsa aquí para bajarlo otra vez» y elige distinto. |

### ¿Con guion o sin guion?

Algunas facturas llevan un guion dentro del número (por ejemplo `72-59802`). **Tú decides justo después de pulsar «Renombrar y descargar ZIP»**, en una ventana que se abre en ese momento (cada opción trae un ejemplo y te dice cuándo elegirla). La elección vale para la carpeta **y para los archivos de adentro cuyo nombre lleve ese número**.

| Opción | La factura `72-59802` queda… | Elígela cuando… |
|---|---|---|
| **Con guion** | Carpeta `72-59802` | Tu programa espera el número tal como está en la factura. |
| **Sin guion** | Carpeta `7259802` | Tu programa no acepta guiones o ya trabajas los números pegados. |

Si **ninguna** factura de la carga tiene guion, la ventana no aparece y el ZIP baja directo. Puedes cerrar la ventana con **Cancelar**, con la ✕ o con la tecla Esc: no se descarga nada.

**Cómo se saca la factura del nombre de la carpeta.** Los **dos primeros bloques** separados por guion son el código de la entidad y se descartan; lo que sigue es la factura:

| Nombre original | Con guion | Sin guion |
|---|---|---|
| `668505-34-7259802` | `7259802` | `7259802` |
| `668505-34-72-59802` | `72-59802` | `7259802` |
| `72-59802` (ya viene sola) | `72-59802` | `7259802` |

> ⚠️ **Supuesto a confirmar:** esta regla parte de que, cuando la factura trae guion, el nombre de la carpeta la trae completa (`668505-34-72-59802`). Si en tus descargas el nombre viene distinto, dímelo con un ejemplo real. Si el código de entidad tiene otra cantidad de bloques, se cambia con la variable `PREFIX_BLOCKS` (por defecto 2).

---

## 5. Qué hace cada parte de la pantalla

| Parte | Para qué es |
|---|---|
| **El robot y sus tres cuadros** (Total, OK, Avisos) | Total = carpetas de factura encontradas; OK = las que quedaron sin problema; Avisos = cosas que debes revisar. El robot muestra engranajes mientras trabaja. |
| **Cargar elementos** | La zona para arrastrar, los botones Carpetas y ZIP(s), las etiquetas de lo cargado y el botón **Renombrar y descargar ZIP**. |
| **Backblaze B2** (panel oscuro) | Solo si el administrador activó las copias en la nube. Pestaña **Resumen**: cuántas copias hay, su tamaño y a cuántas horas se borran solas. Pestaña **Archivos**: la lista de copias (la más nueva primero). «Borrar copias» pide confirmación y vacía también lo cargado en pantalla. Si no hay Backblaze, el panel lo dice y la herramienta funciona igual. |
| **Vista previa — carpetas renombradas** (derecha) | Antes de renombrar: cómo quedarían los nombres. Después: el resultado real. Los ZIP dicen «se lee al procesar» porque su contenido solo se conoce al abrirlos. |
| **Terminal** («renombot — output» / «furipsbot — output») | Lo que fue pasando, en orden. Si algo falla dice qué archivo y por qué. El botón de copiar sirve para mandarlo a soporte. |
| **Avisos en amarillo** | Cosas para mirar antes de usar el ZIP (por ejemplo, dos carpetas distintas que quedarían con el mismo número: la segunda se llama `7259802_2`). |
| **Estado** y **Backblaze** (arriba a la derecha) | «Listo» o «Trabajando…», y si las copias en la nube están activas. |
| **Botón «?»** | Abre este manual. Si el administrador activó la clave, también aparece **Salir**. |

**Lo que el programa hace solo:** quita carpetas que no sirven (Descargas, Temp, Desktop y la marca de fecha como `DescargaMasiva-202605291006`); abre ZIP dentro de ZIP (hasta 3 niveles); ignora archivos del sistema (`Thumbs.db`, `.DS_Store`, `__MACOSX`); cambia los caracteres que Windows no permite; si dos archivos quedarían con el mismo nombre, al segundo le agrega ` (2)` y avisa.

---

## 6. Dónde guarda archivos

- Lo que subes se guarda **solo en el servidor**, en una carpeta temporal, y se **borra solo** a los **30 minutos** sin usar la pantalla (o al pulsar **Limpiar todo**). Si el servidor se reinicia, también se borra.
- No se guarda nada en tu computador salvo el ZIP que tú descargas.
- La preferencia «con guion / sin guion» se recuerda en tu navegador (no en el servidor).

---

## 7. Problemas frecuentes

| Qué pasa | Qué hacer |
|---|---|
| Pide la clave | El administrador activó la clave (variable `APP_PASSWORD`). Pídesela. Si ya no la quieren, se borra esa variable en Railway. |
| «Tu trabajo ya no está en el servidor» | Pasaron más de 30 minutos sin usarlo, o el servidor se reinició. Pulsa **Renombrar y descargar ZIP** otra vez (lo cargado sigue en tu pantalla). |
| «Demasiados intentos con clave equivocada» | Espera 5 minutos. |
| Un archivo «se omitió» por grande | Límite: 500 MB por archivo. Súbelo por aparte o pártelo. |
| «Esta carga es demasiado grande» | Límite: 1500 MB por trabajo. Descarga el ZIP, pulsa **Limpiar todo** y carga el siguiente lote. |
| Un ZIP «está dañado» o «tiene contraseña» | Bájalo de nuevo; si tiene contraseña, ábrelo en tu computador y súbelo como carpeta. |
| FURIPSBot: «No se encontró ningún FURIPS» | Los archivos deben llamarse `FURIPS1…` o `FURIPS2…` y estar dentro de una carpeta por factura (o dentro de un ZIP con el nombre de la factura). |
| «El servidor no respondió» | Puede estar reiniciándose o despertando. Espera un minuto y vuelve a pulsar **Renombrar y descargar ZIP**. |
| La pantalla se detiene y muestra avisos | Es a propósito: revisa los avisos (carpetas repetidas, archivos omitidos…) y, si estás de acuerdo, corrige lo cargado. |
| Una pantalla de error con «Referencia» | Anota la referencia y mándasela al administrador: con ella se encuentra la causa exacta en el log (ver `docs/railway.md`). |
| Se ven mal íconos o letras | Recarga con Ctrl + F5. |

---

## 8. Seguridad y privacidad

- **Sin clave por defecto:** cualquiera con el enlace puede usar la página. La clave es opcional (`APP_PASSWORD`, ver sección 2); si se activa, tras 5 claves malas seguidas se bloquea 5 minutos.
- Los archivos (que pueden contener datos de pacientes) viven solo en el servidor mientras trabajas y se borran solos. Las copias en Backblaze están apagadas por defecto y, si las activas, se borran solas a las 24 h.
- La página usa HTTPS (Railway), cookies protegidas y cabeceras de seguridad.
- No dejes la pantalla abierta en un computador compartido.

---

## 9. Para quien modifique el código

**Publicar (Railway lo despliega solo al detectar cambios en `main`):**

```bash
git add -A
git commit -m "RenomBot v4.2.2: se quita el aviso de abandonar la página al descargar"
git push origin main
```

Este proyecto **no usa «releases» de GitHub**: basta con `git push`.

**Probar en tu computador:**

```bash
python -m venv .venv && .venv\Scripts\activate        # en Mac/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q tests                             # 75 pruebas automáticas
set COOKIE_SECURE=0 & python app.py                   # abre http://localhost:5000 (sin clave)
```

**Dónde está cada cosa:**

| Archivo | Qué contiene | Cuándo lo tocas |
|---|---|---|
| `naming.py` | **Todas las reglas de nombres** (número de factura, con/sin guion, carpetas basura). | Cambiar cómo se nombra algo. |
| `engine.py` | Leer carpetas y ZIP, guardarlos en disco, calcular el plan de nombres, armar el ZIP. | Soportar otra estructura de ZIP. |
| `app.py` | Rutas web, clave de acceso opcional, trabajos, limpieza automática, Backblaze opcional, revisión de la configuración al arrancar. | Agregar una pantalla o endpoint. |
| `logjson.py`, `gunicorn.conf.py`, `wsgi.py` | El log en JSON para Railway, la ocultación de claves y los fallos de arranque (salida con código 3). | Casi nunca. |
| `docs/railway.md` | **Cómo leer el log de Railway**: campos, filtros y tabla «mensaje → qué hacer». | Cuando algo falle en Railway. |
| `templates/index.html` | La pantalla (un solo molde sirve para las dos herramientas). | Cambiar textos o botones. |
| `templates/_ayuda.html` | El manual que se ve dentro de la app. | **Actualizarlo cuando cambie algo de uso** (y este archivo también). |
| `static/app.js`, `static/style.css` | Comportamiento y estilo de la pantalla (paleta en `:root` al inicio del CSS). | Cambiar colores o la ventana de elección. |
| `static/img/` y `static/SIS-top.png` | Fondos de olas, robot y logo de SIS. | Cambiar el logo (reemplaza `SIS-top.png`, con fondo transparente). |
| `tests/` | Pruebas automáticas. | Agregar una prueba por cada error que se arregle. |

**Para una tercera herramienta:** agrega un `kind` en `engine.make_plan` (cómo se nombran los archivos), un `panel('x', 'kind')` en `index.html` y un `makeBot('x', 'kind')` en `app.js`.

**Notas técnicas:**
- Se usa **1 worker de gunicorn** a propósito: los trabajos viven en memoria/disco de ese proceso. Si algún día se necesitan más, hay que mover el estado a una base (por ejemplo Neon) antes.
- Variables de entorno: ver `.env.example`.
- Se quitaron `Procfile` y `nixpacks.toml` (Railway usa el `Dockerfile`, indicado en `railway.json`) y los endpoints sin uso (`/b2-presign`, `/b2-delete`, `/b2-status/by-bot`).
- Íconos y tipografía van incluidos en `static/vendor/` (ya no dependen de internet).

---

## 10. Novedades

### v4.2.2
- **Sin aviso de «¿Salir del sitio?»:** al pulsar «Renombrar y descargar ZIP» el ZIP se descarga directo, sin ventana extra del navegador. Antes ese aviso salía porque la página se protegía de cerrarse por accidente mientras trabajaba; esa protección se quitó.

### v4.2.1
- **Ajustes tras revisar el log real de Railway:** los sondeos de Backblaze (que la pantalla repite cada ~20 s) ya no llenan el log (salen solo con `LOG_LEVEL=DEBUG`).
- **Pestaña vieja:** si alguien tenía la página abierta de una versión anterior, ahora ve «Esta pantalla quedó desactualizada… recarga con Ctrl + F5» en vez de un error confuso, y el log lo marca con una pista.

### v4.2.0
- **Pantalla igual al modelo:** barra superior con olas y logo de SIS, robot con engranajes y contadores Total / OK / Avisos, tarjeta «Cargar elementos», panel oscuro de Backblaze B2, vista previa de carpetas renombradas y terminal oscura. Colores del Dashboard de Radicación y del logo de SIS.
- **Un solo botón:** «Renombrar y descargar ZIP» reemplaza «Revisar y preparar» + «Descargar ZIP». Si hay avisos o errores, se detiene antes de descargar.
- **Panel Backblaze B2** con resumen, lista de copias y borrado con confirmación (nuevo endpoint `/b2-files`). La antigua caja de «Administración» abajo desapareció.
- Botón redondo **«?»** para abrir el manual dentro de la app.
- **Log listo para Railway:** una línea JSON por evento, errores con causa real y referencia, secretos ocultos, fallos de arranque que se detienen con código 3 y avisos de configuración. Guía en `docs/railway.md`.
- 73 pruebas automáticas (incluye fallos reales de arranque y de Backblaze).

### v4.1.0
- **Nuevo estilo** con la paleta del Dashboard de Radicación: barra superior con olas, robot con contadores, tarjetas con borde verde, registro tipo terminal y el logo de SIS grande abajo a la derecha.
- **Ventana «¿Cómo quieres guardar el número de factura?»**: reemplaza la tarjeta que estaba dentro de la página. Se abre al pulsar «Descargar ZIP», con un ejemplo y una frase de cuándo elegir cada opción.
- **Sin clave de acceso:** la página abre directo. La clave pasa a ser opcional (variable `APP_PASSWORD`).
- FURIPSBot ya no usa otro color: se ve igual que RenomBot.
- Logo de SIS actualizado (sin fondo, se ve bien sobre cualquier color).
- 47 pruebas automáticas.

### v4.0.0

**Seguridad**
- Clave de acceso (en la v4.1 pasó a ser opcional).
- Backblaze apagado por defecto y con borrado automático; el botón de borrar pide confirmación y vive en «Copias de respaldo en la nube».
- Archivos temporales en disco (no en memoria) con borrado automático; servidor sin permisos de administrador; versiones de librerías fijas.

**Arreglos**
- Facturas distintas con el mismo número ya no se mezclan: se separan (`7259802`, `7259802_2`) y se avisa.
- Carpetas con más de ~500 archivos ya no fallan (subida por tandas).
- El botón de descarga ya no falla la segunda vez; se puede descargar las veces que haga falta.
- Facturas de 8 o más cifras ya no se descartan como si fueran fechas.
- Archivos muy comprimibles (por ejemplo XML grandes) ya no se omiten en silencio.
- Una factura con guion en el número (`72-59802`) ya no se reduce a `59802`.
- FURIPSBot: acepta varias carpetas a la vez, ZIP con archivos sueltos y ZIP dentro de ZIP; ya no muestra «0 facturas» con ZIP; el nombre de factura se acorta igual que en RenomBot.
- La vista previa usa las mismas reglas que el resultado real (antes mostraba un nombre falso para los ZIP).
- Memoria: con 400 MB de archivos el servidor usó unos 86 MB (antes necesitaba más de 1 GB).

**Nuevo**
- Elegir **con guion / sin guion** al descargar (carpetas y nombres de archivo).
- Pantalla en pasos (Cargar → Revisar → Descargar), resultado antes de descargar y avisos claros.
- Manual dentro de la app.
- Pruebas automáticas que corren en GitHub en cada cambio.

**Pendiente / no probado**
- No se probó contra un Backblaze real (la parte opcional de copias): el código usa la librería oficial, pero conviene probarlo una vez si lo activas.
- No se probó en Railway ni se construyó el contenedor (`Dockerfile`) en este entorno: sí se probó el mismo servidor (gunicorn) con Chrome, y que las versiones fijas de `requirements.txt` se instalen limpias. Si Railway marca error al construir, mándame el mensaje.
