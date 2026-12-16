"""Agrupa cada licitación en un proyecto (sección MAPA).

1. Asignación manual en grupos.json (la mantiene la revisión semanal).
2. Proyecto de proyectos.json detectado por palabras clave (campo "proyecto").
3. Nombre derivado automáticamente del título de la licitación.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GRUPOS_JSON = ROOT / "grupos.json"


def _n(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in nfkd if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def load_grupos() -> dict:
    try:
        g = json.loads(GRUPOS_JSON.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        g = {}
    g.setdefault("asignaciones", {})
    g.setdefault("proyectos", {})
    return g


# --- nombre automático ---------------------------------------------------
_STATUS = re.compile(r"\s*[\(\[]?(adjudicada|formalizada|anulada|desierta)[\)\]]?\s*$|\s*[—–-]\s*correcci[oó]n de errores.*$", re.I)
_TAIL = re.compile(r"\s*[-–]?\s*\b(lot|lote)\s*\d+\b.*$|\s*\((ref|clau|clave)[^)]*\)|\s*\b(clau|clave)\s*:.*$|\s*\b\d+\s+lotes?\b.*$", re.I)
_LEAD = [
    r"^\s*[\w./-]*\d[\w./-]*;?\s+",  # códigos de expediente al inicio
    r"^(servicios? de )?asistencia t[eé]cnica (especializada )?(en t[uú]neles )?(para |al |a la )?(el |la )?(control|seguimiento|direcci[oó]n|redacci[oó]n|gesti[oó]n)[^:]*?\b(de |del )(las |los )?(obras? )?(del |de )?(proyecto )?(de |del )?(la |el |los |las )?",
    r"^(servicios?|contrato de servicios|contracte de serveis|consultor[ií]a y asistencia)( para| per a| de)? (la |l'|el )?(redacci[oó]n|redacci[oó]|direcci[oó]n|control|asistencia t[eé]cnica|assist[eè]ncia t[eè]cnica|realizaci[oó]n)[^:]{0,80}?\b(de |del |per a |para )(les |las |los |la |el )?(obras? |obres )?(de |del )?(proyecto |projecte )?(constructivo |de construcci[oó]n |constructiu )?(de |del |per a )?(la |el |les |los |las )?",
    r"^(ejecuci[oó]n de )?(las )?obras? (de ejecuci[oó]n )?(del |de los |de )?(proyectos? )?(de construcci[oó]n |constructivo |de )?(de |del |para )?(la |el |los |las )?",
    r"^execuci[oó] (d'obra |de les obres )(del |de )?(projecte )?(de |per a )?(la |el |les |l')?",
    r"^obres (de |del )?(la |el |les |l')?",
    r"^emergencia de las obras( y de los servicios)?( motivados)? por graves da[nñ]os en (el |los )?",
    r"^redacci[oó]n del proyecto (constructivo |de construcci[oó]n |de ejecuci[oó]n )?(de |del |para )?(la |el |los |las )?",
    r"^(el )?objeto del contrato (es|consiste en) (la )?(redacci[oó]n del proyecto constructivo correspondiente a |construcci[oó]n de )?(la |el )?",
    r"^proyecto (de |del )?(la |el )?",
]
_CUT = re.compile(r"\.\s|,\s*(en la l[ií]nea|en el|entre|pp\.?\s*kk|p\.?k\.?)|\s+punto kilom[eé]trico|\s*\(ref|:\s|;\s", re.I)


def derive_group(title: str) -> str:
    t = re.sub(r"\s+", " ", (title or "").replace("&nbsp;", " ")).strip()
    t = _STATUS.sub("", t)
    t = _TAIL.sub("", t)
    for pat in _LEAD:
        t2 = re.sub(pat, "", t, count=1, flags=re.I)
        if len(t2) >= 12:
            t = t2
    m = _CUT.search(t)
    if m and m.start() >= 12:
        t = t[:m.start()]
    t = t.strip(" .,;:-–\"“”'")
    if len(t) > 95:
        t = t[:95].rsplit(" ", 1)[0] + "…"
    return (t[:1].upper() + t[1:]) if t else (title or "Proyecto sin nombre")[:95]


def clase_of(rec: dict) -> str:
    """obra | ingenieria (siempre una de las dos)."""
    if rec.get("type") in ("obra", "ingenieria"):
        return rec["type"]
    cpv = str(rec.get("cpv") or "")
    if cpv.startswith("45"):
        return "obra"
    if cpv[:2] in ("71", "79", "72", "73"):
        return "ingenieria"
    if re.search(r"\b(servicio|servei|asistencia|assist[eè]ncia|redacci[oó]n|redacci[oó]|consultor|direcci[oó]n|control)\b", rec.get("title") or "", re.I):
        return "ingenieria"
    return "obra"


def apply_groups(records: list[dict], curated: set[str]) -> dict:
    """Pone rec['grupo'], rec['clase'] y ajusta rec['proyecto']. Devuelve estadísticas."""
    g = load_grupos()
    asig = g["asignaciones"]
    stats = {"manual": 0, "lista": 0, "auto": 0}
    auto_keys: dict[str, str] = {}
    for r in records:
        r["clase"] = clase_of(r)
        if r.get("id") in asig:
            name = asig[r["id"]]
            r["proyecto"] = name if name in curated else None
            r["grupo"] = name
            r["grupoAuto"] = False
            stats["manual"] += 1
        elif r.get("proyecto") in curated:
            r["grupo"] = r["proyecto"]
            r["grupoAuto"] = False
            stats["lista"] += 1
        else:
            name = derive_group(r.get("title") or "")
            key = _n(name)
            name = auto_keys.setdefault(key, name)
            r["grupo"] = name
            r["grupoAuto"] = True
            stats["auto"] += 1
    return stats
