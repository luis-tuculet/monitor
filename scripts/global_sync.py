"""Proceso automático diario para actualizar el Google Sheet General del equipo.

Lee palabras clave desde `Config_Keywords` y fuentes desde `Config_Fuentes`,
ejecuta búsquedas de los últimos 2 días (`when:2d`) en los motores gratuitos,
deduplica estrictamente contra la pestaña `Resultados` y agrega solo registros nuevos.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

# Permitir ejecución directa como `python scripts/global_sync.py`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import CUTOFF_DATE  # noqa: E402
from engines.bing_news import search_bing_news  # noqa: E402
from engines.custom_search import search_custom_search  # noqa: E402
from engines.gdelt import search_gdelt  # noqa: E402
from engines.google_news import search_google_news  # noqa: E402
from services.deduplicator import normalize_and_deduplicate  # noqa: E402
from services.google_workspace import (  # noqa: E402
    GoogleWorkspaceService,
    extract_sheet_id,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("global_sync")


def run_global_sync(
    sheet_url_or_id: str,
    when_days: int = 2,
    use_cse: bool = True,
) -> tuple[int, int]:
    """Ejecuta la sincronización global y retorna `(nuevos_insertados, duplicados_omitidos)`."""
    sheet_id = extract_sheet_id(sheet_url_or_id)
    logger.info("Conectando con Google Workspace (Sheet ID: %s)...", sheet_id)

    service = GoogleWorkspaceService.from_environment()
    status = service.validate_sheet(sheet_id)
    if not status["is_ready"]:
        raise RuntimeError(
            f"El Sheet '{status['title']}' no está listo para sincronización. "
            f"Permiso escritura={status['can_edit']}, pestañas faltantes={status['missing_tabs']}."
        )

    keywords = service.get_keywords(sheet_id)
    sources = service.get_sources(sheet_id)

    if not keywords:
        logger.warning("No se encontraron palabras clave en Config_Keywords. Nada que sincronizar.")
        return 0, 0

    if not sources:
        logger.warning("No se encontraron fuentes en Config_Fuentes. Nada que sincronizar.")
        return 0, 0

    logger.info(
        "Iniciando monitoreo (últimos %d días) para %d keyword(s) y %d fuente(s).",
        when_days,
        len(keywords),
        len(sources),
    )

    cse_enabled = bool(
        use_cse
        and os.getenv("GOOGLE_CSE_API_KEY", "").strip()
        and os.getenv("GOOGLE_CSE_CX", "").strip()
    )

    raw_results: list[dict[str, str]] = []
    all_warnings: list[str] = []

    for kw in keywords:
        logger.info("Buscando keyword: %s", kw)

        # 1. Bing News RSS (enlaces directos)
        try:
            bing_res, bing_warn = search_bing_news(
                keyword=kw,
                sources=sources,
                when_days=when_days,
            )
            raw_results.extend(bing_res)
            all_warnings.extend(bing_warn)
            logger.info("  Bing News RSS: %d resultados", len(bing_res))
        except Exception as exc:
            logger.exception("Error en Bing News RSS para '%s': %s", kw, exc)

        # 2. Google News RSS (when:2d)
        try:
            gnews_res, gnews_warn = search_google_news(
                keyword=kw,
                sources=sources,
                when_days=when_days,
            )
            raw_results.extend(gnews_res)
            all_warnings.extend(gnews_warn)
            logger.info("  Google News RSS: %d resultados", len(gnews_res))
        except Exception as exc:
            logger.exception("Error en Google News RSS para '%s': %s", kw, exc)

        # 2. GDELT DOC 2.0 (sourcecountry:AR)
        try:
            gdelt_res, gdelt_warn = search_gdelt(
                keyword=kw,
                sources=sources,
                when_days=when_days,
            )
            raw_results.extend(gdelt_res)
            all_warnings.extend(gdelt_warn)
            logger.info("  GDELT DOC 2.0: %d resultados", len(gdelt_res))
        except Exception as exc:
            logger.exception("Error en GDELT para '%s': %s", kw, exc)

        # 3. Google Custom Search (.gob.ar) si hay credenciales configuradas
        if cse_enabled:
            try:
                cse_res, cse_warn = search_custom_search(
                    keyword=kw,
                    sources=sources,
                    when_days=when_days,
                    max_requests=10,
                    pages_per_source=1,
                )
                raw_results.extend(cse_res)
                all_warnings.extend(cse_warn)
                logger.info("  Google CSE (.gob.ar): %d resultados", len(cse_res))
            except Exception as exc:
                logger.exception("Error en Google CSE para '%s': %s", kw, exc)

    for warn in all_warnings:
        logger.warning("Aviso de motor: %s", warn)

    df_clean = normalize_and_deduplicate(raw_results, min_date=CUTOFF_DATE)
    logger.info(
        "Total de resultados candidatos tras normalización interna: %d",
        len(df_clean),
    )

    if df_clean.empty:
        logger.info("Se agregaron 0 registros nuevos. Se omitieron 0 duplicados.")
        return 0, 0

    nuevos, duplicados = service.append_results_to_general_sheet(
        sheet_id=sheet_id,
        records=df_clean,
    )
    logger.info(
        "Se agregaron %d registros nuevos. Se omitieron %d duplicados.",
        nuevos,
        duplicados,
    )
    return nuevos, duplicados


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sincronización diaria automática del Monitor de Medios y Organismos Argentinos."
    )
    parser.add_argument(
        "--sheet",
        default=os.getenv("GOOGLE_SHEET_URL") or os.getenv("GOOGLE_SHEET_ID", ""),
        help="URL o ID del Google Sheet General (o variable de entorno GOOGLE_SHEET_URL / GOOGLE_SHEET_ID).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=2,
        help="Ventana de días hacia atrás a consultar (por defecto: 2).",
    )
    parser.add_argument(
        "--no-cse",
        action="store_true",
        help="Desactivar Google Custom Search incluso si hay claves en entorno.",
    )
    args = parser.parse_args()

    if not args.sheet:
        logger.error(
            "Debés indicar el Sheet General mediante --sheet o la variable de entorno GOOGLE_SHEET_URL."
        )
        return 1

    try:
        run_global_sync(
            sheet_url_or_id=args.sheet,
            when_days=args.days,
            use_cse=not args.no_cse,
        )
        return 0
    except Exception as exc:
        logger.exception("Fallo en la sincronización global: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
