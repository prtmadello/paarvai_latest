from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from api_service.app.db.session import get_db
from api_service.app.services.heatmap_service import generate_heatmap, get_heatmap_images
from typing import List

router = APIRouter()

@router.get("/api/v1/get_heatmaps", response_model=List[str])
def heatmap_api(db: Session = Depends(get_db)):
    from api_service.app.services.heatmap_service import load_heatmap_zones
    
    zones, _ = load_heatmap_zones()  # Returns (zones, time_cfg)
    camera_ids = set()
    for zone in zones:
        camera_ids.add(zone.camera_id)
    
    for camera_id in camera_ids:
        generate_heatmap(db, camera_id)
    
    images = get_heatmap_images()
    return images

