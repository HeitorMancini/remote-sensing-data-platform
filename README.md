# Remote Sensing PoC — PostgreSQL 16 + PostGIS 3.4 + Streamlit

Projeto acadêmico de geoprocessamento e gestão fundiária com **PostgreSQL 16**, **PostGIS 3.4**, **pg_trgm**, **ETL em Python 3.11 (GeoPandas/Shapely/Faker)** e interface web **Streamlit + Folium (Leaflet)**, empacotado em **Docker Compose** para desenvolvimento local e deploy em **Ubuntu Server (Home Lab)**.

## Arquitetura do Projeto

```text
.
├── fazendas_produtores_demo.csv  # Dataset de demonstração anonimizado (959 linhas / 935 CARs únicos / 128 docs fictícios)
├── docker-compose.yml            # Orquestração dos serviços db, etl e web
├── .env.example                  # Modelo de variáveis de ambiente
├── db/init/01_schema.sql         # Extensões (postgis, pg_trgm), tabelas, índices GiST/GIN e view
├── etl/
│   ├── Dockerfile                # Python 3.11-slim + stack geoespacial
│   ├── requirements.txt
│   └── load_data.py              # Limpeza, reprojeção (4674 <-> 5880), mockup e LGPD
├── web/
│   ├── Dockerfile                # Python 3.11-slim + Streamlit + Folium
│   ├── requirements.txt
│   └── app.py                    # Consultas em tempo real, busca trigram e mapa Leaflet
└── scripts/
    └── backup.sh                 # Rotina de pg_dump + retenção para cron
```

### Decisões Técnicas (alinhadas à stack)

- **Banco e Índices**: PostgreSQL 16 + PostGIS 3.4 + `pg_trgm`.
  - Índices espaciais **GiST** em `propriedades(geom)` e `propriedades(geom_monitorada)`.
  - Índice **GIN (`gin_trgm_ops`)** em `produtores(nome_produtor)` para busca por similaridade de texto.
  - Resolução de entidades N:N entre produtores e CAR na tabela `vinculos_propriedade` (`PROPRIETARIO`, `ARRENDATARIO`, `CONDOMINO`).
- **Padrões Geodésicos**:
  - Armazenamento oficial em **SIRGAS 2000 (`EPSG:4674`)**.
  - Operações métricas de erosão e recorte assimétrico no ETL em **Brazil Polyconic (`EPSG:5880`)**.
  - Cálculo de áreas reais (`ST_Area(geom::geography) / 10000.0`) e omissão (`ST_Difference`) em tempo real na view `vw_analise_propriedades`, exportando **GeoJSON** (`ST_AsGeoJSON`) para o Leaflet.
- **LGPD**: documentos reais do CSV não são gravados no banco — são convertidos em hash `SHA-256` com salt (`LGPD_SALT`) e substituídos por nomes e CPFs/CNPJs fictícios determinísticos gerados via `Faker('pt_BR')`.

---

## 1. Desenvolvimento Local (Windows / Linux com Podman ou Docker)

### Pré-requisitos
- **Podman / Podman Desktop** (com `podman machine init && podman machine start` no Windows) **ou** [Docker Desktop](https://www.docker.com/products/docker-desktop/).
- Nos comandos abaixo, substitua `docker` por `podman` se estiver usando Podman (`podman compose ...`).

### Passo a passo

1. Crie o arquivo `.env` a partir do modelo e ajuste senhas/salt:
   ```bash
   cp .env.example .env
   ```

2. Suba o banco PostgreSQL + PostGIS e aguarde ficar saudável (`healthy`):
   ```bash
   docker compose up -d db
   docker compose ps
   ```

3. Execute o ETL para anonimizar os dados, gerar as geometrias mockup e popular o PostGIS:
   ```bash
   docker compose --profile etl run --rm etl
   ```
   > O ETL é **idempotente**: pode ser reexecutado com segurança caso você atualize o CSV ou ajuste os parâmetros.

4. Suba a interface Streamlit:
   ```bash
   docker compose up -d web
   ```
   Acesse no navegador: **http://localhost:8501**

5. *(Opcional)* Para conectar via DBeaver ou QGIS durante o desenvolvimento local:
   - Host: `localhost` | Porta: `5432` | Banco/Usuário/Senha: conforme `.env`.

---

## 2. Deploy no Ubuntu Server (Home Lab)

1. Instale Docker e Docker Compose no Ubuntu Server:
   ```bash
   sudo apt update && sudo apt install -y docker.io docker-compose-v2 git
   sudo usermod -aG docker "$USER"
   ```
   *(Faça logout/login para aplicar o grupo `docker`.)*

2. Clone ou copie o projeto para o servidor (ex: `/opt/remote-sensing`):
   ```bash
   cd /opt/remote-sensing
   cp .env.example .env
   nano .env   # Defina POSTGRES_PASSWORD e LGPD_SALT fortes; mantenha DB_BIND_HOST=127.0.0.1
   ```

3. Suba os serviços e carregue os dados:
   ```bash
   docker compose up -d db
   docker compose --profile etl run --rm etl
   docker compose up -d web
   ```

4. **Segurança de Rede (Firewall + Cloudflare Tunnel)**:
   - Como `DB_BIND_HOST=127.0.0.1` e `WEB_BIND_HOST=127.0.0.1`, nem a porta `5432` nem a `8501` ficam expostas diretamente na rede pública.
   - No `ufw`, libere apenas SSH (ou acesso via Tailscale/LAN) e mantenha `5432` bloqueada:
     ```bash
     sudo ufw allow OpenSSH
     sudo ufw enable
     sudo ufw status
     ```
   - Configure o **Cloudflare Tunnel (`cloudflared`)** apontando seu domínio HTTPS (porta `443`) para `http://127.0.0.1:8501`.

5. **Backups diários com `pg_dump` + `cron`**:
   ```bash
   chmod +x /opt/remote-sensing/scripts/backup.sh
   crontab -e
   ```
   Adicione a linha (backup diário às 03:00 com retenção de 7 dias):
   ```cron
   0 3 * * * cd /opt/remote-sensing && /opt/remote-sensing/scripts/backup.sh >> /var/log/agro_backup.log 2>&1
   ```

   Para restaurar um backup:
   ```bash
   cat backups/agro_poc_YYYYMMDD_HHMMSS.dump | docker exec -i agro_postgis pg_restore -U agro_user -d agro_poc --clean --if-exists
   ```
