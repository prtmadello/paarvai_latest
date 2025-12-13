from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import and_, func, case, String, literal_column
from datetime import datetime, date, timezone
from zoneinfo import ZoneInfo
from api_service.app.db.session import get_db
from api_service.app.db.models import DailyObjectCounts, EventType, PersonDetails
from pydantic import BaseModel
from typing import List

router = APIRouter()

# IST timezone (UTC+5:30)
IST = ZoneInfo("Asia/Kolkata")

class TrendDataPoint(BaseModel):
    hour: int
    count: int
    male: int
    female: int

@router.get("/api/v1/get-trend-graph", response_model=List[TrendDataPoint])
def get_trend_graph(db: Session = Depends(get_db)):
    # Get today's date in IST timezone
    now_ist = datetime.now(IST)
    today_ist = now_ist.date()
    
    # Start and end of day in IST (convert to UTC for database comparison)
    start_of_day_ist = datetime.combine(today_ist, datetime.min.time()).replace(tzinfo=IST)
    end_of_day_ist = datetime.combine(today_ist, datetime.max.time()).replace(tzinfo=IST)
    
    start_of_day_utc = start_of_day_ist.astimezone(timezone.utc).replace(tzinfo=None)
    end_of_day_utc = end_of_day_ist.astimezone(timezone.utc).replace(tzinfo=None)
    
    hour_expr = literal_column("""
        EXTRACT(HOUR FROM (
            (COALESCE(daily_object_counts.in_time, daily_object_counts.date)::timestamp 
             AT TIME ZONE 'UTC') 
            AT TIME ZONE 'Asia/Kolkata'
        ))
    """)
    
    # Get gender from DailyObjectCounts.gender (works for both known and unknown)
    # For known people, also check PersonDetails.person_metadata if gender not in DailyObjectCounts
    gender_from_person = func.lower(func.cast(PersonDetails.person_metadata['gender'].astext, String))
    gender_field = func.lower(func.coalesce(DailyObjectCounts.gender, gender_from_person))
    
    # Query includes both known (person_id exists) and unknown (person_id is NULL) people
    # Filter by category="customer" only to exclude employees from trend graph
    # The outerjoin ensures we get all entries from DailyObjectCounts, even if person_id is NULL
    hourly_counts = db.query(
        hour_expr.label('hour'),
        func.count(DailyObjectCounts.id).label('count'),
        func.sum(case((gender_field == 'male', 1), else_=0)).label('male_count'),
        func.sum(case((gender_field == 'female', 1), else_=0)).label('female_count')
    ).outerjoin(
        PersonDetails, DailyObjectCounts.person_id == PersonDetails.id
    ).filter(
        and_(
            DailyObjectCounts.event_type == EventType.entry,
            DailyObjectCounts.date >= start_of_day_utc,
            DailyObjectCounts.date <= end_of_day_utc,
            DailyObjectCounts.category == "customer"  # Only count customers, exclude employees
        )
    ).group_by(hour_expr).order_by(hour_expr).all()
        
    count_dict = {}
    for row in hourly_counts:
        hour = int(row.hour)
        count_dict[hour] = {
            'count': int(row.count or 0),
            'male': int(row.male_count or 0),
            'female': int(row.female_count or 0)
        }
    
    result = []
    for hour in range(24):
        data = count_dict.get(hour, {'count': 0, 'male': 0, 'female': 0})
        result.append(TrendDataPoint(
            hour=hour,
            count=data['count'],
            male=data['male'],
            female=data['female']
        ))
    
    return result

