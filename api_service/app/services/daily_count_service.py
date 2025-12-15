from sqlalchemy.orm import Session
from sqlalchemy import and_
from datetime import date, datetime
from api_service.app.db.models import DailyPeopleCounts, PersonRole
from api_service.app.utils.logger import get_logger
import uuid

logger = get_logger(__name__)

class DailyCountService:    
    def __init__(self, db: Session):
        self.db = db
    
    def get_or_create_today(self) -> DailyPeopleCounts:
        """Get or create today's count record"""
        try:
            today = date.today()
            count_record = self.db.query(DailyPeopleCounts).filter(
                DailyPeopleCounts.date == today
            ).first()
            
            if not count_record:
                count_record = DailyPeopleCounts(
                    id=uuid.uuid4(),
                    date=today,
                    customer_total_visited=0,
                    customer_live=0,
                    customer_known=0,
                    customer_unknown=0,
                    customer_known_male=0,
                    customer_known_female=0,
                    customer_unknown_male=0,
                    customer_unknown_female=0,
                    employee_total_visited=0,
                    employee_live=0,
                    vehicle_total_visited=0,
                    vehicle_live=0
                )
                self.db.add(count_record)
                self.db.commit()
                self.db.refresh(count_record)
            
            return count_record
        except Exception as e:
            logger.error(f"DailyCountService - get_or_create_today - Error getting or creating today's count record: {e}")
            raise
    
    def increment_entry(self, role: PersonRole, is_known: bool = False, gender: str = None):

        try:
            count_record = self.get_or_create_today()
            
            # CRITICAL: Employees should NEVER be counted as customers
            # Check employee role first to ensure they are excluded from customer counts
            if role == PersonRole.employee:
                count_record.employee_total_visited += 1
                count_record.employee_live += 1
            elif role == PersonRole.customer or role == PersonRole.unknown:
                count_record.customer_total_visited += 1
                count_record.customer_live += 1
                if is_known:
                    count_record.customer_known += 1
                    # Increment gender-specific known customer counts
                    if gender and gender.lower() == "male":
                        count_record.customer_known_male += 1
                    elif gender and gender.lower() == "female":
                        count_record.customer_known_female += 1
                else:
                    count_record.customer_unknown += 1
                    # Increment gender-specific unknown customer counts
                    if gender and gender.lower() == "male":
                        count_record.customer_unknown_male += 1
                    elif gender and gender.lower() == "female":
                        count_record.customer_unknown_female += 1
            
            count_record.updated_at = datetime.utcnow()
            self.db.commit()
            self.db.refresh(count_record)
        except Exception as e:
            logger.error(f"DailyCountService - increment_entry - Error incrementing entry for role {role}: {e}")
            self.db.rollback()
            raise
    
    def decrement_exit(self, role: PersonRole, is_known: bool = False, gender: str = None):
        
        try:
            count_record = self.get_or_create_today()
            
            if role == PersonRole.customer or role == PersonRole.unknown:
                if count_record.customer_live > 0:
                    count_record.customer_live -= 1
                    # Decrement gender-specific customer counts
                    if is_known:
                        # Decrement gender-specific known customer counts
                        if gender and gender.lower() == "male" and count_record.customer_known_male > 0:
                            count_record.customer_known_male -= 1
                        elif gender and gender.lower() == "female" and count_record.customer_known_female > 0:
                            count_record.customer_known_female -= 1
                    else:
                        # Decrement gender-specific unknown customer counts
                        if gender and gender.lower() == "male" and count_record.customer_unknown_male > 0:
                            count_record.customer_unknown_male -= 1
                        elif gender and gender.lower() == "female" and count_record.customer_unknown_female > 0:
                            count_record.customer_unknown_female -= 1
            elif role == PersonRole.employee:
                if count_record.employee_live > 0:
                    count_record.employee_live -= 1
            
            count_record.updated_at = datetime.utcnow()
            self.db.commit()
            self.db.refresh(count_record)
        except Exception as e:
            logger.error(f"DailyCountService - decrement_exit - Error decrementing exit for role {role}: {e}")
            self.db.rollback()
            raise
    
    def get_today_counts(self) -> dict:
        """Get today's counts"""
        count_record = self.get_or_create_today()
        
        return {
            "customer": {
                "total_visited": count_record.customer_total_visited,
                "live": count_record.customer_live,
                "known": count_record.customer_known,
                "unknown": count_record.customer_unknown
            },
            "employee": {
                "total_visited": count_record.employee_total_visited,
                "live": count_record.employee_live
            },
            "vehicles": {
                "total_visited": count_record.vehicle_total_visited,
                "live": count_record.vehicle_live
            }
        }
    
    def increment_vehicle_entry(self):
        """
        Increment vehicle total_visited count when a new vehicle is detected.
        - total_visited: increases (cumulative count for the day)
        - live: should be updated separately via update_vehicle_live_count
        """
        try:
            count_record = self.get_or_create_today()
            count_record.vehicle_total_visited += 1
            count_record.updated_at = datetime.utcnow()
            self.db.commit()
            self.db.refresh(count_record)
        except Exception as e:
            logger.error(f"DailyCountService - increment_vehicle_entry - Error incrementing vehicle entry: {e}")
            self.db.rollback()
            raise
    
    def update_vehicle_live_count(self, live_count: int):
        """
        Update the live vehicle count based on current detections.
        - live: current number of vehicles detected in the frame
        
        Args:
            live_count: Current number of vehicles detected
        """
        try:
            count_record = self.get_or_create_today()
            count_record.vehicle_live = live_count
            count_record.updated_at = datetime.utcnow()
            self.db.commit()
            self.db.refresh(count_record)
        except Exception as e:
            logger.error(f"DailyCountService - update_vehicle_live_count - Error updating vehicle live count: {e}")
            self.db.rollback()
            raise
    
    def get_counts_by_date(self, target_date: date) -> dict:
        """Get counts for a specific date"""
        try:
            count_record = self.db.query(DailyPeopleCounts).filter(
                DailyPeopleCounts.date == target_date
            ).first()
            
            if not count_record:
                return {
                    "customer": {"total_visited": 0, "live": 0, "known": 0, "unknown": 0},
                    "employee": {"total_visited": 0, "live": 0},
                    "vehicles": {"total_visited": 0, "live": 0}
                }
            
            return {
                "customer": {
                    "total_visited": count_record.customer_total_visited,
                    "live": count_record.customer_live,
                    "known": count_record.customer_known,
                    "unknown": count_record.customer_unknown
                },
                "employee": {
                    "total_visited": count_record.employee_total_visited,
                    "live": count_record.employee_live
                },
                "vehicles": {
                    "total_visited": count_record.vehicle_total_visited,
                    "live": count_record.vehicle_live
                }
            }
        except Exception as e:
            logger.error(f"DailyCountService - get_counts_by_date - Error getting counts for date {target_date}: {e}")
            raise

