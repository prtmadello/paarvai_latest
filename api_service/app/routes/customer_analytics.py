from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import and_, func, distinct
from datetime import date, datetime
from api_service.app.db.session import get_db
from api_service.app.db.models import DailyObjectCounts, PersonDetails, PersonRole, EventType, DailyPeopleCounts
from pydantic import BaseModel
from api_service.app.utils.logger import get_logger

logger = get_logger(__name__)

router = APIRouter()

class CustomerCounts(BaseModel):
    total: int
    male: int
    female: int

class CustomerAnalyticsResponse(BaseModel):
    new_customers: CustomerCounts
    existing_customers: CustomerCounts

@router.get("/api/v1/get-customer-analytics", response_model=CustomerAnalyticsResponse)
def get_customer_analytics(db: Session = Depends(get_db)):
    today = date.today()
    start_of_day = datetime.combine(today, datetime.min.time())
    end_of_day = datetime.combine(today, datetime.max.time())
    
    try:
        # Count recognized customers (known customers)
        # Recognized = person_name is not null and not "Unknown", with role = customer
        known_customers_count = db.query(func.count(distinct(DailyObjectCounts.person_id))).join(
            PersonDetails, DailyObjectCounts.person_id == PersonDetails.id
        ).filter(
            and_(
                DailyObjectCounts.event_type == EventType.entry,
                DailyObjectCounts.date >= start_of_day,
                DailyObjectCounts.date <= end_of_day,
                PersonDetails.role == PersonRole.customer,
                PersonDetails.person_name.isnot(None),
                PersonDetails.person_name != "Unknown"
            )
        ).scalar() or 0
        
        # Get total customers from DailyPeopleCounts (includes both known and unknown)
        daily_count = db.query(DailyPeopleCounts).filter(
            DailyPeopleCounts.date == today
        ).first()
        
        total_customers_count = daily_count.customer_total_visited if daily_count else 0
        
        # Unknown customers = total - known
        unknown_customers_count = total_customers_count - known_customers_count
        
        logger.debug(f"get_customer_analytics - Known: {known_customers_count}, Total: {total_customers_count}, Unknown: {unknown_customers_count}")
        
        return CustomerAnalyticsResponse(
            new_customers=CustomerCounts(
                total=unknown_customers_count,
                male=0,
                female=0
            ),
            existing_customers=CustomerCounts(
                total=known_customers_count,
                male=0,
                female=0
            )
        )
    except Exception as e:
        logger.error(f"get_customer_analytics - Error querying customer analytics: {e}")
        raise

