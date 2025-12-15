from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from api_service.app.routes import incident_alerts, people_count, visited_people, trend_graph, customer_analytics, camera_stream, heatmap, register_person, combined_people_data
from api_service.app.utils.path_utils import get_workspace_root, get_ai_service_dir
from api_service.app.utils.logger import get_logger
import os

logger = get_logger(__name__)

app = FastAPI(title="Paarvai API Service", version="1.0.0")

# Configure CORS to allow cross-origin requests
# This is needed when HTML files are opened directly (file:// protocol) or from different origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allow all origins (for development)
    # For production, specify exact origins:
    # allow_origins=["http://localhost:8000", "http://127.0.0.1:8000", "null"],
    allow_credentials=True,
    allow_methods=["*"],  # Allow all HTTP methods
    allow_headers=["*"],  # Allow all headers
)

# Get workspace root and ai_service directory using robust path finder
workspace_root = get_workspace_root()
ai_service_dir = get_ai_service_dir()

# Mount static file directories
# Serve incident videos: localhost:8000/incident_videos/2025-11-12/video.mp4
incident_videos_dir = os.path.join(ai_service_dir, "incident_videos")
if os.path.exists(incident_videos_dir):
    app.mount("/incident_videos", StaticFiles(directory=incident_videos_dir, html=True), name="incident_videos")
    logger.info(f"main - Mounted incident_videos from: {incident_videos_dir}")
else:
    logger.warning(f"main - Incident videos directory not found: {incident_videos_dir}")

# Serve face images: localhost:8000/face_images/identity_id_name_timestamp.jpg
face_images_dir = os.path.join(ai_service_dir, "output", "face_images")
# Create directory if it doesn't exist
os.makedirs(face_images_dir, exist_ok=True)
if os.path.exists(face_images_dir):
    app.mount("/face_images", StaticFiles(directory=face_images_dir), name="face_images")
    logger.info(f"main - Mounted face_images from: {face_images_dir}")
else:
    logger.warning(f"main - Face images directory not found: {face_images_dir}")

# Serve storage files if needed: localhost:8000/storage/file.json
storage_dir = os.path.join(ai_service_dir, "storage")
if os.path.exists(storage_dir):
    app.mount("/storage", StaticFiles(directory=storage_dir), name="storage")

# Serve heatmap images: localhost:8000/static/heatmap_camera_X.png
static_dir = os.path.join(workspace_root, "api_service", "static")
os.makedirs(static_dir, exist_ok=True)
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")
    logger.info(f"main - Mounted static from: {static_dir}")
else:
    logger.warning(f"main - Static directory not found: {static_dir}")

# create api layer rounts -> lets follow this file alone team
app.include_router(incident_alerts.router)
app.include_router(people_count.router)
app.include_router(visited_people.router)
app.include_router(combined_people_data.router)
app.include_router(trend_graph.router)
app.include_router(customer_analytics.router)
app.include_router(camera_stream.router)
app.include_router(heatmap.router)
app.include_router(register_person.router)

@app.get("/")
def root():
    return {"message": "Paarvai API Service is running"}

@app.get("/health")
def health():
    return {"status": "healthy"}

