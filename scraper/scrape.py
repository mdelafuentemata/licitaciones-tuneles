#!/usr/bin/env python3
"""
Scraper de licitaciones de túneles (obra civil + ingeniería) en España.

Fuentes
-------
1. PLACSP — datos abiertos de la Plataforma de Contratación del Sector Público
   (fuente principal). Dos feeds ATOM/CODICE que se actualizan a diario:
     · perfiles del contratante alojados en la Plataforma (Estado, ADIF,
       ayuntamientos, muchas CCAA…)
     · plataformas agregadas (Cataluña, Madrid, País Vasco, Andalucía, Galicia…)
   Cada anuncio trae estado (PUB/EV/ADJ/RES/ANUL), tipo de contrato, CPV,
   plazo e importe estructurados.
2. BOE — Sección V·A (fuente complementaria).

Clasificación (común a ambas fuentes)
-------------------------------------
  · Se descartan suministros, mantenimiento, limpieza, etc. (tipo de contrato
    o CPV) y las instalaciones electromecánicas (exclusiones del título).
  · OBRA       = contrato de obras con término de túnel en el objeto o CPV de túnel.
  · INGENIERÍA = contrato de servicios de ingeniería (CPV 71…) con término de
                 túnel en el objeto o CPV de túnel.
  · REVISAR    = obra/ingeniería cuyo objeto no menciona túnel pero coincide con
                 una palabra clave de un proyecto en curso (proyectos.json).
  Los términos de túnel se comparan por palabras completas, con exclusiones
  explícitas ("túnel de lavado", "galería de tiro", "soterramiento de línea
  eléctrica"…).

Variables de entorno
--------------------
  PLACSP_DAYS         días hacia atrás que se recorren en los feeds (def. 10)
  PLACSP_ZIP_MONTHS   si > 0, carga inicial desde los ZIP mensuales de los
                      últimos N meses (para recuperar lo que siga en plazo)
  PLACSP_MAX_PAGES    tope de páginas por feed (def. 400)
  BOE_DAYS            días del BOE que se revisan (def. 8)
  SOURCES             "boe,placsp" (def.)
  DRY_RUN             si "1", no escribe data.json (solo informa)

Ejecutado por GitHub Actions cada lunes (ver .github/workflows/scrape.yml).
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
import unicodedata
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geo import geolocate  # noqa: E402
from grupos import apply_groups, load_grupos  # noqa: E402

# =====================================================================
# CONFIGURACIÓN
# =====================================================================

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_JSON = REPO_ROOT / "data.json"
PROYECTOS_JSON = REPO_ROOT / "proyectos.json"

USER_AGENT = "tunnel-tenders-bot/2.0 (+https://github.com/mdelafuentemata/licitaciones-tuneles)"
SLEEP_BOE = 0.3

PLACSP_DAYS = int(os.environ.get("PLACSP_DAYS") or 10)
PLACSP_ZIP_MONTHS = int(os.environ.get("PLACSP_ZIP_MONTHS") or 0)
PLACSP_MAX_PAGES = int(os.environ.get("PLACSP_MAX_PAGES") or 400)
# Tiempo máximo para la PLACSP: si no responde, se sigue con lo descargado y se publica igualmente
PLACSP_BUDGET_MIN = float(os.environ.get("PLACSP_BUDGET_MIN") or 60)
PLACSP_DEADLINE = time.time() + PLACSP_BUDGET_MIN * 60


class PlacspTimeout(RuntimeError):
    pass


def _check_placsp_budget(url: str) -> None:
    if "contrataciondelestado" in url and time.time() > PLACSP_DEADLINE:
        raise PlacspTimeout(f"presupuesto de {PLACSP_BUDGET_MIN:.0f} min para la PLACSP agotado")
BOE_DAYS = int(os.environ.get("BOE_DAYS") or 8)
SOURCES = {s.strip() for s in (os.environ.get("SOURCES") or "boe,placsp").split(",")}
DRY_RUN = os.environ.get("DRY_RUN") == "1"

PLACSP_BASE = "https://contrataciondelsectorpublico.gob.es/sindicacion"
PLACSP_FEEDS = {
    "perfiles": {
        "atom": f"{PLACSP_BASE}/sindicacion_643/licitacionesPerfilesContratanteCompleto3.atom",
        "zip": f"{PLACSP_BASE}/sindicacion_643/licitacionesPerfilesContratanteCompleto3_{{ym}}.zip",
    },
    "agregadas": {
        "atom": f"{PLACSP_BASE}/sindicacion_1044/PlataformasAgregadasSinMenores.atom",
        "zip": f"{PLACSP_BASE}/sindicacion_1044/PlataformasAgregadasSinMenores_{{ym}}.zip",
    },
}

# CPV específicos de túnel / obra subterránea
TUNNEL_CPV = {
    "45221200": "Obras de túneles, pozos y pasos subterráneos",
    "45221240": "Construcción de túneles",
    "45221241": "Túneles de carretera",
    "45221242": "Túneles de ferrocarril",
    "45221243": "Túneles peatonales",
    "45221244": "Túneles para canales",
    "45221245": "Túneles subfluviales",
    "45221246": "Túneles submarinos",
    "45221247": "Trabajos de construcción de túneles",
    "45221248": "Revestimientos de túneles",
    "45221250": "Obra subterránea (excepto túneles y pozos)",
}

# Términos de túnel en el objeto (texto normalizado: minúsculas, sin tildes,
# signos sustituidos por espacios). Se comparan por palabra completa.
TUNNEL_RE = re.compile("|".join([
    r"\btunel\w*",                       # túnel, túneles, tuneladora, tunela (eu)…
    r"\bmicrotunel\w*",
    r"\bemboquille\w*",
    r"\bcaverna\w*",
    r"\bsoterra\w*( \w+){0,4} (via|vies|vias|ferroc\w*|ferrov\w*|tren|metro|autovia|autopista|avenida|avinguda|trafico|transit|estacio\w*|rodalies|cercanias|a \d+|m \d+)\b",
    r"\bgaleri(a|as|es) (de )?(servicio|servicios|visitable|visitables|evacuacion|emergencia|drenaje|acceso|seguridad|ataque|conduccion|cables|instalaciones|subterranea|subterranees|subterraneas|inspeccion)\b",
    r"\bpozos? de (ataque|ventilacion|emergencia|extraccion)\b",
    r"\bhinca de tub\w*",
    r"\bobras? subterrane\w*",
    r"\btrinchera cubierta\b",
]))

# Usos de esas palabras que NO son túneles de obra civil
NOT_TUNNEL_RE = re.compile("|".join([
    r"\btunel\w* (de |del |para |d )?(lavado|lavavajillas|cavitacion|viento|arrastre|secado|congelacion|frio|pintura|enfriamiento|horno|termorretractil|vapor|plasma|aerodinamico|hidrodinamico|rentat)\w*",
    r"\blavado\w*( \w+){0,3} tunel\w*",
    r"\bgaleria\w* de (tiro|arte|exposicion\w*|experimentacion)\b",
    r"\bsoterra\w*( \w+){0,4} (linea|lineas|linia|linies|electric\w*|tension|tensio|baja|media|cableado|contenedor\w*|contenidor\w*|residuos|residus|telecomunicacion\w*|telefonic\w*|alumbrado)\b",
    r"\bcontenedores? soterrad\w*",
    r"\btunel\w* (de |del )?(compost\w*)",
    r"\b(calles?|carrer|carrers|avenida|avinguda) (del |de )?tunel\w*",
]))

# Ámbito excluido (instalaciones, suministros, servicios no técnicos)
EXCLUSION_RE = re.compile(r"\b(" + "|".join([
    r"senalizacion", r"balizamiento", r"iluminacion", r"alumbrado", r"luminarias",
    r"cctv", r"megafonia", r"telecomunicaciones", r"fibra optica",
    r"proteccion contra incendios", r"contraincendios", r"deteccion de incendios",
    r"ventilacion electromecanica", r"alimentacion ininterrumpida", r"sai",
    r"catenaria", r"subestacion\w*", r"instalaciones de proteccion\w*",
    r"suministro\w*", r"limpieza", r"vigilancia presencial", r"responsable de seguridad",
    r"explotacion y mantenimiento", r"mantenimiento de las instalaciones",
    r"tren tierra", r"proteccion al tren",
    r"lineas? electric\w*", r"(baja|media|alta) tension", r"avifauna",
    r"pci", r"acometida\w*",
    r"subministrament\w*", r"senyal\w*", r"senaletica", r"centros? de transformacion", r"centres de transformacio",
    r"eficiencia energetica", r"gsm r", r"bloqueo telefonico", r"telemando", r"sistemas? de comunicacion\w*", r"trenzados?",
]) + r")\b")

PROC_CODES = {
    "1": "Abierto", "2": "Restringido", "3": "Negociado sin publicidad",
    "4": "Negociado con publicidad", "5": "Diálogo competitivo",
    "6": "Contrato menor", "7": "Derivado de acuerdo marco", "8": "Concurso de proyectos",
    "9": "Abierto simplificado", "10": "Asociación para la innovación",
    "11": "Derivado de asociación para la innovación", "12": "Basado en sistema dinámico",
    "13": "Licitación con negociación", "100": "Normas internas", "999": "Otros",
}
INSTALL_CPV_PREFIXES = {"4531", "4532", "4533", "4534", "4535", "4540", "4541", "4542", "4543", "4544", "4545"}
# Para 'revisar' por palabra clave de proyecto, el objeto debe hablar de infraestructura
INFRA_RE = re.compile(r"\b(metro|ferroc\w*|ferrov\w*|linea|linia|estacio\w*|rodalies|cercanias|tren|tramo|variante|subfluvial|bombeo|hidroelectric\w*|autovia|tunel\w*)\b")
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


# =====================================================================
# UTILIDADES
# =====================================================================

def strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower()


def norm(text: str) -> str:
    """Minúsculas, sin tildes, signos -> espacios, con espacios en los extremos."""
    return " " + re.sub(r"[^a-z0-9]+", " ", strip_accents(text)).strip() + " "


def http_get(url: str, stream: bool = False, accept: str = "*/*") -> requests.Response:
    """GET con reintentos (la PLACSP corta conexiones de forma intermitente)."""
    last = None
    for attempt in range(6):
        _check_placsp_budget(url)
        try:
            r = requests.get(url, headers={"User-Agent": USER_AGENT, "Accept": accept},
                             timeout=(30, 120 if "contrataciondelestado" in url else 300), stream=stream)
            if 400 <= r.status_code < 500 and r.status_code != 429:
                r.raise_for_status()  # error definitivo (p. ej. 404 de un BOE inexistente): sin reintentos
            r.raise_for_status()
            return r
        except requests.HTTPError as e:
            if e.response is not None and 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                raise
            last = e
            wait = 15 * (attempt + 1)
            print(f"  ! {e} en {url[:90]}… reintento en {wait}s", file=sys.stderr)
            time.sleep(wait)
            continue
        except Exception as e:  # noqa: BLE001
            last = e
            if isinstance(e, PlacspTimeout):
                raise
            wait = 15 * (attempt + 1)
            print(f"  ! {type(e).__name__} en {url[:90]}… reintento en {wait}s", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"No se pudo descargar {url}: {last}")


def ft(el, path: str) -> str:
    if el is None:
        return ""
    x = el.find(path)
    return (x.text or "").strip() if x is not None and x.text else ""


def parse_dt(s: str):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:  # noqa: BLE001
        return None


def deadline_text(date_str: str, time_str: str = "") -> str:
    try:
        y, m, d = (int(p) for p in date_str.split("-"))
        hhmm = time_str[:5] if time_str else ""
        return f"{d} {MESES[m - 1]} {y}" + (f", {hhmm}" if hhmm else "")
    except Exception:  # noqa: BLE001
        return date_str or "—"


def org_group_for(text: str) -> str:
    n = strip_accents(text)
    if "adif" in n:
        return "adif"
    if "carreteras" in n:
        return "dgc"
    if "confederacion hidrografica" in n:
        return "chs"
    return ""


def cpv_label(code: str) -> str:
    return f"{code} ({TUNNEL_CPV[code]})" if code in TUNNEL_CPV else code


def norm_expediente(exp: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (exp or "").upper())


# =====================================================================
# PALABRAS CLAVE DE PROYECTOS (proyectos.json)
# =====================================================================

def load_projects() -> list[tuple[str, list[str]]]:
    """[(nombre del proyecto, [palabras clave normalizadas])] desde proyectos.json."""
    out = []
    try:
        data = json.loads(PROYECTOS_JSON.read_text(encoding="utf-8"))
        for cat in data.get("categorias", []):
            for p in cat.get("proyectos", []):
                kws = [norm(k).strip() for k in p.get("keywords", []) if k and len(k.strip()) >= 4]
                if kws:
                    out.append((p.get("nombre", ""), kws))
    except Exception as e:  # noqa: BLE001
        print(f"  ! No se pudieron leer las keywords de proyectos.json: {e}", file=sys.stderr)
    return out


PROJECTS = load_projects()
PROJECT_KEYWORDS = sorted({k for _, kws in PROJECTS for k in kws})


def match_project(text: str) -> str | None:
    t = norm(text)
    for name, kws in PROJECTS:
        if any(f" {k} " in t for k in kws):
            return name
    return None


def has_project_keyword(text: str) -> bool:
    return match_project(text) is not None


# =====================================================================
# CLASIFICACIÓN COMÚN
# =====================================================================

def tunnel_hit(title: str) -> bool:
    t = norm(title)
    t = NOT_TUNNEL_RE.sub(" ", t)
    return bool(TUNNEL_RE.search(t))


def kind_from_cpv(cpvs: list[str]) -> str | None:
    if not cpvs:
        return None
    c = cpvs[0]
    if c.startswith("45"):
        return "obra"
    if c.startswith("71"):
        return "servicios"
    return "otro"


def classify(title: str, cpvs: list[str], kind: str | None) -> dict | None:
    """kind: 'obra' | 'servicios' | 'suministro' | 'otro' | None (desconocido)."""
    t = norm(title)
    if EXCLUSION_RE.search(t):
        return None
    if cpvs and cpvs[0][:4] in INSTALL_CPV_PREFIXES:
        return None  # obras de instalaciones / acabados (electricidad, telecom, fachadas…)
    hit = tunnel_hit(title)
    tcpv = any(c in TUNNEL_CPV for c in cpvs)
    proj = match_project(title)
    # Para 'revisar' (solo coincide la palabra clave del proyecto) exigimos CPV
    # de ingeniería civil o de servicios técnicos: fuera edificación, urbanización
    # menor, cementerios, etc.
    if proj and not hit and not tcpv and not INFRA_RE.search(t):
        proj = None
    if proj and not hit and not tcpv:
        if not any(c[:4] in ("4500", "4520", "4522", "4523", "4524", "4525", "4526") or c.startswith("71")
                   for c in cpvs):
            proj = None

    if kind == "obra":
        if hit or tcpv:
            return {"type": "obra", "confidence": "alta" if (hit and tcpv) else "media", "proyecto": proj}
        if proj:
            return {"type": "revisar", "confidence": "baja", "proyecto": proj}
        return None
    if kind == "servicios":
        if not any(c.startswith("71") for c in cpvs):
            return None  # servicios no técnicos (mantenimiento, limpieza, transporte…)
        if hit or tcpv:
            return {"type": "ingenieria", "confidence": "alta" if hit else "media", "proyecto": proj}
        if proj:
            return {"type": "revisar", "confidence": "baja", "proyecto": proj}
        return None
    if kind is None and hit:
        return {"type": "revisar", "confidence": "baja", "proyecto": proj}
    return None


# =====================================================================
# FUENTE 1: PLACSP
# =====================================================================

def next_link(root) -> str | None:
    for link in root.findall("{*}link"):
        if link.get("rel") == "next":
            return link.get("href")
    return None


def walk_atom(url: str, since: datetime):
    """Recorre la cadena de páginas ATOM (de más nueva a más antigua) hasta 'since'."""
    nxt, pages = url, 0
    while nxt and pages < PLACSP_MAX_PAGES:
        root = ET.fromstring(http_get(nxt).content)
        pages += 1
        entries = root.findall("{*}entry")
        newest = None
        for e in entries:
            up = parse_dt(ft(e, "{*}updated"))
            if up and (newest is None or up > newest):
                newest = up
            if up and up < since:
                continue
            yield e
        if entries and newest and newest < since:
            break
        nxt = next_link(root)
    print(f"   {pages} páginas recorridas")


def months_back(n: int) -> list[str]:
    now = datetime.now(timezone.utc)
    y, m, out = now.year, now.month, []
    for _ in range(n):
        out.append(f"{y}{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out


def walk_zip(url: str):
    """Itera las entradas de todos los ficheros .atom de un ZIP mensual."""
    with tempfile.TemporaryFile() as f:
        r = http_get(url, stream=True)
        size = 0
        for chunk in r.iter_content(1 << 20):
            _check_placsp_budget(url)
            f.write(chunk)
            size += len(chunk)
        print(f"   ZIP {size / 1e6:.0f} MB")
        f.seek(0)
        with zipfile.ZipFile(f) as z:
            names = [n for n in z.namelist() if n.endswith(".atom")]
            print(f"   {len(names)} ficheros .atom")
            for name in names:
                with z.open(name) as fh:
                    for _ev, el in ET.iterparse(fh, events=("end",)):
                        if el.tag.endswith("}entry"):
                            yield el
                            el.clear()


def parse_placsp_entry(e, feed: str) -> tuple[str, datetime | None, dict | None, str] | None:
    """-> (id, updated, registro|None, estado) o None si no es una licitación."""
    eid = ft(e, "{*}id")
    if not eid:
        return None
    num = eid.rstrip("/").split("/")[-1]
    rid = f"placsp-{feed[:3]}-{num}"
    updated = parse_dt(ft(e, "{*}updated"))
    cfs = e.find("{*}ContractFolderStatus")
    if cfs is None:
        return None
    estado = ft(cfs, "{*}ContractFolderStatusCode")
    pp = cfs.find("{*}ProcurementProject")
    title = ft(pp, "{*}Name") or ft(e, "{*}title")
    cpvs = [x.text.strip() for x in cfs.iter() if x.tag.endswith("}ItemClassificationCode") and x.text]
    cpvs = list(dict.fromkeys(cpvs))

    # Filtro barato antes de extraer el resto
    if not (tunnel_hit(title) or any(c in TUNNEL_CPV for c in cpvs) or has_project_keyword(title)):
        return (rid, updated, None, "IGNORAR")
    if estado in ("ANUL", "PRE"):
        return (rid, updated, None, estado)

    tcode = ft(pp, "{*}TypeCode")
    kind = {"3": "obra", "31": "obra", "32": "obra", "2": "servicios", "22": "servicios",
            "1": "suministro"}.get(tcode) or kind_from_cpv(cpvs)
    cls = classify(title, cpvs, kind)
    if not cls:
        return (rid, updated, None, "IGNORAR")

    lcp = cfs.find("{*}LocatedContractingParty")
    org = ft(lcp, "{*}Party/{*}PartyName/{*}Name")
    agent = ft(lcp, "{*}Party/{*}AgentParty/{*}PartyName/{*}Name")
    if agent and strip_accents(agent) not in strip_accents(org):
        org_full = f"{org} ({agent})"
    else:
        org_full = org
    importe = ft(pp, "{*}BudgetAmount/{*}TaxExclusiveAmount") or ft(pp, "{*}BudgetAmount/{*}EstimatedOverallContractAmount")
    lugar = ft(pp, "{*}RealizedLocation/{*}CountrySubentity")
    nuts = ft(pp, "{*}RealizedLocation/{*}CountrySubentityCode")
    loc = lugar or ft(lcp, "{*}Party/{*}PostalAddress/{*}CityName")
    winner = ft(cfs, "{*}TenderResult/{*}WinningParty/{*}PartyName/{*}Name")
    dur_el = pp.find("{*}PlannedPeriod/{*}DurationMeasure") if pp is not None else None
    duracion = ""
    if dur_el is not None and dur_el.text:
        unit = {"MON": "meses", "DAY": "días", "ANN": "años"}.get(dur_el.get("unitCode", ""), dur_el.get("unitCode", ""))
        duracion = f"{dur_el.text.strip()} {unit}".strip()
    tp = cfs.find("{*}TenderingProcess")
    end_date = ft(tp, "{*}TenderSubmissionDeadlinePeriod/{*}EndDate")
    end_time = ft(tp, "{*}TenderSubmissionDeadlinePeriod/{*}EndTime")
    issue = ""
    for x in cfs.iter():
        if x.tag.endswith("}IssueDate") and x.text:
            issue = x.text.strip()
            break
    link_el = e.find("{*}link")
    principal = next((c for c in cpvs if c in TUNNEL_CPV), cpvs[0] if cpvs else "")
    try:
        importe_f = float(importe) if importe else None
    except ValueError:
        importe_f = None

    rec = {
        "id": rid,
        "fuente": "PLACSP",
        "type": cls["type"],
        "confidence": cls["confidence"],
        "proyecto": cls.get("proyecto"),
        "title": title,
        "org": org_full,
        "orgGroup": org_group_for(f"{org} {agent}"),
        "expediente": ft(cfs, "{*}ContractFolderID"),
        "location": loc,
        "lugar": lugar,
        "nuts": nuts,
        "adjudicatario": winner or None,
        "deadline": f"{end_date}T{(end_time or '23:59:59')[:8]}" if end_date else None,
        "deadlineText": deadline_text(end_date, end_time) if end_date else "—",
        "importe": importe_f,
        "duracion": duracion,
        "proc": PROC_CODES.get(ft(tp, "{*}ProcedureCode"), ""),
        "cpv": cpv_label(principal),
        "obj": "",
        "historical": False,
        "estado": estado,
        "awarded": estado in ("ADJ", "RES"),
        "cerrada": estado in ("EV", "ADJ", "RES"),
        "published": issue,
        "updated": updated.isoformat() if updated else "",
        "boeUrl": None,
        "placspUrl": link_el.get("href") if link_el is not None else None,
    }
    return (rid, updated, rec, estado)


def scrape_placsp() -> tuple[dict, set]:
    """-> ({id: registro más reciente}, {ids anulados/sin interés a eliminar})."""
    best: dict[str, tuple[datetime | None, dict | None, str]] = {}
    since = datetime.now(timezone.utc) - timedelta(days=PLACSP_DAYS)

    def consider(parsed):
        if not parsed:
            return
        rid, up, rec, estado = parsed
        if estado == "IGNORAR":
            return
        prev = best.get(rid)
        if prev is None or (up and prev[0] and up > prev[0]) or (prev[0] is None):
            best[rid] = (up, rec, estado)

    for feed, urls in PLACSP_FEEDS.items():
        print(f"-- PLACSP {feed} --")
        if PLACSP_ZIP_MONTHS > 0:
            for ym in reversed(months_back(PLACSP_ZIP_MONTHS)):
                print(f"   ZIP {ym}")
                try:
                    for e in walk_zip(urls["zip"].format(ym=ym)):
                        consider(parse_placsp_entry(e, feed))
                except Exception as ex:  # noqa: BLE001
                    print(f"  ! ZIP {ym} no disponible: {ex}", file=sys.stderr)
        try:
            for e in walk_atom(urls["atom"], since):
                consider(parse_placsp_entry(e, feed))
        except Exception as ex:  # noqa: BLE001
            print(f"  ! Feed {feed} interrumpido: {ex}", file=sys.stderr)

    keep = {rid: rec for rid, (_up, rec, _st) in best.items() if rec}
    drop = {rid for rid, (_up, rec, st) in best.items() if rec is None and st in ("ANUL",)}
    print(f"PLACSP: {len(keep)} licitaciones de túnel (de {len(best)} candidatas), {len(drop)} anuladas")
    return keep, drop


# =====================================================================
# FUENTE 2: BOE (Sección V·A)
# =====================================================================

def boe_summary_url(date: datetime) -> str:
    # Endpoint de datos abiertos del sumario por fecha (APIsumarioBOE.pdf)
    return f"https://www.boe.es/datosabiertos/api/boe/sumario/{date.strftime('%Y%m%d')}"


def boe_list(date: datetime) -> list[dict]:
    out = []
    try:
        r = http_get(boe_summary_url(date), accept="application/xml")
        time.sleep(SLEEP_BOE)
        root = ET.fromstring(r.text.strip())
    except Exception as e:  # noqa: BLE001
        print(f"  ! Sumario BOE {date:%Y-%m-%d}: {e}", file=sys.stderr)
        return out
    for seccion in root.iter("seccion"):
        if seccion.attrib.get("codigo", "") != "5A":   # V·A Contratación del Sector Público
            continue
        for item in seccion.iter("item"):
            aid = item.attrib.get("id", "") or ft(item, "identificador")
            titulo = ft(item, "titulo")
            if aid and titulo:
                out.append({"id": aid, "titulo": titulo})
    return out


TITLE_RE = re.compile(r"^Anuncio de (.+?) de:\s*(.+?)\.\s*Objeto:\s*(.+?)(?:\.?\s*Expediente:\s*(\S+?)\.?)?\s*$", re.S)


def split_boe_title(title: str) -> tuple[str, str, str, str]:
    """'Anuncio de licitación de: ORG. Objeto: X. Expediente: E.' -> (tipo, org, objeto, exp)."""
    m = TITLE_RE.match((title or "").strip())
    if not m:
        return "", "", (title or "").strip(), ""
    return m.group(1).strip(), m.group(2).strip(), m.group(3).strip(), (m.group(4) or "").strip()


def boe_cpvs(texto: str) -> list[str]:
    m = re.search(r"C[oó]digos?\s+CPV[^:]*:(.{0,700})", texto, re.I | re.S)
    zone = m.group(1) if m else ""
    return list(dict.fromkeys(re.findall(r"\b(\d{8})\b", zone)))


def boe_plazo(texto: str) -> tuple[str, str]:
    m = re.search(r"Hasta las (\d{1,2}):(\d{2}) horas? del (\d{1,2}) de (\w+) de (\d{4})", texto, re.I)
    if not m:
        return "", ""
    hh, mm, dd, mes, yyyy = m.groups()
    meses = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
             "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
    mn = meses.get(strip_accents(mes), 0)
    if not mn:
        return "", ""
    try:
        dt = datetime(int(yyyy), mn, int(dd), int(hh), int(mm))
    except ValueError:
        return "", ""
    return dt.isoformat(), deadline_text(dt.strftime("%Y-%m-%d"), f"{int(hh):02d}:{mm}")


def boe_importe(texto: str) -> float | None:
    m = re.search(r"Valor estimado[:\s]+([\d.,]+)\s*euros", texto, re.I)
    if not m:
        return None
    try:
        return float(m.group(1).replace(".", "").replace(",", "."))
    except ValueError:
        return None


BOE_NUTS_RE = re.compile(r"Lugar (?:del emplazamiento principal de las obras|principal de (?:prestaci[oó]n de los servicios|ejecuci[oó]n|entrega de los suministros))\s*:\s*(ES\w{0,3})", re.I)
BOE_WINNER_RE = re.compile(r"Adjudicatarios?:\s*12\.1\)\s*Nombre:\s*(.+?)\s*12\.\d\)", re.S)


def boe_record(aid: str, title_full: str, cpvs: list[str], texto: str = "", base: dict | None = None) -> dict | None:
    tipo_anuncio, org, objeto, exp = split_boe_title(title_full)
    if strip_accents(tipo_anuncio).startswith(("desistimiento", "renuncia", "anulacion")):
        return None
    cls = classify(objeto, cpvs, kind_from_cpv(cpvs))
    if not cls:
        return None
    rec = dict(base or {})
    rec.update({
        "id": aid.lower(),
        "fuente": "BOE",
        "type": cls["type"],
        "confidence": cls["confidence"],
        "proyecto": cls.get("proyecto"),
        "title": objeto,
        "obj": "",
        "placspUrl": None,
        "boeUrl": rec.get("boeUrl") or f"https://www.boe.es/diario_boe/txt.php?id={aid.upper()}",
    })
    if org:
        rec["org"] = org
    rec.setdefault("org", "")
    rec["orgGroup"] = org_group_for(rec["org"])
    rec["expediente"] = exp or rec.get("expediente") or aid.upper()
    rec["cpv"] = cpv_label(next((c for c in cpvs if c in TUNNEL_CPV), cpvs[0] if cpvs else "")) or rec.get("cpv", "")
    ta = strip_accents(tipo_anuncio)
    if ta.startswith(("formalizacion", "adjudicacion")):
        rec["awarded"] = True
        rec["cerrada"] = True
    if texto:
        dl_iso, dl_txt = boe_plazo(texto)
        rec["deadline"] = dl_iso or rec.get("deadline")
        rec["deadlineText"] = dl_txt or rec.get("deadlineText") or "—"
        rec["importe"] = boe_importe(texto) if boe_importe(texto) is not None else rec.get("importe")
        m = BOE_NUTS_RE.search(texto)
        if m:
            rec["nuts"] = m.group(1).upper()
        m = BOE_WINNER_RE.search(texto)
        if m:
            rec["adjudicatario"] = m.group(1).strip().rstrip(".")
    for k, v in {"location": "", "deadline": None, "deadlineText": "—", "importe": None, "duracion": "",
                 "proc": "", "historical": False}.items():
        rec.setdefault(k, v)
    return rec


def scrape_boe() -> dict:
    out = {}
    today = datetime.now(tz=timezone.utc).astimezone()
    for delta in range(0, BOE_DAYS):
        d = today - timedelta(days=delta)
        anuncios = boe_list(d)
        print(f"-- BOE {d:%Y-%m-%d}: {len(anuncios)} anuncios en V·A")
        for a in anuncios:
            _t, _o, objeto, _e = split_boe_title(a["titulo"])
            if not (tunnel_hit(objeto) or has_project_keyword(objeto)):
                continue
            try:
                r = http_get(f"https://www.boe.es/diario_boe/xml.php?id={a['id']}", accept="application/xml")
                time.sleep(SLEEP_BOE)
                root = ET.fromstring(r.text.strip())
            except Exception as e:  # noqa: BLE001
                print(f"  ! Detalle {a['id']}: {e}", file=sys.stderr)
                continue
            texto_el = root.find(".//texto")
            texto = " ".join("".join(texto_el.itertext()).split()) if texto_el is not None else ""
            titulo = ft(root.find(".//metadatos"), "titulo") or a["titulo"]
            rec = boe_record(a["id"], titulo, boe_cpvs(texto), texto)
            if rec:
                out[rec["id"]] = rec
                print(f"   + {rec['id']} [{rec['type']}] {rec['title'][:80]}")
    print(f"BOE: {len(out)} licitaciones de túnel")
    return out


# =====================================================================
# LIMPIEZA DE REGISTROS ANTIGUOS DEL BOE
# =====================================================================

def reclassify_legacy(t: dict) -> dict | None:
    """Vuelve a pasar los registros BOE ya guardados por el clasificador actual."""
    if t.get("historical"):
        return t
    if t.get("fuente") == "PLACSP":
        cpv = re.findall(r"\d{8}", t.get("cpv") or "")[:1]
        kind = {"obra": "obra", "ingenieria": "servicios"}.get(t["type"])
        if kind is None:  # revisar: deducimos del CPV
            kind = kind_from_cpv(cpv)
            kind = "servicios" if kind == "servicios" else ("obra" if kind == "obra" else None)
        if kind == "servicios" and cpv and not cpv[0].startswith("71"):
            cpv = ["71000000"] + cpv  # el CPV guardado es el principal; era un servicio técnico
        cls = classify(t.get("title", ""), cpv, kind)
        if not cls:
            return None
        t.update({"type": cls["type"], "confidence": cls["confidence"], "proyecto": cls.get("proyecto")})
        return t
    cpv = re.findall(r"\d{8}", t.get("cpv") or "")
    return boe_record(t["id"], t.get("title", ""), cpv[:1], base=t)


# =====================================================================
# MAIN
# =====================================================================

def main():
    print("== Scraper de licitaciones de túneles (PLACSP + BOE) ==")
    print(f"Fuentes: {sorted(SOURCES)} · PLACSP_DAYS={PLACSP_DAYS} · ZIP_MONTHS={PLACSP_ZIP_MONTHS} · DRY_RUN={DRY_RUN}")
    print(f"Palabras clave de proyectos (proyectos.json): {len(PROJECT_KEYWORDS)}")

    existing = json.loads(DATA_JSON.read_text(encoding="utf-8")) if DATA_JSON.exists() else {"tenders": []}
    by_id: dict[str, dict] = {}
    removed_legacy = 0
    for t in existing.get("tenders", []):
        r = reclassify_legacy(t)
        if r is None:
            removed_legacy += 1
            continue
        by_id[r["id"]] = r
    print(f"data.json: {len(existing.get('tenders', []))} registros, {removed_legacy} descartados al reclasificar")

    if "placsp" in SOURCES:
        keep, drop = scrape_placsp()
        for rid in drop:
            by_id.pop(rid, None)
        by_id.update(keep)
    if "boe" in SOURCES:
        by_id.update(scrape_boe())

    # Si una licitación está en la PLACSP y en el BOE, se queda la de la PLACSP
    placsp_exps = {norm_expediente(t.get("expediente")) for t in by_id.values()
                   if t.get("fuente") == "PLACSP" and len(norm_expediente(t.get("expediente"))) >= 5}
    dups = [rid for rid, t in by_id.items() if t.get("fuente") != "PLACSP"
            and norm_expediente(t.get("expediente")) in placsp_exps]
    for rid in dups:
        by_id.pop(rid)
    print(f"Duplicados BOE/PLACSP eliminados: {len(dups)}")

    # Varios anuncios BOE del mismo expediente (licitación + corrección de
    # errores, etc.): se queda el más reciente (mayor número de anuncio).
    groups: dict[str, list[str]] = {}
    for rid, t in by_id.items():
        if t.get("fuente") == "PLACSP" or t.get("historical"):
            continue
        key = norm_expediente(t.get("expediente"))
        if len(key) >= 5:
            groups.setdefault(key, []).append(rid)
    for rids in groups.values():
        if len(rids) < 2:
            continue
        # preferimos el clasificado (no 'revisar') y, a igualdad, el más reciente
        best = max(rids, key=lambda r: (by_id[r]["type"] != "revisar", r))
        for r in rids:
            if r != best:
                by_id.pop(r)

    final = sorted(by_id.values(), key=lambda t: (t.get("deadline") or ""), reverse=True)

    # Proyecto de cada licitación y geolocalización para la sección MAPA
    pcoords: dict = {}
    curated: set = set()
    try:
        for c in json.loads(PROYECTOS_JSON.read_text(encoding="utf-8")).get("categorias", []):
            for p in c.get("proyectos", []):
                curated.add(p["nombre"])
                if isinstance(p.get("coords"), list) and len(p["coords"]) == 2:
                    pcoords[p["nombre"]] = (p["coords"], p.get("ubicacion") or p["nombre"])
    except Exception as ex:  # noqa: BLE001
        print(f"  ! proyectos.json: {ex}", file=sys.stderr)
    for name, info in load_grupos().get("proyectos", {}).items():
        if isinstance(info.get("coords"), list) and len(info["coords"]) == 2:
            pcoords[name] = (info["coords"], info.get("ubicacion") or name)
    print("Agrupación en proyectos:", apply_groups(final, curated))
    from collections import Counter as _C
    gstats = _C()
    for t in final:
        for k in ("geo", "geoPrec", "geoLabel"):
            t.pop(k, None)
        g = geolocate(t, pcoords)
        if g:
            t.update(g)
        gstats[g["geoPrec"] if g else "sin ubicación"] += 1
    print("Geolocalización:", dict(gstats))
    from collections import Counter
    print("Resumen por tipo:", dict(Counter(t["type"] for t in final)))
    now = datetime.now()
    abiertas = [t for t in final if not t.get("cerrada") and not t.get("awarded") and t.get("deadline")
                and (parse_dt(t["deadline"]) or now).replace(tzinfo=None) >= now]
    print(f"En plazo: {len(abiertas)}")
    for t in abiertas[:60]:
        print(f"   · [{t['type']}] {t['deadlineText']} · {t['org'][:40]} · {t['title'][:90]}")

    if DRY_RUN:
        print("DRY_RUN: no se escribe data.json")
        return
    payload = {"lastUpdate": datetime.now(tz=timezone.utc).astimezone().isoformat(timespec="seconds"),
               "tenders": final}
    DATA_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"data.json escrito: {len(final)} licitaciones.")


if __name__ == "__main__":
    main()
