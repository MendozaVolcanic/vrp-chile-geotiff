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

    def bajar(self, tag, nombre):
        return self.rel[tag][nombre][0]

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
    with pytest.raises(RuntimeError):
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
