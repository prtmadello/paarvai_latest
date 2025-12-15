import cv2
import numpy as np
from ultralytics import YOLO
import os
from typing import List, Dict, Tuple
from ai_service.utils.logger import get_logger

logger = get_logger(__name__)

class HumanDetector:
    def __init__(self, model_path: str = None, conf_threshold: float = 0.25):
        try:
            if model_path is None:
                BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                config_path = os.path.join(BASE_DIR, "config", "models.yml")
                import yaml
                with open(config_path, 'r') as f:
                    config = yaml.safe_load(f)
                model_path = os.path.join(BASE_DIR, config.get("human_model_path", "models/yolov8n.pt"))
                logger.debug(f"HumanDetector - __init__ - Loaded model path from config: {model_path}")
            
            logger.info(f"HumanDetector - __init__ - Loading YOLO model from {model_path} with conf_threshold={conf_threshold}")
            self.model = YOLO(model_path)
            self.conf_threshold = conf_threshold
            self.class_id = 0  # just refered the doc for human class as 0
            logger.info(f"HumanDetector - __init__ - Successfully initialized HumanDetector")
        except FileNotFoundError as e:
            logger.error(f"HumanDetector - __init__ - Model file not found: {model_path}")
            raise
        except Exception as e:
            logger.error(f"HumanDetector - __init__ - Failed to initialize HumanDetector: {e}")
            raise
    
    def detect(self, frame: np.ndarray) -> List[Dict]:
        try:
            results = self.model(frame, conf=self.conf_threshold, classes=[self.class_id], verbose=False)
            
            detections = []
            for result in results:
                boxes = result.boxes
                for box in boxes:
                    x1, y1, x2, y2 = box.xyxy[0].cpu().numpy()
                    confidence = float(box.conf[0].cpu().numpy())
                    
                    detections.append({
                        "bbox": (int(x1), int(y1), int(x2), int(y2)),
                        "confidence": confidence
                    })
            
            logger.debug(f"HumanDetector - detect - Detected {len(detections)} human(s) with confidence >= {self.conf_threshold}")
            return detections
        except Exception as e:
            logger.error(f"HumanDetector - detect - Error during human detection: {e}")
            return []

