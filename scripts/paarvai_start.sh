#!/bin/bash

echo "==============================="
echo "🚀 Paarvai System Startup"
echo "==============================="

# ---- ENV SELECTION ----
ENVIRONMENT=${1:-dev}   # default = dev

BASE_DIR="/apps/$ENVIRONMENT"
APP_DIR="$BASE_DIR/paarvai_app"
UI_DIR="$BASE_DIR/paarvai_ui/paarvai"
VENV="$APP_DIR/myenv"
LOG_DIR="/var/log"

echo "🌍 Environment: $ENVIRONMENT"
echo "📁 App Directory: $APP_DIR"

# ---- VALIDATE ENV ----
if [[ ! -d "$APP_DIR" ]]; then
  echo "❌ Environment directory not found: $APP_DIR"
  exit 1
fi

# ---- BOOT DELAY ----
echo "⏳ Waiting for system to stabilize..."
sleep 30

# ---- DOCKER WAIT LOOP ----
echo "🐳 Waiting for Docker..."
until docker info &>/dev/null
do
    sleep 5
done
echo "✅ Docker is ready"

# ---- KILL OLD PROCESSES ----
echo "🧹 Cleaning up old processes..."
pkill -f "$APP_DIR/ai_service/camera_main.py"
pkill -f "$APP_DIR/api_service/main.py"
pkill -f "npm run dev"
pkill -f vite
pkill -f node

sleep 2

# ---- DOCKER STARTUP ----
echo "🐳 Starting Docker containers..."
cd "$APP_DIR" || exit
docker compose down
docker compose up -d kafka zookeeper

sleep 5

# ---- PYTHON ENV ----
echo "🐍 Activating virtual environment..."
source "$VENV/bin/activate"

# ---- AI SERVICE ----
echo "🤖 Starting AI service..."
PYTHONPATH="$APP_DIR" \
nohup python "$APP_DIR/ai_service/camera_main.py" \
  >> "$LOG_DIR/paarvai_ai.log" 2>&1 &

# ---- API SERVICE ----
echo "🌐 Starting API service..."
PYTHONPATH="$APP_DIR" \
nohup python "$APP_DIR/api_service/main.py" \
  >> "$LOG_DIR/paarvai_api.log" 2>&1 &

# ---- FRONTEND ----
echo "🎨 Starting UI service..."
cd "$UI_DIR" || exit
nohup npm run dev >> "$LOG_DIR/paarvai_ui.log" 2>&1 &

echo "✅ All services started"

