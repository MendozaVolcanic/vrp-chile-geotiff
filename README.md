# GeoTIFF de VRP Chile

Un GeoTIFF por pasada de satélite (MODIS y VIIRS) sobre 11 volcanes chilenos, para abrir en QGIS y medir. Cada archivo
muestra unos 50 x 50 km alrededor del volcán en el infrarrojo, y qué píxeles marcó como anómalos
[VRP Chile](https://github.com/MendozaVolcanic/VRP-chile).

**No es un producto de MIROVA ni un aviso oficial de actividad volcánica.** Es material de investigación, generado
automáticamente y sin revisión humana.

## Dónde están los archivos

En [Releases](https://github.com/MendozaVolcanic/vrp-chile-geotiff/releases):

| Release | Qué trae |
|---|---|
| Nombre del volcán (`Villarrica`, `Lascar`...) | Un GeoTIFF por pasada, los últimos 45 días |
| Mes (`2026-12`) | Un ZIP por volcán con todas las pasadas del mes. Aparece desde el día 11 del mes siguiente |
| `estado` | Uso interno, no trae imágenes |

Volcanes: Isluga, Láscar, Lastarria, Tupungatito, Planchón-Peteroa, Nevados de Chillán, Copahue, Llaima, Villarrica,
Puyehue-Cordón Caulle y Chaitén. Son los que MIROVA también vigila, y por eso se conoce su grilla.

El nombre es `<Volcan>_<AAAAMMDD>_<HHMM>_<SENSOR>.tif`, con la hora en UTC. Los terminados en `_750` son VIIRS a 750 m;
los demás VIIRS son a 375 m; MODIS es a 1 km.

## Qué trae cada archivo

| Banda | Nombre | Unidad | Qué es |
|---|---|---|---|
| 1 | `MIR_radiancia` | W m⁻² sr⁻¹ µm⁻¹ | Infrarrojo medio, donde más se nota un foco muy caliente aunque ocupe una parte chica del píxel |
| 2 | `TIR_radiancia` | W m⁻² sr⁻¹ µm⁻¹ | Infrarrojo térmico, que sigue la temperatura general del suelo y las nubes |
| 3 | `NTI` | sin unidad | Índice térmico normalizado: (MIR - TIR) / (MIR + TIR). Más cerca de cero, más caliente |
| 4 | `alertado` | 1 o 0 | 1 donde el detector marcó el píxel como anómalo |

| Sensor | MIR | TIR | Celda |
|---|---|---|---|
| VIIRS 375 m | I04 (3,74 µm) | I05 (11,45 µm) | 375 m |
| VIIRS 750 m | M13 (4,05 µm) | M15 (10,763 µm) | 750 m |
| MODIS | B22 (3,959 µm), y B21 donde B22 satura | B31 (11,03 µm) | 1.000 m |

Las longitudes de onda son las que usa el cálculo. La proyección es UTM (EPSG:32718 o 32719). Donde no hay dato el valor
es NaN. Las etiquetas del archivo dicen satélite, hora, gránulo de NASA, versión del producto (NRT o Standard), versión
del código, potencia radiada (VRP, en MW) y ángulos del satélite y del Sol.

## Cómo verlo en QGIS

Como trae varias bandas, QGIS puede abrirlo como una imagen en colores que no significa nada. En Propiedades, Simbología,
elige «Unibanda pseudocolor» y la banda 1, 2 o 3.

## Límites

- Los valores están interpolados a la grilla fija de MIROVA. No son los píxeles originales del satélite: un foco chico
  aparece repartido entre celdas vecinas.
- No hay corrección atmosférica ni máscara de nubes. Una nube tapa el calor del volcán.
- De día, el infrarrojo medio incluye luz del Sol reflejada.
- En VIIRS 375 m, una muestra saturada entra con el valor tope del sensor, que no es una medición. La etiqueta
  `MUESTRAS_SATURADAS_AL_TECHO` dice cuántas hay.
- Un píxel alertado no siempre es volcánico: puede ser un incendio, una fuente industrial o un falso positivo.
- Una pasada se publica primero con el producto NRT de NASA y después se reemplaza por el Standard, con el mismo nombre.
- Puede faltar alguna pasada: si su archivo no se alcanza a guardar, no se vuelve a generar.

## De dónde sale

- **Datos:** NASA. MODIS Nivel 1B (Terra y Aqua) y VIIRS Nivel 1B (Suomi NPP, NOAA-20 y NOAA-21), de LAADS DAAC y LANCE.
- **Método:** el detector sigue el código que publicó MIROVA (Middle InfraRed Observation of Volcanic Activity,
  Universidad de Turín, [mirovaweb.it](https://www.mirovaweb.it/)) para VIIRS 750 m, de Diego Coppola,
  [doi:10.17605/OSF.IO/ZM62W](https://doi.org/10.17605/OSF.IO/ZM62W), adaptado a los otros dos sensores. La grilla es la
  de los GeoTIFF que MIROVA publicaba. Referencias: Coppola et al. (2016),
  [doi:10.1144/SP426.5](https://doi.org/10.1144/SP426.5), y Campus et al. (2022),
  [doi:10.3390/s22051713](https://doi.org/10.3390/s22051713). MIROVA no participa en este repositorio ni revisa sus
  resultados.
- **Proceso:** el NRT de VRP-chile deja la grilla de cada pasada nueva en un artefacto temporal, y `recoger.py` la
  convierte aquí cada hora. No se interpola ni se corrige nada en este paso.

Código bajo AGPL-3.0-or-later y archivos derivados bajo CC BY 4.0, igual que VRP-chile. Los datos de NASA y el método de MIROVA conservan sus
propias condiciones.
