"""
RenomBot · SIS — Motor de procesado (v4.0)
==========================================
Idea general (para quien mantenga el código):

1. SUBIR  → cada tanda de archivos se guarda en DISCO (no en memoria) dentro
            de la carpeta temporal del trabajo. Los ZIP se abren en el acto y
            lo que traen también va a disco. Ver `ingest_upload`.
2. PLANEAR → con la lista de archivos guardados se calcula cómo quedaría cada
            nombre, «con guion» o «sin guion». Ver `make_plan`. No toca disco.
3. ARMAR  → al descargar, se arma el ZIP final leyendo del disco. Ver `build_zip`.
            Como lo guardado no cambia, se puede descargar las veces que haga
            falta y en los dos formatos.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import zipfile
import zlib
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import BinaryIO, Callable, Dict, List, Optional, Tuple

from naming import (
    MODE_SIN,
    adapt_filename,
    file_unique,
    folder_upload_parts,
    invoice_forms,
    is_system_file,
    pick,
    safe_path,
    safe_segment,
    with_suffix_unique,
    zip_entry_parts,
)

LogFn = Callable[[str, str], None]
_CHUNK = 1024 * 1024


# ─── Errores y límites ────────────────────────────────────────────────────────
class FileTooBig(Exception):
    """Un archivo individual supera el límite: se salta y se avisa."""


class JobTooBig(Exception):
    """El lote completo supera el límite: se detiene la subida."""


@dataclass
class Limits:
    max_file_bytes: int = 500 * 1024 * 1024
    max_job_bytes: int = 1500 * 1024 * 1024
    max_entries: int = 20000
    max_zip_depth: int = 3


@dataclass
class Entry:
    seq: int
    path: str       # ruta ya limpia, ej. «668505-34-7259802/doc.pdf»
    size: int


# ─── Almacén en disco ─────────────────────────────────────────────────────────
class Stage:
    """Carpeta temporal de UN trabajo. Todo lo subido vive aquí hasta que expira."""

    def __init__(self, root: str, limits: Limits):
        self.root = root
        self.in_dir = os.path.join(root, "in")
        self.out_dir = os.path.join(root, "out")
        os.makedirs(self.in_dir, exist_ok=True)
        os.makedirs(self.out_dir, exist_ok=True)
        self.limits = limits
        self.entries: List[Entry] = []
        self.total_bytes = 0
        self._seq = 0
        self._lock = threading.Lock()

    def file_path(self, e: Entry) -> str:
        return os.path.join(self.in_dir, f"{e.seq}.bin")

    def add(self, path: str, src: BinaryIO) -> Entry:
        """Copia 'src' a disco contando los bytes REALES (no los que diga el ZIP)."""
        with self._lock:
            if len(self.entries) >= self.limits.max_entries:
                raise JobTooBig(f"más de {self.limits.max_entries} archivos en total")
            self._seq += 1
            seq = self._seq
        dest = os.path.join(self.in_dir, f"{seq}.bin")
        size = 0
        try:
            with open(dest, "wb") as out:
                while True:
                    chunk = src.read(_CHUNK)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > self.limits.max_file_bytes:
                        raise FileTooBig(f"supera {self.limits.max_file_bytes // 1024 // 1024} MB")
                    with self._lock:
                        if self.total_bytes + size > self.limits.max_job_bytes:
                            raise JobTooBig(
                                f"supera {self.limits.max_job_bytes // 1024 // 1024} MB en total"
                            )
                    out.write(chunk)
        except BaseException:
            try:
                os.remove(dest)
            except OSError:
                pass
            raise
        entry = Entry(seq=seq, path=path, size=size)
        with self._lock:
            self.entries.append(entry)
            self.total_bytes += size
        return entry

    def reset(self) -> None:
        """Borra todo lo subido y los ZIP generados (empezar de cero)."""
        with self._lock:
            self.entries = []
            self.total_bytes = 0
        for d in (self.in_dir, self.out_dir):
            shutil.rmtree(d, ignore_errors=True)
            os.makedirs(d, exist_ok=True)

    def destroy(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


# ─── Subida: lectura de carpetas y ZIP ────────────────────────────────────────
def _copy_capped(src: BinaryIO, dst: BinaryIO, cap: int) -> None:
    n = 0
    while True:
        chunk = src.read(_CHUNK)
        if not chunk:
            return
        n += len(chunk)
        if n > cap:
            raise FileTooBig(f"supera {cap // 1024 // 1024} MB")
        dst.write(chunk)


def ingest_upload(
    stage: Stage, stream: BinaryIO, fs_name: str, path_raw: str, log: LogFn
) -> Tuple[int, int]:
    """
    Guarda UN archivo subido (suelto o dentro de una carpeta) y, si es ZIP,
    lo abre. Devuelve (archivos_guardados, archivos_de_sistema_omitidos).
    """
    fs_name = (fs_name or "").strip().strip('"').strip()
    path_norm = safe_path(path_raw[:4096] if path_raw else fs_name)
    parts = [p for p in path_norm.split("/") if p]
    last_seg = parts[-1] if parts else fs_name

    if fs_name.lower().endswith(".zip") or last_seg.lower().endswith(".zip"):
        zip_name = safe_segment(fs_name if fs_name.lower().endswith(".zip") else last_seg)
        return _ingest_zip(stage, stream, zip_name, log, depth=0, forced_folder=None)

    if is_system_file(path_norm):
        return 0, 1
    clean = folder_upload_parts(path_norm)
    if not clean:
        return 0, 0
    try:
        stage.add("/".join(clean), stream)
        return 1, 0
    except FileTooBig as exc:
        log(f"  ⚠ «{clean[-1][:60]}» se omitió: {exc}", "warn")
        return 0, 0


def _ingest_zip(
    stage: Stage,
    stream: BinaryIO,
    zip_name: str,
    log: LogFn,
    depth: int,
    forced_folder: Optional[str],
) -> Tuple[int, int]:
    """
    Abre un ZIP y guarda su contenido.
      · ZIP normal  → casos A, B y C (ver naming.zip_entry_parts)
      · ZIP dentro de un ZIP (caso D) → todo va a la carpeta con el nombre del ZIP interno
    """
    zip_stem = zip_name[:-4] if zip_name.lower().endswith(".zip") else zip_name
    added = skipped = 0

    try:
        zf = zipfile.ZipFile(stream)
    except zipfile.BadZipFile:
        log(f"  ✗ «{zip_name}»: el ZIP está dañado o no es un ZIP", "error")
        return 0, 0

    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if not infos:
            log(f"  ⚠ «{zip_name}»: el ZIP está vacío", "warn")
            return 0, 0

        for info in infos:
            raw = safe_path(info.filename)
            if not raw or is_system_file(raw):
                skipped += 1
                continue
            name = raw.split("/")[-1]

            if info.flag_bits & 0x1:
                log(f"  ⚠ «{name[:60]}» tiene contraseña y no se puede abrir", "warn")
                continue

            # Caso D: ZIP dentro de ZIP
            if name.lower().endswith(".zip"):
                if depth >= stage.limits.max_zip_depth:
                    log(f"  ⚠ «{name[:60]}»: demasiados ZIP uno dentro de otro, se omitió", "warn")
                    continue
                try:
                    with tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024) as tmp:
                        with zf.open(info) as src:
                            _copy_capped(src, tmp, stage.limits.max_file_bytes)
                        tmp.seek(0)
                        a, s = _ingest_zip(stage, tmp, name, log, depth + 1, name[:-4])
                    added += a
                    skipped += s
                except FileTooBig as exc:
                    log(f"  ⚠ ZIP interno «{name[:60]}» se omitió: {exc}", "warn")
                except (zipfile.BadZipFile, zlib.error, RuntimeError, OSError) as exc:
                    log(f"  ✗ ZIP interno «{name[:60]}»: {exc}", "error")
                continue

            # Casos A / B / C
            if forced_folder is not None:
                path = f"{forced_folder}/{name}"
            else:
                parts = zip_entry_parts(raw, zip_stem)
                if not parts:
                    continue
                path = "/".join(parts)

            try:
                with zf.open(info) as src:
                    stage.add(path, src)
                added += 1
            except FileTooBig as exc:
                log(f"  ⚠ «{name[:60]}» se omitió: {exc}", "warn")
            except (zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError, OSError) as exc:
                log(f"  ✗ «{name[:60]}» no se pudo leer: {exc}", "error")

    log(f"  ZIP «{zip_name}» → {added} archivo(s)", "ok")
    return added, skipped


# ─── Plan de nombres ──────────────────────────────────────────────────────────
@dataclass
class Plan:
    mode: str
    kind: str
    items: List[Tuple[Entry, str]] = field(default_factory=list)   # (archivo guardado, nombre dentro del ZIP)
    rows: List[dict] = field(default_factory=list)                  # una fila por carpeta de origen
    warnings: List[str] = field(default_factory=list)
    ignored: int = 0


def _deepest_forms(segs_forms: List[Tuple[str, str]]) -> Tuple[str, str]:
    for f in reversed(segs_forms):
        if f[0] != f[1]:
            return f
    return ("", "")


def make_plan(entries: List[Entry], kind: str, mode: str) -> Plan:
    """Calcula el nombre final de cada archivo para 'mode' = 'con' o 'sin' guion."""
    return _plan_furips(entries, mode) if kind == "furips" else _plan_renom(entries, mode)


def _plan_renom(entries: List[Entry], mode: str) -> Plan:
    plan = Plan(mode=mode, kind="renom")
    groups: "OrderedDict[Tuple[str, ...], List[Entry]]" = OrderedDict()
    for e in sorted(entries, key=lambda x: x.path):
        parts = e.path.split("/")
        groups.setdefault(tuple(parts[:-1]), []).append(e)

    used_dirs: Dict[str, Tuple[str, ...]] = {}
    used_files: set = set()
    loose = 0

    for key, ents in groups.items():
        forms = [invoice_forms(s) for s in key]
        segs = [pick(f, mode) for f in forms]
        dup_renamed = False
        if segs:
            final = "/".join(segs)
            if final in used_dirs and used_dirs[final] != key:
                c = 2
                while "/".join(segs[:-1] + [f"{segs[-1]}_{c}"]) in used_dirs:
                    c += 1
                new_leaf = f"{segs[-1]}_{c}"
                plan.warnings.append(
                    f"Dos carpetas distintas quedarían con el mismo nombre «{segs[-1]}»; "
                    f"«{key[-1]}» se llamará «{new_leaf}». Revísala."
                )
                segs = segs[:-1] + [new_leaf]
                final = "/".join(segs)
                dup_renamed = True
            used_dirs[final] = key
        else:
            final = ""

        inv_forms = _deepest_forms(forms)
        for e in ents:
            fname = e.path.split("/")[-1]
            fname = adapt_filename(fname, inv_forms, mode) if inv_forms[0] else fname
            arc = f"{final}/{fname}" if final else fname
            unique = file_unique(arc, used_files)
            if unique != arc:
                plan.warnings.append(f"Archivo repetido en «{final or 'raíz'}»: se guardó como «{unique.split('/')[-1]}».")
            used_files.add(unique)
            plan.items.append((e, unique))
            if not final:
                loose += 1

        plan.rows.append({
            "key": "/".join(key) if key else "",
            "origen": key[-1] if key else "(archivos sueltos)",
            "final": segs[-1] if segs else "",
            "archivos": len(ents),
            "repetida": dup_renamed,
        })

    if loose:
        plan.warnings.append(f"{loose} archivo(s) no venían dentro de ninguna carpeta y quedan sueltos en el ZIP.")
    return plan


def _plan_furips(entries: List[Entry], mode: str) -> Plan:
    plan = Plan(mode=mode, kind="furips")
    used: set = set()
    rows: "OrderedDict[Tuple[str, ...], dict]" = OrderedDict()
    no_folder = 0

    for e in sorted(entries, key=lambda x: x.path):
        parts = e.path.split("/")
        if len(parts) < 2:
            no_folder += 1
            plan.ignored += 1
            continue
        fname, parent = parts[-1], parts[-2]
        key = tuple(parts[:-1])
        row = rows.setdefault(key, {
            "key": "/".join(key), "origen": parent, "final": "", "archivos": 0, "repetida": False,
        })
        if not fname.upper().startswith(("FURIPS1", "FURIPS2")):
            plan.ignored += 1
            continue

        forms = invoice_forms(parent)
        inv = pick(forms, mode)
        row["final"] = inv
        dot = fname.rfind(".")
        stem, ext = (fname[:dot], fname[dot:]) if dot > 0 else (fname, "")
        new_name = f"{inv}_{adapt_filename(stem, forms, mode) if forms[0] != forms[1] else stem}{ext}"
        unique = file_unique(new_name, used)
        if unique != new_name:
            row["repetida"] = True
            plan.warnings.append(f"Nombre repetido: «{new_name}» se guardó como «{unique}». Revisa la factura {parent}.")
        used.add(unique)
        plan.items.append((e, unique))
        row["archivos"] += 1

    if no_folder:
        plan.warnings.append(f"{no_folder} archivo(s) no venían dentro de una carpeta de factura y se ignoraron.")
    plan.rows = [r for r in rows.values() if r["archivos"] > 0]
    return plan


# ─── Armado del ZIP ───────────────────────────────────────────────────────────
# Estos formatos ya vienen comprimidos: volver a comprimirlos solo gasta tiempo.
_ALREADY_COMPRESSED = frozenset({
    ".pdf", ".zip", ".jpg", ".jpeg", ".png", ".gif", ".docx", ".xlsx", ".pptx", ".7z", ".rar", ".gz", ".mp4",
})


def build_zip(
    stage: Stage,
    plan: Plan,
    dest: str,
    level: int = 6,
    progress: Optional[Callable[[int, int], None]] = None,
) -> int:
    """Arma el ZIP final leyendo del disco. Devuelve el tamaño en bytes."""
    tmp = dest + ".part"
    total = len(plan.items)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=level) as zout:
        for i, (entry, arc) in enumerate(plan.items, 1):
            ext = os.path.splitext(arc)[1].lower()
            ctype = zipfile.ZIP_STORED if ext in _ALREADY_COMPRESSED else zipfile.ZIP_DEFLATED
            zout.write(stage.file_path(entry), arc, compress_type=ctype)
            if progress and (i % 200 == 0 or i == total):
                progress(i, total)
    os.replace(tmp, dest)
    return os.path.getsize(dest)
