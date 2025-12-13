import os
import sys
from pathlib import Path

def _get_logger():
    """Lazy import to avoid circular dependency."""
    from ai_service.utils.logger import get_logger
    return get_logger(__name__)

def get_workspace_root(start_path: str = None) -> str:
 
    if start_path is None:
        # Try to get the path from the calling module's __file__
        frame = sys._getframe(1)
        try:
            file_path = frame.f_globals.get('__file__')
            if file_path:
                start_path = os.path.dirname(os.path.abspath(file_path))
            else:
                start_path = os.getcwd()
        finally:
            del frame
    
    # Normalize the path (handles Windows paths correctly)
    current = Path(os.path.abspath(start_path)).resolve()
    
    # Walk up the directory tree looking for workspace markers
    for parent in [current] + list(current.parents):
        # Check if this directory contains both ai_service and api_service
        ai_service_dir = parent / "ai_service"
        api_service_dir = parent / "api_service"
        docker_compose = parent / "docker-compose.yml"
        
        if ai_service_dir.exists() and ai_service_dir.is_dir():
            if api_service_dir.exists() and api_service_dir.is_dir():
                # Found workspace root!
                return str(parent.resolve())
            # Also accept if docker-compose.yml exists (for ai_service-only usage)
            if docker_compose.exists():
                return str(parent.resolve())
    
    # Fallback: try current working directory
    cwd = Path(os.getcwd()).resolve()
    ai_service_dir = cwd / "ai_service"
    api_service_dir = cwd / "api_service"
    if ai_service_dir.exists() and ai_service_dir.is_dir():
        if api_service_dir.exists() and api_service_dir.is_dir():
            return str(cwd)
    
    # Last resort: raise error
    error_msg = (
        f"Could not find workspace root. Searched from: {start_path}\n"
        f"Workspace root should contain both 'ai_service' and 'api_service' directories."
    )
    _get_logger().error(f"get_workspace_root - {error_msg}")
    raise RuntimeError(error_msg)


def get_ai_service_dir() -> str:
    """Get the absolute path to the ai_service directory."""
    try:
        workspace_root = get_workspace_root()
        ai_service_dir = os.path.join(workspace_root, "ai_service")
        if not os.path.exists(ai_service_dir):
            error_msg = f"ai_service directory not found at: {ai_service_dir}"
            _get_logger().error(f"get_ai_service_dir - {error_msg}")
            raise RuntimeError(error_msg)
        return ai_service_dir
    except Exception as e:
        _get_logger().error(f"get_ai_service_dir - Error getting ai_service directory: {e}")
        raise


def get_api_service_dir() -> str:
    """Get the absolute path to the api_service directory."""
    try:
        workspace_root = get_workspace_root()
        api_service_dir = os.path.join(workspace_root, "api_service")
        if not os.path.exists(api_service_dir):
            error_msg = f"api_service directory not found at: {api_service_dir}"
            _get_logger().error(f"get_api_service_dir - {error_msg}")
            raise RuntimeError(error_msg)
        return api_service_dir
    except Exception as e:
        _get_logger().error(f"get_api_service_dir - Error getting api_service directory: {e}")
        raise

