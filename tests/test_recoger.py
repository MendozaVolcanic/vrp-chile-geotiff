"""Recolección y retención: ninguna pasada se borra sin quedar antes en el ZIP de su mes, y sólo entra lo que produjo el
NRT en la rama principal de VRP-chile."""
import io
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import recoger as R  # noqa: E402
from test_convertir import _npz  # noqa: E402

V = "NevadosDeChillan"


def _t(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def _art(i, creado="2026-12-15T06:00:00Z", rama="main", repo=1, vencido=False, nombre=f"grillas-{V}"):
    return {"id": i, "name": nombre, "expired": vencido, "created_at": creado,
            "workflow_run": {"head_branch": rama, "repository_id": 1, "head_repository_id": repo}}


class Falso:
    """GitHub en memoria: {tag: {nombre: (bytes, fecha de subida)}}."""

    def __init__(self, ahora):
        self.ahora, self.rel, self.arts, self.zips, self.log = ahora, {}, [], {}, []

    def artefactos(self, nombre):
        return [a for a in self.arts if a["name"] == nombre]

    def bajar_artefacto(self, i):
        return self.zips[i]

    def asegurar_release(self, tag, titulo, notas):
        self.rel.setdefault(tag, {})

    def archivos(self, tag):
        return {n: f for n, (_, f) in self.rel.get(tag, {}).items()}

    def bajar(self, tag, nombre, tamano=None):
        return self.rel[tag][nombre][0]

    def tamanos(self, tag):
        return {n: len(d) for n, (d, _) in self.rel.get(tag, {}).items()}

    def reparar(self, tag):
        pass

    def reemplazar(self, tag, ruta):
        self.subir(tag, ruta)

    def subir(self, tag, ruta):
        self.log.append(("subir", tag, Path(ruta).name))
        self.rel[tag][Path(ruta).name] = (Path(ruta).read_bytes(), self.ahora)

    def borrar(self, tag, nombre):
        self.log.append(("borrar", tag, nombre))
        del self.rel[tag][nombre]


def _zip(**archivos):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, d in archivos.items():
            z.writestr(n, d)
    return b.getvalue()


def _npz_bytes(tmp_path, **k):
    return _npz(tmp_path, **k)[0].read_bytes()


N = f"{V}_20261214_1854_VIIRS_NOAA20"


def test_solo_artefactos_de_la_rama_principal_del_propio_repositorio():
    arts = [_art(1), _art(2, rama="otra"), _art(3, repo=99), _art(4, vencido=True), _art(5), _art(6, creado="2026-12-15T05:00:00Z")]
    assert [a["id"] for a in R.elegir(arts, hechos={5}, rama="main")] == [6, 1]      # del más viejo al más nuevo


def test_recoge_convierte_publica_y_no_repite(tmp_path):
    gh = Falso(_t("2026-12-15T07:00"))
    gh.arts, gh.zips = [_art(1)], {1: _zip(**{f"{N}.npz": _npz_bytes(tmp_path)})}
    assert R.recoger(gh, [V], tmp_path / "w") == 1
    assert list(gh.rel[V]) == [f"{N}.tif"]
    assert json.loads(gh.rel[R.TAG_ESTADO][R.ESTADO][0])["hechos"] == {"1": "2026-12-15T06:00:00Z"}
    assert R.recoger(gh, [V], tmp_path / "w2") == 0


def test_la_version_mas_nueva_de_una_pasada_queda(tmp_path):
    import rasterio
    gh = Falso(_t("2026-12-15T07:00"))
    gh.arts = [_art(2, creado="2026-12-15T09:00:00Z"), _art(1)]
    gh.zips = {1: _zip(**{f"{N}.npz": _npz_bytes(tmp_path, product_version="nrt")}),
               2: _zip(**{f"{N}.npz": _npz_bytes(tmp_path, product_version="standard")})}
    R.recoger(gh, [V], tmp_path / "w")
    (tmp_path / "x.tif").write_bytes(gh.rel[V][f"{N}.tif"][0])
    with rasterio.open(tmp_path / "x.tif") as s:
        assert s.tags()["VERSION_PRODUCTO"] == "standard"


@pytest.mark.parametrize("malo", ["../../fuera.npz", "otro.txt", "Lascar_20261214_1854_VIIRS_NOAA20.npz"])
def test_ignora_nombres_que_no_son_una_pasada_de_ese_volcan(tmp_path, malo):
    gh = Falso(_t("2026-12-15T07:00"))
    gh.arts, gh.zips = [_art(1)], {1: _zip(**{malo: _npz_bytes(tmp_path)})}
    assert R.recoger(gh, [V], tmp_path / "w") == 0 and not gh.rel.get(V)


def test_un_archivo_malo_no_detiene_los_demas_y_queda_avisado(tmp_path, capsys):
    gh = Falso(_t("2026-12-15T07:00"))
    otro = f"{V}_20261214_1936_VIIRS_NOAA21"
    gh.arts, gh.zips = [_art(1)], {1: _zip(**{f"{otro}.npz": b"roto", f"{N}.npz": _npz_bytes(tmp_path)})}
    assert R.recoger(gh, [V], tmp_path / "w") == 1
    assert "::warning" in capsys.readouterr().out


def test_si_la_subida_falla_el_artefacto_se_reintenta(tmp_path):
    gh = Falso(_t("2026-12-15T07:00"))
    gh.arts, gh.zips = [_art(1)], {1: _zip(**{f"{N}.npz": _npz_bytes(tmp_path)})}
    real, gh.subir = gh.subir, lambda tag, ruta: (_ for _ in ()).throw(RuntimeError("red"))
    with pytest.raises(RuntimeError):       # era lo único que había por hacer
        R.recoger(gh, [V], tmp_path / "w")
    gh.subir = real
    assert R.recoger(gh, [V], tmp_path / "w2") == 1


def _con_pasadas(gh, dias, subida):
    gh.rel[V] = {f"{V}_{d}_0500_VIIRS_SNPP.tif": (d.encode(), subida) for d in dias}


def test_el_mes_se_empaca_desde_el_dia_11_del_siguiente(tmp_path):
    gh = Falso(_t("2027-01-10T23:00"))
    _con_pasadas(gh, ["20261201", "20261231", "20270102"], _t("2026-12-31T08:00"))
    assert R.empacar(gh, [V], tmp_path, gh.ahora) == 0
    gh.ahora = _t("2027-01-11T01:00")
    assert R.empacar(gh, [V], tmp_path, gh.ahora) == 1
    with zipfile.ZipFile(io.BytesIO(gh.rel["2026-12"][f"{V}_2026-12.zip"][0])) as z:
        assert sorted(z.namelist()) == [f"{V}_20261201_0500_VIIRS_SNPP.tif", f"{V}_20261231_0500_VIIRS_SNPP.tif"]
    assert R.empacar(gh, [V], tmp_path, gh.ahora) == 0                     # sin novedades no se rehace


def test_reempacar_conserva_lo_que_ya_no_esta_suelto(tmp_path):
    gh = Falso(_t("2027-01-11T01:00"))
    _con_pasadas(gh, ["20261201", "20261231"], _t("2026-12-31T08:00"))
    R.empacar(gh, [V], tmp_path, gh.ahora)
    del gh.rel[V][f"{V}_20261201_0500_VIIRS_SNPP.tif"]
    gh.rel[V][f"{V}_20261231_0500_VIIRS_SNPP.tif"] = (b"estandar", _t("2027-01-20T00:00"))
    gh.ahora = _t("2027-01-20T01:00")
    assert R.empacar(gh, [V], tmp_path, gh.ahora) == 1
    with zipfile.ZipFile(io.BytesIO(gh.rel["2026-12"][f"{V}_2026-12.zip"][0])) as z:
        assert len(z.namelist()) == 2 and z.read(f"{V}_20261231_0500_VIIRS_SNPP.tif") == b"estandar"


def test_no_borra_nada_sin_zip_que_lo_contenga(tmp_path):
    gh = Falso(_t("2027-02-20T00:00"))
    _con_pasadas(gh, ["20261201", "20270215"], _t("2026-12-01T08:00"))
    assert R.limpiar(gh, [V], gh.ahora) == 0
    R.empacar(gh, [V], tmp_path, gh.ahora)
    assert R.limpiar(gh, [V], gh.ahora) == 1
    assert list(gh.rel[V]) == [f"{V}_20270215_0500_VIIRS_SNPP.tif"]


def test_no_borra_una_pasada_resubida_despues_del_zip(tmp_path):
    gh = Falso(_t("2027-02-20T00:00"))
    _con_pasadas(gh, ["20261201"], _t("2026-12-01T08:00"))
    R.empacar(gh, [V], tmp_path, gh.ahora)
    gh.rel[V][f"{V}_20261201_0500_VIIRS_SNPP.tif"] = (b"nueva", _t("2027-02-20T02:00"))
    assert R.limpiar(gh, [V], gh.ahora) == 0


def test_conserva_45_dias():
    gh = Falso(_t("2027-02-15T12:00"))
    _con_pasadas(gh, ["20261231", "20270101"], _t("2027-01-01T08:00"))
    gh.rel["2026-12"] = {f"{V}_2026-12.zip": (b"", _t("2027-01-11T00:00"))}
    gh.rel["2027-01"] = {f"{V}_2027-01.zip": (b"", _t("2027-02-11T00:00"))}
    assert R.limpiar(gh, [V], gh.ahora) == 1 and list(gh.rel[V]) == [f"{V}_20270101_0500_VIIRS_SNPP.tif"]


def test_un_zip_por_corrida_para_no_agotar_la_cuota(tmp_path):
    gh = Falso(_t("2027-01-11T01:00"))
    _con_pasadas(gh, ["20261201"], _t("2026-12-31T08:00"))
    gh.rel["Lascar"] = {"Lascar_20261201_0500_VIIRS_SNPP.tif": (b"a", _t("2026-12-31T08:00"))}
    assert R.empacar(gh, [V, "Lascar"], tmp_path, gh.ahora, maximo=1) == 1
    assert R.empacar(gh, [V, "Lascar"], tmp_path, gh.ahora, maximo=1) == 1


def test_frescura():
    gh = Falso(_t("2026-12-17T07:00"))
    assert R.horas_sin_novedad(gh, [V], gh.ahora) is None                  # todavía no llega nada: no es una falla
    _con_pasadas(gh, ["20261214"], _t("2026-12-15T07:00"))
    assert R.horas_sin_novedad(gh, [V], gh.ahora) == 48


# ---------------------------------------------------------------- correcciones de la verificación independiente (S227)
def _dos_volcanes(tmp_path):
    gh = Falso(_t("2026-12-15T07:00"))
    gh.arts = [_art(1, nombre="grillas-Lascar"), _art(2), _art(3, creado="2026-12-15T06:30:00Z")]
    gh.zips = {1: b"esto no es un zip", 2: _zip(**{f"{N}.npz": _npz_bytes(tmp_path)}), 3: _zip()}
    return gh


def test_un_artefacto_corrupto_no_detiene_a_los_demas_ni_se_reintenta(tmp_path, capsys):
    gh = _dos_volcanes(tmp_path)
    assert R.recoger(gh, ["Lascar", V], tmp_path / "w") == 1
    assert "::warning" in capsys.readouterr().out
    assert set(json.loads(gh.rel[R.TAG_ESTADO][R.ESTADO][0])["hechos"]) == {"1", "2", "3"}


def test_si_falla_la_red_en_un_volcan_siguen_los_otros_y_se_respeta_el_orden(tmp_path):
    """El artefacto siguiente del mismo volcán espera: si pasara antes, al reintentar el viejo taparía al Standard."""
    gh = _dos_volcanes(tmp_path)
    gh.arts = [_art(1, nombre="grillas-Lascar"), _art(4, nombre="grillas-Lascar", creado="2026-12-15T06:40:00Z"), _art(2)]
    gh.zips[4] = _zip()
    real = gh.bajar_artefacto
    gh.bajar_artefacto = lambda i: (_ for _ in ()).throw(RuntimeError("red")) if i == 1 else real(i)
    assert R.recoger(gh, ["Lascar", V], tmp_path / "w") == 1
    assert set(json.loads(gh.rel[R.TAG_ESTADO][R.ESTADO][0])["hechos"]) == {"2"}


def test_si_nada_se_pudo_hacer_la_corrida_queda_en_rojo(tmp_path):
    gh = _dos_volcanes(tmp_path)
    gh.artefactos = lambda n: (_ for _ in ()).throw(RuntimeError("GitHub caído"))
    with pytest.raises(RuntimeError):
        R.recoger(gh, ["Lascar", V], tmp_path / "w")


def test_empacar_y_limpiar_siguen_si_falla_un_volcan(tmp_path):
    gh = Falso(_t("2027-02-20T00:00"))
    _con_pasadas(gh, ["20261201"], _t("2026-12-01T08:00"))
    gh.rel["Lascar"] = {"Lascar_20261201_0500_VIIRS_SNPP.tif": (b"a", _t("2026-12-01T08:00"))}
    real = gh.archivos
    gh.archivos = lambda t: (_ for _ in ()).throw(RuntimeError("red")) if t == "Lascar" else real(t)
    assert R.empacar(gh, ["Lascar", V], tmp_path, gh.ahora) == 1
    assert R.limpiar(gh, ["Lascar", V], gh.ahora) == 1


def test_vigila_cada_volcan_y_no_solo_el_mas_nuevo():
    gh = Falso(_t("2026-12-17T07:00"))
    _con_pasadas(gh, ["20261217"], _t("2026-12-17T06:00"))
    gh.rel["Lascar"] = {"Lascar_20261214_0500_VIIRS_SNPP.tif": (b"a", _t("2026-12-14T07:00"))}
    assert R.horas_sin_novedad(gh, [V, "Lascar"], gh.ahora) == 72


class GhSimulado(R.GitHub):
    """El cliente de verdad con un GitHub en memoria debajo, para cortar la subida en cada paso."""

    def __init__(self, cortar=None):
        self.destino, self.origen, self.cortar, self._vistos = "d/r", "o/r", cortar, {}
        self.nube = {"X.zip": {"i": 1, "d": b"viejo"}}

    def _archivos(self, tag):
        return [{"n": n, "i": a["i"], "s": len(a["d"]), "f": "2027-01-11T00:00:00Z"} for n, a in self.nube.items()]

    def _gh(self, *a, **k):
        paso = a[1] if a[0] == "release" else a[2]
        if self.cortar == paso:
            raise RuntimeError("corte")
        if paso == "upload":
            assert Path(a[3]).name == "X.zip.nuevo"      # nunca directo sobre el que ya existe
            self.nube[Path(a[3]).name] = {"i": 2, "d": Path(a[3]).read_bytes()}
        elif paso == "DELETE":
            self.nube = {n: x for n, x in self.nube.items() if str(x["i"]) != a[3].split("/")[-1]}
        elif paso == "PATCH":
            viejo = next(n for n, x in self.nube.items() if str(x["i"]) == a[3].split("/")[-1])
            self.nube[a[-1].split("=")[1]] = self.nube.pop(viejo)


@pytest.mark.parametrize("cortar,queda", [("upload", b"viejo"), ("DELETE", b"viejo"), ("PATCH", b"nuevo"), (None, b"nuevo")])
def test_un_zip_nunca_se_pierde_si_se_corta_la_subida(tmp_path, monkeypatch, cortar, queda):
    monkeypatch.setattr(R.time, "sleep", lambda s: None)
    (tmp_path / "X.zip").write_bytes(b"nuevo")
    gh = GhSimulado(cortar)
    if cortar:
        with pytest.raises(RuntimeError):
            gh.reemplazar("m", tmp_path / "X.zip")
    else:
        gh.reemplazar("m", tmp_path / "X.zip")
    gh.cortar = None
    gh.reparar("m")
    assert {n: a["d"] for n, a in gh.nube.items()} == {"X.zip": queda}


def test_bajar_no_usa_la_api_y_comprueba_el_tamano(monkeypatch):
    gh = GhSimulado()
    gh._gh = lambda *a, **k: pytest.fail("consulta a la API")
    vistos = []

    def abrir(url, timeout):
        vistos.append(url)
        return io.BytesIO(b"viejo" if len(vistos) > 1 else b"vie")

    monkeypatch.setattr(R, "urlopen", abrir)
    monkeypatch.setattr(R.time, "sleep", lambda s: None)
    assert gh.bajar("m", "X.zip", 5) == b"viejo" and len(vistos) == 2       # la primera vino cortada y se repitió
    assert vistos[0] == "https://github.com/d/r/releases/download/m/X.zip"


def test_un_volcan_que_nunca_llega_cuenta_desde_la_primera_pasada_de_los_demas():
    gh = Falso(_t("2026-12-17T07:00"))
    gh.rel[V] = {f"{V}_20261214_0500_VIIRS_SNPP.tif": (b"a", _t("2026-12-14T07:00")),
                 f"{V}_20261217_0500_VIIRS_SNPP.tif": (b"a", _t("2026-12-17T06:00"))}
    assert R.horas_sin_novedad(gh, [V, "Lascar"], gh.ahora) == 72


def test_avisa_si_las_pasadas_viejas_no_se_estan_archivando():
    gh = Falso(_t("2027-02-20T00:00"))
    _con_pasadas(gh, ["20261201", "20270115"], _t("2026-12-01T08:00"))
    assert R.sin_archivar(gh, [V, "Lascar"], gh.ahora) == [V]
    _con_pasadas(gh, ["20270105"], _t("2027-01-05T08:00"))       # 46 días: la limpieza todavía tiene plazo
    assert R.sin_archivar(gh, [V], gh.ahora) == []


def test_una_descarga_cortada_se_reintenta_y_no_se_da_por_hecha(tmp_path):
    gh = Falso(_t("2026-12-15T07:00"))
    entero = _zip(**{f"{N}.npz": _npz_bytes(tmp_path)})
    gh.arts, gh.zips = [dict(_art(1), size_in_bytes=len(entero))], {1: entero[:100]}
    with pytest.raises(RuntimeError):
        R.recoger(gh, [V], tmp_path / "w")
    gh.zips[1] = entero
    assert R.recoger(gh, [V], tmp_path / "w") == 1
