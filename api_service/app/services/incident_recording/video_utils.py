import os
import urllib.parse
from typing import Optional, Dict
from api_service.app.utils.logger import get_logger

logger = get_logger(__name__)


def is_video_file(source_path: str) -> bool:
    """Check if the source is a video file (not RTSP/camera stream)"""
    if not source_path:
        return False
    # Check if it's a network stream
    if source_path.startswith(("rtsp://", "http://", "https://", "rtmp://")):
        return False
    # Check if it's an existing file
    from api_service.app.utils.path_utils import get_workspace_root
    workspace_root = get_workspace_root()
    if os.path.isabs(source_path):
        return os.path.isfile(source_path)
    else:
        # Try relative to workspace
        abs_path = os.path.join(workspace_root, source_path)
        return os.path.isfile(abs_path)


def parse_rtsp_url(rtsp_url: str) -> Optional[Dict[str, str]]:
    """Parse RTSP URL to extract components"""
    try:
        parsed = urllib.parse.urlparse(rtsp_url)
        return {
            "scheme": parsed.scheme,
            "username": parsed.username or "",
            "password": urllib.parse.unquote(parsed.password or ""),
            "host": parsed.hostname or "",
            "port": parsed.port or 554,
            "path": parsed.path
        }
    except Exception as e:
        logger.error(f"video_utils - parse_rtsp_url - Failed to parse RTSP URL {rtsp_url}: {e}")
        return None


def format_nvr_timestamp(dt) -> str:
    """Format datetime for NVR playback URL (YYYY_MM_DD_HH_MM_SS)"""
    return dt.strftime("%Y_%m_%d_%H_%M_%S")


def get_relative_path(absolute_path: str) -> str:
    """Convert absolute path to relative path from ai_service directory"""
    from api_service.app.utils.path_utils import get_workspace_root
    
    workspace_root = get_workspace_root()
    ai_service_dir = os.path.join(workspace_root, "ai_service")
    return os.path.relpath(absolute_path, ai_service_dir)


def validate_video_file(video_path: str, min_size: int = 5000) -> tuple:
    """
    Validate video file exists and has valid size.
    Returns (is_valid, error_message)
    """
    if not os.path.exists(video_path):
        return False, f"Video file not found: {video_path}"
    
    file_size = os.path.getsize(video_path)
    if file_size < min_size:
        return False, f"Video file is too small: {file_size} bytes (minimum: {min_size} bytes)"
    
    return True, None


def get_video_duration(video_path: str) -> Optional[float]:
    """Get video duration in seconds using ffprobe"""
    import subprocess
    
    probe_cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        video_path
    ]
    
    try:
        result = subprocess.run(probe_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        duration = float(result.stdout.decode().strip())
        return duration if duration > 0 else None
    except Exception as e:
        logger.error(f"video_utils - get_video_duration - Could not read duration for {video_path}: {e}")
        return None

