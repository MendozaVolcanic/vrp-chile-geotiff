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
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import urlopen

from convertir import convertir

ORIGEN = "MendozaVolcanic/VRP-chile"
DESTINO = "MendozaVolcanic/vrp-chile-geotiff"
VOLCANES = ("Isluga", "Lascar", "Lastarria", "Tupungatito", "PlanchonPeteroa", "NevadosDeChillan", "Copahue", "Llaima",
            "Villarrica", "PuyehueCordonCaulle", "Chaiten")
DIAS_SUELTOS = 45
DIAS_ESPERA_ZIP = 10
HORAS_AVISO = 48
TAG_ESTADO, ESTADO = "estado", "estado.json"
PROVISORIO = ".nuevo"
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


def _aviso(titulo, detalle):
    print(f"::warning title={titulo}::{detalle}")


def _leer_estado(gh):
    if ESTADO not in gh.archivos(TAG_ESTADO):
        return {}
    try:
        return json.loads(gh.bajar(TAG_ESTADO, ESTADO, gh.tamanos(TAG_ESTADO)[ESTADO]))["hechos"]
    except (ValueError, KeyError) as e:      # sin estado sólo se repiten los artefactos de 7 días, no se pierde nada
        _aviso("Estado ilegible", repr(e))
        return {}


def _publicar(gh, v, contenido, patron, trabajo):
    """Convierte y sube las pasadas de un artefacto. Una grilla o un ZIP ilegibles no mejoran reintentando: se avisa y
    se sigue. Una falla de red sí sale de aquí, para reintentar el artefacto."""
    try:
        z = zipfile.ZipFile(io.BytesIO(contenido))
    except zipfile.BadZipFile as e:
        _aviso("Artefacto ilegible", f"{v}: {e!r}")
        return 0
    n = 0
    with z:
        for nombre in sorted(x for x in z.namelist() if patron.fullmatch(x)):
            try:
                npz = trabajo / nombre
                npz.parent.mkdir(parents=True, exist_ok=True)
                npz.write_bytes(z.read(nombre))
                tif = convertir(npz, trabajo / "tif")
            except Exception as e:
                _aviso("Pasada sin GeoTIFF", f"{nombre}: {e!r}")
                continue
            gh.asegurar_release(v, f"{v}: últimos {DIAS_SUELTOS} días",
                                "Un GeoTIFF por pasada. Qué trae cada banda: README del repositorio. "
                                "Lo anterior está en los ZIP mensuales.")
            gh.subir(v, tif)
            n += 1
    return n


def recoger(gh, volcanes, trabajo, rama="main", prefijo="grillas-"):
    """Publica las pasadas nuevas y devuelve cuántas. Un artefacto se anota como hecho sólo si todo se subió.

    POR QUÉ una falla detiene sólo a su volcán: los artefactos viven 7 días, y uno que fallara siempre dejaría a los otros
    diez sin recoger. POR QUÉ sí detiene los siguientes del mismo volcán: si pasaran antes, al reintentar el viejo su
    producto NRT taparía al Standard."""
    trabajo = Path(trabajo)
    estado = _leer_estado(gh)
    total, fallas, revisados = 0, [], 0
    for v in volcanes:
        patron = re.compile(_PASADA.format(v=v) + r"\.npz", re.ASCII)
        try:
            for art in elegir(gh.artefactos(prefijo + v), {int(i) for i in estado}, rama):
                contenido = gh.bajar_artefacto(art["id"])
                if len(contenido) != art.get("size_in_bytes", len(contenido)):
                    raise RuntimeError(f"artefacto {art['id']} cortado: {len(contenido)} de {art['size_in_bytes']} bytes")
                total += _publicar(gh, v, contenido, patron, trabajo)
                estado[str(art["id"])] = art["created_at"]
                corte = (gh.ahora - timedelta(days=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
                estado = {i: f for i, f in estado.items() if f >= corte}
                trabajo.mkdir(parents=True, exist_ok=True)
                (trabajo / ESTADO).write_text(json.dumps({"hechos": estado}, indent=1), encoding="utf-8")
                gh.asegurar_release(TAG_ESTADO, "Estado interno",
                                    "Qué artefactos del NRT ya se recogieron. No trae imágenes.")
                gh.subir(TAG_ESTADO, trabajo / ESTADO)
            revisados += 1
        except Exception as e:
            _aviso("Volcán sin recoger", f"{v}: {e!r}; se reintenta en la próxima corrida")
            fallas.append(v)
    if fallas and not revisados:
        raise RuntimeError(f"no se pudo recoger ningún volcán: {', '.join(fallas)}")
    return total


def _cerrado(mes, ahora):
    siguiente = (datetime.strptime(mes, "%Y-%m").replace(tzinfo=timezone.utc) + timedelta(days=32)).replace(day=1)
    return ahora >= siguiente + timedelta(days=DIAS_ESPERA_ZIP)


def _empacar_volcan(gh, v, trabajo, ahora, cupo):
    sueltos = {n: f for n, f in gh.archivos(v).items() if n.endswith(".tif")}
    hechos = 0
    for mes in sorted({_mes(n) for n in sueltos}):
        if hechos >= cupo:
            break
        if not _cerrado(mes, ahora):
            continue
        gh.reparar(mes)
        zip_ = f"{v}_{mes}.zip"
        previo = gh.archivos(mes).get(zip_)
        nuevos = [n for n, f in sueltos.items() if _mes(n) == mes and (previo is None or f > previo)]
        if not nuevos:
            continue
        contenido = {}
        if previo is not None:
            with zipfile.ZipFile(io.BytesIO(gh.bajar(mes, zip_, gh.tamanos(mes)[zip_]))) as z:
                contenido = {n: z.read(n) for n in z.namelist()}
        tamanos = gh.tamanos(v)
        contenido.update({n: gh.bajar(v, n, tamanos[n]) for n in nuevos})
        ruta = Path(trabajo) / zip_
        with zipfile.ZipFile(ruta, "w", zipfile.ZIP_STORED) as z:     # los TIF ya vienen comprimidos
            for n in sorted(contenido):
                z.writestr(n, contenido[n])
        gh.asegurar_release(mes, f"Archivo mensual {mes}", "Un ZIP por volcán con los GeoTIFF de todas las pasadas del mes.")
        gh.reemplazar(mes, ruta)
        hechos += 1
    return hechos


def empacar(gh, volcanes, trabajo, ahora, maximo=1):
    """Arma o completa los ZIP de los meses cerrados, uno por corrida para que cada una sea corta: a uno por hora, los 11
    quedan listos el mismo día."""
    hechos = 0
    for v in volcanes:
        if hechos >= maximo:
            break
        try:
            hechos += _empacar_volcan(gh, v, trabajo, ahora, maximo - hechos)
        except Exception as e:
            _aviso("ZIP mensual sin armar", f"{v}: {e!r}; se reintenta en la próxima corrida")
    return hechos


def limpiar(gh, volcanes, ahora):
    """Borra las pasadas sueltas de más de 45 días que ya están en el ZIP de su mes."""
    corte = (ahora - timedelta(days=DIAS_SUELTOS)).replace(hour=0, minute=0, second=0, microsecond=0)
    n_borradas, zips = 0, {}
    for v in volcanes:
        try:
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
        except Exception as e:
            _aviso("Limpieza incompleta", f"{v}: {e!r}; se reintenta en la próxima corrida")
    return n_borradas


def horas_sin_novedad(gh, volcanes, ahora):
    """Horas sin novedad del volcán más atrasado, o None si todavía no llega ninguna pasada. Un volcán del que nunca llegó
    nada cuenta desde la primera pasada de los demás."""
    subidas = [[f for n, f in gh.archivos(v).items() if n.endswith(".tif")] for v in volcanes]
    if not any(subidas):
        return None
    primera = min(min(x) for x in subidas if x)
    return (ahora - min(max(x, default=primera) for x in subidas)).total_seconds() / 3600


def sin_archivar(gh, volcanes, ahora):
    """Volcanes con pasadas sueltas que ya debieron pasar al ZIP mensual y borrarse (3 días de gracia)."""
    corte = ahora - timedelta(days=DIAS_SUELTOS + 3)
    return [v for v in volcanes if any(n.endswith(".tif") and _fecha(n) < corte for n in gh.archivos(v))]


class GitHub:
    """Las consultas a GitHub, con el programa gh y el GH_TOKEN del entorno."""

    def __init__(self, destino=DESTINO, origen=ORIGEN):
        self.destino, self.origen, self._releases, self._vistos = destino, origen, None, {}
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
                           '.[] | select(.state == "uploaded") | {n: .name, i: .id, s: .size, f: .created_at} | tojson')

    def archivos(self, tag):
        """{nombre: fecha}. POR QUÉ created_at: es cuándo se subió el contenido; updated_at cambia al renombrar, y un ZIP
        renombrado parecería más nuevo que pasadas que no contiene."""
        self._vistos[tag] = self._archivos(tag)
        return {a["n"]: datetime.fromisoformat(a["f"].replace("Z", "+00:00")) for a in self._vistos[tag]}

    def tamanos(self, tag):
        return {a["n"]: a["s"] for a in self._vistos[tag]}

    def bajar(self, tag, nombre, tamano):
        """Por el enlace público y no por la API: un mes son unas 450 pasadas, y la API cobra dos consultas por cada una
        de las 1.000 por hora que permite el GITHUB_TOKEN. Sólo sirve con este repositorio público."""
        if tag == TAG_ESTADO:      # cambia cada hora y es uno solo: por la API no puede venir una copia vieja
            return self._gh("release", "download", tag, "-R", self.destino, "--pattern", nombre, "--output", "-")
        for i in range(4):
            try:
                with urlopen(f"https://github.com/{self.destino}/releases/download/{tag}/{nombre}", timeout=60) as r:
                    datos = r.read()
                if len(datos) == tamano:
                    return datos
                falla = f"llegaron {len(datos)} de {tamano} bytes"
            except OSError as e:
                falla = repr(e)
            time.sleep(5 * (i + 1))
        raise RuntimeError(f"bajar {tag}/{nombre}: {falla}")

    def subir(self, tag, ruta):
        self._gh("release", "upload", tag, str(ruta), "-R", self.destino, "--clobber")
        time.sleep(1)      # GitHub limita las escrituras seguidas

    def _borrar_id(self, i):
        self._gh("api", "-X", "DELETE", f"repos/{self.destino}/releases/assets/{i}")

    def _renombrar(self, i, nombre):
        self._gh("api", "-X", "PATCH", f"repos/{self.destino}/releases/assets/{i}", "-f", f"name={nombre}")

    def borrar(self, tag, nombre):
        self._borrar_id(next(a["i"] for a in self._vistos[tag] if a["n"] == nombre))
        time.sleep(1)

    def reemplazar(self, tag, ruta):
        """Como subir, pero el archivo anterior se borra sólo cuando el nuevo ya está arriba. POR QUÉ: gh --clobber borra
        primero, y un ZIP mensual perdido a medio camino no se puede rehacer porque sus pasadas sueltas ya no existen."""
        ruta = Path(ruta)
        nuevo = ruta.with_name(ruta.name + PROVISORIO)
        shutil.copyfile(ruta, nuevo)
        self.subir(tag, nuevo)
        self.reparar(tag, completo=nuevo.name)

    def reparar(self, tag, completo=None):
        """Termina un reemplazo que quedó a medias. Si el anterior sigue ahí, el provisorio se descarta (se rehace solo),
        salvo que sea el que se acaba de subir completo."""
        hay = {a["n"]: a["i"] for a in self._archivos(tag)}
        for n, i in hay.items():
            if not n.endswith(PROVISORIO):
                continue
            final = n[:-len(PROVISORIO)]
            if final in hay and n != completo:
                self._borrar_id(i)
                continue
            if final in hay:
                self._borrar_id(hay[final])
            self._renombrar(i, final)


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
        if atrasados := sin_archivar(gh, VOLCANES, gh.ahora):
            print(f"::error::No se están armando los ZIP mensuales de {', '.join(atrasados)}: revisar «Recoger pasadas»")
            sys.exit(1)
        return
    with tempfile.TemporaryDirectory() as d:
        print("Pasadas publicadas:", recoger(gh, VOLCANES, d, rama=a.rama, prefijo=a.prefijo))
        print("ZIP mensuales armados:", empacar(gh, VOLCANES, d, gh.ahora))
        print("Pasadas sueltas borradas:", limpiar(gh, VOLCANES, gh.ahora))


if __name__ == "__main__":
    main()
