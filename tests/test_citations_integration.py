"""Bloque I contra la API real del BOE. Solo se ejecutan con RUN_BOE_INTEGRATION=1.

Fecha de referencia: 2026-05-23 (examen de la convocatoria publicada en 2025).
Los resultados esperados están SIN CONFIRMAR contra la API.
"""
import asyncio
import os

import pytest

from mcp_boe.tools.citations import CitationTools
from mcp_boe.utils.http_client import BOEHTTPClient

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_BOE_INTEGRATION") != "1", reason="necesita red a boe.es"
)

EXAMEN = "2026-05-23"
CE = "BOE-A-1978-31229"
L39 = "BOE-A-2015-10565"
L30_1984 = "BOE-A-1984-17387"
D315 = "BOE-A-1964-2140"
ENS_2010 = "BOE-A-2010-1330"   # no está en el código del BOE (derogado)
ENS_2022 = "BOE-A-2022-7191"
RGPD = "DOUE-L-2016-89807"


def verificar(law_id, article, date):
    async def _run():
        async with BOEHTTPClient() as client:
            return await CitationTools(client).verify(law_id, article, date)

    return asyncio.run(_run())


def caso(id_, law_id, article, date, status, motivo=None):
    return pytest.param(law_id, article, date, status, motivo, id=id_)


@pytest.mark.parametrize("law_id, article, date, status, motivo", [
    caso("ce-vigente", CE, "14", EXAMEN, "vigente"),
    caso("ce-inexistente", CE, "999", EXAMEN, "inexistente"),
    caso("lpac-aun-no-vigente", L39, "21", "2016-01-01", "no_verificable", "aun_no_vigente"),
    caso("ens2010-derogado", ENS_2010, "1", EXAMEN, "derogado"),
    caso("ens2010-vigente-en-2021", ENS_2010, "1", "2021-01-01", "vigente"),
    caso("ens2010-ultimo-dia", ENS_2010, "1", "2022-05-04", "vigente"),
    caso("ens2022-dia-publicacion", ENS_2022, "1", "2022-05-04", "no_verificable", "aun_no_vigente"),
    caso("ens2022-entra-en-vigor", ENS_2022, "1", "2022-05-05", "vigente"),
    caso("articulo-derogado", D315, "6", EXAMEN, "derogado"),
    pytest.param(L30_1984, "1", EXAMEN, "vigente", None, id="numeracion-en-letra",
                 marks=pytest.mark.xfail(reason="sin confirmar cómo titula la API estos bloques", strict=False)),
    # Identificador inventado: comprueba que la API responde 404.
    caso("id-inventado", "BOE-A-2099-1", "1", EXAMEN, "no_verificable", "fuera_de_cobertura"),
    caso("rgpd-fuera-de-cobertura", RGPD, "5", EXAMEN, "no_verificable", "fuera_de_cobertura"),
])
def test_estados(law_id, article, date, status, motivo):
    r = verificar(law_id, article, date)
    assert (r["status"], r["motivo"]) == (status, motivo), r["notes"]


@pytest.mark.parametrize("article, contiene", [("30", "sábados"), ("21", "tres meses")])
def test_plazos_lpac(article, contiene):
    r = verificar(L39, article, EXAMEN)
    assert r["status"] == "vigente", r["notes"]
    assert contiene in r["text"].lower()


@pytest.mark.parametrize("date, contiene, no_contiene", [
    ("2023-06-01", "disminuidos", "personas con discapacidad"),
    (EXAMEN, "personas con discapacidad", "disminuidos"),
])
def test_redaccion_art_49(date, contiene, no_contiene):
    r = verificar(CE, "49", date)
    assert r["status"] == "vigente", r["notes"]
    assert contiene in r["text"].lower()
    assert no_contiene not in r["text"].lower()