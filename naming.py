"""
RenomBot · SIS — Reglas de nombres (v4.0)
=========================================
Aquí vive TODA la lógica de «cómo se llama cada carpeta y cada archivo».
No usa Flask ni disco: son funciones simples, fáciles de probar.

Regla del número de factura
---------------------------
Las carpetas de la descarga masiva se llaman así:

    668505-34-7259802        →  factura 7259802
    668505-34-72-59802       →  factura 72-59802   (la factura trae su propio guion)
    72-59802                 →  factura 72-59802   (ya viene limpia)

Los primeros PREFIX_BLOCKS bloques (por defecto 2) son el código de la
entidad y se descartan. Lo que sigue es el número de factura.

El usuario elige al descargar:
    «con guion» → 72-59802
    «sin guion» → 7259802
"""
from __future__ import annotations

import os
import re
import unicodedata
from typing import List, Tuple

PREFIX_BLOCKS = int(os.environ.get("PREFIX_BLOCKS", "2"))
MAX_SEGMENT_LEN = 120

MODE_CON = "con"
MODE_SIN = "sin"
VALID_MODES = (MODE_CON, MODE_SIN)

# ─── Limpieza de nombres ──────────────────────────────────────────────────────
_WIN_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WIN_RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$", re.IGNORECASE)

_JUNK_NAMES = frozenset({"downloads", "descargas", "temp", "tmp", "desktop", "documents"})
# Marca de fecha y hora de la descarga masiva: 202605291006 (12 cifras) o con segundos (14).
# Antes se descartaba cualquier número de 8+ cifras y se perdían facturas largas.
_TIMESTAMP_RE = re.compile(r"^20\d{10}(\d{2})?$")

_SYSTEM_FILES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})


def safe_segment(p: str) -> str:
    """Limpia UN nombre de carpeta o archivo para que Windows lo acepte."""
    p = unicodedata.normalize("NFC", p).strip()
    p = _WIN_ILLEGAL.sub("_", p)
    p = p.rstrip(". ")
    if _WIN_RESERVED.match(p):
        p = "_" + p
    if len(p) > MAX_SEGMENT_LEN:
        base, dot, ext = p.rpartition(".")
        if dot and 0 < len(ext) <= 10:
            p = base[: MAX_SEGMENT_LEN - len(ext) - 1] + "." + ext
        else:
            p = p[:MAX_SEGMENT_LEN]
    return p


def safe_path(path: str) -> str:
    """Limpia una ruta completa: separadores, '..' y cada nombre."""
    parts: List[str] = []
    for p in path.replace("\\", "/").split("/"):
        p = safe_segment(p)
        if not p or p in (".", ".."):
            continue
        parts.append(p)
    return "/".join(parts)


def is_junk_segment(s: str) -> bool:
    """Carpetas que no aportan nada (descargas, fechas de la descarga masiva...)."""
    if not s or s in (".", ".."):
        return True
    low = s.lower()
    if low.startswith("descargamasiva-"):
        return True
    if _TIMESTAMP_RE.match(s):
        return True
    return low in _JUNK_NAMES


def is_system_file(path: str) -> bool:
    """Archivos que crea el sistema (Mac/Windows) y que nadie quiere en el ZIP."""
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    if not parts:
        return True
    if any(p.lower() == "__macosx" for p in parts):
        return True
    name = parts[-1]
    return name.lower() in _SYSTEM_FILES or name.startswith("~$") or name.startswith("._")


# ─── Número de factura ────────────────────────────────────────────────────────
_INVOICE_RE = re.compile(r"^[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+$")
_DUP_SUFFIX_RE = re.compile(r"\s*\(\d+\)$")   # "7259802 (1)" que agrega el navegador


def _looks_like_invoice(seg: str) -> bool:
    return bool(_INVOICE_RE.match(seg)) and any(c.isdigit() for c in seg)


def invoice_forms(seg: str) -> Tuple[str, str]:
    """
    Devuelve (con_guion, sin_guion) para el nombre de una carpeta.
    Si el nombre no parece de factura se devuelve igual en ambos.
    """
    base = _DUP_SUFFIX_RE.sub("", seg)
    if not _looks_like_invoice(base):
        return seg, seg
    blocks = base.split("-")
    if len(blocks) > PREFIX_BLOCKS:
        blocks = blocks[PREFIX_BLOCKS:]
    return "-".join(blocks), "".join(blocks)


def pick(forms: Tuple[str, str], mode: str) -> str:
    return forms[1] if mode == MODE_SIN else forms[0]


def adapt_filename(name: str, forms: Tuple[str, str], mode: str) -> str:
    """
    Si el NOMBRE DE UN ARCHIVO lleva el número de factura, lo deja escrito
    como eligió el usuario. Solo actúa si la factura tiene guion (si no, con
    y sin guion son iguales y no hay nada que cambiar).
    """
    con, sin = forms
    if con == sin:
        return name
    src, dst = (con, sin) if mode == MODE_SIN else (sin, con)
    pattern = r"(?<![0-9A-Za-z])" + re.escape(src) + r"(?![0-9A-Za-z])"
    return re.sub(pattern, dst, name)


def folder_forms(seg: str) -> Tuple[str, str]:
    """Alias claro para carpetas intermedias."""
    return invoice_forms(seg)


# ─── Rutas dentro de un ZIP ───────────────────────────────────────────────────
def zip_entry_parts(raw_path: str, zip_stem: str) -> List[str]:
    """
    Rutas de un ZIP «normal»:
      A) archivo suelto           a.pdf               → <nombre_del_zip>/a.pdf
      B) carpeta/archivo          7259802/a.pdf       → 7259802/a.pdf
      C) raíz/carpeta/archivo     3208/7259802/a.pdf  → 7259802/a.pdf
    (el caso D, ZIP dentro de ZIP, lo resuelve engine.py)
    """
    parts = [p for p in raw_path.split("/") if p]
    if not parts:
        return []
    if len(parts) == 1:
        final = [zip_stem, parts[0]]
    elif len(parts) == 2:
        final = parts
    else:
        final = parts[1:]
    middle = [p for p in final[:-1] if not is_junk_segment(p)]
    return middle + [final[-1]]


def folder_upload_parts(path_norm: str) -> List[str]:
    """Rutas de una carpeta subida desde el navegador: se quitan las carpetas basura."""
    parts = [p for p in path_norm.split("/") if p]
    if not parts:
        return []
    dirs = [p for p in parts[:-1] if not is_junk_segment(p)]
    return dirs + [parts[-1]]


# ─── Nombres repetidos ────────────────────────────────────────────────────────
def with_suffix_unique(name: str, used: set, sep: str = "_") -> str:
    """name → name_2, name_3 ... hasta que no exista en 'used'."""
    if name not in used:
        return name
    c = 2
    while f"{name}{sep}{c}" in used:
        c += 1
    return f"{name}{sep}{c}"


def file_unique(name: str, used: set) -> str:
    """doc.pdf → doc (2).pdf si ya existe."""
    if name not in used:
        return name
    base, dot, ext = name.rpartition(".")
    if not dot or not base:
        base, ext = name, ""
    else:
        ext = "." + ext
    c = 2
    while f"{base} ({c}){ext}" in used:
        c += 1
    return f"{base} ({c}){ext}"
