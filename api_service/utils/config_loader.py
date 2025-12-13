# compatibility wrapper for api_service to re-export the shared loader in common/
# This allows api_service modules to keep using `from api_service.utils.config_loader import load_config`
# while the canonical implementation is centrally maintained in common/config_loader.py.

try:
    from common.config_loader import load_config, load_common, load_sources  # type: ignore
except Exception:
    # Fallback to safe stubs if common.config_loader is not importable (very rare)
    try:
        from common.config_loader import load_config, load_common, load_sources  # type: ignore
    except Exception:
        from omegaconf import OmegaConf

        def load_config(*args, **kwargs):
            return OmegaConf.create({})

        def load_common(*args, **kwargs):
            return OmegaConf.create({})

        def load_sources(*args, **kwargs):
            return OmegaConf.create({})

__all__ = ["load_config", "load_common", "load_sources"]