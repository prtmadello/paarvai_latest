from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import and_, distinct
from datetime import datetime, date
from api_service.app.db.session import get_db
from api_service.app.db.models import DailyObjectCounts, PersonDetails, PersonRole, EventType
from api_service.app.utils.logger import get_logger
from pydantic import BaseModel
from typing import List, Optional
import os

logger = get_logger(__name__)

router = APIRouter()

class VisitedPersonResponse(BaseModel):
    person_id: str
    person_name: Optional[str]
    role: str
    gender: Optional[str]
    face_image_path: Optional[str]
    first_seen: datetime
    last_seen: datetime
    
    class Config:
        from_attributes = True

@router.get("/api/v1/get-visited-people", response_model=List[VisitedPersonResponse])
def get_visited_people(db: Session = Depends(get_db)):
    """
    Get all recognized people who have visited today
    Returns person details including face_image_path if available
    """
    today = date.today()
    start_of_day = datetime.combine(today, datetime.min.time())
    end_of_day = datetime.combine(today, datetime.max.time())
    
    try:
        # Query unique persons who entered today
        entry_events = db.query(DailyObjectCounts).join(
            PersonDetails, DailyObjectCounts.person_id == PersonDetails.id
        ).filter(
            and_(
                DailyObjectCounts.event_type == EventType.entry,
                DailyObjectCounts.date >= start_of_day,
                DailyObjectCounts.date <= end_of_day,
                PersonDetails.person_name.isnot(None),  # Only recognized people
                PersonDetails.person_name != "Unknown"
            )
        ).distinct(DailyObjectCounts.person_id).all()
    except Exception as e:
        logger.error(f"get_visited_people - Error querying entry events: {e}")
        raise
    
    # Build result with person details
    result = []
    processed_person_ids = set()
    
    for event in entry_events:
        if not event.person_id or event.person_id in processed_person_ids:
            continue
        
        processed_person_ids.add(event.person_id)
        
        try:
            person = event.person
            if person:
                # Get first and last seen times for this person today
                try:
                    person_events = db.query(DailyObjectCounts).filter(
                        and_(
                            DailyObjectCounts.person_id == event.person_id,
                            DailyObjectCounts.event_type == EventType.entry,
                            DailyObjectCounts.date >= start_of_day,
                            DailyObjectCounts.date <= end_of_day
                        )
                    ).order_by(DailyObjectCounts.in_time.asc()).all()
                except Exception as e:
                    logger.error(f"get_visited_people - Error querying person events for person_id {event.person_id}: {e}")
                    person_events = []
                
                first_seen = person_events[0].in_time if person_events else event.date
                last_seen = person_events[-1].in_time if person_events else event.date
                
                # Get gender from metadata if available
                gender = None
                if person.person_metadata and isinstance(person.person_metadata, dict):
                    gender = person.person_metadata.get("gender")
                
                # Convert path to URL if face_image_path exists
                face_image_url = None
                if person.face_image_path:
                    base_url = os.getenv('API_BASE_URL', 'http://localhost:8000')
                    
                    if os.path.isabs(person.face_image_path):
                        filename = os.path.basename(person.face_image_path)
                        face_image_url = f"{base_url.rstrip('/')}/face_images/{filename}"
                    elif person.face_image_path.startswith('face_images/'):
                        face_image_url = f"{base_url.rstrip('/')}/{person.face_image_path}"
                    else:
                        face_image_url = f"{base_url.rstrip('/')}/face_images/{person.face_image_path}"
                
                result.append(VisitedPersonResponse(
                    person_id=str(person.id),
                    person_name=person.person_name,
                    role=person.role.value,
                    gender=gender,
                    face_image_path=face_image_url,
                    first_seen=first_seen,
                    last_seen=last_seen
                ))
        except Exception as e:
            logger.error(f"get_visited_people - Error processing person for event person_id {event.person_id}: {e}")
            continue
    
    # Sort by first_seen (most recent first)
    result.sort(key=lambda x: x.first_seen, reverse=True)
    
    return result

