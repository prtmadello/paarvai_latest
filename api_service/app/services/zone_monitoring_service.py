from datetime import datetime
from shapely.geometry import Point, Polygon
from typing import Dict, Set
import os
import yaml
from api_service.app.utils.logger import get_logger

logger = get_logger(__name__)

DEFAULT_ALERT_THRESHOLD = 15
DEFAULT_ALERT_COOLDOWN = 30  
INACTIVITY_THRESHOLD = 15  

def get_alert_threshold() -> int:
    """Get alert threshold from config file, default to 120 seconds"""
    try:
        from api_service.app.utils.path_utils import get_api_service_dir
        
        api_service_dir = get_api_service_dir()
        config_path = os.path.join(api_service_dir, "config", "zones.yaml")
        
        if not os.path.exists(config_path):
            return DEFAULT_ALERT_THRESHOLD
        
        with open(config_path, 'r') as f:
            config = yaml.safe_load(f) or {}
        
        threshold = config.get("alert_threshold", DEFAULT_ALERT_THRESHOLD)
        try:
            threshold = int(threshold)
            if threshold <= 0:
                return DEFAULT_ALERT_THRESHOLD
            return threshold
        except (ValueError, TypeError):
            return DEFAULT_ALERT_THRESHOLD
    except Exception:
        return DEFAULT_ALERT_THRESHOLD

class PersonMonitor:
    def __init__(self, track_id, entry_time, alert_threshold):
        self.track_id = track_id
        self.entry_time = entry_time
        self.last_seen_time = entry_time
        self.alert_sent = False
        self.inside_box = True
        self.alert_threshold = alert_threshold

    def update(self, timestamp, inside):
        if inside:
            if not self.inside_box:
                self.entry_time = timestamp
            self.last_seen_time = timestamp
            self.inside_box = True
        else:
            self.inside_box = False

    def should_alert(self, current_time):
        if self.inside_box and not self.alert_sent:
            time_diff = current_time - self.entry_time
            if time_diff >= self.alert_threshold:
                logger.debug(f"PersonMonitor - should_alert - Alert triggered: track_id={self.track_id}, time_diff={time_diff:.2f}s, threshold={self.alert_threshold}s, entry_time={self.entry_time}, current_time={current_time}")
                self.alert_sent = True  # mark as alerted (will be reset after cooldown)
                return True
        return False
    
    def reset_alert_flag(self):
        """Reset alert flag to allow person to trigger another alert after cooldown"""
        self.alert_sent = False

class ZoneMonitoringService:
    def __init__(self):
        self.alert_threshold = self._load_alert_threshold()
        self.alert_cooldown = self._load_alert_cooldown()
        self.zones = self._load_zone_config()
        self.monitors_per_camera: Dict[str, Dict[int, PersonMonitor]] = {
            cam_id: {} for cam_id in self.zones.keys()
        }
        # Changed from Set to Dict to store {track_id: last_alert_timestamp}
        self.alert_history: Dict[str, Dict[int, float]] = {
            cam_id: {} for cam_id in self.zones.keys()
        }
        logger.debug(f"ZoneMonitoringService - __init__ - Zone monitoring service initialized with {len(self.zones)} camera zones, alert_threshold={self.alert_threshold}s, alert_cooldown={self.alert_cooldown}s")
    
    def _load_alert_threshold(self) -> int:
        """Load alert threshold from config file, default to 120 seconds"""
        try:
            from api_service.app.utils.path_utils import get_api_service_dir
            
            api_service_dir = get_api_service_dir()
            config_path = os.path.join(api_service_dir, "config", "zones.yaml")
            
            if not os.path.exists(config_path):
                logger.warning(f"ZoneMonitoringService - _load_alert_threshold - Zone config file not found at: {config_path}, using default alert_threshold={DEFAULT_ALERT_THRESHOLD}s")
                return DEFAULT_ALERT_THRESHOLD
            
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f) or {}
            
            threshold = config.get("alert_threshold", DEFAULT_ALERT_THRESHOLD)
            try:
                threshold = int(threshold)
                if threshold <= 0:
                    logger.warning(f"ZoneMonitoringService - _load_alert_threshold - Invalid alert_threshold value: {threshold}, using default {DEFAULT_ALERT_THRESHOLD}s")
                    return DEFAULT_ALERT_THRESHOLD
                return threshold
            except (ValueError, TypeError):
                logger.warning(f"ZoneMonitoringService - _load_alert_threshold - Invalid alert_threshold value: {threshold}, using default {DEFAULT_ALERT_THRESHOLD}s")
                return DEFAULT_ALERT_THRESHOLD
        except Exception as e:
            logger.error(f"ZoneMonitoringService - _load_alert_threshold - Error loading alert_threshold from config: {e}, using default {DEFAULT_ALERT_THRESHOLD}s")
            return DEFAULT_ALERT_THRESHOLD
    
    def _load_alert_cooldown(self) -> int:
        """Load alert cooldown from config file, default to 900 seconds (15 minutes)"""
        try:
            from api_service.app.utils.path_utils import get_api_service_dir
            
            api_service_dir = get_api_service_dir()
            config_path = os.path.join(api_service_dir, "config", "zones.yaml")
            
            if not os.path.exists(config_path):
                logger.warning(f"ZoneMonitoringService - _load_alert_cooldown - Zone config file not found at: {config_path}, using default alert_cooldown={DEFAULT_ALERT_COOLDOWN}s")
                return DEFAULT_ALERT_COOLDOWN
            
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f) or {}
            
            cooldown = config.get("alert_cooldown", DEFAULT_ALERT_COOLDOWN)
            try:
                cooldown = int(cooldown)
                if cooldown <= 0:
                    logger.warning(f"ZoneMonitoringService - _load_alert_cooldown - Invalid alert_cooldown value: {cooldown}, using default {DEFAULT_ALERT_COOLDOWN}s")
                    return DEFAULT_ALERT_COOLDOWN
                return cooldown
            except (ValueError, TypeError):
                logger.warning(f"ZoneMonitoringService - _load_alert_cooldown - Invalid alert_cooldown value: {cooldown}, using default {DEFAULT_ALERT_COOLDOWN}s")
                return DEFAULT_ALERT_COOLDOWN
        except Exception as e:
            logger.error(f"ZoneMonitoringService - _load_alert_cooldown - Error loading alert_cooldown from config: {e}, using default {DEFAULT_ALERT_COOLDOWN}s")
            return DEFAULT_ALERT_COOLDOWN
    
    def _load_zone_config(self) -> Dict[str, Polygon]:
        try:
            from api_service.app.utils.path_utils import get_api_service_dir
            
            api_service_dir = get_api_service_dir()
            config_path = os.path.join(api_service_dir, "config", "zones.yaml")
            
            if not os.path.exists(config_path):
                logger.warning(f"ZoneMonitoringService - _load_zone_config - Zone config file not found at: {config_path}")
                return {}
            
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f) or {}
            
            zones = {}
            zone_configs = config.get("zones", {})
            
            for camera_id, zone_points in zone_configs.items():
                if isinstance(zone_points, list) and len(zone_points) >= 3:
                    polygon_points = []
                    for point in zone_points:
                        if isinstance(point, (list, tuple)) and len(point) >= 2:
                            polygon_points.append((float(point[0]), float(point[1])))
                    
                    if len(polygon_points) >= 3:
                        zones[camera_id] = Polygon(polygon_points)
                        logger.debug(f"ZoneMonitoringService - _load_zone_config - Loaded zone for {camera_id}: {len(polygon_points)} points")
            
            return zones
        except Exception as e:
            logger.error(f"ZoneMonitoringService - _load_zone_config - Error loading zone config: {e}", exc_info=True)
            return {}
    
    def process_human_tracking(self, camera_id: str, track_id: int, bbox_x1: float, 
                               bbox_y1: float, bbox_x2: float, bbox_y2: float, 
                               timestamp_str: str) -> bool:
  
        if camera_id not in self.zones:
            return False
        
        try:
            if isinstance(timestamp_str, str):
                try:
                    if "-" in timestamp_str and ":" in timestamp_str and len(timestamp_str.split()) == 2:
                        dt = datetime.strptime(timestamp_str, "%d-%m-%Y %H:%M:%S")  
                    else:
                        dt = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
                except:
                    dt = datetime.utcnow()
            else:
                dt = datetime.utcnow()
            
            timestamp = dt.timestamp()
            
            polygon = self.zones[camera_id]
            monitors = self.monitors_per_camera[camera_id]
            
            cx = (bbox_x1 + bbox_x2) / 2
            cy = bbox_y2
            point = Point(cx, cy)
            inside = polygon.contains(point)
            
            if inside:
                if track_id not in monitors:
                    monitors[track_id] = PersonMonitor(track_id, timestamp, self.alert_threshold)
                    logger.debug(f"ZoneMonitoringService - process_human_tracking - New person entered zone: camera={camera_id}, track_id={track_id}, entry_time={timestamp}")
                else:
                    person = monitors[track_id]
                    if timestamp - person.entry_time > 3600:  # 1 hour
                        logger.debug(f"ZoneMonitoringService - process_human_tracking - Resetting stale entry_time for track_id={track_id}, old_entry={person.entry_time}, new_entry={timestamp}")
                        person.entry_time = timestamp
                
                person = monitors[track_id]
                person.update(timestamp, inside)
                
                # Check if cooldown has passed for this track_id
                last_alert_time = self.alert_history[camera_id].get(track_id, 0)
                time_since_last_alert = timestamp - last_alert_time
                cooldown_passed = time_since_last_alert >= self.alert_cooldown
                
                # If cooldown passed, reset alert flag to allow new alert
                if cooldown_passed and last_alert_time > 0:
                    person.reset_alert_flag()
                    logger.debug(f"ZoneMonitoringService - process_human_tracking - Cooldown passed for track_id={track_id}, resetting alert flag. Time since last alert: {time_since_last_alert:.1f}s")
                
                # Check if person can trigger alert (either never alerted, or cooldown passed)
                can_alert = track_id not in self.alert_history[camera_id] or cooldown_passed
                
                if can_alert:
                    time_in_zone = timestamp - person.entry_time
                    if time_in_zone < 0:
                        logger.warning(f"ZoneMonitoringService - process_human_tracking - Negative time_in_zone detected: {time_in_zone:.2f}s for track_id={track_id}, entry_time={person.entry_time}, current_time={timestamp}")
                        person.entry_time = timestamp
                        time_in_zone = 0
                    
                    if person.should_alert(timestamp):
                        logger.warning(f"ZoneMonitoringService - process_human_tracking - Zone violation alert: Person {track_id} stayed inside zone > {self.alert_threshold}s (actual: {time_in_zone:.2f}s) on camera {camera_id}")
                        # Store timestamp of when alert was sent
                        self.alert_history[camera_id][track_id] = timestamp
                        return True
            else:
                if track_id in monitors:
                    monitors[track_id].update(timestamp, inside)
            
            inactive_ids = [
                tid for tid, p in monitors.items()
                if timestamp - p.last_seen_time > INACTIVITY_THRESHOLD
            ]
            for tid in inactive_ids:
                del monitors[tid]
                # Remove from alert history when person becomes inactive
                if tid in self.alert_history[camera_id]:
                    del self.alert_history[camera_id][tid]
            
            return False
        except Exception as e:
            logger.error(f"ZoneMonitoringService - process_human_tracking - Error processing human tracking: {e}", exc_info=True)
            return False

