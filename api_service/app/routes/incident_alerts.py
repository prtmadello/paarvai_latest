from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import and_
from typing import List, Optional
from datetime import datetime, date
from api_service.app.db.session import get_db
from api_service.app.db.models import IncidentAlert
from api_service.app.services.zone_monitoring_service import get_alert_threshold
from pydantic import BaseModel
from api_service.app.utils.logger import get_logger
import os

logger = get_logger(__name__)

router = APIRouter()

class IncidentAlertResponse(BaseModel):
    id: str
    person_id: Optional[str]
    recognized_name: Optional[str]
    camera_id: str
    gender: Optional[str]
    face_id: Optional[str]  # Changed from int to str to support "person_1" format
    alert_type: str
    message: str  # Human-readable alert message
    video_file_path: Optional[str]  # Path to recorded incident video
    created_at: datetime
    
    class Config:
        from_attributes = True

@router.get("/api/v1/incident_alert", response_model=List[IncidentAlertResponse])
def get_incident_alerts(db: Session = Depends(get_db)):
    """Get today's incident alerts with date and time"""
    today = date.today()
    start_of_day = datetime.combine(today, datetime.min.time())
    end_of_day = datetime.combine(today, datetime.max.time())
    
    try:
        alerts = db.query(IncidentAlert).filter(
            and_(
                IncidentAlert.created_at >= start_of_day,
                IncidentAlert.created_at <= end_of_day
            )
        ).order_by(IncidentAlert.created_at.desc()).all()
        
        if not alerts:
            logger.debug(f"get_incident_alerts - No incident alerts found for date: {today}")
            return []
        
        result = []
        for alert in alerts:
            try:
                # Generate human-readable message based on alert type
                if alert.alert_type == "camera_obstruction":
                    message = f"Camera obstruction detected on camera {alert.camera_id}"
                elif alert.alert_type == "zone_violation":
                    track_id_str = alert.face_id or "Unknown"
                    threshold = get_alert_threshold()
                    message = f"Person (Track ID: {track_id_str}) stayed inside restricted zone for more than {threshold} seconds on camera {alert.camera_id}"
                elif alert.alert_type == "zone_people_count":
                    message = f"Crowd forming in the zone threshold exceeded on camera {alert.camera_id}"
                else:
                    name = alert.recognized_name or "Unknown"
                    face_id_str = alert.face_id or "Unknown"
                    message = f"Blocked person ID {face_id_str}, name: {name} walking in the premises"
                
                # Convert relative path to URL if video_file_path exists
                video_url = None
                if alert.video_file_path:
                    base_url = os.getenv('API_BASE_URL', 'http://localhost:8000')
                    if alert.video_file_path.startswith('incident_videos/'):
                        video_url = f"{base_url.rstrip('/')}/{alert.video_file_path}"
                    elif not os.path.isabs(alert.video_file_path):
                        video_url = f"{base_url.rstrip('/')}/incident_videos/{alert.video_file_path}"
                    else:
                        # Legacy absolute path - keep as is
                        video_url = alert.video_file_path
                
                result.append(IncidentAlertResponse(
                    id=str(alert.id),
                    person_id=str(alert.person_id) if alert.person_id else None,
                    recognized_name=alert.recognized_name,
                    camera_id=alert.camera_id,
                    gender=alert.gender,
                    face_id=alert.face_id,
                    alert_type=alert.alert_type,
                    message=message,
                    video_file_path=video_url,
                    created_at=alert.created_at
                ))
            except Exception as e:
                logger.error(f"get_incident_alerts - Error processing alert ID {alert.id}: {e}")
                continue
        
        return result
    except Exception as e:
        logger.error(f"get_incident_alerts - Error querying incident alerts: {e}")
        raise

