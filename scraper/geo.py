"""Geolocalización aproximada de licitaciones para la sección MAPA.

Orden de preferencia:
  1. proyecto vinculado (coordenadas de proyectos.json)
  2. municipio del órgano de contratación cuando es un ayuntamiento
  3. término municipal citado en el objeto ("t.m. de X", "término municipal de X")
  4. municipio citado en el objeto (fuera del nombre de la línea ferroviaria)
  5. provincia citada en el objeto ("(Guipúzcoa)", "provincia de X")
  6. código NUTS del lugar de ejecución (provincia o comunidad)
  7. lugar de ejecución declarado en la PLACSP (nombre de provincia o comunidad)
Devuelve None si no hay ninguna pista fiable.
Cartografía de referencia: IGN (es-atlas), puntos interiores de cada polígono.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_G = json.loads((_HERE / "geo_es.json").read_text(encoding="utf-8"))


def _n(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in nfkd if not unicodedata.combining(c)).lower()
    return " " + re.sub(r"[^a-z0-9]+", " ", t).strip() + " "


PROV = {k: (v["n"].split("/")[0], tuple(v["c"])) for k, v in _G["prov"].items() if k != "54"}
CCAA = {k: (v["n"].split("/")[0], tuple(v["c"])) for k, v in _G["ccaa"].items() if k != "20"}

# NUTS 3 -> provincia INE ; NUTS 2 -> comunidad INE
NUTS3 = {
    "ES111": "15", "ES112": "27", "ES113": "32", "ES114": "36", "ES120": "33", "ES130": "39",
    "ES211": "01", "ES212": "20", "ES213": "48", "ES220": "31", "ES230": "26", "ES241": "22",
    "ES242": "44", "ES243": "50", "ES300": "28", "ES411": "05", "ES412": "09", "ES413": "24",
    "ES414": "34", "ES415": "37", "ES416": "40", "ES417": "42", "ES418": "47", "ES419": "49",
    "ES421": "02", "ES422": "13", "ES423": "16", "ES424": "19", "ES425": "45", "ES431": "06",
    "ES432": "10", "ES511": "08", "ES512": "17", "ES513": "25", "ES514": "43", "ES521": "03",
    "ES522": "12", "ES523": "46", "ES531": "07", "ES532": "07", "ES533": "07", "ES611": "04",
    "ES612": "11", "ES613": "14", "ES614": "18", "ES615": "21", "ES616": "23", "ES617": "29",
    "ES618": "41", "ES620": "30", "ES630": "51", "ES640": "52", "ES703": "38", "ES704": "35",
    "ES705": "35", "ES706": "38", "ES707": "38", "ES708": "35", "ES709": "38",
}
NUTS2 = {
    "ES11": "12", "ES12": "03", "ES13": "06", "ES21": "16", "ES22": "15", "ES23": "17", "ES24": "02",
    "ES30": "13", "ES41": "07", "ES42": "08", "ES43": "11", "ES51": "09", "ES52": "10", "ES53": "04",
    "ES61": "01", "ES62": "14", "ES63": "18", "ES64": "19", "ES70": "05",
}

# Nombres de provincia y variantes habituales -> código INE
PROV_ALIAS: dict[str, str] = {}
for code, raw in _G["prov"].items():
    if code == "54":
        continue
    for part in raw["n"].split("/"):
        PROV_ALIAS[_n(part)] = code
for alias, code in {
    "alava": "01", "araba": "01", "alicante": "03", "baleares": "07", "illes balears": "07",
    "islas baleares": "07", "mallorca": "07", "menorca": "07", "ibiza": "07", "eivissa": "07",
    "castellon": "12", "la coruna": "15", "coruna": "15", "a coruna": "15", "gerona": "17",
    "guipuzcoa": "20", "gipuzkoa": "20", "lerida": "25", "orense": "32", "vizcaya": "48", "bizkaia": "48",
    "gran canaria": "35", "lanzarote": "35", "fuerteventura": "35", "tenerife": "38", "la palma": "38",
    "la gomera": "38", "el hierro": "38", "rioja": "26", "navarra": "31", "asturias": "33",
    "cantabria": "39", "valencia": "46", "murcia": "30", "madrid": "28",
}.items():
    PROV_ALIAS[_n(alias)] = code

CCAA_ALIAS: dict[str, str] = {}
for code, raw in _G["ccaa"].items():
    if code == "20":
        continue
    for part in raw["n"].split("/"):
        CCAA_ALIAS[_n(part)] = code
for alias, code in {"andalucia": "01", "aragon": "02", "catalunya": "09", "cataluna": "09",
                    "comunidad valenciana": "10", "pais vasco": "16", "euskadi": "16",
                    "castilla y leon": "07", "castilla la mancha": "08", "galicia": "12",
                    "extremadura": "11", "canarias": "05"}.items():
    CCAA_ALIAS[_n(alias)] = code

# Municipios: nombre normalizado -> [(lat, lon, prov, nombre)]
MUN: dict[str, list[tuple[float, float, str, str]]] = {}
_SKIP_MUN = re.compile(r"^(comunidad|ledania|faceria|mancomunidad|parzoneria|sierra de|monte)\b|\d|,", re.I)
for name, lat, lon, prov in _G["mun"]:
    if _SKIP_MUN.search(_n(name).strip()) or _SKIP_MUN.search(name):
        continue
    for part in name.split("/"):
        key = _n(part)
        MUN.setdefault(key, []).append((lat, lon, prov, part.strip()))

# Palabras corrientes que también son nombres de municipio: no se usan en la búsqueda libre
STOP_MUN = {_n(w) for w in """
campo fuentes ronda prado torre puente valle ribera rivera granja calzada castillo iglesia villa mesas
robles pinos santos molinos olivares arroyo cuevas centro pozos salas paredes palomares cabanas
estacion tramo linea norte sur oeste este real nueva nuevo mayor plaza puerto playa montes monte
rubio santa santo vega vegas viso olmos moral moraleda serrada sierra rosal carrascal carrion
almenara colmenar castellar navas barrios campos cerezo nava villar lago lagos tapia toral torres
mina minas presa canal canales rio rios pena penas alameda paterna vilches cabezon villanueva
""".split()} | {_n("la estación"), _n("el puerto"), _n("los santos"), _n("san juan"), _n("santiago")}

LINEA_RE = re.compile(r"\b(lineas?|linia|linies)\b[^.;()]*?(?=\b(tramo|trayecto|tram|trajecte|entre|pp kk|p k|pk|en el|en la|a su paso)\b|[.;()]|$)", re.I)
TM_RE = re.compile(r"\b(?:t\.?\s?m\.?|termino municipal|terme municipal|termino de|municipio de|concello de|localidad de)\s+(?:de\s+)?([A-ZÁÉÍÓÚÑÇÀÈÒ][\wÁÉÍÓÚÑÇÀÈÒáéíóúñçàèòüï'’\- ]{2,40})")
ORG_MUN_RE = re.compile(r"\b(?:ayuntamiento|ajuntament|concello|udala|ayto\.?|excmo\.? ayuntamiento)\s+(?:de\s+|d'|d’|del\s+)?([\wÁÉÍÓÚÑÇÀÈÒáéíóúñçàèòüï'’\- ]{2,40}?)(?:\s*\(|\s*[-–]|$|,|\.)", re.I)
PAREN_RE = re.compile(r"\(([^()]{3,45})\)")
PROVDE_RE = re.compile(r"\bprovincias?\s+de\s+([\wáéíóúñü ]{3,30})", re.I)


def _mun_lookup(name: str, prov_hint: str | None = None):
    hits = MUN.get(_n(name))
    if not hits:
        return None
    if prov_hint:
        hits2 = [h for h in hits if h[2] == prov_hint]
        if hits2:
            hits = hits2
    if len(hits) != 1:
        return None
    return hits[0]


def _prov_in(text_n: str) -> str | None:
    for alias, code in sorted(PROV_ALIAS.items(), key=lambda kv: -len(kv[0])):
        if alias in text_n:
            return code
    return None


def _deaccent(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c))


THING_RE = re.compile(
    r"\b(?:tunel(?:es)?|calle|c/|avda\.?|avenida|paseo|plaza|glorieta|distrito|barrio|provincia|comunidad|estacion|"
    r"carretera|embalse|rio|canal|puerto|hospital|parque|ronda|pozo|mina|galeria)\b"
    r"(?:\s+(?:n\.?\s?[ºo°]?\s*\d+|este|oeste|norte|sur|\d+))?"
    r"\s+(?:de\s+la\s+|de\s+los\s+|de\s+las\s+|del\s+|de\s+|d')?[A-Za-z][\w'.]*(?:\s+[A-Z][\w'.]*){0,2}", re.I)
PAIR_RE = re.compile(r"\b[A-Z][\w.]+(?:\s[A-Z][\w.]+)?\s?[-–]\s?[A-Z][\w.]+(?:[-–][A-Z][\w.]+)*")
CTX_TRAMO = re.compile(r"(tramo|trayecto|tram|trajecte|entre|subtramo)\s*[:.]?\s*$", re.I)


def _clean_for_scan(text: str) -> str:
    t = _deaccent(text)
    t = re.sub(r"\(([^()]{3,40})\)", lambda m: " " if _n(m.group(1)) in PROV_ALIAS else m.group(0), t)
    t = LINEA_RE.sub(" ", t)
    t = THING_RE.sub(" ", t)
    out, last = [], 0
    for m in PAIR_RE.finditer(t):
        if not CTX_TRAMO.search(t[max(0, m.start() - 14):m.start()]):
            out.append(t[last:m.start()]); out.append(" "); last = m.end()
    out.append(t[last:])
    return "".join(out)


def _scan_municipality(text: str):
    """Busca nombres de municipio en el texto (fuera de nombres de línea, túnel, calle...)."""
    clean = _clean_for_scan(text)
    letters = [c for c in clean if c.isalpha()]
    mostly_upper = sum(c.isupper() for c in letters) > 0.6 * max(1, len(letters))
    tn = _n(clean)
    best = None
    for m in re.finditer(r"[A-Za-z'’]+(?:[\s\-][A-Za-z'’]+){0,5}", clean):
        words = re.split(r"[\s\-]+", m.group(0))
        for i in range(len(words)):
            w = re.sub(r"^[ld]['’]", "", words[i], flags=re.I)
            if not w[:1].isupper() and not mostly_upper:
                continue
            for j in range(min(len(words), i + 6), i, -1):
                cand = " ".join(words[i:j])
                key = _n(cand)
                if key in STOP_MUN or len(key.strip()) < 5:
                    continue
                if mostly_upper and j - i == 1 and len(key.strip()) < 7:
                    continue
                hits = MUN.get(key)
                if hits and len(hits) == 1 and key in tn:
                    if best is None or len(key) > len(best[0]):
                        best = (key, hits[0])
                    break
    return best[1] if best else None


# Órganos de contratación de ámbito local o autonómico -> (nivel, código INE)
ORG_AREA = [
    (r"madrid calle 30|metro de madrid|empresa municipal de transportes de madrid", ("mun", "Madrid", "28")),
    (r"ferrocarril metropolita de barcelona|transports metropolitans de barcelona|barcelona sagrera", ("mun", "Barcelona", "08")),
    (r"canal de isabel ii", ("prov", "28")),
    (r"diputacion foral de bizkaia|bizkaiko foru|interbiak|metro bilbao|bilbao bizkaia", ("prov", "48")),
    (r"diputacion foral de gipuzkoa|gipuzkoako foru|bidegi", ("prov", "20")),
    (r"diputacion foral de alava|arabako foru", ("prov", "01")),
    (r"comunidad de madrid|consorcio regional de transportes de madrid", ("ccaa", "13")),
    (r"generalitat valenciana|ferrocarrils de la generalitat valenciana|metrovalencia", ("ccaa", "10")),
    (r"generalitat de catalunya|infraestructures ferroviaries de catalunya|ferrocarrils de la generalitat", ("ccaa", "09")),
    (r"junta de andalucia|agencia de obra publica de la junta", ("ccaa", "01")),
    (r"xunta de galicia", ("ccaa", "12")),
    (r"gobierno vasco|euskal trenbide sarea|eusko jaurlaritza|euskotren", ("ccaa", "16")),
    (r"generalitat valenciana|ferrocarrils de la generalitat valenciana|metrovalencia", ("ccaa", "10")),
    (r"principado de asturias", ("ccaa", "03")),
    (r"gobierno de cantabria", ("ccaa", "06")),
    (r"gobierno de aragon", ("ccaa", "02")),
    (r"junta de castilla y leon", ("ccaa", "07")),
    (r"junta de comunidades de castilla la mancha", ("ccaa", "08")),
    (r"junta de extremadura", ("ccaa", "11")),
    (r"region de murcia|comunidad autonoma de la region de murcia", ("ccaa", "14")),
    (r"gobierno de canarias", ("ccaa", "05")),
    (r"illes balears|islas baleares", ("ccaa", "04")),
    (r"gobierno de navarra|comunidad foral de navarra", ("ccaa", "15")),
    (r"gobierno de la rioja", ("ccaa", "17")),
]


def _org_area(org: str):
    o = _n(org)
    m = re.search(r"diputacion provincial de ([a-z ]{3,30}?)(?: |$)", o)
    if m:
        c = _prov_in(" " + m.group(1).strip() + " ")
        if c:
            return {"geo": list(PROV[c][1]), "geoPrec": "provincia", "geoLabel": PROV[c][0]}
    for pat, val in ORG_AREA:
        if re.search(pat, o):
            if val[0] == "mun":
                hit = _mun_lookup(val[1], val[2])
                return {"geo": [hit[0], hit[1]], "geoPrec": "municipio", "geoLabel": hit[3]}
            if val[0] == "prov":
                return {"geo": list(PROV[val[1]][1]), "geoPrec": "provincia", "geoLabel": PROV[val[1]][0]}
            return {"geo": list(CCAA[val[1]][1]), "geoPrec": "comunidad", "geoLabel": CCAA[val[1]][0]}
    return None


def geolocate(rec: dict, project_coords: dict) -> dict | None:
    """-> {"geo": [lat, lon], "geoPrec": ..., "geoLabel": ...} o None."""
    p = rec.get("grupo") or rec.get("proyecto")
    if p and p in project_coords:
        coords, label = project_coords[p]
        return {"geo": list(coords), "geoPrec": "proyecto", "geoLabel": label}

    title = rec.get("title") or ""
    text = f"{title}. {rec.get('obj') or ''}"
    org = rec.get("org") or ""
    tn = _n(text)
    prov_hint = _prov_in(_n(" ".join(PAREN_RE.findall(text)))) or (
        NUTS3.get((rec.get("nuts") or "")[:5]) if len(rec.get("nuts") or "") >= 5 else None)

    m = ORG_MUN_RE.search(org)
    if not m and re.match(r"\s*area de gobierno\b", _n(org)):
        hit = _mun_lookup("Madrid", "28")
        return {"geo": [hit[0], hit[1]], "geoPrec": "municipio", "geoLabel": "Madrid"}
    if m:
        hit = _mun_lookup(m.group(1).strip(), prov_hint)
        if hit:
            return {"geo": [hit[0], hit[1]], "geoPrec": "municipio", "geoLabel": hit[3]}

    for m in TM_RE.finditer(text):
        words = m.group(1).split()
        for j in range(len(words), 0, -1):
            hit = _mun_lookup(" ".join(words[:j]), prov_hint)
            if hit:
                return {"geo": [hit[0], hit[1]], "geoPrec": "municipio", "geoLabel": hit[3]}

    for inner in PAREN_RE.findall(text):
        for part in re.split(r"[,/]| y | i ", inner):
            hit = _mun_lookup(part.strip(), prov_hint) if _n(part) not in STOP_MUN else None
            if hit and _n(part) not in PROV_ALIAS:
                return {"geo": [hit[0], hit[1]], "geoPrec": "municipio", "geoLabel": hit[3]}

    hit = _scan_municipality(text)
    if hit and (not prov_hint or hit[2] == prov_hint):
        return {"geo": [hit[0], hit[1]], "geoPrec": "municipio", "geoLabel": hit[3]}

    code = None
    for inner in PAREN_RE.findall(text):
        code = code or PROV_ALIAS.get(_n(inner))
    m = PROVDE_RE.search(text)
    if not code and m:
        code = _prov_in(_n(m.group(1)))
    if not code:
        code = _prov_in(_n(_clean_for_scan(text))) if not re.search(r"\blinea", tn) else None
    if code and code in PROV:
        return {"geo": list(PROV[code][1]), "geoPrec": "provincia", "geoLabel": PROV[code][0]}

    nuts = (rec.get("nuts") or "").upper()
    if nuts[:5] in NUTS3:
        c = NUTS3[nuts[:5]]
        return {"geo": list(PROV[c][1]), "geoPrec": "provincia", "geoLabel": PROV[c][0]}
    lugar = _n(rec.get("lugar") or "")
    if lugar.strip():
        c = PROV_ALIAS.get(lugar)
        if c:
            return {"geo": list(PROV[c][1]), "geoPrec": "provincia", "geoLabel": PROV[c][0]}
        c = CCAA_ALIAS.get(lugar)
        if c:
            return {"geo": list(CCAA[c][1]), "geoPrec": "comunidad", "geoLabel": CCAA[c][0]}
    area = _org_area(org)
    if area and (area["geoPrec"] != "comunidad" or nuts[:4] not in NUTS2):
        return area
    if nuts[:4] in NUTS2:
        c = NUTS2[nuts[:4]]
        return {"geo": list(CCAA[c][1]), "geoPrec": "comunidad", "geoLabel": CCAA[c][0]}
    return None
