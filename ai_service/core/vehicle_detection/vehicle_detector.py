import cv2
import numpy as np
from ultralytics import YOLO
import os
from typing import List, Dict, Tuple
from ai_service.utils.logger import get_logger

logger = get_logger(__name__)

class VehicleDetector:
    def __init__(self, model_path: str = None, conf_threshold: float = 0.25):
        try:
            if model_path is None:
                BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                config_path = os.path.join(BASE_DIR, "config", "models.yml")
                import yaml
                with open(config_path, 'r') as f:
                    config = yaml.safe_load(f)
                model_path = os.path.join(BASE_DIR, config.get("human_model_path", "models/yolov8n.pt"))
                logger.debug(f"VehicleDetector - __init__ - Loaded model path from config: {model_path}")
            
            logger.info(f"VehicleDetector - __init__ - Loading YOLO model from {model_path} with conf_threshold={conf_threshold}")
            self.model = YOLO(model_path)
            self.conf_threshold = conf_threshold
            # YOLO COCO class IDs for vehicles: car=2, motorcycle=3, bus=5, truck=7
            self.vehicle_class_ids = [2, 3, 5, 7]
            logger.info(f"VehicleDetector - __init__ - Successfully initialized VehicleDetector")
        except FileNotFoundError as e:
            logger.error(f"VehicleDetector - __init__ - Model file not found: {model_path}")
            raise
        except Exception as e:
            logger.error(f"VehicleDetector - __init__ - Failed to initialize VehicleDetector: {e}")
            raise
    
    def detect(self, frame: np.ndarray) -> List[Dict]:
        try:
            results = self.model(frame, conf=self.conf_threshold, classes=self.vehicle_class_ids, verbose=False)
            
            detections = []
            for result in results:
                boxes = result.boxes
                for box in boxes:
                    x1, y1, x2, y2 = box.xyxy[0].cpu().numpy()
                    confidence = float(box.conf[0].cpu().numpy())
                    class_id = int(box.cls[0].cpu().numpy())
                    
                    # Map class ID to vehicle type name
                    vehicle_type = self._get_vehicle_type(class_id)
                    
                    detections.append({
                        "bbox": (int(x1), int(y1), int(x2), int(y2)),
                        "confidence": confidence,
                        "class_id": class_id,
                        "vehicle_type": vehicle_type
                    })
            
            logger.debug(f"VehicleDetector - detect - Detected {len(detections)} vehicle(s) with confidence >= {self.conf_threshold}")
            return detections
        except Exception as e:
            logger.error(f"VehicleDetector - detect - Error during vehicle detection: {e}")
            return []
    
    def _get_vehicle_type(self, class_id: int) -> str:
        vehicle_type_map = {
            2: "car",
            3: "motorcycle",
            5: "bus",
            7: "truck"
        }
        return vehicle_type_map.get(class_id, "vehicle")

