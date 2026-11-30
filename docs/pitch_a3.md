# Pitch A3 — Auditoria de Royalties & Monitoramento Fundiário (Apresentação Solo)

> **Disciplina:** Análise de Dados e Big Data — Avaliação A3 (10,0 pts)  
> **Formato:** Apresentação individual (1 integrante) — **5 a 7 minutos**  
> **Posicionamento da Startup:** Plataforma de auditoria geoespacial para detentoras de biotecnologia, sementeiras e cooperativas detectarem **omissão de área plantada** (royalties) e resolverem **vínculos de arrendamento** com integridade ACID.

---

## Slide 1 — Abertura & A Dor Real do Mercado (45s)

**Título:** O Problema Invisível dos Royalties no Agronegócio  
**Gancho (fala):**
> "A maior parte da soja cultivada no Brasil usa biotecnologia patenteada. Durante anos, o controle de royalties dependeu do mapa (talhonamento) enviado pelo próprio produtor. Por interesse comercial, parte dos produtores envia talhonamentos imprecisos ou incompletos para omitir hectares plantados — e muitas vezes quem cultiva a terra é um arrendatário diferente do dono legal no CAR.  
> Na minha vivência de estágio com esse fluxo, ficou claro que esse problema não se resolve em planilhas: **ele exige um banco capaz de unir resolução jurídica de vínculos (CPF/CNPJ ↔ CAR) com batimento geométrico preciso**."

- **Público-alvo:** Detentoras de biotecnologia/sementes, tradings, seguradoras e bancos agrícolas.
- **Proposta de valor:** Cruzar cadastro comercial, SICAR, arrendamentos e visão computacional para calcular **exatamente quantos hectares foram omitidos e quem está vinculado àquela área**.
- **KPIs de sucesso:**
  1. Área omitida em hectares (`area_omissao_ha`) e `% de omissão` por imóvel.
  2. Divergência entre área declarada e área geodésica real (`area_postgis_ha`).
  3. Taxa de integridade na ingestão (`932` CARs saneados de `935` únicos).
  4. Latência de consulta e sobreposição no mapa (`< 200 ms` com índices GiST/GIN).

---

## Slide 2 — Fluxo de Dados da Solução (Da Dor ao Banco) (45s)

Como o fluxo completo de negócio se traduz em arquitetura de dados:

1. **Base Comercial (CPFs/CNPJs):** parte dos produtores licenciados (`produtores`, anonimizados com `SHA-256` + `Faker` na PoC).
2. **Coleta Fundiária (SICAR):** obtém os registros do CAR e perímetros `MULTIPOLYGON` (`propriedades` em `EPSG:4674`).
3. **Resolução de Arrendamentos & Fluxo Reverso:** cruza `CPF/CNPJ ↔ CAR` nos dois sentidos para identificar proprietários, arrendatários, condôminos e grupos econômicos (`vinculos_propriedade`, N:N).
4. **Estratificação Regional (UF / Macrorregiões):** segmenta por `uf` e `codigo_ibge` para respeitar diferenças climáticas/calendário de plantio no gabarito manual (*ground truth*).
5. **Visão Computacional (IA):** modelo treinado identifica a área efetiva de soja dentro do CAR *(na PoC, simulada por erosão proporcional e recorte assimétrico em `EPSG:5880`)*.
6. **Batimento e Detecção de Omissão:** sobrepõe o polígono detectado ao declarado via **`ST_Difference`** e calcula os hectares ocultados com **`ST_Area`**.

---

## Slide 3 — Diagnóstico dos Dados & 5 Vs do Big Data (45s)

- **Amostra real da PoC (`fazendas_produtores_POC.csv`):**
  - **959 registros brutos** → **128 documentos únicos** → **935 CARs únicos** em **14 UFs** (`0,24 ha` a `114.556 ha`).
  - **Dados estruturados:** `codigo_car`, `uf`, `codigo_ibge`, `area_declarada_ha`, `tipo_vinculo`.
  - **Dados semiestruturados / espaciais:** geometrias WKT (`MULTIPOLYGON`) e saída `GeoJSON`.
- **Padrão de acesso:** leitura intensiva em consultas/mapas + cargas periódicas em lote (ETL) + escritas transacionais pontuais ao atualizar arrendamentos.
- **Os 5 Vs aplicados ao problema:**
  - **Veracidade (principal gargalo):** dados do CAR trazem duplicatas, auto-interseções e até truncamentos (encontramos **3 CARs cortados em 32.759 caracteres** por limite de célula do Excel!).
  - **Variedade:** mistura de cadastro comercial, texto para busca nominal e polígonos complexos.
  - **Volume:** polígonos de alta resolução com milhares de vértices; em escala Brasil (SICAR), milhões de imóveis.
  - **Valor:** recuperação direta de receita de royalties e mitigação de risco socioambiental.
  - **Velocidade:** processamento pesado em lote (ETL/IA) + resposta instantânea no batimento visual.

---

## Slide 4 — Eixo 1: Por que PostgreSQL 16 + PostGIS 3.4 + `pg_trgm`? (1 min)

**Tipo escolhido:** **Relacional (SQL) com Motor Espacial (PostGIS) e Trigram (`pg_trgm`)**.

- **Justificativa ligada às necessidades do projeto:**
  1. **Integridade ACID na resolução de entidades:** um CAR pode ter múltiplos vínculos (proprietário + arrendatário + condômino). Chaves estrangeiras e `UNIQUE (produtor_id, propriedade_id, tipo_vinculo)` impedem duplicidade ou vínculo órfão no fluxo reverso.
  2. **Batimento geométrico dentro do banco:** o PostGIS executa `ST_Difference` (cálculo da omissão), `ST_Area(geom::geography)` (área geodésica real no elipsoide SIRGAS 2000) e `ST_AsGeoJSON` (entrega direta ao Leaflet).
  3. **Busca aproximada de nomes (`pg_trgm`):** localiza produtores mesmo com erros de digitação usando índice GIN.
  4. **Teorema CAP:** cobrança de royalties e auditoria fundiária exigem **Consistência forte (ACID / CP em nó único)**; não podemos aceitar consistência eventual (BASE) dizendo que uma fazenda tem donos/áreas diferentes dependendo da réplica lida.

**Alternativas consideradas e descartadas:**
- **MongoDB (Documentos):** suporta GeoJSON (`2dsphere`), mas não garante integridade referencial ACID N:N nativa para resolver arrendamentos/fluxo reverso e não oferece o mesmo arsenal topológico (`ST_MakeValid`, `ST_Difference` geodésico) do PostGIS.
- **Neo4j (Grafos):** seria útil apenas se o foco exclusivo fosse descobrir teias societárias de 5º nível (Serasa); para o núcleo `produtor ↔ CAR` + operações pesadas sobre polígonos vetoriais, traz complexidade e perda de capacidade geoespacial sem ganho proporcional.
- **Time-Series / DW puro (ex.: InfluxDB, BigQuery):** excelente para séries históricas de NDVI ou BI massivo, mas inadequado para transações OLTP de vínculos contratuais e latência baixa em mapas interativos com baixo custo.

---

## Slide 5 — Eixo 2: Modelagem, Índices e Normalização (1 min)

**Modelo Lógico e Físico (3FN — Terceira Forma Normal):**

```text
[ produtores ] 1 ────< [ vinculos_propriedade ] >──── 1 [ propriedades ]
  id (PK)                  id (PK)                        id (PK)
  doc_hash (UNIQUE)        produtor_id (FK)               codigo_car (UNIQUE)
  doc_ficticio (UNIQUE)    propriedade_id (FK)            uf, codigo_ibge
  nome_produtor            tipo_vinculo (CHECK)           area_declarada_ha
  tipo_pessoa (PF/PJ)      ativo, data_inicio/fim         geom (MultiPolygon, 4674)
  cidade_uf                UNIQUE(prod, prop, tipo)       geom_monitorada (4674)
```

- **Por que normalizar (3FN) + View?**
  - Um polígono `MultiPolygon` pode ocupar dezenas de KB; na 3FN, ele é armazenado **uma única vez** em `propriedades`, mesmo que haja vários arrendatários ligados em `vinculos_propriedade`.
  - A view **`vw_analise_propriedades`** entrega a visão consolidada para a API/Streamlit com cálculo de `area_postgis_ha`, `area_monitorada_ha`, `area_omissao_ha`, `pct_omissao` e `geom_omissao` sem duplicar geometrias em disco.
- **Índices escolhidos:**
  - **GiST** em `propriedades(geom)` e `propriedades(geom_monitorada)` → acelera consultas espaciais por *bounding box*.
  - **GIN (`gin_trgm_ops`)** em `produtores(nome_produtor)` → busca textual aproximada rápida.
  - **B-Tree** em `uf` (estratificação regional), FKs (`produtor_id`, `propriedade_id`) e chaves únicas.

---

## Slide 6 — Qualidade, ETL, LGPD e Governança (45s)

- **Qualidade e tratamento de dados sujos (`etl/load_data.py`):**
  - Remoção automática de **24** linhas duplicadas exatas `(car, doc)`.
  - Padronização numérica (`area` com vírgula → `NUMERIC(14,4)`), extração de `uf` e `codigo_ibge` do CAR.
  - Reparo topológico (`buffer(0)` / `make_valid`) e conversão segura para `MultiPolygon`.
  - **Detecção real de corrupção:** descarte auditado (com log `WARNING`) dos **3 CARs truncados em 32.759 caracteres**, mantendo **932 propriedades íntegras**, **128 produtores** e **932 vínculos**.
  - Reprojeção correta: cálculo métrico em **Brazil Polyconic (`EPSG:5880`)** e armazenamento oficial em **SIRGAS 2000 (`EPSG:4674`)**.
- **LGPD (dados pessoais protegidos):**
  - Nenhum CPF real do conjunto original é persistido no banco.
  - Aplicamos **`SHA-256` com salt (`LGPD_SALT`)** para manter a chave de deduplicação (`doc_hash`) e **`Faker('pt_BR')`** determinístico para nomes e documentos fictícios.
- **Infraestrutura e Segurança (Home Lab Ubuntu + Docker):**
  - Containers isolados (`db`, `etl`, `web`) na rede interna `agro_net`.
  - Portas `5432` e `8501` restritas a `127.0.0.1` (acesso via túnel SSH / Cloudflare Tunnel HTTPS 443) + backup diário automatizado (`scripts/backup.sh` com `pg_dump -Fc` e retenção de 7 dias).

---

## Slide 7 — Demonstração da PoC & 5 Consultas de Negócio (1 min 30s)

> **Na demo ao vivo (`http://localhost:8501`):** filtrar por UF/omissão, buscar um produtor por trecho do nome, abrir o mapa Leaflet com as 3 camadas sobrepostas (CAR Oficial × Monitorada × Omissão em vermelho) e simular o cadastro de um `ARRENDATARIO` na aba de vínculos.

**5 consultas SQL que respondem diretamente às perguntas do negócio:**

1. **Maiores omissões de área (royalties potencialmente sonegados):**
   ```sql
   SELECT codigo_car, uf, nome_produtor, area_postgis_ha, area_monitorada_ha, area_omissao_ha, pct_omissao
   FROM vw_analise_propriedades
   ORDER BY area_omissao_ha DESC
   LIMIT 10;
   ```
2. **Estratificação por Estado (UF) — área total e média de omissão regional:**
   ```sql
   SELECT uf, COUNT(*) AS qtd_imoveis,
          ROUND(SUM(area_postgis_ha), 2) AS area_total_ha,
          ROUND(SUM(area_omissao_ha), 2) AS omissao_total_ha,
          ROUND(AVG(pct_omissao), 2) AS media_omissao_pct
   FROM vw_analise_propriedades
   GROUP BY uf
   ORDER BY area_total_ha DESC;
   ```
3. **Auditoria de declaração — diferença entre área informada e área geodésica real:**
   ```sql
   SELECT codigo_car, uf, area_declarada_ha, area_postgis_ha,
          ROUND(ABS(area_declarada_ha - area_postgis_ha), 2) AS diferenca_ha
   FROM vw_analise_propriedades
   ORDER BY diferenca_ha DESC
   LIMIT 10;
   ```
4. **Busca aproximada de produtor por nome (`pg_trgm` + índice GIN):**
   ```sql
   SELECT nome_produtor, doc_ficticio, codigo_car, area_postgis_ha,
          ROUND(similarity(nome_produtor, 'Silva')::numeric, 3) AS score
   FROM vw_analise_propriedades
   WHERE nome_produtor % 'Silva' OR nome_produtor ILIKE '%Silva%'
   ORDER BY score DESC
   LIMIT 10;
   ```
5. **Fluxo reverso — imóveis por produtor e identificação de arrendamentos/condomínios:**
   ```sql
   SELECT p.nome_produtor, p.doc_ficticio, COUNT(vp.propriedade_id) AS total_imoveis,
          STRING_AGG(DISTINCT vp.tipo_vinculo, ', ') AS tipos_vinculo
   FROM produtores p
   JOIN vinculos_propriedade vp ON vp.produtor_id = p.id
   GROUP BY p.id, p.nome_produtor, p.doc_ficticio
   HAVING COUNT(vp.propriedade_id) > 1
   ORDER BY total_imoveis DESC
   LIMIT 10;
   ```

---

## Slide 8 — Limitações, Escala 100x e Declaração de IA (45s)

- **Limitações atuais da PoC:**
  - A camada `geom_monitorada` simula a saída do modelo de visão computacional (em produção, entra a máscara segmentada de Sentinel-2/Planet por macrorregião).
  - Não há integração em tempo real com API externa da Serasa (modelado estruturalmente via `vinculos_propriedade`).
  - Os 3 CARs truncados na fonte exigem re-extração direta do shapefile oficial do SICAR.
- **Se o projeto crescesse 100x (escala nacional de milhões de CARs):**
  1. **Particionamento declarativo** de `propriedades` por `uf` (alinhado à estratificação regional do modelo de IA).
  2. **`MATERIALIZED VIEW`** para `vw_analise_propriedades` + entrega de **Vector Tiles (`ST_AsMVT`)** no lugar de GeoJSON bruto no mapa.
  3. **Read Replicas** do PostgreSQL para separar o painel analítico das escritas do ETL/contratos.
  4. **Persistência poliglota complementar:** manter PostGIS como fonte única cadastral/geométrica e adicionar armazenamento colunar/séries temporais (Parquet/TimescaleDB) para histórico de safras e índices de vegetação (NDVI/EVI).
- **Declaração de uso de IA (item 2 do edital):**
  - *Ferramentas de IA auxiliaram na estruturação dos containers Docker, na implementação do pipeline ETL/Streamlit, na revisão da modelagem SQL e na organização deste roteiro; todas as decisões de negócio, a adaptação do fluxo original de estágio com anonimização LGPD, os testes em servidor Ubuntu Home Lab e a validação das consultas foram conduzidos e revisados por mim.*
