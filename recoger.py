"""Recoge las grillas que deja el NRT de VRP-chile, las publica como GeoTIFF y ordena el archivo.

Uso (en GitHub Actions, con GH_TOKEN = GITHUB_TOKEN de este repositorio): python recoger.py [--vigilar]

Dónde queda cada cosa (releases de este repositorio, para que el historial de git no crezca):
- release <Volcan>: un GeoTIFF por pasada, los últimos 45 días.
- release <AAAA-MM>: un ZIP por volcán con todas las pasadas del mes, desde el día 11 del mes siguiente.
- release estado: qué artefactos del NRT ya se recogieron.

POR QUÉ el ZIP espera al día 11: el NRT reemplaza el producto NRT por el Standard de NASA en los días siguientes, y los
artefactos viven 7 días. Una pasada suelta se borra sólo si el ZIP de su mes es más nuevo que ella.
"""
import argparse
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from convertir import convertir

ORIGEN = "MendozaVolcanic/VRP-chile"
DESTINO = "MendozaVolcanic/vrp-chile-geotiff"
VOLCANES = ("Isluga", "Lascar", "Lastarria", "Tupungatito", "PlanchonPeteroa", "NevadosDeChillan", "Copahue", "Llaima",
            "Villarrica", "PuyehueCordonCaulle", "Chaiten")
DIAS_SUELTOS = 45
DIAS_ESPERA_ZIP = 10
HORAS_AVISO = 48
TAG_ESTADO, ESTADO = "estado", "estado.json"
_PASADA = r"{v}_(\d{{8}})_\d{{4}}_(?:MODIS|VIIRS)_[A-Z0-9]+(?:_750)?"


def _fecha(nombre):
    return datetime.strptime(nombre.split("_")[1], "%Y%m%d").replace(tzinfo=timezone.utc)


def _mes(nombre):
    return _fecha(nombre).strftime("%Y-%m")


def elegir(artefactos, hechos, rama):
    """Los artefactos por recoger, del más viejo al más nuevo (así la última versión de una pasada es la que queda).

    POR QUÉ mirar el repositorio de origen además de la rama: en un repositorio público, un pull request de un fork puede
    subir un artefacto con el mismo nombre y una rama que también se llame main."""
    ok = [a for a in artefactos if not a["expired"] and a["id"] not in hechos
          and a["workflow_run"]["head_branch"] == rama
          and a["workflow_run"]["head_repository_id"] == a["workflow_run"]["repository_id"]]
    return sorted(ok, key=lambda a: (a["created_at"], a["id"]))


def recoger(gh, volcanes, trabajo, rama="main", prefijo="grillas-"):
    """Publica las pasadas nuevas y devuelve cuántas. Un artefacto se anota como hecho sólo si todo se subió."""
    trabajo = Path(trabajo)
    estado = {}
    if ESTADO in gh.archivos(TAG_ESTADO):
        estado = json.loads(gh.bajar(TAG_ESTADO, ESTADO))["hechos"]
    total = 0
    for v in volcanes:
        patron = re.compile(_PASADA.format(v=v) + r"\.npz")
        for art in elegir(gh.artefactos(prefijo + v), {int(i) for i in estado}, rama):
            with zipfile.ZipFile(io.BytesIO(gh.bajar_artefacto(art["id"]))) as z:
                for nombre in sorted(n for n in z.namelist() if patron.fullmatch(n)):
                    npz = trabajo / nombre
                    npz.parent.mkdir(parents=True, exist_ok=True)
                    npz.write_bytes(z.read(nombre))
                    try:
                        tif = convertir(npz, trabajo / "tif")
                    except Exception as e:  # una grilla ilegible no mejora reintentando: se avisa y se sigue
                        print(f"::warning title=Pasada sin GeoTIFF::{nombre}: {e!r}")
                        continue
                    gh.asegurar_release(v, f"{v}: últimos {DIAS_SUELTOS} días",
                                        "Un GeoTIFF por pasada. Qué trae cada banda: README del repositorio. "
                                        "Lo anterior está en los ZIP mensuales.")
                    gh.subir(v, tif)
                    total += 1
            estado[str(art["id"])] = art["created_at"]
            corte = (gh.ahora - timedelta(days=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
            estado = {i: f for i, f in estado.items() if f >= corte}
            (trabajo / ESTADO).parent.mkdir(parents=True, exist_ok=True)
            (trabajo / ESTADO).write_text(json.dumps({"hechos": estado}, indent=1), encoding="utf-8")
            gh.asegurar_release(TAG_ESTADO, "Estado interno", "Qué artefactos del NRT ya se recogieron. No trae imágenes.")
            gh.subir(TAG_ESTADO, trabajo / ESTADO)
    return total


def _cerrado(mes, ahora):
    siguiente = (datetime.strptime(mes, "%Y-%m").replace(tzinfo=timezone.utc) + timedelta(days=32)).replace(day=1)
    return ahora >= siguiente + timedelta(days=DIAS_ESPERA_ZIP)


def empacar(gh, volcanes, trabajo, ahora, maximo=1):
    """Arma o completa los ZIP de los meses cerrados. POR QUÉ uno por corrida: bajar un mes son unas 400 consultas a la
    API y el GITHUB_TOKEN permite 1.000 por hora; a uno por hora los 11 quedan listos el mismo día."""
    hechos = 0
    for v in volcanes:
        sueltos = {n: f for n, f in gh.archivos(v).items() if n.endswith(".tif")}
        for mes in sorted({_mes(n) for n in sueltos}):
            if hechos >= maximo:
                return hechos
            zip_ = f"{v}_{mes}.zip"
            previo = gh.archivos(mes).get(zip_)
            nuevos = [n for n, f in sueltos.items() if _mes(n) == mes and (previo is None or f > previo)]
            if not _cerrado(mes, ahora) or not nuevos:
                continue
            contenido = {}
            if previo is not None:
                with zipfile.ZipFile(io.BytesIO(gh.bajar(mes, zip_))) as z:
                    contenido = {n: z.read(n) for n in z.namelist()}
            contenido.update({n: gh.bajar(v, n) for n in nuevos})
            ruta = Path(trabajo) / zip_
            with zipfile.ZipFile(ruta, "w", zipfile.ZIP_STORED) as z:     # los TIF ya vienen comprimidos
                for n in sorted(contenido):
                    z.writestr(n, contenido[n])
            gh.asegurar_release(mes, f"Archivo mensual {mes}", "Un ZIP por volcán con los GeoTIFF de todas las pasadas del mes.")
            gh.subir(mes, ruta)
            hechos += 1
    return hechos


def limpiar(gh, volcanes, ahora):
    """Borra las pasadas sueltas de más de 45 días que ya están en el ZIP de su mes."""
    corte = (ahora - timedelta(days=DIAS_SUELTOS)).replace(hour=0, minute=0, second=0, microsecond=0)
    n_borradas, zips = 0, {}
    for v in volcanes:
        for n, subida in sorted(gh.archivos(v).items()):
            if not n.endswith(".tif") or _fecha(n) >= corte:
                continue
            mes = _mes(n)
            if mes not in zips:
                zips[mes] = gh.archivos(mes)
            z = zips[mes].get(f"{v}_{mes}.zip")
            if z is not None and z >= subida:
                gh.borrar(v, n)
                n_borradas += 1
    return n_borradas


def horas_sin_novedad(gh, volcanes, ahora):
    """Horas desde la última subida, o None si todavía no llega ninguna pasada."""
    subidas = [f for v in volcanes for n, f in gh.archivos(v).items() if n.endswith(".tif")]
    return None if not subidas else (ahora - max(subidas)).total_seconds() / 3600


class GitHub:
    """Las consultas a GitHub, con el programa gh y el GH_TOKEN del entorno."""

    def __init__(self, destino=DESTINO, origen=ORIGEN):
        self.destino, self.origen, self._releases = destino, origen, None
        self.ahora = datetime.now(timezone.utc)

    @staticmethod
    def _gh(*args, intentos=3):
        for i in range(intentos):
            r = subprocess.run(["gh", *args], capture_output=True)
            if r.returncode == 0:
                return r.stdout
            if i + 1 < intentos:
                time.sleep(5 * (i + 1))
        raise RuntimeError(f"gh {' '.join(args[:3])}: {r.stderr.decode('utf-8', 'replace')[:300]}")

    def _lista(self, ruta, filtro):
        out = self._gh("api", "--paginate", ruta, "--jq", filtro).decode("utf-8")
        return [json.loads(x) for x in out.splitlines() if x.strip()]

    def artefactos(self, nombre):
        return self._lista(f"repos/{self.origen}/actions/artifacts?name={nombre}&per_page=100", ".artifacts[] | tojson")

    def bajar_artefacto(self, i):
        return self._gh("api", f"repos/{self.origen}/actions/artifacts/{i}/zip")

    def _ids(self):
        if self._releases is None:
            self._releases = {r["t"]: r["i"] for r in self._lista(f"repos/{self.destino}/releases?per_page=100",
                                                                  ".[] | {t: .tag_name, i: .id} | tojson")}
        return self._releases

    def asegurar_release(self, tag, titulo, notas):
        if tag not in self._ids():
            interno = ["--prerelease"] if tag == TAG_ESTADO else []     # para que no aparezca como «Latest»
            self._gh("release", "create", tag, "-R", self.destino, "--title", titulo, "--notes", notas, *interno)
            self._releases = None

    def _archivos(self, tag):
        if tag not in self._ids():
            return []
        return self._lista(f"repos/{self.destino}/releases/{self._ids()[tag]}/assets?per_page=100",
                           '.[] | select(.state == "uploaded") | {n: .name, i: .id, f: .updated_at} | tojson')

    def archivos(self, tag):
        return {a["n"]: datetime.fromisoformat(a["f"].replace("Z", "+00:00")) for a in self._archivos(tag)}

    def bajar(self, tag, nombre):
        return self._gh("release", "download", tag, "-R", self.destino, "--pattern", nombre, "--output", "-")

    def subir(self, tag, ruta):
        self._gh("release", "upload", tag, str(ruta), "-R", self.destino, "--clobber")
        time.sleep(1)      # GitHub limita las escrituras seguidas

    def borrar(self, tag, nombre):
        self._gh("release", "delete-asset", tag, nombre, "-R", self.destino, "--yes")
        time.sleep(1)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--vigilar", action="store_true", help="sólo comprueba que sigan llegando pasadas")
    p.add_argument("--rama", default="main")
    p.add_argument("--prefijo", default="grillas-")
    a = p.parse_args()
    gh = GitHub()
    if a.vigilar:
        h = horas_sin_novedad(gh, VOLCANES, gh.ahora)
        print("Sin pasadas todavía" if h is None else f"Última subida hace {h:.1f} h")
        if h is not None and h > HORAS_AVISO:
            print(f"::error::No llegan pasadas hace {h:.0f} h: revisar el NRT de VRP-chile y el flujo «Recoger pasadas»")
            sys.exit(1)
        return
    with tempfile.TemporaryDirectory() as d:
        print("Pasadas publicadas:", recoger(gh, VOLCANES, d, rama=a.rama, prefijo=a.prefijo))
        print("ZIP mensuales armados:", empacar(gh, VOLCANES, d, gh.ahora))
        print("Pasadas sueltas borradas:", limpiar(gh, VOLCANES, gh.ahora))


if __name__ == "__main__":
    main()
