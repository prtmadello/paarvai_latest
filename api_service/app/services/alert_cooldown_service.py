from datetime import datetime
from typing import Optional
from sqlalchemy.orm import Session
from api_service.app.db.models import IncidentAlert
from api_service.app.services.alert_service import _load_config
from api_service.app.utils.logger import get_logger
import uuid

logger = get_logger(__name__)


def should_trigger_alert(
    alert_type: str,
    db_session: Session,
    person_id: Optional[str] = None,
    camera_id: Optional[str] = None,
    track_id: Optional[int] = None
) -> bool:
    try:
        # Load cooldown configuration
        config = _load_config()
        cooldown_times = config.get('alerts', {}).get('cooldown_times', {})
        cooldown_seconds = cooldown_times.get(alert_type)
        
        # If no cooldown configured, allow alert
        if cooldown_seconds is None:
            logger.debug(f"should_trigger_alert - No cooldown configured for {alert_type}, allowing alert")
            return True
        
        # Build query based on alert type
        query = db_session.query(IncidentAlert).filter(
            IncidentAlert.alert_type == alert_type
        )
        
        if alert_type == 'blocked_person':
            # Blocked person: check by person_id (UUID) or face_id (for non-UUID identity_ids)
            if not person_id:
                logger.warning(f"should_trigger_alert - No person_id provided for blocked_person alert, allowing alert")
                return True
            
            # Try to convert person_id to UUID
            person_uuid = None
            is_valid_uuid = False
            try:
                person_uuid = uuid.UUID(person_id) if isinstance(person_id, str) else person_id
                is_valid_uuid = True
            except (ValueError, TypeError):
                # person_id is not a UUID (could be visitor_123, person_xxx, etc.)
                # In this case, we'll check by face_id instead
                is_valid_uuid = False
            
            if is_valid_uuid:
                # Check by person_id (UUID)
                query = query.filter(IncidentAlert.person_id == person_uuid)
            else:
                # Check by face_id (which stores the identity_id string for non-UUID cases)
                # Also need to check camera_id to ensure it's the same camera
                if camera_id:
                    query = query.filter(
                        IncidentAlert.face_id == str(person_id),
                        IncidentAlert.camera_id == camera_id
                    )
                else:
                    query = query.filter(IncidentAlert.face_id == str(person_id))
            
        elif alert_type == 'camera_obstruction':
            # Camera obstruction: check by camera_id
            if not camera_id:
                logger.warning(f"should_trigger_alert - No camera_id provided for camera_obstruction alert, allowing alert")
                return True
            
            query = query.filter(IncidentAlert.camera_id == camera_id)
            
        elif alert_type == 'zone_people_count':
            # Zone people count: check by camera_id
            if not camera_id:
                logger.warning(f"should_trigger_alert - No camera_id provided for zone_people_count alert, allowing alert")
                return True
            
            query = query.filter(IncidentAlert.camera_id == camera_id)
            
        elif alert_type == 'zone_violation':
            # Zone violation: check by camera_id and track_id (stored in face_id)
            if not camera_id or track_id is None:
                logger.warning(f"should_trigger_alert - Missing camera_id or track_id for zone_violation alert, allowing alert")
                return True
            
            query = query.filter(
                IncidentAlert.camera_id == camera_id,
                IncidentAlert.face_id == str(track_id)
            )
        else:
            # Unknown alert type, allow alert
            logger.warning(f"should_trigger_alert - Unknown alert_type: {alert_type}, allowing alert")
            return True
        
        # Get the most recent matching alert
        last_alert = query.order_by(IncidentAlert.created_at.desc()).first()
        
        if not last_alert:
            # No previous alert found, allow this alert
            logger.debug(f"should_trigger_alert - No previous {alert_type} alert found, allowing alert")
            return True
        
        # Calculate time difference
        current_time = datetime.utcnow()
        time_diff = (current_time - last_alert.created_at).total_seconds()
        
        if time_diff >= cooldown_seconds:
            # Cooldown passed, allow alert
            logger.debug(f"should_trigger_alert - Cooldown passed for {alert_type}: {time_diff:.1f}s >= {cooldown_seconds}s, allowing alert")
            return True
        else:
            # Still in cooldown period, block alert
            logger.debug(f"should_trigger_alert - Cooldown active for {alert_type}: {time_diff:.1f}s < {cooldown_seconds}s, blocking alert")
            return False
            
    except Exception as e:
        # On any error, allow alert (fail-open approach)
        logger.error(f"should_trigger_alert - Error checking cooldown for {alert_type}: {e}, allowing alert (fail-open)", exc_info=True)
        return True

