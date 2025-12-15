from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import and_, func
from datetime import datetime, date
from api_service.app.db.session import get_db
from api_service.app.db.models import DailyObjectCounts, PersonDetails, PersonRole, EventType, IncidentAlert
from api_service.app.services.count_service import get_count_service
from api_service.app.services.daily_count_service import DailyCountService
from api_service.app.utils.logger import get_logger
from pydantic import BaseModel

logger = get_logger(__name__)

router = APIRouter()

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

class PeopleCountResponse(BaseModel):
    total_incident: int
    total_entry_today: int
    customer: CustomerCounts
    employee: EmployeeCounts
    vehicles: VehicleCounts

@router.get("/api/v1/get-people-count", response_model=PeopleCountResponse)
def get_people_count(db: Session = Depends(get_db)):

    today = date.today()
    start_of_day = datetime.combine(today, datetime.min.time())
    end_of_day = datetime.combine(today, datetime.max.time())
    
    try:
        total_incident = db.query(func.count(IncidentAlert.id)).filter(
            and_(
                IncidentAlert.created_at >= start_of_day,
                IncidentAlert.created_at <= end_of_day
            )
        ).scalar() or 0
    except Exception as e:
        logger.error(f"get_people_count - Error querying incident alerts: {e}")
        total_incident = 0
    
    try:
        # Get counts from centralized database table
        daily_count_service = DailyCountService(db)
        counts = daily_count_service.get_today_counts()
        
        # Subtract employee counts from customer counts to ensure employees are not double-counted
        # (due to line crossing logic, employees may have been added as customers)
        employee_total = counts["employee"]["total_visited"]
        employee_live = counts["employee"]["live"]
        
        # Calculate adjusted customer counts by subtracting employee counts
        customer_total_visited = max(0, counts["customer"]["total_visited"] - employee_total)
        customer_live = max(0, counts["customer"]["live"] - employee_live)
        
        total_entry_today = customer_total_visited + employee_total
        
        return PeopleCountResponse(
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
        logger.error(f"get_people_count - Missing key in counts dictionary: {e}")
        raise
    except Exception as e:
        logger.error(f"get_people_count - Error getting daily counts: {e}")
        raise

