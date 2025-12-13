from datetime import datetime
from shapely.geometry import Point, Polygon
from typing import Dict, List
import os
import yaml
import time
from api_service.app.utils.logger import get_logger

logger = get_logger(__name__)

class Zone:
    def __init__(self, name, camera_id, polygon_coordinates, threshold):
        self.name = name
        self.camera_id = camera_id
        self.polygon_coordinates = Polygon(polygon_coordinates)
        self.threshold = threshold
        self.last_alert_sent = 0
        self.alert_cooldown = 120     #seconds
        self.last_count = 0
        self.was_above_threshold = False  
    
    def update(self, detections, frame_number, timestamp):
        current_inside = 0
        seen_track_ids = set()  
        
        for det in detections:
            track_id = det.get('pid')
            if track_id in seen_track_ids:
                continue
            seen_track_ids.add(track_id)
            
            x1, y1, x2, y2 = det['bbox']
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            if self.polygon_coordinates.contains(Point(cx, cy)):
                current_inside += 1
        
        return self.check_alert(current_inside, timestamp)
    
    def check_alert(self, current_inside, timestamp):
        now = time.time()
        is_above_threshold = current_inside > self.threshold
        
        if is_above_threshold:
            #just_crossed_threshold = not self.was_above_threshold
            
            cooldown_passed = (now - self.last_alert_sent) >= self.alert_cooldown
            
            if  cooldown_passed:
            
            #if just_crossed_threshold or cooldown_passed:
                logger.warning(f"Zone - check_alert - Zone counting alert: Zone {self.name} has {current_inside} people (threshold: {self.threshold}) at {timestamp}")
                self.last_alert_sent = now
                self.last_count = current_inside
                self.was_above_threshold = True
                return True, current_inside
            else:
                self.last_count = current_inside
                self.was_above_threshold = True
                return False, current_inside
        else:
            self.last_count = current_inside
            self.was_above_threshold = False
            return False, current_inside


class ZoneCountingService:
    def __init__(self):
        self.zones = self._load_zone_config()
        self.detections_per_frame: Dict[tuple, Dict] = {}  # Changed to Dict to store by track_id
        logger.debug(f"ZoneCountingService - __init__ - Zone counting service initialized with {len(self.zones)} zones")
        for zone in self.zones:
            logger.debug(f"ZoneCountingService - __init__ - Zone: {zone.name}, Camera: {zone.camera_id}, Threshold: {zone.threshold}")
    
    def _load_zone_config(self) -> List[Zone]:
        """Load zones from the same 'zones:' section used by zone monitoring service"""
        try:
            from api_service.app.utils.path_utils import get_api_service_dir
            
            api_service_dir = get_api_service_dir()
            config_path = os.path.join(api_service_dir, "config", "zones.yaml")
            
            if not os.path.exists(config_path):
                logger.warning(f"ZoneCountingService - _load_zone_config - Zone config file not found at: {config_path}")
                return []
            
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f) or {}
            
            zones = []
            default_threshold = config.get("count_threshold", 2)
            
            zone_configs = config.get("zones", {})
            
            for camera_id, zone_points in zone_configs.items():
                if isinstance(zone_points, list) and len(zone_points) >= 3:
                    polygon_points = []
                    for point in zone_points:
                        if isinstance(point, (list, tuple)) and len(point) >= 2:
                            polygon_points.append((float(point[0]), float(point[1])))
                    
                    if len(polygon_points) >= 3:
                        # Use camera_id as zone name (e.g., "camera_2", "camera_3")
                        zone_name = f"{camera_id}_zone"
                        zone = Zone(zone_name, camera_id, polygon_points, default_threshold)
                        zones.append(zone)
                        logger.debug(f"ZoneCountingService - _load_zone_config - Loaded counting zone: {zone_name} for {camera_id} (threshold: {default_threshold})")
            
            return zones
        except Exception as e:
            logger.error(f"ZoneCountingService - _load_zone_config - Error loading zone counting config: {e}", exc_info=True)
            return []
    
    def process_human_tracking(self, camera_id: str, frame_id: int, track_id: int,
                               bbox_x1: float, bbox_y1: float, bbox_x2: float, bbox_y2: float,
                               timestamp_str: str) -> tuple:
      
        if not self.zones:
            return False, None, 0
        
        try:
            key = (camera_id, frame_id)
            
            if key not in self.detections_per_frame:
                self.detections_per_frame[key] = {}
            
            self.detections_per_frame[key][track_id] = {
                "pid": track_id,
                "bbox": (bbox_x1, bbox_y1, bbox_x2, bbox_y2),
                "timestamp": timestamp_str
            }
            
            detections_list = list(self.detections_per_frame[key].values())
            
            for zone in self.zones:
                if zone.camera_id == camera_id:
                    should_alert, people_count = zone.update(detections_list, frame_id, timestamp_str)
                    
                    if frame_id % 30 == 0:  # Log every 30 frames
                        logger.debug(f"ZoneCountingService - process_human_tracking - Zone counting check: zone={zone.name}, frame_id={frame_id}, detections={len(detections_list)}, count={people_count}, threshold={zone.threshold}")
                    
                    if should_alert:
                        logger.info(f"ZoneCountingService - process_human_tracking - Zone counting alert triggered: zone={zone.name}, count={people_count}, threshold={zone.threshold}, frame_id={frame_id}")
                        return True, zone.name, people_count
            
            if len(self.detections_per_frame) > 100:
                oldest_key = min(self.detections_per_frame.keys(), key=lambda x: x[1])
                del self.detections_per_frame[oldest_key]
            
            return False, None, 0
        except Exception as e:
            logger.error(f"ZoneCountingService - process_human_tracking - Error processing human tracking for zone counting: {e}", exc_info=True)
            return False, None, 0

