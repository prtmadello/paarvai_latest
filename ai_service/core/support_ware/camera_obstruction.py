import cv2
import numpy as np
import time
from datetime import datetime
from typing import Dict, Optional, Tuple
import os
import yaml

from ai_service.kafka.producer import EventProducer
from ai_service.core.face_detection.video_stream import VideoStream
from ai_service.utils.logger import get_logger


class CameraObstructionDetector:    
    def __init__(self, obstruction_threshold: float = 0.70, enabled: bool = True):
        # Default threshold increased to 0.70 to reduce false positives
        self.obstruction_threshold = obstruction_threshold
        self.enabled = enabled
        self.logger = get_logger(__name__)
        self.producer = EventProducer()
        # Cooldown validation is handled by database in API service
        
    def detect_obstruction(self, frame: np.ndarray) -> Tuple[float, dict]:
        if not self.enabled:
            return 0.0, {}
        
        try:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            total_pixels = gray.shape[0] * gray.shape[1]
            
            # 1. Check for darkness (too dark images)
            # Check multiple darkness thresholds
            # Made less sensitive to reduce false positives in dull lighting
            very_dark_pixels = np.sum(gray < 15)  # Very dark (almost black)
            dark_pixels = np.sum(gray < 40)  # Dark
            dim_pixels = np.sum(gray < 70)  # Dim
            
            very_dark_ratio = very_dark_pixels / total_pixels
            dark_ratio = dark_pixels / total_pixels
            dim_ratio = dim_pixels / total_pixels
            
            # Calculate darkness score (weighted)
            darkness_score = min(
                (very_dark_ratio * 1.0 + (dark_ratio - very_dark_ratio) * 0.7 + 
                 (dim_ratio - dark_ratio) * 0.4),
                1.0
            )
            
            # 2. Check for blur using Laplacian variance (better than edge density)
            # Laplacian variance is a well-established blur detection metric
            laplacian_var = cv2.Laplacian(gray, cv2.CV_64F).var()
            # Lower variance = more blur
            # Typical sharp images have variance > 100, blurry < 50
            # Made much less sensitive to reduce false positives - only trigger on extreme blur
            # Further reduced sensitivity to prevent false positives
            if laplacian_var < 3:
                blur_score = 1.0  # Extremely blurry (likely obstructed)
            elif laplacian_var < 8:
                blur_score = 0.7  # Very blurry
            elif laplacian_var < 15:
                blur_score = 0.4  # Somewhat blurry
            elif laplacian_var < 30:
                blur_score = 0.2  # Slightly blurry (normal for some cameras)
            else:
                blur_score = 0.0  # Sharp or acceptable
            
            # 3. Check for uniform/static images (camera stuck or covered)
            # Calculate standard deviation of pixel values
            std_dev = np.std(gray)
            # Very low std_dev indicates uniform image (possibly covered or stuck)
            # Made much less sensitive - only trigger on extremely uniform images
            # Further reduced sensitivity to prevent false positives
            if std_dev < 1.5:
                uniform_score = 1.0  # Extremely uniform (likely covered)
            elif std_dev < 3:
                uniform_score = 0.7  # Very uniform (possibly stuck)
            elif std_dev < 6:
                uniform_score = 0.4  # Somewhat uniform
            elif std_dev < 10:
                uniform_score = 0.2  # Slightly uniform (normal for static scenes)
            else:
                uniform_score = 0.0  # Normal variation
            
            # 4. Check for overexposure (too bright/white)
            bright_pixels = np.sum(gray > 240)
            bright_ratio = bright_pixels / total_pixels
            overexposure_score = min(bright_ratio * 2.0, 1.0) if bright_ratio > 0.5 else 0.0
            
            # Combine all scores
            # Use max but apply reduction factor to reduce false positives
            # Only severe issues (score >= 0.9) are considered true obstructions
            max_score = max(darkness_score, blur_score, uniform_score, overexposure_score)
            
            # Apply reduction: scores below 0.9 are scaled down to reduce false positives
            # This means only extreme issues trigger alerts
            if max_score >= 0.9:
                obstruction_score = max_score  # Severe issue - likely real obstruction
            elif max_score >= 0.7:
                obstruction_score = max_score * 0.6  # Moderate issue - scale down
            elif max_score >= 0.5:
                obstruction_score = max_score * 0.4  # Minor issue - scale down significantly
            else:
                obstruction_score = max_score * 0.2  # Very minor - almost ignore
            
            details = {
                "darkness_score": darkness_score,
                "blur_score": blur_score,
                "uniform_score": uniform_score,
                "overexposure_score": overexposure_score,
                "laplacian_variance": laplacian_var,
                "std_dev": std_dev,
                "dark_ratio": dark_ratio,
                "bright_ratio": bright_ratio
            }
            
            return float(obstruction_score), details
        except Exception as e:
            self.logger.error(f"CameraObstructionDetector - detect_obstruction - Error detecting obstruction: {e}")
            return 0.0, {"error": str(e)}
    
    def check_and_alert_obstruction(self, camera_id: str, camera_url: str, 
                                    camera_location: str, frame: np.ndarray = None,
                                    error_message: Optional[str] = None) -> bool:
  
        # Only treat None frames as obstruction if there's an explicit error message
        # (indicating persistent failure). Don't alert on occasional None frames.
        if error_message:
            # Camera accessibility issue - persistent failure
            obstruction_score = 1.0
            details = {"error": error_message}
        elif frame is None:
            # Occasional None frame - don't treat as obstruction, just return
            self.logger.debug(f"CameraObstructionDetector - check_and_alert_obstruction - Frame is None for {camera_id}, skipping obstruction check")
            return False
        else:
            obstruction_score, details = self.detect_obstruction(frame)
        
        if obstruction_score >= self.obstruction_threshold:
            reason_parts = []
            if details:
                if details.get("darkness_score", 0) >= 0.5:
                    reason_parts.append(f"darkness={details['darkness_score']:.2f}")
                if details.get("blur_score", 0) >= 0.5:
                    reason_parts.append(f"blur={details['blur_score']:.2f}")
                if details.get("uniform_score", 0) >= 0.5:
                    reason_parts.append(f"uniform/static={details['uniform_score']:.2f}")
                if details.get("overexposure_score", 0) >= 0.5:
                    reason_parts.append(f"overexposure={details['overexposure_score']:.2f}")
            
            reason_str = f"Reasons: {', '.join(reason_parts)}" if reason_parts else "Connection/accessibility issue"
            self.logger.warning(
                f"CameraObstructionDetector - check_and_alert_obstruction - "
                f"Obstruction detected on camera {camera_id}: score={obstruction_score:.2f} "
                f"(threshold={self.obstruction_threshold}), {reason_str}"
            )
            
            self._trigger_obstruction_alert(
                camera_id=camera_id,
                camera_url=camera_url,
                camera_location=camera_location,
                obstruction_score=obstruction_score,
                error_message=error_message,
                details=details
            )
            return True
        
        return False
    
    def monitor_camera(self, camera_id: str, camera_url: str, camera_location: str, 
                      duration_seconds: int = 60, check_interval: float = 1.0) -> bool:
        self.logger.info(f"CameraObstructionDetector - monitor_camera - Starting obstruction monitoring for camera {camera_id} ({camera_location}) for {duration_seconds} seconds")
        
        stream = None
        start_time = time.time()
        obstruction_detected = False
        max_obstruction_score = 0.0
        frames_checked = 0
        consecutive_failures = 0
        max_consecutive_failures = 5
        
        # Require multiple consecutive problematic frames before alerting (reduce false positives)
        consecutive_problematic_frames = 0
        min_consecutive_problematic = 3  # Require 3 consecutive frames above threshold
        
        try:
            stream = VideoStream(camera_url, resize=None)
            
            while (time.time() - start_time) < duration_seconds:
                frame = stream.read()
                
                if frame is None:
                    consecutive_failures += 1
                    self.logger.warning(f"CameraObstructionDetector - monitor_camera - Failed to read frame from camera {camera_id} (consecutive failures: {consecutive_failures})")
                    
                    if consecutive_failures >= max_consecutive_failures:
                        # Too many consecutive failures - treat as obstruction
                        obstruction_detected = self.check_and_alert_obstruction(
                            camera_id=camera_id,
                            camera_url=camera_url,
                            camera_location=camera_location,
                            frame=None,
                            error_message=f"Failed to read {consecutive_failures} consecutive frames"
                        )
                        if obstruction_detected:
                            break
                    
                    time.sleep(check_interval)
                    continue
                
                consecutive_failures = 0  # Reset on successful read
                obstruction_score, details = self.detect_obstruction(frame)
                frames_checked += 1
                max_obstruction_score = max(max_obstruction_score, obstruction_score)
                
                # Only alert if we have multiple consecutive problematic frames (reduce false positives)
                if obstruction_score >= self.obstruction_threshold:
                    consecutive_problematic_frames += 1
                    self.logger.debug(
                        f"CameraObstructionDetector - monitor_camera - Camera {camera_id} frame {frames_checked} "
                        f"has obstruction score {obstruction_score:.2f} (consecutive: {consecutive_problematic_frames}/{min_consecutive_problematic})"
                    )
                    
                    if consecutive_problematic_frames >= min_consecutive_problematic:
                        # Multiple consecutive problematic frames - likely a real obstruction
                        obstruction_detected = self.check_and_alert_obstruction(
                            camera_id=camera_id,
                            camera_url=camera_url,
                            camera_location=camera_location,
                            frame=frame
                        )
                        if obstruction_detected:
                            break  # Exit early if obstruction detected and alert sent
                else:
                    # Reset counter if frame is below threshold
                    consecutive_problematic_frames = 0
                
                time.sleep(check_interval)
            
            if not obstruction_detected:
                self.logger.info(
                    f"CameraObstructionDetector - monitor_camera - Monitoring completed for camera {camera_id}: "
                    f"No obstruction detected (max score: {max_obstruction_score:.2f}, frames checked: {frames_checked})"
                )
            else:
                self.logger.warning(
                    f"CameraObstructionDetector - monitor_camera - Monitoring completed for camera {camera_id}: "
                    f"Obstruction detected (max score: {max_obstruction_score:.2f})"
                )
        
        except Exception as e:
            self.logger.error(f"CameraObstructionDetector - monitor_camera - Error monitoring camera {camera_id}: {e}")
            # If we can't even connect to the camera, that's also an issue
            obstruction_detected = self.check_and_alert_obstruction(
                camera_id=camera_id,
                camera_url=camera_url,
                camera_location=camera_location,
                frame=None,
                error_message=str(e)
            )
        
        finally:
            if stream:
                try:
                    stream.release()
                except:
                    pass
        
        return obstruction_detected
    
    def _trigger_obstruction_alert(self, camera_id: str, camera_url: str, 
                                   camera_location: str, obstruction_score: float,
                                   error_message: Optional[str] = None,
                                   details: Optional[dict] = None):
        """Trigger alert for camera obstruction"""
        timestamp = datetime.utcnow()
        
        # Build detailed error message
        detailed_message = error_message or ""
        if details:
            issue_types = []
            if details.get("darkness_score", 0) >= 0.5:
                issue_types.append("too dark")
            if details.get("blur_score", 0) >= 0.5:
                issue_types.append("too blurry")
            if details.get("uniform_score", 0) >= 0.5:
                issue_types.append("uniform/static (possibly covered)")
            if details.get("overexposure_score", 0) >= 0.5:
                issue_types.append("overexposed")
            
            if issue_types:
                if detailed_message:
                    detailed_message += f" | Issues: {', '.join(issue_types)}"
                else:
                    detailed_message = f"Issues detected: {', '.join(issue_types)}"
        
        alert_data = {
            "type": "camera_obstruction_alert",
            "camera_id": camera_id,
            "camera_url": camera_url,
            "camera_location": camera_location,
            "obstruction_score": obstruction_score,
            "timestamp": timestamp.isoformat(),
            "alert_type": "camera_obstruction",
            "error_message": detailed_message,
            "details": details or {}
        }
        
        try:
            self.producer.publish_obstruction_alert(
                camera_id=camera_id,
                camera_url=camera_url,
                camera_location=camera_location,
                obstruction_score=obstruction_score,
                timestamp=timestamp,
                error_message=detailed_message
            )
            self.logger.info(f"CameraObstructionDetector - _trigger_obstruction_alert - Obstruction alert published for camera {camera_id}: {detailed_message}")
        except Exception as e:
            self.logger.error(f"CameraObstructionDetector - _trigger_obstruction_alert - Failed to publish obstruction alert: {e}")


def load_camera_config():
    from ai_service.utils.path_utils import get_ai_service_dir
    
    ai_service_dir = get_ai_service_dir()
    config_path = os.path.join(ai_service_dir, "config", "cameras.yml")
    
    if not os.path.exists(config_path):
        raise FileNotFoundError(f"Camera config not found: {config_path}")
    with open(config_path, 'r') as f:
        config = yaml.safe_load(f)
    camera_list = config.get("cameras", config.get("camera", []))
    return camera_list


def monitor_all_cameras(obstruction_threshold: float = 0.70, 
                        duration_seconds: int = 60,
                        check_interval: float = 1.0):
    logger = get_logger(__name__)
    detector = CameraObstructionDetector(obstruction_threshold=obstruction_threshold)
    
    try:
        cameras = load_camera_config()
        logger.info(f"monitor_all_cameras - Starting obstruction monitoring for {len(cameras)} cameras")
        
        for camera in cameras:
            camera_id = camera.get("id")
            camera_url = camera.get("url")
            camera_location = camera.get("location", "Unknown location")
            
            if not camera_id or not camera_url:
                logger.warning(f"monitor_all_cameras - Skipping invalid camera config: {camera}")
                continue
            
            detector.monitor_camera(
                camera_id=camera_id,
                camera_url=camera_url,
                camera_location=camera_location,
                duration_seconds=duration_seconds,
                check_interval=check_interval
            )
        
        logger.info("monitor_all_cameras - Completed obstruction monitoring for all cameras")
    except Exception as e:
        logger.error(f"monitor_all_cameras - Error during camera monitoring: {e}")