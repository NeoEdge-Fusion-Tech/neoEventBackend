# NeoEvent Backend — Setup & Run Commands

Reference guide for running the NeoEvent backend (`Django` + `Celery` + `FastAPI` + `PostgreSQL/pgvector` + `Redis`) using either the **5-Container Docker Stack** or the **Native Ubuntu (WSL 2) Virtual Environment Fallback**.

---

## Option 1: Full 5-Container Docker Compose Stack (Recommended)

Runs all 5 services isolated on the `neoevents_net` bridge network using `.env.dev` and `docker/docker-compose.dev.yml`, with zero host Python/DB dependencies.

### Service & Port Map

| Container | Image / Build | Internal Host:Port | Host Port | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `neoevents_db_dev` | `pgvector/pgvector:pg17` | `db:5432` | `5434` | Avoids `5432`/`5433` host conflicts |
| `neoevents_redis_dev` | `redis:7-alpine` | `redis:6379` | `6380` | Avoids `6379` host conflict |
| `neoevents_django_dev` | `docker/Dockerfile.django` | `django:8000` | `8000` | Auto-runs `migrate` via `entrypoint.sh` |
| `neoevents_celery_dev` | `docker/Dockerfile.django` | — | — | Runs `celery -A core worker --loglevel=info` |
| `neoevents_fastapi_dev` | `docker/Dockerfile.fastapi` | `fastapi:8002` | `8002` | InsightFace AI microservice |

### First-Time & Daily Startup

```bash
# 1. Navigate to the backend root (WSL 2 Ubuntu)
cd ~/sevenwings/02_startups/neoEvent/backend

# 2. Ensure Unix LF line endings on container shell scripts (run once / after Windows edits)
sed -i 's/\r$//' entrypoint.sh start_dev.sh

# 3. Validate the merged Compose configuration (optional)
docker compose --env-file .env.dev -f docker/docker-compose.dev.yml config

# 4. Build and start all 5 containers in detached mode
docker compose --env-file .env.dev -f docker/docker-compose.dev.yml up --build -d
# Or using the helper script:
# ./start_dev.sh -d
```

### Logs, Inspection & Management Commands

```bash
# Watch startup logs (wait for Django migrations & FastAPI InsightFace init)
docker compose -f docker/docker-compose.dev.yml logs -f django celery fastapi

# Check container status and healthchecks
docker compose -f docker/docker-compose.dev.yml ps

# Verify pgvector extension inside PostgreSQL
docker exec -it neoevents_db_dev psql -U postgres -d neoE_db -c "\dx"

# Create a Django superuser (for /admin/ or /api/neo-admin/)
docker compose -f docker/docker-compose.dev.yml exec django python manage.py createsuperuser

# Run Django management commands or tests inside the container
docker compose -f docker/docker-compose.dev.yml exec django python manage.py migrate
docker compose -f docker/docker-compose.dev.yml exec django python manage.py shell
docker compose -f docker/docker-compose.dev.yml exec django pytest

# Stop containers (preserves Postgres, Redis, media, and InsightFace model volumes)
docker compose -f docker/docker-compose.dev.yml down

# Stop containers AND wipe all persistent volumes (destructive reset)
docker compose -f docker/docker-compose.dev.yml down -v
```

### API Endpoints

* **Django API Root:** `http://localhost:8000/`
* **Django Swagger UI:** `http://localhost:8000/api/docs/`
* **Django ReDoc:** `http://localhost:8000/api/redoc/`
* **Django Admin:** `http://localhost:8000/admin/`
* **FastAPI Swagger UI:** `http://localhost:8002/docs`

---

## Option 2: Native Ubuntu Fallback Setup (`.venv` Without Docker)

Use this standalone workflow if Docker is unavailable. It relies on `.env` configured for native `localhost` services (`DB_PORT=5432`, `REDIS_URL=redis://localhost:6379/0`).

> **Port Note:** Ensure no other PostgreSQL or Redis service (such as Docker containers) is bound to `5432` or `6379` before starting the native services, or update `DB_PORT` / `REDIS_URL` in `.env` accordingly.

### Step 1: Extracted Credentials & Environment Variables (`.env`)

| Variable | Value | Purpose |
| :--- | :--- | :--- |
| `DEBUG` / `ENV` | `True` / `local` | Enables debug mode and local `media/` disk storage |
| `DB_NAME` | `neoE_db` | PostgreSQL database name |
| `DB_USER` | `postgres` | PostgreSQL user |
| `DB_PASSWORD` | `iyanupy0007` | PostgreSQL password |
| `DB_HOST` / `DB_PORT` | `localhost` / `5432` | Native PostgreSQL connection |
| `REDIS_URL` | `redis://localhost:6379/0` | Native Redis Celery broker & result backend |
| `USE_SQS` | `False` | Uses Celery + Redis instead of AWS SQS |
| `FASTAPI_PROCESS_BATCH_URL` | `http://localhost:8002/process-batch` | Batch AI endpoint |
| `FASTAPI_PROCESS_REFERENCE_URL` | `http://localhost:8002/process-reference` | Selfie AI endpoint |
| `EMAIL_BACKEND` | `django.core.mail.backends.console.EmailBackend` | Prints emails to console locally |

### Step 2: Install & Start Native PostgreSQL (`+ pgvector`) and Redis

```bash
# 1. Install PostgreSQL, Redis, and Python C-extension build dependencies
sudo apt-get update
sudo apt-get install -y postgresql postgresql-contrib redis-server \
    build-essential python3.12-dev libpq-dev libgl1 libglib2.0-0

# 2. Install pgvector matching your installed PostgreSQL major version
PG_VER=$(pg_config --version | awk '{print $2}' | cut -d. -f1)
sudo apt-get install -y "postgresql-${PG_VER}-pgvector"

# 3. Start PostgreSQL and Redis services
sudo service postgresql start
sudo service redis-server start

# 4. Verify Redis is alive (should print PONG)
redis-cli ping
```

### Step 3: Create Database, User Password & Enable `pgvector`

```bash
sudo -u postgres psql <<'SQL'
ALTER USER postgres WITH PASSWORD 'iyanupy0007';
CREATE DATABASE "neoE_db" OWNER postgres;
\c "neoE_db"
CREATE EXTENSION IF NOT EXISTS vector;
GRANT ALL PRIVILEGES ON DATABASE "neoE_db" TO postgres;
SQL
```

### Step 4: Create Python 3.12 Virtual Environments & Run Migrations

Two virtual environments keep Django (`psycopg2-binary==2.9.12`, `pgvector>=0.3.0`) and FastAPI (`psycopg2-binary==2.9.9`, `pgvector==0.2.5`) isolated cleanly:

```bash
cd ~/sevenwings/02_startups/neoEvent/backend

# 1. Django + Celery virtual environment
python3.12 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
python manage.py migrate
# Optional: python manage.py createsuperuser
deactivate

# 2. FastAPI AI Classifier virtual environment
python3.12 -m venv .venv-ai
source .venv-ai/bin/activate
pip install --upgrade pip
pip install -r media_classifier/requirements.txt
deactivate
```

### Step 5: Start the 3 Application Processes (3 Separate Terminals)

**Terminal 1 — Django API (Port `8000`):**
```bash
cd ~/sevenwings/02_startups/neoEvent/backend
source .venv/bin/activate
python manage.py runserver 0.0.0.0:8000
```

**Terminal 2 — Celery Worker:**
```bash
cd ~/sevenwings/02_startups/neoEvent/backend
source .venv/bin/activate
celery -A core worker --loglevel=info
```

**Terminal 3 — FastAPI AI Classifier (Port `8002`):**
```bash
cd ~/sevenwings/02_startups/neoEvent/backend
source .venv-ai/bin/activate
uvicorn media_classifier.main:app --host 0.0.0.0 --port 8002 --reload
```
