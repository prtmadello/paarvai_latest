"""
Shared configuration loader using OmegaConf.

Features:
- Loads and merges config/common.yml, config/sources/*.yml and legacy ai_service/config/*.yml
- Supports runtime dotlist overrides (e.g. ["kafka.enabled=true"])
- Normalizes source entries (ensures 'uris' is a list, applies input_defaults)
- Resolves model paths relative to repository root
- Convenience getters: load_config(), load_camera_config(), load_database_config()
- Safe: skips missing/invalid files, resolves ${env:...} interpolations

Usage:
    from common.config_loader import load_config, load_camera_config, load_database_config
    cfg = load_config()
    cameras = load_camera_config()
"""
from __future__ import annotations

import glob
import logging
import os
from typing import Dict, List, Optional

from omegaconf import DictConfig, OmegaConf

logger = logging.getLogger(__name__)

# Paths: assume this file is at <repo_root>/common/config_loader.py
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(REPO_ROOT, "config")
AI_SERVICE_CONFIG_DIR = os.path.join(REPO_ROOT, "ai_service", "config")
COMMON_PATH = os.path.join(CONFIG_DIR, "common.yml")
SOURCES_DIR = os.path.join(CONFIG_DIR, "sources")


def _load_yaml_files_from_dir(dirpath: str, pattern: str = "*.yml") -> List[DictConfig]:
    """Load YAML files from a directory and return a list of DictConfig objects (sorted by filename)."""
    cfgs: List[DictConfig] = []
    if not os.path.isdir(dirpath):
        return cfgs

    files = sorted(glob.glob(os.path.join(dirpath, pattern)))
    for f in files:
        try:
            cfg = OmegaConf.load(f)
            cfgs.append(cfg)
        except Exception as e:
            logger.warning("Skipping invalid config file %s: %s", f, e)
    return cfgs


def load_common() -> DictConfig:
    """Load config/common.yml if present, otherwise return an empty config."""
    if os.path.exists(COMMON_PATH):
        try:
            return OmegaConf.load(COMMON_PATH)
        except Exception as e:
            logger.error("Failed to load common config %s: %s", COMMON_PATH, e)
            return OmegaConf.create({})
    return OmegaConf.create({})


def load_sources() -> DictConfig:
    """
    Load source-specific YAMLs from config/sources and legacy ai_service/config.
    Files are merged in filename-sorted order (so later files override earlier).
    """
    cfgs: List[DictConfig] = []
    cfgs.extend(_load_yaml_files_from_dir(SOURCES_DIR))
    # legacy compatibility: include ai_service/config YAMLs
    cfgs.extend(_load_yaml_files_from_dir(AI_SERVICE_CONFIG_DIR))
    if cfgs:
        try:
            return OmegaConf.merge(*cfgs)
        except Exception as e:
            logger.error("Error merging source configs: %s", e)
            return OmegaConf.create({})
    return OmegaConf.create({})


def _resolve_path(path: str) -> str:
    """Resolve a possibly relative path against repository root."""
    if not path:
        return path
    if os.path.isabs(path):
        return path
    return os.path.normpath(os.path.join(REPO_ROOT, path))


def _resolve_model_paths(cfg: DictConfig) -> None:
    """
    Resolve common model paths (if present) to absolute paths relative to repo root.
    This is a convenience; individual modules can resolve as needed.
    """
    if not cfg or "models" not in cfg or cfg.models is None:
        return

    for key, val in list(cfg.models.items()):
        try:
            if isinstance(val, str) and val:
                cfg.models[key] = _resolve_path(val)
        except Exception:
            # ignore unexpected non-string types
            pass


def _normalize_sources(cfg: DictConfig) -> None:
    """
    Normalize cfg.sources in-place:
      - ensure each source has 'uris' as a list
      - if source.frame_skip missing, use cfg.input_defaults.frame_skip if present
      - normalize legacy keys: 'camera' -> 'sources', 'url' -> 'uris'
    """
    if not cfg:
        return

    # legacy support: if top-level 'camera' exists and 'sources' not present, convert it
    if "sources" not in cfg and "camera" in cfg:
        try:
            cfg.sources = cfg.camera
        except Exception:
            pass

    if "sources" not in cfg or cfg.sources is None:
        return

    # Ensure sources is iterable list-like
    for s in cfg.sources:
        if s is None:
            continue

        # Normalize 'url' -> 'uris' if present
        if "url" in s and ("uris" not in s or s.uris is None):
            s.uris = s.url

        # Ensure uris is a list
        if "uris" in s and s.uris is not None and not isinstance(s.uris, list):
            s.uris = [s.uris]

        # If no uris but legacy 'camera' entries used nested mapping, try common patterns
        if "uris" not in s and "url" not in s and "uri" in s:
            # accept 'uri' single value
            if s.uri is not None and not isinstance(s.uri, list):
                s.uris = [s.uri]

        # Apply default frame_skip from input_defaults if missing
        if ("frame_skip" not in s) or (s.frame_skip is None):
            default_fs = None
            if "input_defaults" in cfg and cfg.input_defaults is not None:
                default_fs = cfg.input_defaults.get("frame_skip", None)
            if default_fs is not None:
                s.frame_skip = default_fs


def merge_dotlist_overrides(cfg: DictConfig, overrides: Optional[List[str]]) -> DictConfig:
    """
    Merge a list of dotlist overrides (e.g., ["kafka.enabled=true", "frame.default_frame_skip=1"])
    on top of cfg and return a new merged config.
    """
    if not overrides:
        return cfg
    try:
        ov = OmegaConf.from_dotlist(overrides)
        merged = OmegaConf.merge(cfg, ov)
        return merged
    except Exception as e:
        logger.warning("Failed to apply overrides %s: %s", overrides, e)
        return cfg


def load_config(overrides: Optional[List[str]] = None) -> DictConfig:
    """
    Load and merge configuration:
      - config/common.yml (base)
      - config/sources/*.yml and ai_service/config/*.yml (overlays)
      - apply overrides (dotlist) if provided
    Returns an OmegaConf DictConfig with env interpolations resolved when possible.
    """
    common = load_common()
    sources = load_sources()

    # Primary merge: sources overlay common (so per-source entries override defaults)
    merged = OmegaConf.merge(common, sources)

    # Normalize and apply conveniences
    _normalize_sources(merged)
    _resolve_model_paths(merged)

    # Apply runtime overrides (dotlist)
    merged = merge_dotlist_overrides(merged, overrides)

    # Resolve environment interpolations and references where possible
    try:
        # Convert to python container with resolve to expand ${env:...}, then convert back to DictConfig
        container = OmegaConf.to_container(merged, resolve=True)
        merged = OmegaConf.create(container)
    except Exception:
        # If resolution fails, return the un-resolved merged config (still usable)
        pass

    return merged


# Convenience getters for common sub-configs used across repo
def load_camera_config(overrides: Optional[List[str]] = None) -> DictConfig:
    """
    Return only the 'sources' portion normalized (with overrides applied).
    """
    cfg = load_config(overrides=overrides)
    if "sources" in cfg and cfg.sources is not None:
        return cfg.sources
    return OmegaConf.create([])


def load_database_config(overrides: Optional[List[str]] = None) -> DictConfig:
    cfg = load_config(overrides=overrides)
    if "database" in cfg and cfg.database is not None:
        return cfg.database
    return OmegaConf.create({})


def load_common_config(overrides: Optional[List[str]] = None) -> DictConfig:
    cfg = load_config(overrides=overrides)
    # Return the original common values (models, thresholds, etc.)
    common_keys = {}
    for k in ["models", "thresholds", "frame", "devices", "input_defaults", "kafka", "counting", "storage"]:
        if k in cfg and cfg[k] is not None:
            common_keys[k] = cfg[k]
    return OmegaConf.create(common_keys)