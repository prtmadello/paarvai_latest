import numpy as np
from ai_service.utils.logger import get_logger

logger = get_logger(__name__)

def is_in_vertical_valid_zone(y1, y2, frame_h):

    cy = (y1 + y2) / 2
    upper_limit = frame_h * 0.30
    lower_limit = frame_h * 0.70  # 1 - 0.30
    return upper_limit < cy < lower_limit

def are_landmarks_visible(landmarks, x1, y1, x2, y2):
    try:
        if landmarks is None or not isinstance(landmarks, dict) or len(landmarks) == 0:
            return False
        
        # Check if all required landmarks exist
        required_keys = ["left_eye", "right_eye", "nose", "left_mouth", "right_mouth"]
        for key in required_keys:
            if key not in landmarks:
                return False
        
        # Get landmark coordinates
        left_eye = landmarks["left_eye"]
        right_eye = landmarks["right_eye"]
        nose = landmarks["nose"]
        left_mouth = landmarks["left_mouth"]
        right_mouth = landmarks["right_mouth"]
        
        # Allow 5% margin from edges to account for detection inaccuracy (reduced from 10%)
        margin_x = (x2 - x1) * 0.05
        margin_y = (y2 - y1) * 0.05
        
        bbox_x1 = x1 + margin_x
        bbox_y1 = y1 + margin_y
        bbox_x2 = x2 - margin_x
        bbox_y2 = y2 - margin_y
        
        # Allow some landmarks to be near edges (for faces not looking directly at camera)
        landmarks_to_check = [left_eye, right_eye, nose, left_mouth, right_mouth]
        landmarks_inside = 0
        for landmark in landmarks_to_check:
            if landmark is None or len(landmark) < 2:
                return False
            lx, ly = landmark[0], landmark[1]
            # Check for valid numeric values (not NaN or inf)
            if not (np.isfinite(lx) and np.isfinite(ly)):
                return False
            # Check if landmark is within face bounds (with relaxed margin)
            if bbox_x1 <= lx <= bbox_x2 and bbox_y1 <= ly <= bbox_y2:
                landmarks_inside += 1
            # Also check if landmark is at least within the full face bbox (for slightly turned faces)
            elif not (x1 <= lx <= x2 and y1 <= ly <= y2):
                # If landmark is completely outside face bbox, that's a problem
                return False
        
        # Require at least 4 out of 5 landmarks to be within the margin bounds
        # This allows for faces that are slightly turned away from camera
        if landmarks_inside < 4:
            return False
        
        # Check if at least one eye is clearly visible (relaxed check for turned faces)
        face_width = x2 - x1
        face_height = y2 - y1
        
        # Calculate eye positions relative to face center
        face_center_x = (x1 + x2) / 2
        face_center_y = (y1 + y2) / 2
        
        left_eye_dist_from_center = abs(left_eye[0] - face_center_x)
        right_eye_dist_from_center = abs(right_eye[0] - face_center_x)
        
        # Allow eyes to be closer to edges (increased threshold from 35% to 50%)
        edge_threshold = face_width * 0.50  # Eyes can be within 50% of face width from center
        if left_eye_dist_from_center > edge_threshold and right_eye_dist_from_center > edge_threshold:
            # Both eyes are too close to edges - likely extreme profile view
            return False
        
        # Check eye separation - allow eyes to be closer together (for turned faces)
        eye_distance = abs(left_eye[0] - right_eye[0])
        min_eye_distance = face_width * 0.15  # Eyes should be at least 15% of face width apart (reduced from 20%)
        if eye_distance < min_eye_distance:
            return False
        
        return True
    except Exception as e:
        logger.error(f"are_landmarks_visible - Error validating landmarks: {e}")
        return False

def is_face_valid_for_recognition(x1, y1, x2, y2, frame_w, frame_h, landmarks=None, yaw=None):
   
    try:
        w = x2 - x1
        h = y2 - y1

        MIN_FACE_SIZE = 80
        if w < MIN_FACE_SIZE or h < MIN_FACE_SIZE:
            return False

        if not is_in_vertical_valid_zone(y1, y2, frame_h):
            return False
        if yaw is not None:
            if abs(yaw) > 55:
                return False
        
        # Check if all facial features are visible
        if landmarks is not None:
            if not are_landmarks_visible(landmarks, x1, y1, x2, y2):
                return False

        return True
    except Exception as e:
        logger.error(f"is_face_valid_for_recognition - Error validating face: {e}")
        return False

