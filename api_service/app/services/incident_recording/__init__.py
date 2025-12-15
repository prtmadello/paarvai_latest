"""
Incident recording module.
Provides modular components for video recording, clipping, NVR extraction, and annotation.
"""
from api_service.app.services.incident_recording.config_loader import (
    get_clip_config,
    load_camera_config,
    load_nvr_config,
    get_input_mode,
    get_video_file_path
)
from api_service.app.services.incident_recording.video_utils import (
    is_video_file,
    parse_rtsp_url,
    format_nvr_timestamp,
    get_relative_path,
    validate_video_file,
    get_video_duration
)
from api_service.app.services.incident_recording.video_recorder import record_camera_video
from api_service.app.services.incident_recording.video_clipper import clip_video_file
from api_service.app.services.incident_recording.nvr_extractor import extract_nvr_clip, build_nvr_playback_url
from api_service.app.services.incident_recording.video_annotator import annotate_blocked_person_video

__all__ = [
    'get_clip_config',
    'load_camera_config',
    'load_nvr_config',
    'get_input_mode',
    'get_video_file_path',
    'is_video_file',
    'parse_rtsp_url',
    'format_nvr_timestamp',
    'get_relative_path',
    'validate_video_file',
    'get_video_duration',
    'record_camera_video',
    'clip_video_file',
    'extract_nvr_clip',
    'build_nvr_playback_url',
    'annotate_blocked_person_video'
]

