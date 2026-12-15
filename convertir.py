"""Convierte la grilla de una pasada (.npz que deja el NRT de VRP-chile) en un GeoTIFF que se abre en QGIS.

Uso: python convertir.py <carpeta con .npz> <carpeta de salida>

La grilla ya viene con la fila 0 al norte, en la proyección UTM y el tamaño de celda de MIROVA: aquí no se interpola ni se
mueve nada, sólo se cambia el envase.
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import Affine

BANDAS = (("mir", "MIR_radiancia", "W m-2 sr-1 um-1"), ("tir", "TIR_radiancia", "W m-2 sr-1 um-1"),
          ("nti", "NTI", "sin unidad"), ("alertado", "alertado", "1 = alertado, 0 = no"))
ETIQUETAS = {"volcan": "VOLCAN", "sensor": "SENSOR", "datetime_utc": "FECHA_HORA_UTC", "granule": "GRANULO",
             "product_version": "VERSION_PRODUCTO", "codigo_sha": "CODIGO_SHA", "banda_mir": "BANDA_MIR",
             "banda_tir": "BANDA_TIR", "lambda_mir_um": "LAMBDA_MIR_UM", "lambda_tir_um": "LAMBDA_TIR_UM",
             "vrp_mw": "VRP_MW", "distance_class": "CLASE_DISTANCIA", "sensor_zenith_deg": "CENIT_SATELITE_GRADOS",
             "solar_zenith_deg": "CENIT_SOL_GRADOS", "motivo_vacio": "MOTIVO_SIN_MEDICION",
             "celdas_sin_dato": "CELDAS_SIN_DATO", "px_saturados_al_techo": "MUESTRAS_SATURADAS_AL_TECHO"}


def convertir(ruta, carpeta):
    """Escribe el GeoTIFF y devuelve su ruta. ValueError si la grilla y su descripción no calzan."""
    ruta = Path(ruta)
    with np.load(ruta, allow_pickle=False) as z:
        m = json.loads(str(z["meta"]))
        datos = [np.asarray(z[k], np.float32) for k, _, _ in BANDAS]
    n = int(m["n"])
    if any(d.shape != (n, n) for d in datos) or not all(math.isfinite(m[k]) for k in ("ul_x", "ul_y", "paso_m")):
        raise ValueError(f"{ruta.name}: la grilla no calza con su descripción")
    salida = Path(carpeta) / f"{ruta.stem}.tif"
    salida.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(salida, "w", driver="GTiff", width=n, height=n, count=len(BANDAS), dtype="float32",
                       crs=f"EPSG:{int(m['epsg'])}", nodata=float("nan"), compress="deflate", predictor=3, zlevel=9,
                       interleave="band", transform=Affine(m["paso_m"], 0, m["ul_x"], 0, -m["paso_m"], m["ul_y"])) as s:
        for i, (d, (_, nombre, unidad)) in enumerate(zip(datos, BANDAS), 1):
            s.write(d, i)
            s.set_band_description(i, nombre)
            s.set_band_unit(i, unidad)
        s.update_tags(FUENTE="VRP Chile, réplica del código de MIROVA sobre datos L1B de NASA; no es un producto de MIROVA",
                      **{e: str(m[k]) for k, e in ETIQUETAS.items() if m.get(k) is not None})
    return salida


if __name__ == "__main__":
    for r in sorted(Path(sys.argv[1]).glob("*.npz")):
        print(convertir(r, sys.argv[2]))
