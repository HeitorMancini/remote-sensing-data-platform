-- Inicialização automática do banco PostgreSQL 16 + PostGIS 3.4 + pg_trgm
-- Executado automaticamente na primeira criação do volume pgdata.

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- 1. Produtores (dados anonimizados conforme LGPD)
CREATE TABLE IF NOT EXISTS produtores (
    id              SERIAL PRIMARY KEY,
    doc_hash        CHAR(64) NOT NULL UNIQUE,
    doc_ficticio    VARCHAR(18) NOT NULL UNIQUE,
    nome_produtor   TEXT NOT NULL,
    tipo_pessoa     VARCHAR(2) NOT NULL DEFAULT 'PF' CHECK (tipo_pessoa IN ('PF', 'PJ')),
    cidade_uf       TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Índice GIN + pg_trgm para busca aproximada por trechos de nomes
CREATE INDEX IF NOT EXISTS idx_produtores_nome_trgm
    ON produtores USING GIN (nome_produtor gin_trgm_ops);

-- 2. Propriedades rurais (CAR) em SIRGAS 2000 (EPSG:4674)
CREATE TABLE IF NOT EXISTS propriedades (
    id                  SERIAL PRIMARY KEY,
    codigo_car          VARCHAR(64) NOT NULL UNIQUE,
    uf                  CHAR(2) NOT NULL,
    codigo_ibge         VARCHAR(10) NOT NULL,
    area_declarada_ha   NUMERIC(14, 4) NOT NULL CHECK (area_declarada_ha >= 0),
    geom                GEOMETRY(MultiPolygon, 4674) NOT NULL,
    geom_monitorada     GEOMETRY(MultiPolygon, 4674),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Índices espaciais GiST
CREATE INDEX IF NOT EXISTS idx_propriedades_geom_gist
    ON propriedades USING GIST (geom);

CREATE INDEX IF NOT EXISTS idx_propriedades_geom_mon_gist
    ON propriedades USING GIST (geom_monitorada);

CREATE INDEX IF NOT EXISTS idx_propriedades_uf
    ON propriedades (uf);

-- 3. Vínculos de propriedade e arrendamentos (resolução N:N entre CPF/CNPJ e CAR)
CREATE TABLE IF NOT EXISTS vinculos_propriedade (
    id              SERIAL PRIMARY KEY,
    produtor_id     INTEGER NOT NULL REFERENCES produtores(id) ON DELETE CASCADE,
    propriedade_id  INTEGER NOT NULL REFERENCES propriedades(id) ON DELETE CASCADE,
    tipo_vinculo    VARCHAR(20) NOT NULL DEFAULT 'PROPRIETARIO'
                    CHECK (tipo_vinculo IN ('PROPRIETARIO', 'ARRENDATARIO', 'CONDOMINO')),
    data_inicio     DATE NOT NULL DEFAULT CURRENT_DATE,
    data_fim        DATE,
    ativo           BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_vinculo_prod_prop_tipo UNIQUE (produtor_id, propriedade_id, tipo_vinculo)
);

CREATE INDEX IF NOT EXISTS idx_vinculos_produtor
    ON vinculos_propriedade (produtor_id);

CREATE INDEX IF NOT EXISTS idx_vinculos_propriedade
    ON vinculos_propriedade (propriedade_id);

-- 4. View analítica para comparação de hectares e cálculo de omissão via PostGIS
CREATE OR REPLACE VIEW vw_analise_propriedades AS
WITH base AS (
    SELECT
        p.id AS propriedade_id,
        p.codigo_car,
        p.uf,
        p.codigo_ibge,
        p.area_declarada_ha,
        p.geom,
        p.geom_monitorada,
        CASE
            WHEN p.geom_monitorada IS NOT NULL THEN
                ST_Multi(
                    ST_CollectionExtract(
                        ST_MakeValid(ST_Difference(p.geom, p.geom_monitorada)),
                        3
                    )
                )
            ELSE p.geom
        END AS geom_omissao
    FROM propriedades p
)
SELECT
    b.propriedade_id,
    b.codigo_car,
    b.uf,
    b.codigo_ibge,
    pr.id AS produtor_id,
    pr.nome_produtor,
    pr.doc_ficticio,
    vp.tipo_vinculo,
    vp.ativo AS vinculo_ativo,
    b.area_declarada_ha,
    ROUND((ST_Area(b.geom::geography) / 10000.0)::numeric, 4) AS area_postgis_ha,
    ROUND((COALESCE(ST_Area(b.geom_monitorada::geography), 0) / 10000.0)::numeric, 4) AS area_monitorada_ha,
    ROUND((COALESCE(ST_Area(b.geom_omissao::geography), 0) / 10000.0)::numeric, 4) AS area_omissao_ha,
    CASE
        WHEN ST_Area(b.geom::geography) > 0 THEN
            ROUND(
                (
                    (COALESCE(ST_Area(b.geom_omissao::geography), 0) / ST_Area(b.geom::geography))
                    * 100.0
                )::numeric,
                2
            )
        ELSE 0.00
    END AS pct_omissao,
    b.geom,
    b.geom_monitorada,
    b.geom_omissao
FROM base b
JOIN vinculos_propriedade vp ON vp.propriedade_id = b.propriedade_id
JOIN produtores pr ON pr.id = vp.produtor_id;
