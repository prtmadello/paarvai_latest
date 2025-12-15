import cv2
import numpy as np
import uuid
import glob
import os
from datetime import datetime
from collections import defaultdict
from shapely.geometry import Polygon, Point
from sqlalchemy.orm import Session
from api_service.app.db.models import HeatmapData
from api_service.app.utils.path_utils import get_workspace_root, get_api_service_dir
from api_service.app.utils.logger import get_logger
import yaml

logger = get_logger(__name__)

# Constants matching reference implementation
TARGET_W = 1280
TARGET_H = 1024
GRID_SIZE = 35
TIME_CFG = {"cool": 1, "warm": 2, "hot": 3}  # Default values, will be loaded from config

class Zone:
    def __init__(self, name, camera_id, polygon_coordinates):
        self.name = name
        self.camera_id = camera_id
        self.polygon = Polygon(polygon_coordinates)

    def inside(self, x, y):
        """Check if point is inside zone polygon (matching reference)"""
        return self.polygon.contains(Point(x, y))

class ZoneManager:
    def __init__(self, zones):
        self.zones = zones
        # CELL_TIME per camera: {(gx, gy): time} - matching reference exactly (flat dict per camera)
        self.cell_time = {}  # camera_id -> defaultdict(float) with keys (gx, gy)
        # PERSON_TIME per camera: {track_id: time} - matching reference exactly (flat dict per camera)
        self.person_time = {}  # camera_id -> defaultdict(float) with keys track_id

    def process_frames(self, frame_dict):
        """
        Process frames matching reference implementation exactly.
        Uses global CELL_TIME per camera, not per zone.
        Matches reference: delta_time = 1 / fps if fps > 0 else 0.04
        """
        # Calculate delta_time from frame timestamps (matching reference: 1/fps or 0.04)
        # Sort frames by frame number to calculate time differences
        sorted_frames = sorted(frame_dict.items(), key=lambda x: x[0][1])  # Sort by frame_no
        
        # Calculate fps from consecutive frame timestamps if available
        # This accounts for frame_skip - if frames are 10 apart, fps calculation handles it
        fps = None
        avg_frame_time = None
        if len(sorted_frames) >= 2:
            try:
                # Calculate average time per frame from multiple frame pairs for better accuracy
                time_diffs = []
                frame_diffs = []
                for i in range(min(5, len(sorted_frames) - 1)):  # Use up to 5 pairs
                    first_key = sorted_frames[i][0]
                    second_key = sorted_frames[i + 1][0]
                    first_detections = frame_dict[first_key]
                    second_detections = frame_dict[second_key]
                    
                    if first_detections and second_detections:
                        ts1_str = first_detections[0]["timestamp"]
                        ts2_str = second_detections[0]["timestamp"]
                        
                        # Parse timestamps
                        ts1 = self._parse_timestamp(ts1_str)
                        ts2 = self._parse_timestamp(ts2_str)
                        
                        if ts1 and ts2:
                            frame_diff = second_key[1] - first_key[1]  # frame_no difference
                            time_diff = (ts2 - ts1).total_seconds()
                            if frame_diff > 0 and time_diff > 0:
                                frame_diffs.append(frame_diff)
                                time_diffs.append(time_diff)
                
                if frame_diffs and time_diffs:
                    # Calculate average fps from all pairs
                    total_frame_diff = sum(frame_diffs)
                    total_time_diff = sum(time_diffs)
                    if total_time_diff > 0:
                        fps = total_frame_diff / total_time_diff
                        # Average time per video frame (matching reference: 1/fps)
                        avg_frame_time = 1 / fps if fps > 0 else None
            except Exception as e:
                logger.debug(f"ZoneManager - process_frames - Could not calculate fps from timestamps: {e}")
        
        # Calculate delta_time per processed frame
        # If we have avg_frame_time, use it; otherwise use fps; otherwise default
        if avg_frame_time and avg_frame_time > 0:
            # avg_frame_time is the time per video frame
            # For each processed frame, accumulate time for that frame
            # If frames are processed with gaps, we'll use the actual time difference
            delta_time = avg_frame_time
        elif fps and fps > 0:
            delta_time = 1 / fps
        else:
            delta_time = 0.04  # Default ~25 fps (matching reference)
        
        logger.debug(f"ZoneManager - process_frames - Calculated fps={fps}, avg_frame_time={avg_frame_time}, delta_time={delta_time:.4f}")
        
        for (camera_id, frame_no), detections in sorted_frames:
            
            # Initialize dicts for this camera if not exists (matching reference structure)
            if camera_id not in self.cell_time:
                self.cell_time[camera_id] = defaultdict(float)  # Flat dict: {(gx, gy): time}
            if camera_id not in self.person_time:
                self.person_time[camera_id] = defaultdict(float)  # Flat dict: {track_id: time}
            
            # Get zones for this camera (matching reference: zones = [z for z in ZONES if z.camera_id == camera_id])
            zones = [z for z in self.zones if z.camera_id == camera_id]
            
            # Process each detection (matching reference logic exactly)
            for det in detections:
                x1, y1, x2, y2 = det["bbox"]
                track_id = det.get("track_id")
                
                # Log if track_id is missing for debugging
                if track_id is None:
                    logger.debug(f"ZoneManager - process_frames - track_id is None in detection for camera {camera_id}. Detection keys: {list(det.keys())}")
                
                # Use bottom center point (matching reference exactly)
                cx = int((x1 + x2) / 2)
                cy = int(y2)  # Bottom of bounding box
                
                # Filter detections by polygon zones (matching reference exactly)
                if not any(z.inside(cx, cy) for z in zones):
                    continue
                
                # Track person time per track_id (matching reference PERSON_TIME exactly)
                if track_id is not None:
                    # Matching reference: PERSON_TIME[track_id] += delta_time (direct accumulation)
                    self.person_time[camera_id][track_id] += delta_time
                
                # Convert to grid coordinates (matching reference exactly)
                gx = cx // GRID_SIZE
                gy = cy // GRID_SIZE
                key = (gx, gy)
                
                # Accumulate time in grid cell (matching reference CELL_TIME exactly)
                # Matching reference: CELL_TIME[key] += delta_time (direct accumulation, flat dict)
                self.cell_time[camera_id][key] += delta_time
                
                # Log heatmap coordinates for reference
                logger.debug(f"Heatmap accumulation - camera_id={camera_id}, grid=({gx}, {gy}), pixel=({cx}, {cy}), "
                           f"delta_time={delta_time:.4f}, total_time={self.cell_time[camera_id][key]:.4f}, track_id={track_id}")
    
    def _parse_timestamp(self, timestamp_str):
        """Parse timestamp string to datetime object"""
        if not timestamp_str:
            return None
        
        timestamp_clean = timestamp_str.replace("Z", "")
        try:
            return datetime.fromisoformat(timestamp_clean)
        except ValueError:
            formats = [
                "%d-%m-%Y %H:%M:%S",
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S",
            ]
            for fmt in formats:
                try:
                    return datetime.strptime(timestamp_clean, fmt)
                except (ValueError, TypeError):
                    continue
            return None

def load_heatmap_zones():
    """
    Load heatmap zones and time thresholds from config file.
    Returns tuple: (zones_list, time_cfg_dict)
    """
    global TIME_CFG
    
    try:
        api_service_dir = get_api_service_dir()
        config_path = os.path.join(api_service_dir, "config", "heatmap_zones.yml")
        
        if not os.path.exists(config_path):
            logger.warning(f"load_heatmap_zones - Config file not found: {config_path}")
            return [], TIME_CFG
        
        with open(config_path, 'r') as f:
            config = yaml.safe_load(f) or {}
        
        # Load time thresholds if present
        if "time_thresholds" in config:
            TIME_CFG = config["time_thresholds"]
            logger.info(f"load_heatmap_zones - Loaded time thresholds: {TIME_CFG}")
        
        zones = []
        zone_configs = config.get("zones", {})
        
        for camera_id, zone_list in zone_configs.items():
            if isinstance(zone_list, list):
                for zone_config in zone_list:
                    if isinstance(zone_config, dict):
                        zone_name = zone_config.get("name")
                        polygon_coords = zone_config.get("polygon", [])
                        
                        if zone_name and polygon_coords:
                            polygon_points = []
                            for point in polygon_coords:
                                if isinstance(point, (list, tuple)) and len(point) >= 2:
                                    polygon_points.append((float(point[0]), float(point[1])))
                            
                            if len(polygon_points) >= 3:
                                zone = Zone(zone_name, camera_id, polygon_points)
                                zones.append(zone)
        
        logger.info(f"load_heatmap_zones - Loaded {len(zones)} zones")
        return zones, TIME_CFG
    except Exception as e:
        logger.error(f"load_heatmap_zones - Error loading heatmap zones: {e}")
        return [], TIME_CFG

def get_data(db: Session, camera_id: str):
    """
    Get heatmap data from database.
    Returns dict {(gx, gy): time} matching reference: grid_data = HEATMAP_STORAGE.get(camera_id, {})
    SUM aggregation - sums time values for duplicate grid cells (matching reference: CELL_TIME[key] += delta_time)
    """
    try:
        # Get all entries for this camera (matching reference: HEATMAP_STORAGE contains all grid cells)
        data = db.query(HeatmapData).filter(
            HeatmapData.camera_id == camera_id
        ).all()
        
        if not data:
            return {}
        
        # Return EXACTLY format: {(gx, gy): time} - SUM aggregation matching reference
        # Matching reference: CELL_TIME[key] += delta_time (accumulates time per grid cell)
        # When same grid cell appears multiple times in DB, we must SUM the time values
        grid_data = {}
        for entry in data:
            # Prefer grid coordinates, fallback to pixel coordinates if needed
            if entry.gx is not None and entry.gy is not None:
                gx, gy = int(entry.gx), int(entry.gy)
            elif entry.x is not None and entry.y is not None:
                # Convert pixel coordinates to grid coordinates (backward compatibility)
                gx = int(entry.x) // GRID_SIZE
                gy = int(entry.y) // GRID_SIZE
            else:
                continue
            
            key = (gx, gy)
            # SUM aggregation - matching reference: CELL_TIME[key] += delta_time (accumulates)
            # If same grid cell appears in multiple DB rows, sum the time values
            if key in grid_data:
                grid_data[key] += float(entry.t)
            else:
                grid_data[key] = float(entry.t)
        
        # Log heatmap coordinates retrieved from database
        if grid_data:
            logger.info(f"get_data - Retrieved {len(grid_data)} grid cells for camera {camera_id}")
            # Log first 10 entries as sample
            sample_entries = list(grid_data.items())[:10]
            for (gx, gy), t in sample_entries:
                logger.debug(f"get_data - camera_id={camera_id}, grid=({gx}, {gy}), time={t:.4f}")
            if len(grid_data) > 10:
                logger.debug(f"get_data - ... and {len(grid_data) - 10} more grid cells")
        
        return grid_data
    except Exception as e:
        logger.error(f"get_data - Error querying heatmap data for camera_id {camera_id}: {e}")
        raise

def generate_heatmap(db: Session, camera_id: str, base_image_path: str = None):
    """
    Generate heatmap image using grid-based data and time thresholds.
    Matches reference implementation logic.
    """
    try:
        data = get_data(db, camera_id)
        
        if not data:
            logger.debug(f"generate_heatmap - No heatmap data found for camera {camera_id}")
            return None
        
        # Load time thresholds from config
        _, time_cfg = load_heatmap_zones()
        cool_t = time_cfg.get("cool", 1)
        warm_t = time_cfg.get("warm", 2)
        hot_t = time_cfg.get("hot", 3)
        
        workspace_root = get_workspace_root()
        background_dir = os.path.join(workspace_root, "api_service", "static", "heatmap_backgrounds")
        if camera_id.startswith("camera_"):
            background_filename = f"{camera_id}.jpeg"
        else:
            background_filename = f"camera_{camera_id}.jpeg"
        background_path = os.path.join(background_dir, background_filename)
        
        if os.path.exists(background_path):
            base_image = cv2.imread(background_path)
            logger.debug(f"generate_heatmap - Loading background image for camera {camera_id}: {background_path}")
            if base_image is None:
                # If image failed to load, fall back to provided path or empty image
                logger.warning(f"generate_heatmap - Failed to load background image from {background_path} for camera {camera_id}")
                if base_image_path and os.path.exists(base_image_path):
                    base_image = cv2.imread(base_image_path)
                else:
                    base_image = np.zeros((TARGET_H, TARGET_W, 3), dtype=np.uint8)
                    base_image.fill(128)
        elif base_image_path and os.path.exists(base_image_path):
            # Fallback to provided base_image_path if camera-specific background doesn't exist
            base_image = cv2.imread(base_image_path)
            logger.debug(f"generate_heatmap - Using provided base_image_path: {base_image_path}")
        else:
            # Fallback to empty gray image if no background found
            logger.warning(f"generate_heatmap - No background image found for camera {camera_id} at {background_path}, using empty image")
            base_image = np.zeros((TARGET_H, TARGET_W, 3), dtype=np.uint8)
            base_image.fill(128)
        
        # Resize base image to target dimensions
        base_image = cv2.resize(base_image, (TARGET_W, TARGET_H))
        
        # Apply base image tinting (matching reference)
        bt = base_image.astype(np.float32)
        bt[:, :, 0] *= 1.35  # Increase red channel
        bt[:, :, 1] *= 0.85  # Decrease green channel
        bt[:, :, 2] *= 0.85  # Decrease blue channel
        base_tinted = np.clip(bt, 0, 255).astype(np.uint8)
        
        # Create heatmap array
        heat = np.zeros((TARGET_H, TARGET_W), dtype=np.float32)
        
        # Process data using grid coordinates (matching reference exactly)
        # data is now a dict {(gx, gy): time} matching reference: grid_data = HEATMAP_STORAGE.get(camera_id, {})
        logger.info(f"generate_heatmap - Processing {len(data)} grid cells for camera {camera_id}")
        
        for (gx, gy), t in data.items():
            # Convert grid coordinates to pixel coordinates for drawing (matching reference exactly)
            # Reference code does NOT filter by minimum time - it draws all cells
            draw_x = gx * GRID_SIZE + GRID_SIZE // 2
            draw_y = gy * GRID_SIZE + GRID_SIZE // 2
            
            # Determine intensity based on time thresholds (matching reference exactly)
            if t <= cool_t:
                intensity = 60
            elif t <= warm_t:
                intensity = 140
            elif t <= hot_t:
                intensity = 180
            else:
                intensity = 220
            
            # Log heatmap coordinates being drawn
            logger.debug(f"generate_heatmap - Drawing: camera_id={camera_id}, grid=({gx}, {gy}), "
                        f"pixel=({draw_x}, {draw_y}), time={t:.4f}, intensity={intensity}")
            
            # Draw circle at grid cell center with determined intensity (matching reference exactly)
            cv2.circle(heat, (draw_x, draw_y), GRID_SIZE, intensity, -1)
        
        # Apply Gaussian blur
        heat = cv2.GaussianBlur(heat, (75, 75), 0)
        
        # Normalize and apply colormap
        norm = cv2.normalize(heat, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
        thermal = cv2.applyColorMap(norm, cv2.COLORMAP_TURBO)  # Use TURBO instead of JET
        
        # Blend base image with heatmap (matching reference weights)
        final = cv2.addWeighted(base_tinted, 0.65, thermal, 0.55, 0)
        
        # Draw zone rectangles (matching reference - zones used only for overlay)
        zones, _ = load_heatmap_zones()
        camera_zones = [z for z in zones if z.camera_id == camera_id]
        
        for zone in camera_zones:
            # Get polygon coordinates
            polygon_coords = list(zone.polygon.exterior.coords)
            # Convert to numpy array of points for drawing
            pts = np.array(polygon_coords, dtype=np.int32)
            # Draw black rectangle outline (matching reference)
            cv2.polylines(final, [pts], isClosed=True, color=(0, 0, 0), thickness=2)
        
        workspace_root = get_workspace_root()
        static_dir = os.path.join(workspace_root, "api_service", "static")
        os.makedirs(static_dir, exist_ok=True)
        
        filename = f"heatmap_{camera_id}.png"
        save_path = os.path.join(static_dir, filename)
        
        if not cv2.imwrite(save_path, final):
            logger.error(f"generate_heatmap - Failed to save heatmap image to {save_path} for camera {camera_id}")
            return None
        
        logger.debug(f"generate_heatmap - Heatmap generated successfully for camera {camera_id}: {filename}")
        return filename
    except Exception as e:
        logger.error(f"generate_heatmap - Error generating heatmap for camera {camera_id}: {e}")
        raise

def get_heatmap_images():
    workspace_root = get_workspace_root()
    static_dir = os.path.join(workspace_root, "api_service", "static")
    
    if not os.path.exists(static_dir):
        return []
    
    images = sorted(glob.glob(os.path.join(static_dir, "heatmap_*.png")))
    base_url = os.getenv('API_BASE_URL', 'http://localhost:8000')
    
    final_urls = []
    for img_path in images[:5]:
        filename = os.path.basename(img_path)
        final_urls.append(f"{base_url.rstrip('/')}/static/{filename}")
    
    return final_urls
