import os
import yaml
from typing import Dict, Optional
from api_service.app.utils.logger import get_logger

logger = get_logger(__name__)


def get_clip_config(key: str, default: int) -> int:
    """Get clip configuration from general.yml, with fallback to default"""
    try:
        from api_service.app.utils.path_utils import get_workspace_root
        
        workspace_root = get_workspace_root()
        config_path = os.path.join(workspace_root, "ai_service", "config", "general.yml")
        
        if os.path.exists(config_path):
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f)
            return config.get(key, default)
    except Exception as e:
        logger.debug(f"config_loader - get_clip_config - Could not read {key}: {e}, using default {default}")
    
    return default


def load_camera_config() -> Dict[str, str]:
    """Load camera configuration from cameras.yml"""
    try:
        from api_service.app.utils.path_utils import get_workspace_root
        
        workspace_root = get_workspace_root()
        config_path = os.path.join(workspace_root, "ai_service", "config", "cameras.yml")
        
        if os.path.exists(config_path):
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f)
            camera_list = config.get("cameras", config.get("camera", []))
            camera_dict = {cam.get("id"): cam.get("url") for cam in camera_list if cam.get("id") and cam.get("url")}
            logger.info(f"config_loader - load_camera_config - Loaded {len(camera_dict)} cameras from config")
            return camera_dict
        else:
            logger.warning(f"config_loader - load_camera_config - Camera config file not found at: {config_path}")
    except Exception as e:
        logger.warning(f"config_loader - load_camera_config - Could not load camera config: {e}")
    
    return {}


def load_nvr_config() -> Dict:
    """Load NVR configuration from general.yml"""
    try:
        from api_service.app.utils.path_utils import get_workspace_root
        
        workspace_root = get_workspace_root()
        general_config_path = os.path.join(workspace_root, "ai_service", "config", "general.yml")
        
        nvr_config = {
            "enabled": False,
            "brand": "hikvision",  # Default to HikVision
            "url_format": "hikvision",  # hikvision, dahua, generic
            "playback_port": 554,
            "channel_mapping": {}  # camera_id -> channel_number
        }
        
        if os.path.exists(general_config_path):
            with open(general_config_path, 'r') as f:
                config = yaml.safe_load(f)
                nvr_settings = config.get("nvr", {})
                if nvr_settings:
                    nvr_config.update(nvr_settings)
                    nvr_config["enabled"] = nvr_settings.get("enabled", False)
        
        logger.info(f"config_loader - load_nvr_config - NVR enabled: {nvr_config.get('enabled', False)}, brand: {nvr_config.get('brand', 'hikvision')}")
        return nvr_config
    except Exception as e:
        logger.warning(f"config_loader - load_nvr_config - Could not load NVR config: {e}")
        return {"enabled": False}


def get_input_mode() -> str:
    """Check input mode from config to determine if we're in video or camera mode"""
    try:
        from api_service.app.utils.path_utils import get_workspace_root
        
        workspace_root = get_workspace_root()
        config_path = os.path.join(workspace_root, "ai_service", "config", "general.yml")
        
        if os.path.exists(config_path):
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f)
            input_mode = config.get("input_mode", "camera")
            # Handle both string and list formats
            if isinstance(input_mode, list):
                input_mode = input_mode[0] if input_mode else "camera"
            return str(input_mode).lower()
    except Exception as e:
        logger.warning(f"config_loader - get_input_mode - Could not read input mode: {e}")
    
    return "camera"  # Default to camera mode


def get_video_file_path(camera_id: Optional[str] = None) -> Optional[str]:
    """Get video file path from config if in video mode
    
    Args:
        camera_id: Optional camera ID to look up specific video file from sources list
    """
    try:
        from api_service.app.utils.path_utils import get_workspace_root, get_ai_service_dir
        
        workspace_root = get_workspace_root()
        config_path = os.path.join(workspace_root, "ai_service", "config", "general.yml")
        
        if os.path.exists(config_path):
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f)
            
            # If camera_id is provided, try to find it in sources list first
            if camera_id:
                sources = config.get("sources", [])
                for source in sources:
                    if isinstance(source, dict) and source.get("id") == camera_id:
                        video_url = source.get("url")
                        if video_url:
                            ai_service_dir = get_ai_service_dir()
                            if os.path.isabs(video_url):
                                return video_url if os.path.exists(video_url) else None
                            else:
                                abs_path = os.path.join(ai_service_dir, video_url)
                                if os.path.exists(abs_path):
                                    logger.info(f"config_loader - get_video_file_path - Found video for camera {camera_id}: {abs_path}")
                                    return abs_path
                                else:
                                    logger.warning(f"config_loader - get_video_file_path - Video file not found for camera {camera_id}: {abs_path}")
            
            # Fallback to single video_path config (legacy support)
            video_path = config.get("video_path")
            if video_path:
                ai_service_dir = get_ai_service_dir()
                if os.path.isabs(video_path):
                    return video_path if os.path.exists(video_path) else None
                else:
                    abs_path = os.path.join(ai_service_dir, video_path)
                    return abs_path if os.path.exists(abs_path) else None
    except Exception as e:
        logger.warning(f"config_loader - get_video_file_path - Could not read video path: {e}")
    
    return None

