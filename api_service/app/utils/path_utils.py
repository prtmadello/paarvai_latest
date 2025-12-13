"""
Cross-platform path utilities for finding workspace root.
Works reliably when running as a module (python -m api_service.main) on both Linux and Windows.
"""
import os
import sys
from pathlib import Path


def get_workspace_root(start_path: str = None) -> str:
    """
    Find the workspace root directory by looking for markers.
    
    The workspace root is identified by the presence of both:
    - ai_service/ directory
    - api_service/ directory
    - docker-compose.yml (optional marker)
    
    Args:
        start_path: Starting path to search from. If None, uses __file__ or current working directory.
    
    Returns:
        Absolute path to workspace root.
    
    Raises:
        RuntimeError: If workspace root cannot be found.
    """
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
    raise RuntimeError(
        f"Could not find workspace root. Searched from: {start_path}\n"
        f"Workspace root should contain both 'ai_service' and 'api_service' directories."
    )


def get_ai_service_dir() -> str:
    """Get the absolute path to the ai_service directory."""
    workspace_root = get_workspace_root()
    ai_service_dir = os.path.join(workspace_root, "ai_service")
    if not os.path.exists(ai_service_dir):
        raise RuntimeError(f"ai_service directory not found at: {ai_service_dir}")
    return ai_service_dir


def get_api_service_dir() -> str:
    """Get the absolute path to the api_service directory."""
    workspace_root = get_workspace_root()
    api_service_dir = os.path.join(workspace_root, "api_service")
    if not os.path.exists(api_service_dir):
        raise RuntimeError(f"api_service directory not found at: {api_service_dir}")
    return api_service_dir

