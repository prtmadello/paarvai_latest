import yaml
import os
from ai_service.utils.path_utils import get_ai_service_dir

def _get_logger():
    """Lazy import to avoid circular dependency."""
    from ai_service.utils.logger import get_logger
    return get_logger(__name__)


def load_yaml(path):
    try:
        with open(path, "r") as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        _get_logger().error(f"load_yaml - Config file not found: {path}")
        raise
    except Exception as e:
        _get_logger().error(f"load_yaml - Error loading YAML file {path}: {e}")
        raise


def load_config():
    ai_service_dir = get_ai_service_dir()
    config_path = os.path.join(ai_service_dir, "config", "general.yml")
    return load_yaml(config_path)


def load_database_config():
    ai_service_dir = get_ai_service_dir()
    config_path = os.path.join(ai_service_dir, "config", "database.yml")
    if os.path.exists(config_path):
        return load_yaml(config_path)
    _get_logger().warning(f"load_database_config - Database config file not found: {config_path}, returning empty config")
    return {}


def load_camera_config():
    ai_service_dir = get_ai_service_dir()
    config_path = os.path.join(ai_service_dir, "config", "cameras.yml")
    return load_yaml(config_path)


def get_camera_source():
    try:
        # Get the ai_service directory using robust path finder
        ai_service_dir = get_ai_service_dir()
        config_dir = os.path.join(ai_service_dir, "config")

        general_cfg = load_yaml(os.path.join(config_dir, "general.yml"))
        cameras_cfg = load_yaml(os.path.join(config_dir, "cameras.yml"))

        input_mode = general_cfg["input_mode"]
        _get_logger().info(f"get_camera_source - Input mode: {input_mode}")

        if input_mode == "camera":
            camera_id = general_cfg["camera_id"]
            # Handle both "camera" and "cameras" keys in YAML
            camera_list = cameras_cfg.get("cameras", cameras_cfg.get("camera", []))
            for cam in camera_list:
                if cam["id"] == camera_id:
                    camera_url = cam["url"]
                    _get_logger().info(f"get_camera_source - Using camera mode: camera_id={camera_id}, url={camera_url}")
                    return camera_url
            error_msg = f"Camera ID {camera_id} not found in cameras.yml"
            _get_logger().error(f"get_camera_source - {error_msg}")
            raise ValueError(error_msg)

        elif input_mode == "video":
            video_path = general_cfg["video_path"]
            # If path is relative, make it absolute relative to ai_service directory
            if not os.path.isabs(video_path):
                video_path = os.path.join(ai_service_dir, video_path)
            _get_logger().info(f"get_camera_source - Using video mode: video_path={video_path}")
            return video_path

        else:
            error_msg = "input_mode must be either 'camera' or 'video'"
            _get_logger().error(f"get_camera_source - {error_msg}")
            raise ValueError(error_msg)
    except Exception as e:
        _get_logger().error(f"get_camera_source - Error getting camera source: {e}")
        raise
