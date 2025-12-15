from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
import subprocess
import time
import os
import yaml
from typing import Optional
from api_service.app.utils.logger import get_logger

logger = get_logger(__name__)

router = APIRouter()


def _load_camera_config():
    """Load camera configuration from cameras.yml"""
    try:
        from api_service.app.utils.path_utils import get_workspace_root
        
        workspace_root = get_workspace_root()
        config_path = os.path.join(workspace_root, "ai_service", "config", "cameras.yml")
        
        if os.path.exists(config_path):
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f)
            camera_list = config.get("cameras", config.get("camera", []))
            # Create a dict mapping camera_id to url
            camera_dict = {cam.get("id"): cam.get("url") for cam in camera_list if cam.get("id") and cam.get("url")}
            logger.info(f"_load_camera_config - Loaded {len(camera_dict)} cameras from config")
            return camera_dict
        else:
            logger.warning(f"_load_camera_config - Camera config file not found at: {config_path}")
    except Exception as e:
        logger.warning(f"_load_camera_config - Could not load camera config: {e}")
    
    return {}


def _get_camera_url(camera_id: str) -> Optional[str]:
    """Get RTSP URL for a given camera_id"""
    # Handle both "3" and "camera_3" formats
    camera_config = _load_camera_config()
    
    # Try direct lookup first
    if camera_id in camera_config:
        return camera_config[camera_id]
    
    # Try with "camera_" prefix
    camera_id_with_prefix = f"camera_{camera_id}" if not camera_id.startswith("camera_") else camera_id
    if camera_id_with_prefix in camera_config:
        return camera_config[camera_id_with_prefix]
    
    # Try removing "camera_" prefix if present
    camera_id_without_prefix = camera_id.replace("camera_", "")
    if camera_id_without_prefix in camera_config:
        return camera_config[camera_id_without_prefix]
    
    return None


def _generate_mjpeg_stream(rtsp_url: str):
    """Generate MJPEG stream from RTSP URL using FFmpeg"""
    ffmpeg_cmd = [
        "ffmpeg",
        "-rtsp_transport", "tcp",      # Use TCP for RTSP (more reliable)
        "-i", rtsp_url,                # Input RTSP URL
        "-an",                         # No audio
        "-vcodec", "mjpeg",            # Output as MJPEG codec
        "-q:v", "5",                   # Quality (2-31, lower = better)
        "-f", "mjpeg",                 # Format: MJPEG
        "pipe:1"                       # Output to stdout
    ]
    
    process = None
    boundary = b"--frame\r\n"
    frame_data = b""
    
    try:
        # Start FFmpeg subprocess
        process = subprocess.Popen(
            ffmpeg_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0
        )
        
        while True:
            # Read chunks from FFmpeg stdout
            chunk = process.stdout.read(4096)
            
            if not chunk:
                # Stream ended - reconnect logic
                if process:
                    try:
                        process.terminate()
                        process.wait(timeout=2)
                    except:
                        pass
                
                logger.warning(f"_generate_mjpeg_stream - Stream ended, reconnecting to {rtsp_url}...")
                time.sleep(1)
                
                # Reconnect
                try:
                    process = subprocess.Popen(
                        ffmpeg_cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        bufsize=0
                    )
                    frame_data = b""  # Reset frame buffer
                    continue
                except Exception as e:
                    logger.error(f"_generate_mjpeg_stream - Failed to reconnect: {e}")
                    break
            
            frame_data += chunk
            
            # Find JPEG frame boundaries
            while True:
                start = frame_data.find(b"\xff\xd8")  # JPEG start marker
                end = frame_data.find(b"\xff\xd9")    # JPEG end marker
                
                if start != -1 and end != -1 and end > start:
                    jpg = frame_data[start:end + 2]
                    frame_data = frame_data[end + 2:]
                    
                    # Yield MJPEG multipart frame
                    yield (
                        boundary +
                        b"Content-Type: image/jpeg\r\n" +
                        f"Content-Length: {len(jpg)}\r\n\r\n".encode() +
                        jpg + b"\r\n"
                    )
                else:
                    break
                    
    except GeneratorExit:
        # Client disconnected
        logger.info("_generate_mjpeg_stream - Client disconnected from stream")
    except Exception as e:
        logger.error(f"_generate_mjpeg_stream - Error in stream generation: {e}")
    finally:
        # Cleanup
        if process:
            try:
                process.terminate()
                process.wait(timeout=2)
            except:
                try:
                    process.kill()
                except:
                    pass


@router.get("/api/v1/camera/{camera_id}/stream")
def stream_camera(camera_id: str):

    # Get RTSP URL for the camera
    rtsp_url = _get_camera_url(camera_id)
    
    if not rtsp_url:
        raise HTTPException(
            status_code=404,
            detail=f"Camera with ID '{camera_id}' not found in configuration"
        )
    
    logger.info(f"stream_camera - Starting MJPEG stream for camera {camera_id} from {rtsp_url}")
    
    return StreamingResponse(
        _generate_mjpeg_stream(rtsp_url),
        media_type="multipart/x-mixed-replace; boundary=frame"
    )

