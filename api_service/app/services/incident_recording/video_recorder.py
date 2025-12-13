import os
import subprocess
from datetime import datetime, timedelta
from typing import Optional
from api_service.app.utils.logger import get_logger
from api_service.app.services.incident_recording.video_utils import get_relative_path, validate_video_file, get_video_duration

logger = get_logger(__name__)


def record_camera_video(
    camera_url: str,
    camera_id: str,
    incident_timestamp: datetime,
    alert_type: str,
    output_base_dir: str,
    duration_seconds: int = 10
) -> Optional[str]:
  
    try:
        # Calculate time range for logging
        current_time = datetime.now()
        time_delay = (current_time - incident_timestamp).total_seconds()
        
        # But since we're already delayed, we record: delay + 7 (after) + some buffer
        seconds_before_incident = 7
        seconds_after_incident = 7
        kafka_delay = max(0, time_delay)  # Ensure non-negative
        
        # Ideal: delay + 7 seconds after + some buffer to get as much "before" context as possible
        calculated_duration = int(kafka_delay + seconds_after_incident + seconds_before_incident)
        
        # Use the calculated duration if it's longer than the provided duration_seconds
        actual_duration = max(calculated_duration, duration_seconds)
        
        # Expected time range
        recording_start_time = current_time
        recording_end_time = current_time + timedelta(seconds=actual_duration)
        
        # Calculate what portion of the video covers the incident window
        incident_window_start = incident_timestamp - timedelta(seconds=seconds_before_incident)
        incident_window_end = incident_timestamp + timedelta(seconds=seconds_after_incident)
        
        logger.info(f"video_recorder - record_camera_video - Camera ID: {camera_id}")
        logger.info(f"video_recorder - record_camera_video - Kafka Delay: {kafka_delay:.2f}s, Recording Duration: {actual_duration}s")
        logger.debug(f"video_recorder - record_camera_video - Incident Timestamp (when alert occurred): {incident_timestamp.isoformat()}")
        logger.debug(f"video_recorder - record_camera_video - Target Window: {incident_window_start.isoformat()} to {incident_window_end.isoformat()}")
        logger.debug(f"video_recorder - record_camera_video - Recording Start Time (now): {recording_start_time.isoformat()}")
        logger.debug(f"video_recorder - record_camera_video - Recording End Time (expected): {recording_end_time.isoformat()}")
        
        # Prepare filename
        timestamp_str = incident_timestamp.strftime("%Y%m%d_%H%M%S")
        filename = f"{camera_id}_{alert_type}_{timestamp_str}.mp4"

        date_dir = incident_timestamp.strftime("%Y-%m-%d")
        output_dir = os.path.join(output_base_dir, date_dir)
        os.makedirs(output_dir, exist_ok=True)

        output_path = os.path.join(output_dir, filename)

        # FFmpeg command for camera recording with browser-compatible encoding
        ffmpeg_cmd = [
            "ffmpeg",
            "-rtsp_transport", "tcp",
            "-timeout", "20000000",
            "-max_delay", "5000000",
            "-fflags", "nobuffer",
            "-i", camera_url,
            "-t", str(actual_duration),  # Use calculated duration
            "-an",
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "23",
            "-pix_fmt", "yuv420p",  # Required for browser compatibility
            "-movflags", "+faststart",  # Enables progressive download/streaming in browsers
            "-y",
            output_path
        ]

        logger.info(f"video_recorder - record_camera_video - Recording camera {camera_id}: {output_path}")

        timeout = actual_duration + 20
        result = subprocess.run(
            ffmpeg_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout
        )

        stderr_output = result.stderr.decode("utf-8", errors="ignore")

        if result.returncode != 0:
            logger.error(f"video_recorder - record_camera_video - FFMPEG failed for {camera_id}:\n{stderr_output}")
            return None

        # Validate file exists & non-zero size
        is_valid, error_msg = validate_video_file(output_path)
        if not is_valid:
            logger.error(f"video_recorder - record_camera_video - {error_msg}")
            return None

        # Validate video duration
        duration_val = get_video_duration(output_path)
        if duration_val is None or duration_val <= 0:
            logger.error(f"video_recorder - record_camera_video - Invalid duration: {output_path}")
            return None

        logger.info(f"video_recorder - record_camera_video - Video saved: {output_path} ({duration_val:.2f}s)")
        
        # Log final timing summary
        final_time = datetime.now()
        total_processing_time = (final_time - recording_start_time).total_seconds()
        
        # Calculate how much of the incident window was captured
        video_start_time = recording_start_time
        video_end_time = video_start_time + timedelta(seconds=duration_val)
        incident_window_start = incident_timestamp - timedelta(seconds=seconds_before_incident)
        incident_window_end = incident_timestamp + timedelta(seconds=seconds_after_incident)
        
        # Check overlap
        captured_before = max(0, (incident_timestamp - video_start_time).total_seconds())
        captured_after = max(0, (video_end_time - incident_timestamp).total_seconds())
     
        logger.debug(f"video_recorder - record_camera_video - Incident Timestamp: {incident_timestamp.isoformat()}")
        logger.debug(f"video_recorder - record_camera_video - Recording Started: {recording_start_time.isoformat()}")
        logger.debug(f"video_recorder - record_camera_video - Recording Completed: {final_time.isoformat()}")
        logger.info(f"video_recorder - record_camera_video - Incident Window Coverage: {captured_before:.2f}s before, {captured_after:.2f}s after incident")
        
        # Return relative path
        return get_relative_path(output_path)

    except subprocess.TimeoutExpired:
        logger.error(f"video_recorder - record_camera_video - Recording timed out for camera {camera_id}")
        return None
    except Exception as e:
        logger.error(f"video_recorder - record_camera_video - Video recording error: {e}", exc_info=True)
        return None

