"""Pruebas automáticas de RenomBot. Se corren con:  python -m pytest -q"""
import io
import time
import zipfile

import pytest

import app as appmod
import naming


# ─── ayudas ──────────────────────────────────────────────────────────────────
def make_zip(files, deflate=True):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED if deflate else zipfile.ZIP_STORED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def new_job(c, kind="renom"):
    r = c.post("/job/new", json={"kind": kind})
    assert r.status_code == 200
    return r.get_json()["job_id"]


def add(c, jid, files):
    """files: lista de (ruta, bytes). Una tanda."""
    data = {}
    for i, (ruta, contenido) in enumerate(files):
        data[f"file_{i}"] = (io.BytesIO(contenido), ruta.split("/")[-1])
        data[f"path_{i}"] = ruta
    return c.post(f"/job/{jid}/add", data=data, content_type="multipart/form-data")


def finish(c, jid):
    return c.post(f"/job/{jid}/finish")


def download(c, jid, mode):
    assert c.post(f"/job/{jid}/prepare", json={"mode": mode}).status_code == 200
    for _ in range(100):
        st = c.get(f"/job/{jid}/state").get_json()["outputs"].get(mode, {})
        if st.get("status") == "ready":
            break
        assert st.get("status") != "error", st
        time.sleep(0.05)
    r = c.get(f"/job/{jid}/file?mode={mode}")
    assert r.status_code == 200
    return zipfile.ZipFile(io.BytesIO(r.data)), r


def names(z):
    return sorted(i.filename for i in z.infolist())


def run_all(c, files, mode, kind="renom"):
    jid = new_job(c, kind)
    assert add(c, jid, files).status_code == 200
    assert finish(c, jid).status_code == 200
    z, _ = download(c, jid, mode)
    return jid, names(z), z


# ─── reglas de nombres ───────────────────────────────────────────────────────
@pytest.mark.parametrize("origen,con,sin", [
    ("668505-34-7259802", "7259802", "7259802"),
    ("668505-34-72-59802", "72-59802", "7259802"),
    ("72-59802", "72-59802", "7259802"),
    ("7259802", "7259802", "7259802"),
    ("FE-1234", "FE-1234", "FE1234"),
    ("668505-34-7259802 (1)", "7259802", "7259802"),
    ("Mi-Lote", "Mi-Lote", "Mi-Lote"),          # sin cifras: no es factura
])
def test_numero_de_factura(origen, con, sin):
    assert naming.invoice_forms(origen) == (con, sin)


def test_factura_larga_no_se_pierde_pero_la_fecha_si_se_descarta():
    assert not naming.is_junk_segment("12345678")        # antes se perdía (8+ cifras)
    assert not naming.is_junk_segment("202605291")       # 9 cifras: factura, no fecha
    assert naming.is_junk_segment("202605291006")        # fecha de la descarga masiva
    assert naming.is_junk_segment("DescargaMasiva-2026")


def test_nombre_de_archivo_con_el_numero():
    f = ("72-59802", "7259802")
    assert naming.adapt_filename("soporte_72-59802.pdf", f, "sin") == "soporte_7259802.pdf"
    assert naming.adapt_filename("soporte_7259802.pdf", f, "con") == "soporte_72-59802.pdf"
    assert naming.adapt_filename("soporte_172-598021.pdf", f, "sin") == "soporte_172-598021.pdf"


def test_nombres_peligrosos():
    assert ".." not in naming.safe_path("../../etc/passwd").split("/")
    assert naming.safe_segment("CON.txt") == "_CON.txt"
    assert naming.safe_segment("a:b?.pdf") == "a_b_.pdf"


# ─── clave de acceso ─────────────────────────────────────────────────────────
def test_sin_clave_no_se_puede_usar_nada(anon):
    assert anon.get("/").status_code == 302
    for ruta, metodo in [("/b2-status", "get"), ("/clear-b2", "post"), ("/job/new", "post"),
                         ("/api/preview", "post"), ("/b2-delete", "post")]:
        r = getattr(anon, metodo)(ruta)
        assert r.status_code in (401, 404, 405), (ruta, r.status_code)
    assert anon.post("/job/new", json={"kind": "renom"}).status_code == 401


def test_health_es_publico_y_no_muestra_datos(anon):
    r = anon.get("/health")
    assert r.status_code == 200 and set(r.get_json()) == {"ok", "version"}


def test_clave_mala_y_bloqueo(anon):
    for _ in range(5):
        assert anon.post("/login", data={"password": "mala"}).status_code == 200
    assert anon.post("/login", data={"password": "mala"}).status_code == 429
    assert anon.post("/login", data={"password": "clave-de-prueba"}).status_code == 429


def test_sin_clave_configurada_abre_directo(anon, monkeypatch):
    monkeypatch.setattr(appmod, "APP_PASSWORD", "")
    r = anon.get("/")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Renombrar y descargar ZIP" in html
    assert "Salir" not in html                      # sin clave no hay sesión que cerrar
    assert anon.get("/login").status_code == 302    # y la pantalla de clave no se muestra
    assert anon.post("/job/new", json={"kind": "renom"}).status_code in (200, 201)


def test_con_clave_configurada_se_ve_salir(client):
    assert "Salir" in client.get("/").get_data(as_text=True)


def test_la_ventana_de_guion_esta_en_la_pagina(client):
    html = client.get("/").get_data(as_text=True)
    assert "r-modeModal" in html and "¿Cómo quieres guardar el número de factura?" in html


def test_pagina_principal_con_clave(client):
    html = client.get("/").get_data(as_text=True)
    assert "Manual de usuario" in html and "Renombrar y descargar ZIP" in html
    assert "cdnjs" not in html and "googleapis" not in html      # todo va incluido


# ─── el problema 6: facturas con el mismo número ─────────────────────────────
def test_facturas_distintas_con_mismo_numero_no_se_mezclan(client):
    jid, ns, z = run_all(client, [
        ("668505-34-7259802/factura.pdf", b"A"),
        ("111111-99-7259802/factura.pdf", b"B"),
    ], "con")
    assert ns == ["7259802/factura.pdf", "7259802_2/factura.pdf"]
    assert len(set(ns)) == len(ns)
    assert {z.read(n) for n in ns} == {b"A", b"B"}
    avisos = finish(client, jid).get_json()["avisos"]["con"]
    assert any("mismo nombre" in a for a in avisos)


def test_misma_carpeta_en_dos_tandas_se_junta(client):
    jid = new_job(client)
    add(client, jid, [("Lote/668505-34-7259802/a.pdf", b"1")])
    add(client, jid, [("Lote/668505-34-7259802/b.pdf", b"2")])
    assert finish(client, jid).get_json()["carpetas"] == 1
    z, _ = download(client, jid, "con")
    assert names(z) == ["Lote/7259802/a.pdf", "Lote/7259802/b.pdf"]


def test_archivo_repetido_en_la_misma_carpeta(client):
    _, ns, _ = run_all(client, [("7259802/a.pdf", b"1"), ("x/7259802/a.pdf", b"2")], "con")
    assert len(set(ns)) == len(ns)


# ─── con guion / sin guion ───────────────────────────────────────────────────
def test_elegir_con_o_sin_guion_al_descargar(client):
    jid = new_job(client)
    add(client, jid, [
        ("668505-34-72-59802/72-59802_soporte.pdf", b"x"),
        ("668505-34-72-59802/historia.pdf", b"y"),
        ("668505-34-7259803/7259803_otro.pdf", b"z"),
    ])
    r = finish(client, jid).get_json()
    assert r["hay_guion"] is True
    assert {(x["con"], x["sin"]) for x in r["rows"]} == {("72-59802", "7259802"), ("7259803", "7259803")}
    con, resp = download(client, jid, "con")
    assert names(con) == ["72-59802/72-59802_soporte.pdf", "72-59802/historia.pdf", "7259803/7259803_otro.pdf"]
    assert "con_guion" in resp.headers["Content-Disposition"]
    sin, resp = download(client, jid, "sin")                # el mismo trabajo, el otro formato
    assert names(sin) == ["7259802/7259802_soporte.pdf", "7259802/historia.pdf", "7259803/7259803_otro.pdf"]
    assert "sin_guion" in resp.headers["Content-Disposition"]


def test_si_nadie_tiene_guion_no_hay_que_elegir(client):
    jid = new_job(client)
    add(client, jid, [("668505-34-7259802/a.pdf", b"x")])
    assert finish(client, jid).get_json()["hay_guion"] is False
    _, resp = download(client, jid, "con")
    assert "guion" not in resp.headers["Content-Disposition"]


def test_con_y_sin_guion_pueden_chocar_y_se_separan(client):
    # «72-59802» y «7259802» son distintas con guion, pero iguales sin guion.
    jid = new_job(client)
    add(client, jid, [("72-59802/a.pdf", b"1"), ("7259802/a.pdf", b"2")])
    r = finish(client, jid).get_json()
    assert r["avisos"]["con"] == [] and r["avisos"]["sin"]
    z, _ = download(client, jid, "sin")
    assert names(z) == ["7259802/a.pdf", "7259802_2/a.pdf"]


# ─── problema 4 y 5: tamaño de la carga y descargar de nuevo ─────────────────
def test_carpeta_con_muchos_archivos(client):
    jid = new_job(client)
    for t in range(0, 1200, 100):
        assert add(client, jid, [(f"lote/{i}-34-{7000000 + i}/doc.pdf", b"x") for i in range(t, t + 100)]).status_code == 200
    assert finish(client, jid).get_json()["archivos"] == 1200
    z, _ = download(client, jid, "con")
    assert len(z.infolist()) == 1200


def test_una_sola_peticion_con_1200_archivos_tampoco_falla(client):
    jid = new_job(client)
    r = add(client, jid, [(f"lote/{7000000 + i}/doc.pdf", b"x") for i in range(1200)])
    assert r.status_code == 200 and r.get_json()["added"] == 1200


def test_se_puede_descargar_varias_veces(client):
    jid = new_job(client)
    add(client, jid, [("7259802/doc.pdf", b"x")])
    finish(client, jid)
    download(client, jid, "con")
    for _ in range(3):
        assert client.get(f"/job/{jid}/file?mode=con").status_code == 200


def test_agregar_mas_invalida_el_zip_anterior(client):
    jid = new_job(client)
    add(client, jid, [("7259802/doc.pdf", b"x")])
    finish(client, jid)
    download(client, jid, "con")
    add(client, jid, [("7259803/doc.pdf", b"y")])
    assert client.get(f"/job/{jid}/file?mode=con").status_code == 404
    finish(client, jid)
    z, _ = download(client, jid, "con")
    assert names(z) == ["7259802/doc.pdf", "7259803/doc.pdf"]


# ─── ZIP ─────────────────────────────────────────────────────────────────────
def test_zip_de_zips(client):
    inner1 = make_zip({"a.pdf": b"1", "a.xml": b"2"})
    inner2 = make_zip({"b.pdf": b"3"})
    outer = make_zip({"668505-34-7259802.zip": inner1, "668505-34-72-59802.zip": inner2})
    jid = new_job(client)
    add(client, jid, [("DescargaMasiva-202605291006.zip", outer)])
    finish(client, jid)
    z, _ = download(client, jid, "con")
    assert names(z) == ["72-59802/b.pdf", "7259802/a.pdf", "7259802/a.xml"]


@pytest.mark.parametrize("contenido,esperado", [
    ({"doc.pdf": b"x"}, ["lote/doc.pdf"]),                                         # A: suelto
    ({"7259802/doc.pdf": b"x"}, ["7259802/doc.pdf"]),                              # B
    ({"3208/668505-34-7259802/doc.pdf": b"x"}, ["7259802/doc.pdf"]),               # C
])
def test_casos_a_b_c(client, contenido, esperado):
    _, ns, _ = run_all(client, [("lote.zip", make_zip(contenido))], "con")
    assert ns == esperado


def test_archivo_muy_comprimible_no_se_pierde(client):
    big = b"<a>" + b"0" * 5_000_000 + b"</a>"          # antes se saltaba por «ratio sospechoso»
    _, ns, z = run_all(client, [("lote.zip", make_zip({"7259802/f.xml": big, "7259802/o.pdf": b"p"}))], "con")
    assert ns == ["7259802/f.xml", "7259802/o.pdf"] and len(z.read("7259802/f.xml")) == len(big)


def test_zip_slip_y_archivos_de_sistema(client):
    z = make_zip({"../../etc/passwd": b"x", "7259802/ok.pdf": b"1", "7259802/.DS_Store": b"m",
                  "__MACOSX/7259802/._ok.pdf": b"m", "7259802/Thumbs.db": b"t"})
    _, ns, _ = run_all(client, [("lote.zip", z)], "con")
    assert all(".." not in n.split("/") for n in ns)
    assert "7259802/ok.pdf" in ns
    assert not any(n.endswith(("DS_Store", "Thumbs.db", "._ok.pdf")) for n in ns)


def test_zip_danado(client):
    jid = new_job(client)
    r = add(client, jid, [("roto.zip", b"esto no es un zip")])
    assert r.status_code == 200 and any("dañado" in x["msg"] for x in r.get_json()["log"])
    assert finish(client, jid).status_code == 400


def test_factura_de_8_cifras_o_mas_no_se_descarta(client):
    _, ns, _ = run_all(client, [("Lote/12345678/doc.pdf", b"x")], "con")
    assert ns == ["Lote/12345678/doc.pdf"]


def test_limite_total_del_trabajo(client, monkeypatch):
    monkeypatch.setattr(appmod.LIMITS, "max_job_bytes", 1000)
    jid = new_job(client)
    r = add(client, jid, [("a/1.pdf", b"x" * 600), ("a/2.pdf", b"x" * 600)])
    assert r.status_code == 413 and "demasiado grande" in r.get_json()["error"]
    monkeypatch.undo()


# ─── FURIPS ──────────────────────────────────────────────────────────────────
def test_furips(client):
    files = [
        ("lote/668505-34-7259802/FURIPS176001096140129042026.txt", b"a"),
        ("lote/668505-34-7259802/FURIPS276001096140129042026.txt", b"b"),
        ("lote/668505-34-7259802/factura.pdf", b"c"),
        ("lote/668505-34-72-59803/furips1abc.txt", b"d"),
    ]
    _, ns, _ = run_all(client, files, "con", kind="furips")
    assert ns == ["72-59803_furips1abc.txt", "7259802_FURIPS176001096140129042026.txt",
                  "7259802_FURIPS276001096140129042026.txt"]
    _, ns, _ = run_all(client, files, "sin", kind="furips")
    assert "7259803_furips1abc.txt" in ns


def test_furips_zip_con_archivos_sueltos(client):
    z = make_zip({"FURIPS1aaa.txt": b"1", "FURIPS2aaa.txt": b"2"})
    _, ns, _ = run_all(client, [("668505-34-7259802.zip", z)], "con", kind="furips")
    assert ns == ["7259802_FURIPS1aaa.txt", "7259802_FURIPS2aaa.txt"]


def test_furips_sin_furips(client):
    jid = new_job(client, "furips")
    add(client, jid, [("7259802/factura.pdf", b"x")])
    assert finish(client, jid).status_code == 400


# ─── otros ───────────────────────────────────────────────────────────────────
def test_vista_previa_usa_las_mismas_reglas(client):
    r = client.post("/api/preview", json={"names": ["668505-34-72-59802", "DescargaMasiva-1", "Lote"]})
    it = {x["origen"]: x for x in r.get_json()["items"]}
    assert (it["668505-34-72-59802"]["con"], it["668505-34-72-59802"]["sin"]) == ("72-59802", "7259802")
    assert it["DescargaMasiva-1"]["ignorar"] is True and it["Lote"]["con"] == "Lote"


def test_trabajo_vencido_se_borra_del_disco(client, monkeypatch):
    import os
    jid = new_job(client)
    add(client, jid, [("7259802/a.pdf", b"x")])
    root = appmod._jobs[jid].stage.root
    assert os.path.isdir(root)
    monkeypatch.setattr(appmod, "JOB_TTL_SEC", -1)
    appmod._purge_jobs()
    assert not os.path.exists(root)
    assert client.post(f"/job/{jid}/finish").status_code == 410


def test_reset_libera_espacio(client):
    import os
    jid = new_job(client)
    add(client, jid, [("7259802/a.pdf", b"x")])
    assert client.post(f"/job/{jid}/reset").status_code == 200
    assert os.listdir(appmod._jobs[jid].stage.in_dir) == []
    assert client.post(f"/job/{jid}/finish").status_code == 400


def test_job_id_invalido(client):
    assert client.post("/job/../add").status_code in (404, 410)
    assert client.get("/job/xyz/state").status_code == 410


# ─── Backblaze (opcional) con un servidor falso ──────────────────────────────
class FakeS3:
    def __init__(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        self.objs = {
            "Renombrado_viejo.zip": {"Key": "Renombrado_viejo.zip", "Size": 10, "LastModified": now - timedelta(hours=30)},
            "FURIPS_nuevo.zip": {"Key": "FURIPS_nuevo.zip", "Size": 20, "LastModified": now},
            "otra_cosa.txt": {"Key": "otra_cosa.txt", "Size": 5, "LastModified": now - timedelta(hours=99)},
        }
        self.uploaded = []

    def upload_file(self, path, bucket, key, ExtraArgs=None):
        import os
        assert os.path.exists(path)
        self.uploaded.append(key)

    def get_paginator(self, _name):
        outer = self

        class P:
            def paginate(self, Bucket):
                return [{"Contents": list(outer.objs.values())}]
        return P()

    def delete_objects(self, Bucket, Delete):
        keys = [o["Key"] for o in Delete["Objects"]]
        for k in keys:
            self.objs.pop(k, None)
        return {"Deleted": [{"Key": k} for k in keys]}


@pytest.fixture()
def fake_b2(monkeypatch):
    fake = FakeS3()
    monkeypatch.setattr(appmod, "B2_KEY_ID", "k")
    monkeypatch.setattr(appmod, "B2_APP_KEY", "s")
    monkeypatch.setattr(appmod, "B2_ENDPOINT", "e")
    monkeypatch.setattr(appmod, "_get_b2", lambda: fake)
    return fake


def test_b2_apagado_por_defecto_no_sube_nada(client, fake_b2):
    jid = new_job(client)
    add(client, jid, [("7259802/a.pdf", b"x")])
    finish(client, jid)
    download(client, jid, "con")
    assert fake_b2.uploaded == []


def test_b2_encendido_sube_la_copia(client, fake_b2, monkeypatch):
    monkeypatch.setattr(appmod, "B2_UPLOAD", True)
    jid = new_job(client)
    add(client, jid, [("7259802/a.pdf", b"x")])
    finish(client, jid)
    download(client, jid, "con")
    assert len(fake_b2.uploaded) == 1 and fake_b2.uploaded[0].startswith("Renombrado_")


def test_b2_borra_copias_vencidas_solo_las_propias(fake_b2):
    appmod._b2_sweep()
    assert set(fake_b2.objs) == {"FURIPS_nuevo.zip", "otra_cosa.txt"}


def test_b2_estado_y_borrado_manual(client, fake_b2):
    r = client.get("/b2-status").get_json()
    assert r["configured"] and r["file_count"] == 2          # solo cuenta los suyos
    assert client.post("/clear-b2").status_code == 200
    for _ in range(50):
        st = client.get("/clear-b2/status").get_json()
        if not st["running"] and st["last_result"]:
            break
        time.sleep(0.05)
    assert st["last_result"]["ok"] and st["last_result"]["deleted_count"] == 2
    assert "otra_cosa.txt" in fake_b2.objs                   # lo ajeno no se toca


def test_b2_lista_de_copias(client, fake_b2):
    r = client.get("/b2-files").get_json()
    assert r["configured"] is True
    nombres = {f["name"] for f in r["files"]}
    assert nombres and all(n.startswith(("Renombrado_", "FURIPS_")) for n in nombres)   # solo las propias
    assert all({"name", "mb", "hours"} <= set(f) for f in r["files"])


def test_b2_lista_sin_configurar(client):
    r = client.get("/b2-files").get_json()
    assert r == {"configured": False, "files": []}


def test_pagina_trae_boton_unico_y_panel_de_respaldo(client):
    html = client.get("/").get_data(as_text=True)
    assert "Renombrar y descargar ZIP" in html
    assert 'id="r-b2"' in html and 'id="f-b2"' in html            # panel de respaldo en las dos herramientas
    assert "Revisar y preparar" not in html
    assert "SIS-top.png" in html
