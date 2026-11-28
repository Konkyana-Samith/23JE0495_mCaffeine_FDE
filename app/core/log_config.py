import logging
import sys
import time


def setup_logging() -> None:
    """Timestamped (UTC) logs to stdout, which Render shows in its Logs tab."""
    root = logging.getLogger()
    if getattr(root, "_po_configured", False):
        return
    handler = logging.StreamHandler(sys.stdout)
    fmt = logging.Formatter("%(asctime)s.%(msecs)03dZ %(levelname)s [%(name)s] %(message)s",
                            datefmt="%Y-%m-%dT%H:%M:%S")
    fmt.converter = time.gmtime
    handler.setFormatter(fmt)
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)  # we log requests ourselves
    logging.getLogger("httpx").setLevel(logging.WARNING)
    root._po_configured = True
