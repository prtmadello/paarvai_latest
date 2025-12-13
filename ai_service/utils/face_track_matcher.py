import numpy as np
from ai_service.utils.geometry_utils import calculate_iou
from ai_service.utils.logger import get_logger

logger = get_logger(__name__)

def match_face_to_track(face_bbox, tracked_humans):
    try:
        fx1, fy1, fx2, fy2 = face_bbox
        face_cx = (fx1 + fx2) / 2
        face_cy = (fy1 + fy2) / 2

        best_track_id = None
        best_score = 0.0

        # First try IoU-based matching
        for tracked in tracked_humans:
            track_id = tracked["track_id"]
            tx1, ty1, tx2, ty2 = tracked["bbox"]
            iou = calculate_iou((fx1, fy1, fx2, fy2), (tx1, ty1, tx2, ty2))
            if iou > best_score:
                best_score = iou
                best_track_id = track_id

        # Accept IoU matches above threshold
        if best_score >= 0.2:
            return best_track_id

        # Fallback to center distance if IoU is low
        best_track_id = None
        best_dist = float("inf")
        for tracked in tracked_humans:
            track_id = tracked["track_id"]
            tx1, ty1, tx2, ty2 = tracked["bbox"]
            tcx = (tx1 + tx2) / 2
            tcy = (ty1 + ty2) / 2
            dist = np.hypot(face_cx - tcx, face_cy - tcy)
            if dist < best_dist:
                best_dist = dist
                best_track_id = track_id

        # Accept distance-based match if reasonably close
        if best_dist < max(60, (fx2 - fx1) * 1.2):  # 60 px or scaled by face width
            return best_track_id

        return None
    except Exception as e:
        logger.error(f"match_face_to_track - Error matching face to track: {e}")
        return None

