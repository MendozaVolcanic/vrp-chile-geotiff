"""El GeoTIFF se mide en QGIS: valores, posición y píxeles alertados tienen que ser los de la grilla del detector."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import convertir as C  # noqa: E402

META = {"volcan": "NevadosDeChillan", "familia": "VIIRS375", "epsg": 32719, "ul_x": 262920.4, "ul_y": 5942749.2,
        "paso_m": 375.0, "n": 134, "banda_mir": "I04", "banda_tir": "I05", "lambda_mir_um": 3.74,
        "lambda_tir_um": 11.45, "codigo_sha": "abc", "datetime_utc": "2026-12-14 18:54", "sensor": "VIIRS_NOAA20",
        "granule": "G.nc", "product_version": "nrt", "vrp_mw": 1.5, "distance_class": None, "px_saturados_al_techo": 0}


def _npz(carpeta, **k):
    meta = dict(META, **k)
    n = meta["n"]
    mir = np.random.default_rng(1).random((n, n)).astype(np.float32)
    mir[0, 0] = np.nan
    tir = mir + 5
    al = np.zeros((n, n), np.uint8)
    al[3, 7] = 1
    ruta = Path(carpeta) / "NevadosDeChillan_20261214_1854_VIIRS_NOAA20.npz"
    np.savez_compressed(ruta, mir=mir, tir=tir, nti=(mir - tir) / (mir + tir), alertado=al, meta=json.dumps(meta))
    return ruta, mir, tir, al


def test_valores_bandas_y_sin_dato(tmp_path):
    ruta, mir, tir, al = _npz(tmp_path)
    with rasterio.open(C.convertir(ruta, tmp_path / "o")) as s:
        assert s.count == 4 and set(s.dtypes) == {"float32"} and np.isnan(s.nodata)
        assert s.descriptions == ("MIR_radiancia", "TIR_radiancia", "NTI", "alertado")
        assert s.units[:2] == ("W m-2 sr-1 um-1",) * 2
        np.testing.assert_array_equal(s.read(1), mir)
        np.testing.assert_array_equal(s.read(2), tir)
        np.testing.assert_array_equal(s.read(4), al)


def test_posicion_fila_cero_al_norte(tmp_path):
    with rasterio.open(C.convertir(_npz(tmp_path)[0], tmp_path / "o")) as s:
        assert s.crs.to_epsg() == 32719
        assert tuple(s.transform)[:6] == (375.0, 0.0, 262920.4, 0.0, -375.0, 5942749.2)
        assert s.xy(0, 0) == pytest.approx((262920.4 + 187.5, 5942749.2 - 187.5))


def test_etiquetas(tmp_path):
    with rasterio.open(C.convertir(_npz(tmp_path)[0], tmp_path / "o")) as s:
        t = s.tags()
    assert t["FECHA_HORA_UTC"] == "2026-12-14 18:54" and t["SENSOR"] == "VIIRS_NOAA20" and t["GRANULO"] == "G.nc"
    assert t["VERSION_PRODUCTO"] == "nrt" and t["CODIGO_SHA"] == "abc" and t["VRP_MW"] == "1.5"
    assert "CLASE_DISTANCIA" not in t          # lo que falta no se escribe como texto «None»


def test_rechaza_una_grilla_que_no_calza_con_su_meta(tmp_path):
    with pytest.raises(ValueError):
        C.convertir(_npz(tmp_path, paso_m=375.0, n=134, ul_x=float("nan"))[0], tmp_path / "o")
    ruta, *_ = _npz(tmp_path)
    with np.load(ruta) as z:
        d = {k: z[k] for k in z.files}
    d["tir"] = d["tir"][:-1]
    np.savez_compressed(ruta, **d)
    with pytest.raises(ValueError):
        C.convertir(ruta, tmp_path / "o")


def test_mismo_contenido_mismos_bytes(tmp_path):
    """Para que una pasada repetida no cuente como archivo nuevo."""
    ruta, *_ = _npz(tmp_path)
    assert C.convertir(ruta, tmp_path / "a").read_bytes() == C.convertir(ruta, tmp_path / "b").read_bytes()
