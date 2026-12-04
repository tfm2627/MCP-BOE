"""Verificación de citas legales contra el BOE consolidado.

get_article_at_date(law_id, article, date) devuelve el texto del artículo tal y como
estaba redactado en `date` y un estado sobre la cita en esa fecha:

    vigente         el artículo tenía contenido en esa fecha
    derogado        la norma o el artículo estaban derogados en esa fecha
    inexistente     el artículo no existe en una norma del BOE consolidado
    no_verificable  no se puede afirmar nada (ver `motivo`); equivale a "no sé"

Principio de diseño: ante cualquier duda se devuelve `no_verificable`, nunca
`vigente` ni `inexistente`. Quien consuma esto (tutor, generador de test) debe
tratar `no_verificable` como abstención.

`aun_no_vigente` es un motivo de `no_verificable`: el artículo estaba publicado
en la fecha pedida, pero todavía no había entrado en vigor.
Motivos de no_verificable
-------------------------
Todos significan "no sé". Se distinguen por lo que puede hacer quien llama:

    entrada_invalida     fecha, artículo o law_id mal formados: corregir la petición
    error_api            fallo de red o 5xx; es pasajero: se puede reintentar
    fuera_de_cobertura   la norma no está en el BOE consolidado (otro boletín, como
                         el RGPD en el DOUE, o 404). Es fijo: reintentar no sirve;
                         buscar en otra fuente. No significa que la norma no exista
    error_interno        excepción en este código (p. ej. la API cambió su formato);
                         queda en el log. No atribuirlo al BOE
    aun_no_vigente       publicado pero aún sin entrar en vigor; `siguiente_version`
                         da la fecha
    (resto)              el BOE responde pero falta un dato para decidir:
                         respuesta_vacia, sin_texto_en_norma, version_sin_fecha,
                         sin_version_en_fecha, version_sin_texto,
                         derogacion_sin_fecha, bloque_no_encontrado, bloque_ambiguo

Hoy ningún consumidor actúa según el motivo. Si al final todos se abstienen sin
más, el resto podría agruparse en un único motivo.

Antes de llamar, el agente puede usar `es_consultable` para descartar agendas,
planes o soluciones técnicas sin norma ni artículo.

Solo Bloque I:
Bloques y versiones
-------------------
En la API del BOE, un bloque es un fragmento de la norma (artículo, disposición,
título o preámbulo), no un bloque del temario. Se identifica con `block_id`:
'a21' suele ser el artículo 21 y 'da1' una disposición adicional.

Cada reforma añade una versión del bloque y conserva las anteriores. Se devuelve
la de `fecha_vigencia` más reciente que no supere la fecha pedida.
`vigente_desde` y `siguiente_version` son informativos, no estados.
"""

import json
import logging
import re
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional

from mcp.types import TextContent, Tool

from ..models.boe_models import validate_boe_identifier
from ..utils.http_client import APIError, BOEHTTPClient

logger = logging.getLogger(__name__)

# Heurística (no es un dato de la API): texto que indica artículo sin contenido.
_RE_DEROGADO = re.compile(r"\(?\s*(derogad[oa]s?|sin contenido|suprimid[oa]s?)\s*\)?\s*\.?", re.I)
# Marcado del BOE: notas al pie y encabezado del artículo.
_RE_NOTA = re.compile(r'<p\b[^>]*class="nota_pie[^"]*"[^>]*>.*?</p>', re.I | re.S)
_RE_ENCABEZADO = re.compile(r'<p\b[^>]*class="articulo"[^>]*>.*?</p>', re.I | re.S)

# Motivos de no_verificable
ERROR_API = "error_api"
ENTRADA_INVALIDA = "entrada_invalida"
RESPUESTA_VACIA = "respuesta_vacia"
SIN_TEXTO = "sin_texto_en_norma"
VERSION_SIN_FECHA = "version_sin_fecha"
SIN_VERSION_EN_FECHA = "sin_version_en_fecha"
VERSION_SIN_TEXTO = "version_sin_texto"
DEROGACION_SIN_FECHA = "derogacion_sin_fecha"
ERROR_INTERNO = "error_interno"
AUN_NO_VIGENTE = "aun_no_vigente"
BLOQUE_NO_ENCONTRADO = "bloque_no_encontrado"
BLOQUE_AMBIGUO = "bloque_ambiguo"
FUERA_DE_COBERTURA = "fuera_de_cobertura"

# Identificador con formato oficial (BOE, DOUE, BOJA...).
_RE_ID_OFICIAL = re.compile(r"[A-Z]{2,5}-[A-Z]-\d{4}-\d{1,6}")

_SUFIJOS = (
    r"(?:bis|ter|quater|quáter|quinquies|sexies|septies|octies|nonies|decies"
    r"|undecies|duodecies|terdecies|quaterdecies|quindecies)"
)
_RE_TITULO_ART = re.compile(rf"^\s*art(?:[íi]culo|\.)?\s*(\d+(?:\s*{_SUFIJOS}\b)?)", re.I)


# Numeración en letra ("Artículo treinta y dos", "Artículo primero"). Sin tildes.
_UNIDADES = "uno dos tres cuatro cinco seis siete ocho nueve".split()
_HASTA_29 = _UNIDADES + (
    "diez once doce trece catorce quince dieciseis diecisiete dieciocho diecinueve "
    "veinte veintiuno veintidos veintitres veinticuatro veinticinco veintiseis "
    "veintisiete veintiocho veintinueve"
).split()
_NUMEROS = {palabra: n for n, palabra in enumerate(_HASTA_29, 1)}
for _d, _decena in enumerate("treinta cuarenta cincuenta sesenta setenta ochenta noventa".split(), 3):
    _NUMEROS[_decena] = _d * 10
    _NUMEROS.update({f"{_decena} y {u}": _d * 10 + i for i, u in enumerate(_UNIDADES, 1)})
_NUMEROS.update({f"ciento {p}": 100 + n for p, n in list(_NUMEROS.items())})
_NUMEROS["cien"] = 100
_NUMEROS.update({p: n for n, p in enumerate(
    "primero segundo tercero cuarto quinto sexto septimo octavo noveno decimo undecimo duodecimo".split(), 1)})
# El número debe ir seguido de sufijo, puntuación o fin: "decimo tercero" no se lee como 10.
_RE_NUMERO_LETRA = re.compile(
    r"^(\s*(?:art(?:iculo|\.)?\s*)?)("
    + "|".join(sorted(_NUMEROS, key=len, reverse=True))
    + rf")(?=(?:\s+{_SUFIJOS})?\s*(?:[.:\-]|$))"
)


def _en_cifras(value: str) -> str:
    """Minúsculas, sin tildes y con el número inicial en cifras."""
    plano = "".join(
        c for c in unicodedata.normalize("NFD", value.lower()) if not unicodedata.combining(c)
    )
    return _RE_NUMERO_LETRA.sub(lambda m: m.group(1) + str(_NUMEROS[m.group(2)]), plano)


def _norm_date(value: str) -> str:
    """Acepta AAAAMMDD o YYYY-MM-DD y devuelve AAAAMMDD. Rechaza fechas inexistentes."""
    v = str(value).strip().replace("-", "")
    error = f"Fecha inválida: {value!r} (usa AAAAMMDD o YYYY-MM-DD)"
    if not re.fullmatch(r"\d{8}", v):
        raise ValueError(error)
    try:
        datetime.strptime(v, "%Y%m%d")  # descarta, p. ej., 20261345 o 20260230
    except ValueError:
        raise ValueError(error) from None
    return v


def es_consultable(law_id: Optional[str], article: Optional[str]) -> bool:
    """Filtro previo para el agente: ¿hay norma identificada y artículo que consultar?"""
    return bool(
        isinstance(law_id, str) and _RE_ID_OFICIAL.fullmatch(law_id)
        and isinstance(article, str) and article.strip()
    )


def _strip_html(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html or "")).strip()


def _fecha(v: Dict[str, Any], campo: str) -> str:
    return str(v.get(campo) or "").replace("-", "")


def _numero_en_titulo(block: Dict[str, Any]) -> Optional[str]:
    m = _RE_TITULO_ART.match(_en_cifras(str(block.get("titulo") or "")))
    return re.sub(r"\s+", "", m.group(1)) if m else None


def _numeracion_no_reconocida(block: Dict[str, Any]) -> bool:
    """Título de artículo cuyo número no sabemos leer ("único" no cuenta)."""
    titulo = _en_cifras(str(block.get("titulo") or "")).strip()
    return (
        titulo.startswith("art")
        and _numero_en_titulo(block) is None
        and not re.match(r"art\w*\.?\s*unico\b", titulo)
    )


class CitationTools:
    """Tool get_article_at_date(law_id, article, date)."""

    def __init__(self, http_client: BOEHTTPClient):
        self.client = http_client

    def get_tools(self) -> List[Tool]:
        return [
            Tool(
                name="get_article_at_date",
                description=(
                    "Obtiene un artículo tal como estaba en una fecha. Devuelve el estado de la "
                    "cita en esa fecha (vigente, derogado, inexistente, no_verificable), el texto "
                    "aplicable en esa fecha, vigente_desde y siguiente_version. Si el estado es "
                    "no_verificable, el campo motivo explica por qué y no debe tratarse como "
                    "ni vigente ni inexistente. No la uses para agendas, planes o soluciones "
                    "técnicas que no tengan norma y artículo."
                ),
                inputSchema={
                    "type": "object",
                    "properties": {
                        "law_id": {
                            "type": "string",
                            "pattern": "^[A-Z]{2,5}-[A-Z]-\\d{4}-\\d{1,6}$",
                            "description": "Identificador oficial (ej: 'BOE-A-2015-10566'). Solo se verifica el BOE consolidado.",
                        },
                        "article": {
                            "type": "string",
                            "description": "Número de artículo (ej: '21', '21 bis') o ID de bloque (ej: 'a21', 'da1')",
                        },
                        "date": {
                            "type": "string",
                            "description": "Fecha de referencia, AAAAMMDD o YYYY-MM-DD",
                        },
                    },
                    "required": ["law_id", "article", "date"],
                    "additionalProperties": False,
                },
            )
        ]

    @staticmethod
    def _block_id(article: str) -> str:
        if not isinstance(article, str):
            raise ValueError(f"Artículo no reconocido: {article!r}")
        a = _en_cifras(article.strip())
        a = re.sub(r"^art(iculo|\.)?\s*", "", a)
        a = re.sub(r"\s+", "", a)
        if re.fullmatch(r"(a\d|da|dt|dd|df)[\w-]*", a):   # ya es ID de bloque
            return a
        if re.match(r"\d", a):
            return "a" + a                                # "21 bis" -> "a21bis"
        raise ValueError(f"Artículo no reconocido: {article!r}")

    @staticmethod
    def _buscar_bloques(texto: List[Dict[str, Any]], block_id: str) -> List[Dict[str, Any]]:
        """Para un artículo manda el título; el ID solo sirve si no lo contradice."""
        by_id = [b for b in texto if str(b.get("id", "")).lower() == block_id]
        m = re.fullmatch(r"a(\d.*)", block_id)
        if not m:
            return by_id
        numero = m.group(1)
        by_title = [b for b in texto if _numero_en_titulo(b) == numero]
        return by_title or [b for b in by_id if _numero_en_titulo(b) is None]

    @staticmethod
    def _consta_inexistente(texto: List[Dict[str, Any]], block_id: str) -> bool:
        """Solo si el número pedido supera al mayor artículo reconocido en la norma."""
        if any(map(_numeracion_no_reconocida, texto)):
            return False
        m = re.fullmatch(r"a(\d+)\D*", block_id)
        numeros = [int(re.match(r"\d+", n).group()) for n in map(_numero_en_titulo, texto) if n]
        return bool(m and numeros) and int(m.group(1)) > max(numeros)

    @staticmethod
    def _result(law_id: str, block_id: Optional[str], date: Optional[str]) -> Dict[str, Any]:
        return {
            "law_id": law_id,
            "block_id": block_id,
            "date": date,
            "status": None,
            "motivo": None,
            "text": None,
            "titulo": None,
            "vigente_desde": None,
            "siguiente_version": None,
            "notes": [],
        }

    @staticmethod
    def _no_verificable(result: Dict[str, Any], motivo: str, note: str) -> Dict[str, Any]:
        result["status"] = "no_verificable"
        result["motivo"] = motivo
        result["notes"].append(note)
        return result

    async def verify(self, law_id: str, article: str, date: str) -> Dict[str, Any]:
        """Núcleo de la verificación. Devuelve siempre un dict con `status`.

        Es la función que debe llamar el agente normativo; get_article_at_date es
        solo el envoltorio MCP.
        """
        result = self._result(law_id, None, None)
        try:
            result["date"] = _norm_date(date)
            result["block_id"] = self._block_id(article)
            if not (isinstance(law_id, str) and _RE_ID_OFICIAL.fullmatch(law_id)):
                raise ValueError(f"Identificador inválido: {law_id}")
            if law_id.startswith("BOE-") and not validate_boe_identifier(law_id):
                raise ValueError(f"Identificador inválido: {law_id}")
        except ValueError as e:
            return self._no_verificable(result, ENTRADA_INVALIDA, str(e))

        if not law_id.startswith("BOE-"):
            return self._no_verificable(
                result, FUERA_DE_COBERTURA,
                "La norma es de otro boletín; esta herramienta solo consulta el BOE consolidado.",
            )

        target = result["date"]
        block_id = result["block_id"]

        try:
            # 1) Norma: existencia y estado global
            try:
                meta = (await self.client.get_law_by_id(law_id, "metadatos")).get("data") or {}
            except APIError as e:
                if getattr(e, "codigo", None) == 404:
                    return self._no_verificable(
                        result, FUERA_DE_COBERTURA,
                        "La API responde 404: la norma no está en el BOE consolidado (puede existir).",
                    )
                raise
            if not meta:
                return self._no_verificable(
                    result, RESPUESTA_VACIA,
                    "La API no devolvió metadatos; no se puede distinguir entre norma inexistente y fallo.",
                )

            law_flagged = meta.get("estatus_derogacion") == "S" or meta.get("vigencia_agotada") == "S"
            raw_derog = str(meta.get("fecha_derogacion") or "")
            law_derog_date = raw_derog.replace("-", "") if re.fullmatch(r"\d{8}|\d{4}-\d{2}-\d{2}", raw_derog) else ""

            # 2) Bloque y sus versiones
            texto = (await self.client.get_law_by_id(law_id, "texto")).get("data", {}).get("texto", [])
            if not texto:
                return self._no_verificable(
                    result, SIN_TEXTO, "La norma existe pero la API no devolvió su texto consolidado."
                )
            bloques = self._buscar_bloques(texto, block_id)
            if len(bloques) > 1:
                return self._no_verificable(
                    result, BLOQUE_AMBIGUO, f"Varios bloques corresponden a '{block_id}'."
                )
            if not bloques:
                if self._consta_inexistente(texto, block_id):
                    result["status"] = "inexistente"
                    result["notes"].append(f"La norma no tiene el artículo '{block_id}'.")
                    return result
                return self._no_verificable(
                    result, BLOQUE_NO_ENCONTRADO,
                    f"No se localiza '{block_id}'; no se puede afirmar que no exista.",
                )
            block = bloques[0]
            result["block_id"] = str(block.get("id", ""))
            result["titulo"] = block.get("titulo")

            versiones = block.get("versiones") or []
            if any(not _fecha(v, "fecha_vigencia") for v in versiones):
                return self._no_verificable(
                    result, VERSION_SIN_FECHA,
                    "Alguna versión del bloque no trae fecha_vigencia; no se puede ordenar el histórico.",
                )
            # AGL Este fragmento elige las versiones que ya estaban en vigor en la fecha pedida y, si no hay ninguna, averigua por qué
            # AGL 1. Empareja cada versión con su fecha de vigencia
            # AGL 2. Filtra las que ya estaban en vigor en la fecha pedida
            # AGL 3. Si no hay ninguna, busca la primera que se publicará después de la fecha pedida (pendientes)
            # y devuelve un motivo de no_verificable
            # AGL 4. Si hay alguna aplicable, elige la más reciente y guarda su fecha de vigencia y la fecha de la siguiente versión (si la hay)
            dated = [(_fecha(v, "fecha_vigencia"), v) for v in versiones]
            applicable = [(d, v) for d, v in dated if d <= target]
            if not applicable:
                # AGL No hay ninguna versión aplicable en la fecha pedida; puede ser que el artículo aún no se haya publicado o 
                # que falte histórico
                pendientes = sorted(
                    d for d, v in dated if "" < _fecha(v, "fecha_publicacion") <= target
                )
                # AGL Si hay alguna versión pendiente de publicación, devuelve la primera y un motivo de no_verificable
                if pendientes:
                    result["siguiente_version"] = pendientes[0]
                    return self._no_verificable(
                        result, AUN_NO_VIGENTE,
                        f"Publicado, pero no entra en vigor hasta {pendientes[0]}.",
                    )
                # AGL No hay ninguna versión aplicable ni pendiente; devuelve un motivo de no_verificable    
                return self._no_verificable(
                    result, SIN_VERSION_EN_FECHA,
                    "No hay versión del artículo en esa fecha (no publicado aún o falta histórico).",
                )
            # AGL Hay al menos una versión aplicable; elige la más reciente y guarda su fecha de vigencia y la fecha de la siguiente versión
            # (si la hay)    
            # AGL La siguiente versión es la primera que se publicará después de la fecha pedida
            # AGL elige el par mayor, comparando primero la fecha de vigencia x[0] y luego la fecha de publicación x[1] (para desempatar)
            # AGL max(..., key=...) usa esa función para comparar los pares de applicable: elige la versión con la fecha de vigencia más reciente y,
            # si hay empate, con la fecha de publicación más reciente. Después asigna el par elegido a active_date y active.
            active_date, active = max(
                applicable, key=lambda x: (x[0], 
                    _fecha(x[1], "fecha_publicacion"))
            )
            # AGL Busca la siguiente versión, que es la primera que se publicará después de la fecha pedida

            later = sorted(d for d, _ in dated if d > target)
            result["vigente_desde"] = active_date
            result["siguiente_version"] = later[0] if later else None

            '''text = _strip_html(active.get("contenido_html", ""))
            if not text:
                return self._no_verificable(
                    result, VERSION_SIN_TEXTO, "La versión aplicable no trae contenido."
                )
            '''
            html = active.get("contenido_html") or ""
            result["notas_boe"] = [_strip_html(n) for n in _RE_NOTA.findall(html)]
            sin_notas = _RE_NOTA.sub(" ", html)
            text = _strip_html(sin_notas)
            cuerpo = _strip_html(_RE_ENCABEZADO.sub(" ", sin_notas))
            if not cuerpo:
                return self._no_verificable(
                    result, VERSION_SIN_TEXTO, "La versión aplicable no trae contenido."
                )
            result["text"] = text

            # 3) Estado
            # AGL Si la norma está marcada como derogada o agotada, pero no tiene fecha de derogación, 
            # devuelve un motivo de no_verificable
            if law_flagged and not law_derog_date:
                return self._no_verificable(
                    result, DEROGACION_SIN_FECHA,
                    "La norma figura como derogada o agotada pero sin fecha utilizable.",
                )
            if law_flagged and law_derog_date <= target:
                result["status"] = "derogado"
                result["notes"].append(f"Norma derogada el {law_derog_date}.")
                
            # AGL elif _RE_DEROGADO.fullmatch(text) or (len(text) < 60 and _RE_DEROGADO.search(text)):
            elif _RE_DEROGADO.fullmatch(cuerpo):
                result["status"] = "derogado"
                result["notes"].append(
                    "La versión aplicable no tiene contenido (heurística sobre el texto, no un dato de la API)."
                )
            else:
                result["status"] = "vigente"
            return result

        except APIError as e:
            return self._no_verificable(result, ERROR_API, f"Error de API: {getattr(e, 'mensaje', e)}")
        except Exception as e:  # noqa: BLE001
            logger.exception("get_article_at_date falló")
            return self._no_verificable(result, ERROR_INTERNO, f"Error inesperado: {e}")

    async def get_article_at_date(self, arguments: Dict[str, Any]) -> List[TextContent]:
        result = await self.verify(arguments["law_id"], arguments["article"], arguments["date"])
        return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False, indent=2))]