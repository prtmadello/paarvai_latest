# Paarvai App – Run Procedure

## Prerequisites
- Docker & Docker Compose installed 
- Python virtual environment (`venv`) set up 
- All dependencies installed (`pip install -r requirements.txt`)

---

## Start Sequence

### 1. Start Kafka
```bash
cd paarvai_app
sudo docker-compose up -d
```

---

### 2. Create Database *(first time only)*
```bash
cd paarvai_app && source venv/bin/activate && python api_service/create_db.py
```

---

### 3. Start AI Service
```bash
cd paarvai_app
source venv/bin/activate
PYTHONPATH=paarvai_app python ai_service/main.py
```

---

### 4. Start API Service
```bash
cd paarvai_app
source venv/bin/activate
PYTHONPATH=paarvai_app python api_service/main.py
```

---

### 5. View Kafka Data (Monitor Logs)
```bash
cd paarvai_app
source venv/bin/activate
PYTHONPATH=paarvai_app python ai_service/tools/kafka_monitor_logs.py
```

---

## Available API Endpoints

| Endpoint | Method | Description |
|-----------|---------|-------------|
| `/health` | GET | Health check – returns service health status |
| `/api/v1/get-people-count` | GET | Returns total incident count, total entries today, and customer/employee/vehicle counts (live, known, unknown) |
| `/api/v1/get-customer-analytics` | GET | Returns new customers (unknown) and existing customers (known) for today |
| `/api/v1/get-trend-graph` | GET | Returns hourly visitor count trend for today (0–23 hours) |
| `/api/v1/get-visted-people` | GET | Returns list of recognized people who visited today with details (name, role, gender, face image, first/last seen) |
| `/api/v1/incident_alert` | GET | Returns list of today's incident alerts (blocked persons, camera obstructions) with video file paths |
---

**Tip:** Always start Kafka first before running the AI or API services.


# Paarvai App – Run Procedure (updated for Docker)

Prereqs
- Docker & Docker Compose installed
- (For GPU mode) nvidia-container-toolkit installed and Docker configured for GPUs
- Ensure .env is configured (do NOT commit .env to repo)

Quick Docker (recommended)
1) Prepare per-service requirements (one-time in development)
   python3 copy_requirements.py

2) Build images (BuildKit recommended)
   DOCKER_BUILDKIT=1 docker-compose build --no-cache

3) Start services
   docker-compose up -d

4) Check logs
   docker-compose logs -f api_service ai_service db kafka

Notes
- The compose file now uses per-service build contexts (./ai_service and ./api_service).
- To switch AI to GPU mode:
  - Edit .env: set AI_DOCKERFILE=Dockerfile.gpu and AI_IMAGE accordingly
  - Ensure host has NVIDIA drivers and nvidia-container-toolkit installed
  - Start AI container with GPU access (compose GPU settings depend on compose version).
- Database:
  - POSTGRES_USER in .env is a regular username (no '@'); pgAdmin email remains an email address.
  - Passwords that start with `#` are quoted to avoid being treated as comments.

Troubleshooting
- If docker-compose build reports "Cannot locate specified Dockerfile", ensure Dockerfiles exist in each service directory and that .dockerignore does not exclude them.
- If API can't connect to DB: check DATABASE_URL in .env and db logs for authentication errors.