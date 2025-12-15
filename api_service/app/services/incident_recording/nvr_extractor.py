import os
import subprocess
import urllib.parse
from datetime import datetime, timedelta
from typing import Optional, Dict
from api_service.app.utils.logger import get_logger
from api_service.app.services.incident_recording.video_utils import parse_rtsp_url, format_nvr_timestamp, get_relative_path, validate_video_file, get_video_duration

logger = get_logger(__name__)


def build_nvr_playback_url(
    camera_url: str,
    camera_id: str,
    start_time: datetime,
    end_time: datetime,
    nvr_config: Dict
) -> Optional[str]:
    """Build NVR playback RTSP URL based on configured format"""
    if not camera_url:
        logger.error(f"nvr_extractor - build_nvr_playback_url - Camera URL not found for {camera_id}")
        return None
    
    rtsp_parts = parse_rtsp_url(camera_url)
    if not rtsp_parts:
        return None
    
    url_format = nvr_config.get("url_format", "hikvision").lower()
    channel_mapping = nvr_config.get("channel_mapping", {})
    channel = channel_mapping.get(camera_id, camera_id)
    
    # Try to extract channel number from camera_id (e.g., "camera_7" -> "7")
    if isinstance(channel, str) and channel.startswith("camera_"):
        try:
            channel = channel.split("_")[-1]
        except:
            pass
    
    username = rtsp_parts["username"]
    password = rtsp_parts["password"]
    host = rtsp_parts["host"]
    port = nvr_config.get("playback_port", rtsp_parts["port"])
    
    start_time_str = format_nvr_timestamp(start_time)
    end_time_str = format_nvr_timestamp(end_time)
    
    # Build URL based on NVR brand/format
    if url_format in ["hikvision", "hik"]:
        playback_url = f"rtsp://{username}:{urllib.parse.quote(password)}@{host}:{port}/cam/realmonitor?channel={channel}&subtype=0&starttime={start_time_str}&endtime={end_time_str}"
    elif url_format in ["dahua", "dh"]:
        playback_url = f"rtsp://{username}:{urllib.parse.quote(password)}@{host}:{port}/cam/playback?channel={channel}&starttime={start_time_str}&endtime={end_time_str}"
    else:
        logger.warning(f"nvr_extractor - build_nvr_playback_url - Unknown NVR format '{url_format}', using HikVision format")
        playback_url = f"rtsp://{username}:{urllib.parse.quote(password)}@{host}:{port}/cam/realmonitor?channel={channel}&subtype=0&starttime={start_time_str}&endtime={end_time_str}"
    
    logger.debug(f"nvr_extractor - build_nvr_playback_url - Built playback URL for {camera_id}: {playback_url[:80]}...")
    return playback_url


def extract_nvr_clip(
    camera_url: str,
    camera_id: str,
    incident_timestamp: datetime,
    output_base_dir: str,
    nvr_config: Dict,
    pre_seconds: int = 5,
    post_seconds: int = 5,
    alert_type: str = "incident",
    alert_id: str = None
) -> Optional[str]:
    """
    Extract a video clip from NVR's historical recording.
    
    Args:
        camera_url: RTSP URL of the camera
        camera_id: Camera identifier
        incident_timestamp: Real-world datetime when incident occurred
        output_base_dir: Base directory for output videos
        nvr_config: NVR configuration dictionary
        pre_seconds: Seconds before incident to include (default: 5)
        post_seconds: Seconds after incident to include (default: 5)
        alert_type: Type of alert/incident
        alert_id: Optional alert ID for database update
    
    Returns:
        Relative path to the extracted clip file, or None if failed
    """
    try:
        if incident_timestamp is None:
            logger.error(f"nvr_extractor - extract_nvr_clip - Invalid incident_timestamp: None")
            return None
        
        # Calculate start and end times
        start_time = incident_timestamp - timedelta(seconds=pre_seconds)
        end_time = incident_timestamp + timedelta(seconds=post_seconds)
        
        if start_time >= end_time:
            logger.error(f"nvr_extractor - extract_nvr_clip - Invalid time range: start >= end")
            return None
        
        clip_duration = (end_time - start_time).total_seconds()
        if clip_duration <= 0:
            logger.error(f"nvr_extractor - extract_nvr_clip - Invalid clip duration: {clip_duration}")
            return None
        
        logger.info(f"nvr_extractor - extract_nvr_clip - Extracting NVR clip for {camera_id}")
        logger.info(f"nvr_extractor - extract_nvr_clip - Incident: {incident_timestamp.isoformat()}")
        logger.info(f"nvr_extractor - extract_nvr_clip - Clip window: {start_time.isoformat()} to {end_time.isoformat()} ({clip_duration:.1f}s)")
        
        # Build NVR playback URL
        playback_url = build_nvr_playback_url(camera_url, camera_id, start_time, end_time, nvr_config)
        if not playback_url:
            logger.error(f"nvr_extractor - extract_nvr_clip - Failed to build NVR playback URL")
            return None
        
        # Prepare output filename
        timestamp_str = incident_timestamp.strftime("%Y%m%d_%H%M%S")
        filename = f"{camera_id}_{alert_type}_{timestamp_str}.mp4"
        
        date_dir = incident_timestamp.strftime("%Y-%m-%d")
        output_dir = os.path.join(output_base_dir, date_dir)
        os.makedirs(output_dir, exist_ok=True)
        
        output_path = os.path.join(output_dir, filename)
        
        # FFmpeg command to extract clip from NVR playback stream
        ffmpeg_cmd = [
            "ffmpeg",
            "-rtsp_transport", "tcp",
            "-timeout", "30000000",  # 30 second timeout for NVR handshake
            "-i", playback_url,
            "-c", "copy",  # Copy codec (no re-encoding) - faster
            "-avoid_negative_ts", "make_zero",
            "-y",
            output_path
        ]
        
        logger.info(f"nvr_extractor - extract_nvr_clip - Extracting clip: {output_path}")
        
        ffmpeg_timeout = int(clip_duration) + 60  # Add 60 second buffer
        result = subprocess.run(
            ffmpeg_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=ffmpeg_timeout
        )
        
        if result.returncode != 0:
            stderr_output = result.stderr.decode("utf-8", errors="ignore")
            logger.error(f"nvr_extractor - extract_nvr_clip - FFMPEG failed for {camera_id}")
            logger.error(f"nvr_extractor - extract_nvr_clip - Error output: {stderr_output[-500:]}")
            return None
        
        # Validate output file
        is_valid, error_msg = validate_video_file(output_path)
        if not is_valid:
            logger.error(f"nvr_extractor - extract_nvr_clip - {error_msg}")
            return None
        
        # Validate video duration
        duration_val = get_video_duration(output_path)
        if duration_val is None or duration_val <= 0:
            logger.error(f"nvr_extractor - extract_nvr_clip - Invalid duration: {output_path}")
            return None
        
        logger.info(f"nvr_extractor - extract_nvr_clip - Clip saved: {output_path} ({duration_val:.2f}s)")
        logger.info(f"nvr_extractor - extract_nvr_clip - Extracted {pre_seconds}s before + {post_seconds}s after incident")
        
        # Return relative path
        return get_relative_path(output_path)
        
    except subprocess.TimeoutExpired:
        logger.error(f"nvr_extractor - extract_nvr_clip - FFmpeg timed out for camera {camera_id}")
        return None
    except Exception as e:
        logger.error(f"nvr_extractor - extract_nvr_clip - Error extracting NVR clip: {e}", exc_info=True)
        return None

