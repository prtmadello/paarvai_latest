import numpy as np
import cv2
import time
from typing import Dict, Tuple, Optional, List
from collections import deque
from ai_service.utils.logger import get_logger

logger = get_logger(__name__)

class HumanTracker:    
    def __init__(self, iou_threshold: float = 0.3, max_disappeared: int = 30, 
                 max_distance: float = 0.5, feature_history_size: int = 5, 
                 initial_next_id: int = 1):
        self.iou_threshold = iou_threshold
        self.max_disappeared = max_disappeared
        self.max_distance = max_distance
        self.feature_history_size = feature_history_size
        
        self.next_id = initial_next_id
        self.tracks: Dict[int, Dict] = {}
        self.frame_count = 0
        
        logger.info(f"HumanTracker - __init__ - Initialized with iou_threshold={iou_threshold}, max_disappeared={max_disappeared}, max_distance={max_distance}, feature_history_size={feature_history_size}")
    
    def _extract_features(self, frame: np.ndarray, bbox: Tuple[int, int, int, int]) -> np.ndarray:
        x1, y1, x2, y2 = bbox
        h, w = frame.shape[:2]
        
        x1 = max(0, min(x1, w))
        y1 = max(0, min(y1, h))
        x2 = max(0, min(x2, w))
        y2 = max(0, min(y2, h))
        
        if x2 <= x1 or y2 <= y1:
            return np.zeros(256, dtype=np.float32)
        
        roi = frame[y1:y2, x1:x2]
        if roi.size == 0:
            return np.zeros(256, dtype=np.float32)
        
        # hsv extraction
        hsv_roi = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv_roi], [0, 1, 2], None, [8, 8, 4], [0, 180, 0, 256, 0, 256])
        hist = cv2.normalize(hist, hist).flatten()
        
        return hist.astype(np.float32)
    
    def _calculate_iou(self, bbox1: Tuple[int, int, int, int], bbox2: Tuple[int, int, int, int]) -> float:
        x1_1, y1_1, x2_1, y2_1 = bbox1
        x1_2, y1_2, x2_2, y2_2 = bbox2
        
        # intersect calc
        x1_i = max(x1_1, x1_2)
        y1_i = max(y1_1, y1_2)
        x2_i = min(x2_1, x2_2)
        y2_i = min(y2_1, y2_2)
        
        if x2_i <= x1_i or y2_i <= y1_i:
            return 0.0
        
        intersection = (x2_i - x1_i) * (y2_i - y1_i)
        area1 = (x2_1 - x1_1) * (y2_1 - y1_1)
        area2 = (x2_2 - x1_2) * (y2_2 - y1_2)
        union = area1 + area2 - intersection
        
        if union == 0:
            return 0.0
        
        return intersection / union
    
    def _calculate_feature_distance(self, feat1: np.ndarray, feat2: np.ndarray) -> float:
        if feat1 is None or feat2 is None:
            return float('inf')
        
        # Normalize features
        norm1 = np.linalg.norm(feat1)
        norm2 = np.linalg.norm(feat2)
        
        if norm1 == 0 or norm2 == 0:
            return float('inf')
        
        feat1_norm = feat1 / norm1
        feat2_norm = feat2 / norm2
        
        # Cosine distance = 1 - cosine similarity
        cosine_sim = np.dot(feat1_norm, feat2_norm)
        return 1.0 - cosine_sim
    
    def _get_averaged_feature(self, track_id: int) -> Optional[np.ndarray]:
        if track_id not in self.tracks:
            return None
        
        history = self.tracks[track_id].get("feature_history", [])
        if len(history) == 0:
            return self.tracks[track_id].get("current_feature")
        
        return np.mean(history, axis=0)
    
    def update(self, frame: np.ndarray, detections: List[Dict]) -> List[Dict]:
        try:
            self.frame_count += 1
            
            detection_features = []
            for det in detections:
                feat = self._extract_features(frame, det["bbox"])
                detection_features.append(feat)
            
            if len(detections) == 0:
                removed_count = 0
                for track_id in list(self.tracks.keys()):
                    self.tracks[track_id]["disappeared"] += 1
                    if self.tracks[track_id]["disappeared"] > self.max_disappeared:
                        del self.tracks[track_id]
                        removed_count += 1
                if removed_count > 0:
                    logger.debug(f"HumanTracker - update - Removed {removed_count} expired track(s) (no detections, frame={self.frame_count})")
                return []
            
            if len(self.tracks) == 0:
                new_tracks_count = 0
                for det, feat in zip(detections, detection_features):
                    track_id = self.next_id
                    self.next_id += 1
                    self.tracks[track_id] = {
                        "bbox": det["bbox"],
                        "confidence": det["confidence"],
                        "current_feature": feat,
                        "feature_history": deque([feat], maxlen=self.feature_history_size),
                        "disappeared": 0,
                        "last_seen": self.frame_count
                    }
                    new_tracks_count += 1
                logger.info(f"HumanTracker - update - Created {new_tracks_count} new track(s) (first frame with detections)")
                tracked = [{"track_id": tid, "bbox": t["bbox"], "confidence": t["confidence"]} 
                           for tid, t in self.tracks.items()]
                return tracked
            
            matched_tracks = set()
            matched_detections = set()
            
            for track_id, track in self.tracks.items():
                if track_id in matched_tracks:
                    continue
                
                best_iou = 0
                best_det_idx = None
                
                for det_idx, det in enumerate(detections):
                    if det_idx in matched_detections:
                        continue
                    
                    iou = self._calculate_iou(track["bbox"], det["bbox"])
                    if iou > best_iou and iou >= self.iou_threshold:
                        best_iou = iou
                        best_det_idx = det_idx
                
                if best_det_idx is not None:
                    # Update track
                    det = detections[best_det_idx]
                    feat = detection_features[best_det_idx]
                    track["bbox"] = det["bbox"]
                    track["confidence"] = det["confidence"]
                    track["current_feature"] = feat
                    track["feature_history"].append(feat)
                    track["disappeared"] = 0
                    track["last_seen"] = self.frame_count
                    matched_tracks.add(track_id)
                    matched_detections.add(best_det_idx)
            
            for det_idx, det in enumerate(detections):
                if det_idx in matched_detections:
                    continue
                
                feat = detection_features[det_idx]
                best_distance = float('inf')
                best_track_id = None
                
                for track_id, track in self.tracks.items():
                    if track_id in matched_tracks:
                        continue
                    
                    # Use averaged feature if available
                    track_feat = self._get_averaged_feature(track_id)
                    if track_feat is None:
                        continue
                    
                    distance = self._calculate_feature_distance(feat, track_feat)
                    if distance < best_distance and distance < self.max_distance:
                        best_distance = distance
                        best_track_id = track_id
                
                if best_track_id is not None:
                    # Update track
                    track = self.tracks[best_track_id]
                    track["bbox"] = det["bbox"]
                    track["confidence"] = det["confidence"]
                    track["current_feature"] = feat
                    track["feature_history"].append(feat)
                    track["disappeared"] = 0
                    track["last_seen"] = self.frame_count
                    matched_tracks.add(best_track_id)
                    matched_detections.add(det_idx)
            
            # Create new tracks for unmatched detections
            new_tracks_count = 0
            for det_idx, det in enumerate(detections):
                if det_idx in matched_detections:
                    continue
                
                feat = detection_features[det_idx]
                track_id = self.next_id
                self.next_id += 1
                self.tracks[track_id] = {
                    "bbox": det["bbox"],
                    "confidence": det["confidence"],
                    "current_feature": feat,
                    "feature_history": deque([feat], maxlen=self.feature_history_size),
                    "disappeared": 0,
                    "last_seen": self.frame_count
                }
                new_tracks_count += 1
            
            if new_tracks_count > 0:
                logger.info(f"HumanTracker - update - Created {new_tracks_count} new track(s) for unmatched detections")
            
            # unmatched
            removed_count = 0
            for track_id in list(self.tracks.keys()):
                if track_id not in matched_tracks:
                    self.tracks[track_id]["disappeared"] += 1
                    if self.tracks[track_id]["disappeared"] > self.max_disappeared:
                        del self.tracks[track_id]
                        removed_count += 1
            
            if removed_count > 0:
                logger.debug(f"HumanTracker - update - Removed {removed_count} expired track(s) (max_disappeared={self.max_disappeared}, frame={self.frame_count})")
            
            # return data
            tracked = []
            for track_id, track in self.tracks.items():
                if track["disappeared"] == 0:  # Only return active tracks
                    tracked.append({
                        "track_id": track_id,
                        "bbox": track["bbox"],
                        "confidence": track["confidence"]
                    })
            
            logger.debug(f"HumanTracker - update - Returning {len(tracked)} active track(s) out of {len(self.tracks)} total track(s)")
            return tracked
        except Exception as e:
            logger.error(f"HumanTracker - update - Error during tracking update: {e}")
            return []

