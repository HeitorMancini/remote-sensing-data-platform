"""Interface web Streamlit + Folium para consultas espaciais no PostGIS."""

import json
import os
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

import folium
import pandas as pd
import psycopg2
import psycopg2.extras
import streamlit as st
from streamlit_folium import st_folium

st.set_page_config(
    page_title="Monitoramento CAR - PostGIS PoC",
    page_icon="🛰️",
    layout="wide",
)


@contextmanager
def get_connection():
    conn = psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "5432")),
        dbname=os.getenv("DB_NAME", "agro_poc"),
        user=os.getenv("DB_USER", "agro_user"),
        password=os.getenv("DB_PASSWORD", "agro_pass_dev"),
    )
    try:
        yield conn
    finally:
        conn.close()


@st.cache_data(ttl=60)
def fetch_filter_options() -> Dict[str, List[str]]:
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT DISTINCT uf FROM propriedades ORDER BY uf;")
        ufs = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT DISTINCT tipo_vinculo FROM vinculos_propriedade ORDER BY tipo_vinculo;")
        vinculos = [r[0] for r in cur.fetchall()]
    return {"ufs": ufs, "vinculos": vinculos}


@st.cache_data(ttl=30)
def query_properties(
    search_term: str,
    ufs: List[str],
    vinculos: List[str],
    min_omissao: float,
    limit: int,
) -> pd.DataFrame:
    conditions = ["1=1"]
    params: List[Any] = []

    term = search_term.strip()
    if term:
        conditions.append(
            """(
                v.nome_produtor %% %s
                OR v.nome_produtor ILIKE %s
                OR v.doc_ficticio ILIKE %s
                OR v.codigo_car ILIKE %s
            )"""
        )
        like_term = f"%{term}%"
        params.extend([term, like_term, like_term, like_term])

    if ufs:
        conditions.append("v.uf = ANY(%s)")
        params.append(ufs)

    if vinculos:
        conditions.append("v.tipo_vinculo = ANY(%s)")
        params.append(vinculos)

    if min_omissao > 0:
        conditions.append("v.pct_omissao >= %s")
        params.append(min_omissao)

    where_sql = " AND ".join(conditions)
    order_sql = (
        "similarity(v.nome_produtor, %s) DESC, v.area_omissao_ha DESC"
        if term
        else "v.area_postgis_ha DESC"
    )
    if term:
        params.append(term)
    params.append(limit)

    sql = f"""
        SELECT
            v.propriedade_id,
            v.codigo_car,
            v.uf,
            v.codigo_ibge,
            v.produtor_id,
            v.nome_produtor,
            v.doc_ficticio,
            v.tipo_vinculo,
            v.vinculo_ativo,
            v.area_declarada_ha,
            v.area_postgis_ha,
            v.area_monitorada_ha,
            v.area_omissao_ha,
            v.pct_omissao
        FROM vw_analise_propriedades v
        WHERE {where_sql}
        ORDER BY {order_sql}
        LIMIT %s;
    """
    with get_connection() as conn:
        return pd.read_sql_query(sql, conn, params=params)


@st.cache_data(ttl=30)
def fetch_property_geojson(propriedade_id: int) -> Optional[Dict[str, Any]]:
    sql = """
        SELECT
            v.codigo_car,
            v.uf,
            v.nome_produtor,
            v.doc_ficticio,
            v.area_declarada_ha,
            v.area_postgis_ha,
            v.area_monitorada_ha,
            v.area_omissao_ha,
            v.pct_omissao,
            ST_Y(ST_Centroid(v.geom)) AS center_lat,
            ST_X(ST_Centroid(v.geom)) AS center_lon,
            ST_AsGeoJSON(v.geom) AS geojson_car,
            ST_AsGeoJSON(v.geom_monitorada) AS geojson_monitorada,
            ST_AsGeoJSON(v.geom_omissao) AS geojson_omissao
        FROM vw_analise_propriedades v
        WHERE v.propriedade_id = %s
        LIMIT 1;
    """
    with get_connection() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, (propriedade_id,))
        row = cur.fetchone()
    return dict(row) if row else None


@st.cache_data(ttl=60)
def fetch_producers_list() -> pd.DataFrame:
    sql = """
        SELECT id, nome_produtor, doc_ficticio, tipo_pessoa, cidade_uf
        FROM produtores
        ORDER BY nome_produtor;
    """
    with get_connection() as conn:
        return pd.read_sql_query(sql, conn)


def render_map(geo_row: Dict[str, Any]) -> folium.Map:
    m = folium.Map(
        location=[geo_row["center_lat"], geo_row["center_lon"]],
        zoom_start=12,
        tiles=None,
    )

    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery",
        name="Satélite (Esri)",
        overlay=False,
        control=True,
    ).add_to(m)

    folium.TileLayer("OpenStreetMap", name="OpenStreetMap", overlay=False, control=True).add_to(m)

    # Camada 1: Limite oficial CAR
    car_gj = json.loads(geo_row["geojson_car"])
    car_layer = folium.GeoJson(
        car_gj,
        name="Limite Oficial CAR (SIRGAS 2000)",
        style_function=lambda _: {
            "fillColor": "#2563eb",
            "color": "#1d4ed8",
            "weight": 2.5,
            "fillOpacity": 0.15,
        },
        tooltip=f"CAR: {geo_row['codigo_car']} | Área PostGIS: {geo_row['area_postgis_ha']} ha",
    )
    car_layer.add_to(m)

    # Camada 2: Área Monitorada (mockup)
    if geo_row.get("geojson_monitorada"):
        mon_gj = json.loads(geo_row["geojson_monitorada"])
        folium.GeoJson(
            mon_gj,
            name="Área Monitorada",
            style_function=lambda _: {
                "fillColor": "#16a34a",
                "color": "#15803d",
                "weight": 2,
                "fillOpacity": 0.35,
            },
            tooltip=f"Monitorada: {geo_row['area_monitorada_ha']} ha",
        ).add_to(m)

    # Camada 3: Área de Omissão (ST_Difference)
    if geo_row.get("geojson_omissao"):
        om_gj = json.loads(geo_row["geojson_omissao"])
        if om_gj.get("coordinates"):
            folium.GeoJson(
                om_gj,
                name="Omissão (ST_Difference)",
                style_function=lambda _: {
                    "fillColor": "#dc2626",
                    "color": "#b91c1c",
                    "weight": 2,
                    "fillOpacity": 0.45,
                },
                tooltip=f"Omissão: {geo_row['area_omissao_ha']} ha ({geo_row['pct_omissao']}%)",
            ).add_to(m)

    m.fit_bounds(car_layer.get_bounds())
    folium.LayerControl(collapsed=False).add_to(m)
    return m


def main() -> None:
    st.title("🛰️ Sensoriamento Remoto & Gestão Fundiária (PostGIS PoC)")
    st.caption(
        "PostgreSQL 16 + PostGIS 3.4 + pg_trgm | Dados anonimizados (LGPD) em SIRGAS 2000 (EPSG:4674)"
    )

    try:
        options = fetch_filter_options()
    except Exception as exc:
        st.error(f"Erro ao conectar ao banco PostgreSQL/PostGIS: {exc}")
        st.info("Verifique se o serviço `db` está ativo e saudável (`docker compose ps`).")
        return

    if not options["ufs"]:
        st.warning("O banco está conectado, mas ainda não há propriedades carregadas.")
        st.code("docker compose --profile etl run --rm etl", language="bash")
        return

    with st.sidebar:
        st.header("Filtros de Consulta")
        search_term = st.text_input(
            "Buscar produtor (pg_trgm), CPF fictício ou CAR",
            placeholder="Ex: Silva, MT-5104609, ...",
        )
        selected_ufs = st.multiselect("UF", options["ufs"], default=[])
        selected_vinculos = st.multiselect("Tipo de vínculo", options["vinculos"], default=[])
        min_omissao = st.slider("Omissão mínima (%)", min_value=0.0, max_value=100.0, value=0.0, step=1.0)
        limit = st.number_input("Limite de registros", min_value=10, max_value=1000, value=200, step=50)

    df = query_properties(search_term, selected_ufs, selected_vinculos, min_omissao, int(limit))

    tab_consulta, tab_vinculos = st.tabs(["📊 Consultas & Mapa", "🤝 Vínculos & Arrendamentos"])

    with tab_consulta:
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Propriedades", f"{len(df):,}".replace(",", "."))
        c2.metric("Produtores únicos", f"{df['produtor_id'].nunique():,}".replace(",", ".") if not df.empty else "0")
        c3.metric("Área PostGIS (ha)", f"{df['area_postgis_ha'].sum():,.2f}" if not df.empty else "0,00")
        c4.metric("Área Monitorada (ha)", f"{df['area_monitorada_ha'].sum():,.2f}" if not df.empty else "0,00")
        c5.metric("Área Omissão (ha)", f"{df['area_omissao_ha'].sum():,.2f}" if not df.empty else "0,00")

        if df.empty:
            st.info("Nenhuma propriedade encontrada com os filtros selecionados.")
        else:
            st.subheader("Tabela Comparativa de Hectares")
            display_cols = [
                "codigo_car",
                "uf",
                "nome_produtor",
                "doc_ficticio",
                "tipo_vinculo",
                "area_declarada_ha",
                "area_postgis_ha",
                "area_monitorada_ha",
                "area_omissao_ha",
                "pct_omissao",
            ]
            st.dataframe(df[display_cols], use_container_width=True, height=320)

            csv_bytes = df[display_cols].to_csv(index=False).encode("utf-8")
            st.download_button(
                label="⬇️ Exportar resultado (CSV)",
                data=csv_bytes,
                file_name="consulta_propriedades_postgis.csv",
                mime="text/csv",
            )

            st.subheader("Visualização Espacial (Leaflet / GeoJSON)")
            prop_labels = {
                int(row.propriedade_id): (
                    f"{row.codigo_car} — {row.nome_produtor} "
                    f"({row.area_postgis_ha:.2f} ha | Omissão: {row.pct_omissao:.1f}%)"
                )
                for row in df.itertuples(index=False)
            }
            selected_prop_id = st.selectbox(
                "Selecione uma propriedade para inspecionar as camadas sobrepostas:",
                options=list(prop_labels.keys()),
                format_func=lambda pid: prop_labels[pid],
            )

            geo_row = fetch_property_geojson(selected_prop_id)
            if geo_row:
                m = render_map(geo_row)
                st_folium(m, width=None, height=520, returned_objects=[])

    with tab_vinculos:
        st.subheader("Resolução de Entidades & Controle de Arrendamentos")
        st.write(
            "Registre novos vínculos (ex: `ARRENDATARIO` ou `CONDOMINO`) preservando integridade "
            "referencial e unicidade via PostgreSQL."
        )
        if df.empty:
            st.info("Filtre ao menos uma propriedade na aba principal para vincular.")
        else:
            producers_df = fetch_producers_list()
            with st.form("form_arrendamento"):
                prop_id_form = st.selectbox(
                    "Propriedade (CAR)",
                    options=df["propriedade_id"].unique().tolist(),
                    format_func=lambda pid: df.loc[df["propriedade_id"] == pid, "codigo_car"].iloc[0],
                )
                prod_id_form = st.selectbox(
                    "Produtor (cadastro anonimizado)",
                    options=producers_df["id"].tolist(),
                    format_func=lambda pid: (
                        f"{producers_df.loc[producers_df['id'] == pid, 'nome_produtor'].iloc[0]} "
                        f"({producers_df.loc[producers_df['id'] == pid, 'doc_ficticio'].iloc[0]})"
                    ),
                )
                tipo_form = st.selectbox("Tipo de vínculo", ["ARRENDATARIO", "CONDOMINO", "PROPRIETARIO"])
                submitted = st.form_submit_button("Salvar vínculo")

            if submitted:
                try:
                    with get_connection() as conn, conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO vinculos_propriedade (produtor_id, propriedade_id, tipo_vinculo, ativo)
                            VALUES (%s, %s, %s, TRUE)
                            ON CONFLICT (produtor_id, propriedade_id, tipo_vinculo)
                            DO UPDATE SET ativo = TRUE;
                            """,
                            (int(prod_id_form), int(prop_id_form), tipo_form),
                        )
                        conn.commit()
                    st.cache_data.clear()
                    st.success("Vínculo salvo com sucesso! Recarregando consulta...")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Erro ao salvar vínculo: {exc}")


if __name__ == "__main__":
    main()
