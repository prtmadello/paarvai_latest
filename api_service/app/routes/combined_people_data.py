from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import and_, func
from datetime import datetime, date
from api_service.app.db.session import get_db
from api_service.app.db.models import DailyObjectCounts, PersonDetails, PersonRole, EventType, IncidentAlert
from api_service.app.services.daily_count_service import DailyCountService
from api_service.app.utils.logger import get_logger
from pydantic import BaseModel
from typing import List, Optional
import os

logger = get_logger(__name__)

router = APIRouter()

# Reuse models from people_count and visited_people routes
class CustomerCounts(BaseModel):
    total_visited: int
    live: int
    known: int
    unknown: int

class EmployeeCounts(BaseModel):
    total_visited: int
    live: int

class VehicleCounts(BaseModel):
    total_visited: int
    live: int

class PeopleCountData(BaseModel):
    total_incident: int
    total_entry_today: int
    customer: CustomerCounts
    employee: EmployeeCounts
    vehicles: VehicleCounts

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

class CombinedPeopleDataResponse(BaseModel):
    people_count: PeopleCountData
    visited_people: List[VisitedPersonResponse]

@router.get("/api/v1/get-combined-people-data", response_model=CombinedPeopleDataResponse)
def get_combined_people_data(db: Session = Depends(get_db)):
    """
    Combined endpoint that returns both people count statistics and visited people list
    """
    today = date.today()
    start_of_day = datetime.combine(today, datetime.min.time())
    end_of_day = datetime.combine(today, datetime.max.time())
    
    # Get people count data
    try:
        total_incident = db.query(func.count(IncidentAlert.id)).filter(
            and_(
                IncidentAlert.created_at >= start_of_day,
                IncidentAlert.created_at <= end_of_day
            )
        ).scalar() or 0
    except Exception as e:
        logger.error(f"get_combined_people_data - Error querying incident alerts: {e}")
        total_incident = 0
    
    try:
        # Get counts from centralized database table
        daily_count_service = DailyCountService(db)
        counts = daily_count_service.get_today_counts()
        
        # Subtract employee counts from customer counts to ensure employees are not double-counted
        employee_total = counts["employee"]["total_visited"]
        employee_live = counts["employee"]["live"]
        
        # Calculate adjusted customer counts by subtracting employee counts
        customer_total_visited = max(0, counts["customer"]["total_visited"] - employee_total)
        customer_live = max(0, counts["customer"]["live"] - employee_live)
        
        total_entry_today = customer_total_visited + employee_total
        
        people_count_data = PeopleCountData(
            total_incident=total_incident,
            total_entry_today=total_entry_today,
            customer=CustomerCounts(
                total_visited=customer_total_visited,
                live=customer_live,
                known=counts["customer"]["known"],
                unknown=counts["customer"]["unknown"]
            ),
            employee=EmployeeCounts(
                total_visited=counts["employee"]["total_visited"],
                live=counts["employee"]["live"]
            ),
            vehicles=VehicleCounts(
                total_visited=counts["vehicles"]["total_visited"],
                live=counts["vehicles"]["live"]
            )
        )
    except KeyError as e:
        logger.error(f"get_combined_people_data - Missing key in counts dictionary: {e}")
        raise
    except Exception as e:
        logger.error(f"get_combined_people_data - Error getting daily counts: {e}")
        raise
    
    # Get visited people data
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
        logger.error(f"get_combined_people_data - Error querying entry events: {e}")
        raise
    
    # Build visited people result
    visited_people_list = []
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
                    logger.error(f"get_combined_people_data - Error querying person events for person_id {event.person_id}: {e}")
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
                
                visited_people_list.append(VisitedPersonResponse(
                    person_id=str(person.id),
                    person_name=person.person_name,
                    role=person.role.value,
                    gender=gender,
                    face_image_path=face_image_url,
                    first_seen=first_seen,
                    last_seen=last_seen
                ))
        except Exception as e:
            logger.error(f"get_combined_people_data - Error processing person for event person_id {event.person_id}: {e}")
            continue
    
    # Sort by first_seen (most recent first)
    visited_people_list.sort(key=lambda x: x.first_seen, reverse=True)
    
    return CombinedPeopleDataResponse(
        people_count=people_count_data,
        visited_people=visited_people_list
    )

