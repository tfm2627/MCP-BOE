# verificar_cita (get_article_at_date) — estado a 2026-11-29

## Alcance
- Solo el Bloque I del temario TAI C1, convocatoria publicada en 2025 (BOE-A-2025-26262).
- Fecha de referencia y corte de contenido: 2026-05-23 (examen). Es un parámetro; no fijarla en el código.
- Normas: código del BOE n.º 470. La edición usada es de 2026-11-25, posterior al corte: contrastar con el temario.

## Principio
Ante la duda, `no_verificable`; nunca `vigente` ni `inexistente`. Quien consuma la tool se abstiene.

## Estados
- `vigente`, `derogado`, `inexistente` (solo artículos de una norma del consolidado).
- `no_verificable` + `motivo`: Todos significan "no sé"; se distinguen por lo que puede hacer quien llama:
  - `entrada_invalida`: corregir la petición.
  - `error_api`: pasajero (red, 5xx); se puede reintentar.
  - `fuera_de_cobertura`: fijo (otro boletín o 404); otra fuente o abstenerse.
  - `error_interno`: fallo de nuestro código; queda en el log.
  - `aun_no_vigente`: `siguiente_version` da la fecha de entrada en vigor.
  - Resto (falta un dato del BOE): respuesta_vacia, sin_texto_en_norma, version_sin_fecha,
    sin_version_en_fecha, version_sin_texto, derogacion_sin_fecha, bloque_no_encontrado, bloque_ambiguo.

## Funciona (probado solo con datos simulados)
- Los 4 estados y los 13 motivos.
- Corregido: fechas imposibles, "(Derogados)", sufijos undecies–quindecies, `article=None`.
- Artículos numerados en letra, en el título y en la petición.
- Identificadores de otro boletín (DOUE...) y 404 del consolidado -> `fuera_de_cobertura`.
- `es_consultable(law_id, article)` para filtrar antes de llamar (solo mira el formato, sin red).
  La existencia de la norma la comprueba la tool con `get_law_by_id`.

## Pendiente
- [X] Ejecutar la integración: `RUN_BOE_INTEGRATION=1 pytest test_citations_integration.py`
- [X] Confirmar que la API real responde 404 para una norma fuera del consolidado (el cliente lo guarda en `APIError.codigo`):
  `RUN_BOE_INTEGRATION=1 pytest test_citations_integration.py -k id-inventado`
  (((El 404 de la API está confirmado: con BOE-A-2099-1 la API real responde 404 y la tool devuelve no_verificable con motivo fuera_de_cobertura. El test comprueba el estado y también el motivo.)))
- [x] Registrar la tool en `server.py`: en `main` del repo no está `citations.py` ni su registro.
- [ ] Revisar que el servidor MCP admite el nuevo patrón de `law_id` (`validate_boe_identifier` solo se aplica a `BOE-`).
- [ ] Hacer que el agente llame a `es_consultable` (la función existe; no está conectada).
- [ ] Confirmar contra la API los títulos en letra (Ley 30/1984). Implementado: 1–199 y ordinales 1.º–12.º.
- [ ] Normas Técnicas de Interoperabilidad: comprobar si sus bloques se localizan por artículo.
- [ ] Derogación parcial y `fecha_caducidad`: no implementadas.
- [ ] La tool no calcula plazos; solo devuelve el texto.
  (2) si el TFM contará las abstenciones por causa, (3) si la tool debe aceptar otros boletines
  o limitar `law_id` a `^BOE-`. Si nadie actúa según el motivo, agrupar el resto en uno solo.
## Archivos y comandos
- Módulo: `citations.py` (en `mcp_boe/tools/`).
- Unitarios: `pytest test_citations_normas_ficticias.py`
- Integración (necesita red; resultados esperados sin confirmar): `test_citations_integracion.py`
## Casos de integración (`tests/test_citations_integration.py`)
+
+Casos diseñados; resultados **sin confirmar** contra la API. "Examen" = 2026-05-23.
+El reparto por temas es orientativo: contrastar con el Anexo V de BOE-A-2025-26262.
+
+| Norma | Tema | Artículo | Fecha | Resultado esperado |
+|---|---|---|---|---|
+| Constitución | 1 | 14 | examen | `vigente` |
+| Constitución | 1 | 999 | examen | `inexistente` |
+| Constitución | 1 | 49 | 2023-06-01 | `vigente`, redacción antigua ("disminuidos") |
+| Constitución | 1 | 49 | examen | `vigente`, redacción nueva ("personas con discapacidad") |
+| Ley 39/2015 | 8 | 21 | 2016-01-01 | `no_verificable` (`aun_no_vigente`) |
+| Ley 39/2015 | 8 | 21 | examen | `vigente`, contiene "tres meses" |
+| Ley 39/2015 | 8 | 30 | examen | `vigente`, contiene "sábados" |
+| ENS 2022 (RD 311/2022) | 8 | 1 | 2022-05-04 | `no_verificable` (`aun_no_vigente`) |
+| ENS 2022 (RD 311/2022) | 8 | 1 | 2022-05-05 | `vigente` |
+| ENS 2010 (histórico) | 8 | 1 | 2021-01-01 | `vigente` |
+| ENS 2010 (histórico) | 8 | 1 | 2022-05-04 | `vigente` (último día) |
+| ENS 2010 (histórico) | 8 | 1 | examen | `derogado` |
+| Ley 30/1984 | 4 (sin confirmar) | 1 | examen | `vigente` (`xfail`, numeración en letra) |
+| Decreto 315/1964 | 4 (sin confirmar) | 6 | examen | `derogado` |
+| RGPD | 7 | 5 | examen | `no_verificable` (`fuera_de_cobertura`) |
+
+Además, `id-inventado` (`BOE-A-2099-1`, art. 1, examen) espera `no_verificable` (`fuera_de_cobertura`).
 