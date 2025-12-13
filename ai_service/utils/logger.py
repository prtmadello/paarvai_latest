import logging
import sys
from datetime import datetime, timezone
from ai_service.utils.config_loader import load_config

class UTCFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        dt = datetime.fromtimestamp(record.created, tz=timezone.utc)
        if datefmt:
            return dt.strftime(datefmt)
        return dt.strftime("%Y-%m-%d %H:%M:%S")

def setup_logger(name=None):
    config = load_config()
    debug_mode = config.get("debug", False)
    
    logger = logging.getLogger(name or __name__)
    
    if logger.handlers:
        return logger
    
    logger.setLevel(logging.DEBUG if debug_mode else logging.ERROR)
    
    handler = logging.StreamHandler(sys.stdout)
    
    if debug_mode:
        handler.setLevel(logging.DEBUG)
    else:
        handler.setLevel(logging.ERROR)
    
    formatter = UTCFormatter("%(asctime)s - %(levelname)s - %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    handler.setFormatter(formatter)
    
    logger.addHandler(handler)
    logger.propagate = False
    
    return logger

def get_logger(name=None):
    return setup_logger(name)

