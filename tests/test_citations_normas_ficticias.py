"""Casos de prueba de get_article_at_date: todos los estados y motivos.

Datos 100 % simulados (norma ficticia BOE-A-2000-1): no llaman a la API del BOE.
Ajusta el módulo con la variable CITATION_MODULE si tu ruta es otra.
"""

import asyncio
import importlib
import json
import os

import pytest

mod = importlib.import_module(os.getenv("CITATION_MODULE", "mcp_boe.tools.citations"))
APIError = mod.APIError

LEY = "BOE-A-2000-1"


def api_error(codigo=500):
    # Misma firma que APIError en models/boe_models.py: el código HTTP va en `codigo`.
    return APIError(codigo=codigo, mensaje="fallo simulado")


class FakeClient:
    def __init__(self, meta, texto):
        self.meta, self.texto = meta, texto

    async def get_law_by_id(self, law_id, parte):
        valor = self.meta if parte == "metadatos" else self.texto
        if isinstance(valor, Exception):
            raise valor
        if parte == "metadatos":
            return {"data": valor}
        return {"data": None if valor is None else {"texto": valor}}


def version(vigencia="20000101", cuerpo="Contenido en vigor.", publicacion=None, extra=""):
    return {
        "fecha_vigencia": vigencia,
        "fecha_publicacion": publicacion or vigencia,
        "contenido_html": f'<p class="articulo">Artículo 1. Objeto.</p><p>{cuerpo}</p>{extra}',
    }


def bloque(num="1", versiones=None, id_=None, titulo=None):
    return {
        "id": id_ or f"a{num}",
        "titulo": titulo or f"Artículo {num}",
        "versiones": [version()] if versiones is None else versiones,
    }


VIVA = {"estatus_derogacion": "N", "vigencia_agotada": "N"}


def derogada(fecha="20210402", campo="estatus_derogacion"):
    return {**VIVA, campo: "S", "fecha_derogacion": fecha}


def verificar(meta=VIVA, texto=None, article="1", date="2026-11-18", law_id=LEY):
    cliente = FakeClient(meta, [bloque()] if texto is None else texto)
    return asyncio.run(mod.CitationTools(cliente).verify(law_id, article, date))


MARCADOR = [bloque(versiones=[version(), version("20150101", "(Derogado)")])]
SOLO_ENCABEZADO = {"fecha_vigencia": "20000101",
                   "contenido_html": '<p class="articulo">Artículo 1.</p>'}

# (id, argumentos, estado esperado, motivo esperado)
CASOS = [
    # vigente
    ("vigente_simple", {}, "vigente", None),
    ("norma_derogada_despues_de_la_fecha", {"meta": derogada(), "date": "20180101"}, "vigente", None),
    ("articulo_antes_de_derogarse", {"texto": MARCADOR, "date": "20141231"}, "vigente", None),
    ("fecha_igual_a_fecha_vigencia", {"date": "20000101"}, "vigente", None),
    ("la_palabra_derogado_dentro_de_texto_vivo",
     {"texto": [bloque(versiones=[version(cuerpo="Queda derogado el Decreto 1/1990.")])]}, "vigente", None),
    ("disposicion_adicional",
     {"texto": [bloque(id_="da1", titulo="Disposición adicional primera")], "article": "da1"}, "vigente", None),
    # derogado
    ("norma_derogada", {"meta": derogada()}, "derogado", None),
    ("norma_derogada_ese_mismo_dia", {"meta": derogada(), "date": "20210402"}, "derogado", None),
    ("vigencia_agotada", {"meta": derogada(campo="vigencia_agotada")}, "derogado", None),
    ("articulo_con_marcador", {"texto": MARCADOR}, "derogado", None),
    ("articulo_sin_contenido",
     {"texto": [bloque(versiones=[version(cuerpo="(Sin contenido).")])]}, "derogado", None),
    ("marcador_con_nota_al_pie",
     {"texto": [bloque(versiones=[version(cuerpo="(Suprimido)",
                                          extra='<p class="nota_pie">Se suprime por la Ley X.</p>')])]},
     "derogado", None),
    # inexistente
    ("articulo_mayor_que_el_ultimo", {"article": "999"}, "inexistente", None),
    # no_verificable: los 13 motivos
    ("norma_404", {"meta": api_error(404)}, "no_verificable", "fuera_de_cobertura"),
    ("rgpd_en_doue", {"law_id": "DOUE-L-2016-89807"}, "no_verificable", "fuera_de_cobertura"),
    ("identificador_none", {"law_id": None}, "no_verificable", "entrada_invalida"),
    ("fecha_mal_formada", {"date": "18/11/2026"}, "no_verificable", "entrada_invalida"),
    ("articulo_no_reconocido", {"article": "xyz"}, "no_verificable", "entrada_invalida"),
    ("identificador_invalido", {"law_id": "Ley 39/2015"}, "no_verificable", "entrada_invalida"),
    ("error_500", {"meta": api_error(500)}, "no_verificable", "error_api"),
    ("404_solo_en_el_texto", {"texto": api_error(404)}, "no_verificable", "error_api"),
    ("metadatos_vacios", {"meta": {}}, "no_verificable", "respuesta_vacia"),
    ("norma_sin_texto", {"texto": []}, "no_verificable", "sin_texto_en_norma"),
    ("hueco_en_la_numeracion",
     {"texto": [bloque("1"), bloque("3")], "article": "2"}, "no_verificable", "bloque_no_encontrado"),
    ("dos_bloques_mismo_numero",
     {"texto": [bloque(), bloque(id_="a1-2")]}, "no_verificable", "bloque_ambiguo"),
    ("version_sin_fecha",
     {"texto": [bloque(versiones=[version(), {"contenido_html": "<p>x</p>"}])]},
     "no_verificable", "version_sin_fecha"),
    ("fecha_anterior_a_publicacion", {"date": "19990101"}, "no_verificable", "sin_version_en_fecha"),
    ("bloque_sin_versiones", {"texto": [bloque(versiones=[])]}, "no_verificable", "sin_version_en_fecha"),
    ("publicado_sin_entrar_en_vigor",
     {"texto": [bloque(versiones=[version("20270101", publicacion="20260101")])]},
     "no_verificable", "aun_no_vigente"),
    ("version_solo_con_encabezado",
     {"texto": [bloque(versiones=[SOLO_ENCABEZADO])]}, "no_verificable", "version_sin_texto"),
    ("derogada_sin_fecha", {"meta": derogada(fecha="")}, "no_verificable", "derogacion_sin_fecha"),
    ("error_sin_codigo_en_el_texto", {"texto": api_error()}, "no_verificable", "error_api"),
]


@pytest.mark.parametrize("args,estado,motivo", [c[1:] for c in CASOS], ids=[c[0] for c in CASOS])
def test_estado(args, estado, motivo):
    r = verificar(**args)
    assert (r["status"], r["motivo"]) == (estado, motivo), r["notes"]


def test_error_interno():
    class Roto:
        async def get_law_by_id(self, law_id, parte):
            return {"data": VIVA} if parte == "metadatos" else {"data": None}

    r = asyncio.run(mod.CitationTools(Roto()).verify(LEY, "1", "20260101"))
    assert (r["status"], r["motivo"]) == ("no_verificable", "error_interno")


def test_vigente_desde_y_siguiente_version():
    t = [bloque(versiones=[version("20000101", "A"), version("20100101", "B"), version("20200101", "C")])]
    r = verificar(texto=t, date="20150101")
    assert (r["vigente_desde"], r["siguiente_version"]) == ("20100101", "20200101")
    assert r["text"].endswith("B")


def test_empate_de_vigencia_gana_la_publicada_despues():
    t = [bloque(versiones=[version(cuerpo="nueva", publicacion="19991231"),
                           version(cuerpo="vieja", publicacion="19990101")])]
    assert verificar(texto=t)["text"].endswith("nueva")


@pytest.mark.parametrize("entrada", ["21 bis", "art. 21 bis", "Artículo 21 bis", "a21bis"])
def test_formas_de_pedir_el_articulo(entrada):
    r = verificar(texto=[bloque("21 bis", id_="a21bis")], article=entrada)
    assert (r["status"], r["block_id"]) == ("vigente", "a21bis")


def test_envoltorio_mcp_devuelve_json():
    tools = mod.CitationTools(FakeClient(VIVA, [bloque()]))
    salida = asyncio.run(tools.get_article_at_date({"law_id": LEY, "article": "1", "date": "20260101"}))
    assert json.loads(salida[0].text)["status"] == "vigente"


# --- Regresiones: errores ya corregidos ---

def test_fecha_imposible():
    assert verificar(date="2026-13-45")["motivo"] == "entrada_invalida"


def test_marcador_en_plural():
    t = [bloque(versiones=[version(cuerpo="(Derogados)")])]
    assert verificar(texto=t)["status"] != "vigente"


def test_sufijo_undecies():
    t = [bloque(), bloque("1 undecies", id_="a1undecies")]
    assert verificar(texto=t)["status"] == "vigente"


def test_articulo_none():
    assert verificar(article=None)["motivo"] == "entrada_invalida"


@pytest.mark.parametrize("law_id, article, esperado", [
    (LEY, "1", True),
    ("DOUE-L-2016-89807", "5", True),
    (None, None, False),
    ("Agenda 2030", "1", False),
    (LEY, "  ", False),
])
def test_es_consultable(law_id, article, esperado):
    assert mod.es_consultable(law_id, article) is esperado


@pytest.mark.parametrize("titulo, pedido", [
    ("Artículo uno. Ámbito de aplicación.", "1"),
    ("Artículo primero", "1"),
    ("Artículo treinta y dos", "32"),
    ("Artículo veintidós", "veintidós"),
    ("Artículo setenta y cinco bis", "75 bis"),
    ("Artículo veintinueve bis", "veintinueve bis"),
    ("Artículo ciento dos", "102"),
])
def test_numeracion_en_letra(titulo, pedido):
    # El id de bloque es opaco a propósito: debe localizarse por el título.
    r = verificar(texto=[bloque(id_="x1", titulo=titulo)], article=pedido)
    assert (r["status"], r["block_id"]) == ("vigente", "x1"), r["notes"]


def test_numeracion_desconocida_no_afirma_inexistente():
    t = [bloque("1"), bloque(id_="x", titulo="Artículo decimotercero")]
    r = verificar(texto=t, article="13")
    assert (r["status"], r["motivo"]) == ("no_verificable", "bloque_no_encontrado")


def test_articulo_unico_no_impide_inexistente():
    t = [bloque(id_="au", titulo="Artículo único"), bloque("1")]
    assert verificar(texto=t, article="999")["status"] == "inexistente"