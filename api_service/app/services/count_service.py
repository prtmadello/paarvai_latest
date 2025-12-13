from typing import Dict
from datetime import datetime
from threading import Lock
from api_service.app.db.models import PersonRole
from api_service.app.utils.logger import get_logger

logger = get_logger(__name__)

class CountService:

    def __init__(self):
        self._lock = Lock()
        self._counts = {
            "customer": {
                "total": 0,
                "known": 0,
                "unknown": 0
            },
            "employee": {
                "total": 0
            }
        }
        self._seen_person_ids = set()
    
    def reset(self):
        """Reset all counts (e.g., at start of day)"""
        try:
            with self._lock:
                self._counts = {
                    "customer": {
                        "total": 0,
                        "known": 0,
                        "unknown": 0
                    },
                    "employee": {
                        "total": 0
                    }
                }
                self._seen_person_ids = set()
            logger.debug(f"CountService - reset - All counts reset successfully")
        except Exception as e:
            logger.error(f"CountService - reset - Error resetting counts: {e}")
    
    def record_entry(self, person_id: str, role: PersonRole, recognized_name: str = None):
        try:
            with self._lock:
                if person_id in self._seen_person_ids:
                    return
                
                self._seen_person_ids.add(person_id)
                
                # CRITICAL: Employees should NEVER be counted as customers
                # Check employee role first to ensure they are excluded from customer counts
                if role == PersonRole.employee:
                    self._counts["employee"]["total"] += 1
                elif role == PersonRole.customer or role == PersonRole.unknown:
                    self._counts["customer"]["total"] += 1
                    # Known if has a recognized name
                    if recognized_name and recognized_name != "Unknown":
                        self._counts["customer"]["known"] += 1
                    else:
                        self._counts["customer"]["unknown"] += 1
        except Exception as e:
            logger.error(f"CountService - record_entry - Error recording entry for person_id {person_id}: {e}")
    
    def record_exit(self, person_id: str):
        """
        Record an exit event
        Removes the person from seen set so they can be counted again if they re-enter
        """
        try:
            with self._lock:
                if person_id in self._seen_person_ids:
                    self._seen_person_ids.remove(person_id)
                    # Note: We don't decrement counts on exit for now
                    # as the requirement is to track total walk-ins
        except Exception as e:
            logger.error(f"CountService - record_exit - Error recording exit for person_id {person_id}: {e}")
    
    def get_counts(self) -> Dict:
        """Get current live counts"""
        with self._lock:
            return {
                "customer": {
                    "total": self._counts["customer"]["total"],
                    "known": self._counts["customer"]["known"],
                    "unknown": self._counts["customer"]["unknown"]
                },
                "employee": {
                    "total": self._counts["employee"]["total"]
                }
            }

# Global instance
_count_service = None

def get_count_service() -> CountService:
    """Get the global count service instance"""
    global _count_service
    if _count_service is None:
        _count_service = CountService()
    return _count_service

