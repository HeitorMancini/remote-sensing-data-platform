"""ETL geoespacial e anonimização LGPD para carga no PostgreSQL + PostGIS."""

import hashlib
import logging
import math
import os
import sys
import time
from typing import Tuple

import geopandas as gpd
import pandas as pd
from faker import Faker
from psycopg2.extras import execute_values
from shapely import wkt
from shapely.affinity import scale
from shapely.geometry import MultiPolygon, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.validation import make_valid
from sqlalchemy import create_engine, text

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("etl")

CRS_STORAGE = "EPSG:4674"   # SIRGAS 2000 (SICAR/IBGE)
CRS_METRIC = "EPSG:5880"    # Brazil Polyconic (operações métricas)


def get_db_url() -> str:
    host = os.getenv("DB_HOST", "localhost")
    port = os.getenv("DB_PORT", "5432")
    name = os.getenv("DB_NAME", "agro_poc")
    user = os.getenv("DB_USER", "agro_user")
    password = os.getenv("DB_PASSWORD", "agro_pass_dev")
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{name}"


def ensure_multipolygon(geom: BaseGeometry) -> MultiPolygon:
    """Garante geometria válida do tipo MultiPolygon."""
    if geom is None or geom.is_empty:
        return MultiPolygon()

    if not geom.is_valid:
        geom = geom.buffer(0)
        if not geom.is_valid:
            geom = make_valid(geom)

    if isinstance(geom, Polygon):
        return MultiPolygon([geom])
    if isinstance(geom, MultiPolygon):
        return geom
    if hasattr(geom, "geoms"):
        polys = [g for g in geom.geoms if isinstance(g, Polygon) and not g.is_empty]
        if polys:
            return MultiPolygon(polys)
    return MultiPolygon()


def parse_car_metadata(car: str) -> Tuple[str, str]:
    """Extrai UF e código IBGE do identificador do CAR (ex: PA-1505031-...)."""
    parts = str(car).strip().split("-")
    uf = parts[0][:2].upper() if len(parts) >= 1 and len(parts[0]) >= 2 else "BR"
    ibge = parts[1][:10] if len(parts) >= 2 else "0000000"
    return uf, ibge


def parse_area_ha(area_str: str) -> float:
    """Converte área no padrão decimal brasileiro (vírgula) para float."""
    cleaned = str(area_str).strip().replace(".", "").replace(",", ".") if "," in str(area_str) else str(area_str).strip()
    return float(cleaned)


def build_mockup_monitored_geom(geom_5880: BaseGeometry, car: str) -> MultiPolygon:
    """
    Gera geometria mockup de área monitorada em EPSG:5880 (metros) usando
    erosão proporcional e recorte assimétrico determinístico por CAR.
    """
    base = ensure_multipolygon(geom_5880)
    if base.is_empty or base.area <= 0:
        return MultiPolygon()

    # Semente determinística pelo código CAR para reprodutibilidade
    car_seed = int(hashlib.sha256(car.encode("utf-8")).hexdigest()[:8], 16)
    erosion_ratio = 0.02 + (car_seed % 5) * 0.01  # 2% a 6% da escala linear
    erosion_m = min(max(math.sqrt(base.area) * erosion_ratio, 2.0), 120.0)

    eroded = base.buffer(-erosion_m)

    # Recorte assimétrico em um dos quadrantes da bounding box
    minx, miny, maxx, maxy = base.bounds
    width = maxx - minx
    height = maxy - miny
    if width > 0 and height > 0 and not eroded.is_empty:
        cut_frac_x = 0.22 + ((car_seed >> 4) % 18) / 100.0  # 22% a 39%
        cut_frac_y = 0.22 + ((car_seed >> 8) % 18) / 100.0
        quadrant = car_seed % 4
        if quadrant == 0:  # Nordeste
            clip_box = box(maxx - width * cut_frac_x, maxy - height * cut_frac_y, maxx + 1, maxy + 1)
        elif quadrant == 1:  # Noroeste
            clip_box = box(minx - 1, maxy - height * cut_frac_y, minx + width * cut_frac_x, maxy + 1)
        elif quadrant == 2:  # Sudoeste
            clip_box = box(minx - 1, miny - 1, minx + width * cut_frac_x, miny + height * cut_frac_y)
        else:  # Sudeste
            clip_box = box(maxx - width * cut_frac_x, miny - 1, maxx + 1, miny + height * cut_frac_y)

        candidate = eroded.difference(clip_box)
        candidate = ensure_multipolygon(candidate)
        if not candidate.is_empty and candidate.area > base.area * 0.15:
            return candidate

    eroded_mp = ensure_multipolygon(eroded)
    if not eroded_mp.is_empty and eroded_mp.area > base.area * 0.15:
        return eroded_mp

    # Fallback para polígonos muito estreitos ou pequenos
    return ensure_multipolygon(scale(base, xfact=0.85, yfact=0.85, origin="centroid"))


def anonymize_producers(docs: pd.Series, salt: str) -> pd.DataFrame:
    """Anonimiza documentos reais (CPF/CNPJ) via SHA-256 + Faker determinístico."""
    unique_docs = sorted(set(str(d).strip() for d in docs))
    used_fake_docs = set()
    records = []

    for raw_doc in unique_docs:
        doc_digits = "".join(ch for ch in raw_doc if ch.isdigit()) or raw_doc
        doc_hash = hashlib.sha256(f"{salt}:{doc_digits}".encode("utf-8")).hexdigest()
        seed_val = int(doc_hash[:16], 16)

        faker = Faker("pt_BR")
        faker.seed_instance(seed_val)

        tipo_pessoa = "PJ" if len(doc_digits) > 11 else "PF"
        nome = faker.company() if tipo_pessoa == "PJ" else faker.name()
        cidade_uf = f"{faker.city()} - {faker.estado_sigla()}"

        fake_doc = faker.cnpj() if tipo_pessoa == "PJ" else faker.cpf()
        while fake_doc in used_fake_docs:
            fake_doc = faker.cnpj() if tipo_pessoa == "PJ" else faker.cpf()
        used_fake_docs.add(fake_doc)

        records.append(
            {
                "raw_doc": raw_doc,
                "doc_hash": doc_hash,
                "doc_ficticio": fake_doc,
                "nome_produtor": nome,
                "tipo_pessoa": tipo_pessoa,
                "cidade_uf": cidade_uf,
            }
        )

    return pd.DataFrame(records)


def wait_for_db(engine, retries: int = 20, delay_s: float = 2.0) -> None:
    """Aguarda o PostgreSQL aceitar conexões e o schema inicial estar pronto."""
    for attempt in range(1, retries + 1):
        try:
            with engine.connect() as conn:
                ready = conn.execute(
                    text("SELECT to_regclass('public.propriedades') IS NOT NULL")
                ).scalar()
                if ready:
                    return
                logger.info("Banco online, aguardando schema inicial (%d/%d)...", attempt, retries)
        except Exception as exc:
            logger.info("Aguardando PostgreSQL (%d/%d): %s", attempt, retries, exc)
        time.sleep(delay_s)
    raise RuntimeError("PostgreSQL/schema não ficou pronto a tempo.")


def run_etl() -> None:
    csv_path = os.getenv("CSV_PATH", "/data/fazendas_produtores_POC.csv")
    lgpd_salt = os.getenv("LGPD_SALT", "dev_salt_padrao")

    if not os.path.exists(csv_path):
        logger.error("Arquivo CSV não encontrado: %s", csv_path)
        sys.exit(1)

    logger.info("Lendo CSV: %s", csv_path)
    df = pd.read_csv(csv_path, dtype=str)
    required_cols = {"car", "doc", "geometry", "area"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(f"Colunas obrigatórias ausentes no CSV: {missing}")

    initial_rows = len(df)
    df["car"] = df["car"].str.strip()
    df["doc"] = df["doc"].str.strip()
    df = df.drop_duplicates(subset=["car", "doc"]).reset_index(drop=True)
    logger.info("Linhas lidas: %d | Após deduplicação (car, doc): %d", initial_rows, len(df))

    # Anonimização LGPD dos produtores
    produtores_df = anonymize_producers(df["doc"], lgpd_salt)
    doc_to_hash = dict(zip(produtores_df["raw_doc"], produtores_df["doc_hash"]))
    logger.info("Produtores únicos anonimizados: %d", len(produtores_df))

    # Deduplicação de propriedades por CAR para geometria oficial
    props_df = df.drop_duplicates(subset=["car"]).copy().reset_index(drop=True)
    props_df["area_declarada_ha"] = props_df["area"].apply(parse_area_ha)
    parsed_meta = props_df["car"].apply(parse_car_metadata)
    props_df["uf"] = [m[0] for m in parsed_meta]
    props_df["codigo_ibge"] = [m[1] for m in parsed_meta]

    logger.info("Convertendo WKT e validando topologia (%d propriedades)...", len(props_df))
    valid_indices = []
    geoms_4674 = []
    skipped_cars = []

    for idx, row in props_df.iterrows():
        try:
            geom = ensure_multipolygon(wkt.loads(row["geometry"]))
            if geom.is_empty:
                raise ValueError("Geometria vazia após validação")
            valid_indices.append(idx)
            geoms_4674.append(geom)
        except Exception as exc:
            skipped_cars.append((row["car"], str(exc)))

    if skipped_cars:
        logger.warning(
            "%d propriedades ignoradas por WKT inválido/truncado: %s",
            len(skipped_cars),
            [c for c, _ in skipped_cars],
        )

    props_df = props_df.loc[valid_indices].copy().reset_index(drop=True)
    valid_cars = set(props_df["car"])
    df = df[df["car"].isin(valid_cars)].reset_index(drop=True)
    gdf = gpd.GeoDataFrame(props_df, geometry=geoms_4674, crs=CRS_STORAGE)

    logger.info("Reprojetando para %s e gerando geometrias mockup monitoradas...", CRS_METRIC)
    gdf_metric = gdf.to_crs(CRS_METRIC)
    monitored_5880 = [
        build_mockup_monitored_geom(geom, car)
        for geom, car in zip(gdf_metric.geometry, gdf_metric["car"])
    ]
    gdf_mon_4674 = gpd.GeoSeries(monitored_5880, crs=CRS_METRIC).to_crs(CRS_STORAGE)
    gdf["geom_wkt"] = [ensure_multipolygon(g).wkt for g in gdf.geometry]
    gdf["geom_mon_wkt"] = [ensure_multipolygon(g).wkt for g in gdf_mon_4674]

    # Conexão e carga transacional idempotente no PostGIS
    engine = create_engine(get_db_url())
    logger.info("Conectando ao PostgreSQL + PostGIS...")
    wait_for_db(engine)

    with engine.begin() as conn:
        raw_conn = conn.connection
        with raw_conn.cursor() as cur:
            # 1. Upsert produtores
            prod_rows = [
                (
                    r.doc_hash,
                    r.doc_ficticio,
                    r.nome_produtor,
                    r.tipo_pessoa,
                    r.cidade_uf,
                )
                for r in produtores_df.itertuples(index=False)
            ]
            execute_values(
                cur,
                """
                INSERT INTO produtores (doc_hash, doc_ficticio, nome_produtor, tipo_pessoa, cidade_uf)
                VALUES %s
                ON CONFLICT (doc_hash) DO UPDATE SET
                    doc_ficticio = EXCLUDED.doc_ficticio,
                    nome_produtor = EXCLUDED.nome_produtor,
                    tipo_pessoa = EXCLUDED.tipo_pessoa,
                    cidade_uf = EXCLUDED.cidade_uf,
                    updated_at = NOW()
                """,
                prod_rows,
            )

            # 2. Upsert propriedades (geom oficial + geom_monitorada em EPSG:4674)
            prop_rows = [
                (
                    r.car,
                    r.uf,
                    r.codigo_ibge,
                    r.area_declarada_ha,
                    r.geom_wkt,
                    r.geom_mon_wkt,
                )
                for r in gdf.itertuples(index=False)
            ]
            execute_values(
                cur,
                """
                INSERT INTO propriedades (
                    codigo_car, uf, codigo_ibge, area_declarada_ha, geom, geom_monitorada
                )
                VALUES %s
                ON CONFLICT (codigo_car) DO UPDATE SET
                    uf = EXCLUDED.uf,
                    codigo_ibge = EXCLUDED.codigo_ibge,
                    area_declarada_ha = EXCLUDED.area_declarada_ha,
                    geom = EXCLUDED.geom,
                    geom_monitorada = EXCLUDED.geom_monitorada,
                    updated_at = NOW()
                """,
                prop_rows,
                template="(%s, %s, %s, %s, ST_GeomFromText(%s, 4674), ST_GeomFromText(%s, 4674))",
                page_size=200,
            )

            # 3. Mapear IDs e inserir vínculos N:N
            cur.execute("SELECT doc_hash, id FROM produtores")
            prod_id_map = dict(cur.fetchall())

            cur.execute("SELECT codigo_car, id FROM propriedades")
            prop_id_map = dict(cur.fetchall())

        seen_cars = set()
        vinculo_rows = []
        for r in df.itertuples(index=False):
            p_hash = doc_to_hash[r.doc]
            prod_id = prod_id_map[p_hash]
            prop_id = prop_id_map[r.car]
            tipo_vinculo = "PROPRIETARIO" if r.car not in seen_cars else "CONDOMINO"
            seen_cars.add(r.car)
            vinculo_rows.append((prod_id, prop_id, tipo_vinculo, True))

        with raw_conn.cursor() as cur:
            execute_values(
                cur,
                """
                INSERT INTO vinculos_propriedade (produtor_id, propriedade_id, tipo_vinculo, ativo)
                VALUES %s
                ON CONFLICT (produtor_id, propriedade_id, tipo_vinculo) DO UPDATE SET
                    ativo = EXCLUDED.ativo
                """,
                vinculo_rows,
            )

        # Estatística rápida pós-carga
        res = conn.execute(
            text(
                """
                SELECT
                    (SELECT COUNT(*) FROM produtores) AS total_produtores,
                    (SELECT COUNT(*) FROM propriedades) AS total_propriedades,
                    (SELECT COUNT(*) FROM vinculos_propriedade) AS total_vinculos
                """
            )
        ).fetchone()
        logger.info(
            "Carga concluída com sucesso! Produtores=%s | Propriedades=%s | Vínculos=%s",
            res.total_produtores,
            res.total_propriedades,
            res.total_vinculos,
        )


if __name__ == "__main__":
    run_etl()
