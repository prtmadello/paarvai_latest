import os
import subprocess
from datetime import datetime, timedelta
from typing import Optional
from api_service.app.utils.logger import get_logger
from api_service.app.utils.path_utils import get_workspace_root
from api_service.app.services.incident_recording.video_utils import get_relative_path, validate_video_file, get_video_duration

logger = get_logger(__name__)


def clip_video_file(
    video_file_path: str,
    incident_timestamp: datetime,
    alert_type: str,
    output_base_dir: str,
    video_start_time: Optional[datetime] = None,
    incident_time_in_video: Optional[float] = None,
    seconds_before: int = 5,
    seconds_after: int = 5,
    alert_id: str = None
) -> Optional[str]:
    
    workspace_root = get_workspace_root()
    
    # Resolve video file path
    if os.path.isabs(video_file_path):
        input_video_path = video_file_path
    else:
        input_video_path = os.path.join(workspace_root, video_file_path)
    
    if not os.path.exists(input_video_path):
        logger.error(f"video_clipper - clip_video_file - Video file not found: {input_video_path}")
        return None
    
    try:
        # Get video duration
        video_duration = get_video_duration(input_video_path)
        if video_duration is None:
            logger.error(f"video_clipper - clip_video_file - Could not read video duration: {input_video_path}")
            return None
        
        # Calculate time position in video file
        if incident_time_in_video is not None:
            incident_time_in_video = float(incident_time_in_video)
            logger.info(f"video_clipper - clip_video_file - Using frame_time (incident_time_in_video): {incident_time_in_video:.2f}s")
        elif video_start_time:
            incident_time_in_video = (incident_timestamp - video_start_time).total_seconds()
            logger.info(f"video_clipper - clip_video_file - Calculated from video_start_time: {incident_time_in_video:.2f}s")
        else:
            logger.error(f"video_clipper - clip_video_file - Cannot determine incident time in video")
            return None
        
        # Validate incident time is within video bounds
        if incident_time_in_video < 0:
            logger.warning(f"video_clipper - clip_video_file - Incident time is negative, using 0")
            incident_time_in_video = 0
        elif incident_time_in_video > video_duration:
            logger.error(f"video_clipper - clip_video_file - Incident time ({incident_time_in_video:.2f}s) exceeds video duration ({video_duration:.2f}s)")
            return None
        
        # Calculate clip start time and duration
        clip_start_time = max(0, incident_time_in_video - seconds_before)
        clip_duration = seconds_before + seconds_after
        
        # Ensure we don't exceed video duration
        if clip_start_time + clip_duration > video_duration:
            clip_duration = video_duration - clip_start_time
            if clip_duration <= 0:
                logger.error(f"video_clipper - clip_video_file - Incident time is beyond video duration")
                return None
        
        logger.info(f"video_clipper - clip_video_file - Clipping from video file: {input_video_path}")
        logger.info(f"video_clipper - clip_video_file - Incident time in video: {incident_time_in_video:.2f}s")
        logger.info(f"video_clipper - clip_video_file - Clip: {clip_start_time:.2f}s to {clip_start_time + clip_duration:.2f}s ({clip_duration}s total)")
        
        # Prepare output filename
        timestamp_str = incident_timestamp.strftime("%Y%m%d_%H%M%S")
        filename = f"video_{alert_type}_{timestamp_str}.mp4"
        
        date_dir = incident_timestamp.strftime("%Y-%m-%d")
        output_dir = os.path.join(output_base_dir, date_dir)
        os.makedirs(output_dir, exist_ok=True)
        
        output_path = os.path.join(output_dir, filename)
        
        # FFmpeg command to extract clip with browser-compatible encoding
        ffmpeg_cmd = [
            "ffmpeg",
            "-ss", str(clip_start_time),
            "-i", input_video_path,
            "-t", str(clip_duration),
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "18",
            "-pix_fmt", "yuv420p",  # Required for browser compatibility
            "-movflags", "+faststart",  # Enables progressive download/streaming in browsers
            "-c:a", "aac",
            "-b:a", "128k",
            "-y",
            output_path
        ]
        
        logger.info(f"video_clipper - clip_video_file - Extracting clip: {output_path}")
        
        timeout = clip_duration + 30
        result = subprocess.run(
            ffmpeg_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout
        )
        
        if result.returncode != 0:
            stderr_output = result.stderr.decode("utf-8", errors="ignore")
            logger.error(f"video_clipper - clip_video_file - FFMPEG failed:\n{stderr_output}")
            return None
        
        # Validate output file
        is_valid, error_msg = validate_video_file(output_path)
        if not is_valid:
            logger.error(f"video_clipper - clip_video_file - {error_msg}")
            return None
        
        # Validate video duration
        duration_val = get_video_duration(output_path)
        if duration_val is None or duration_val <= 0:
            logger.error(f"video_clipper - clip_video_file - Invalid duration: {output_path}")
            return None
        
        logger.info(f"video_clipper - clip_video_file - Clip saved: {output_path} ({duration_val:.2f}s)")
        logger.info(f"video_clipper - clip_video_file - Extracted {seconds_before:.1f}s before + {seconds_after:.1f}s after incident")
        
        # Return relative path
        return get_relative_path(output_path)
        
    except subprocess.TimeoutExpired:
        logger.error(f"video_clipper - clip_video_file - Clipping timed out for: {input_video_path}")
        return None
    except Exception as e:
        logger.error(f"video_clipper - clip_video_file - Video clipping error: {e}", exc_info=True)
        return None

