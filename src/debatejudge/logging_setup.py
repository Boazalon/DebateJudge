"""Logging configuration shared by all entry points."""

import logging


def setup_logging(level: int = logging.INFO) -> None:
    """Log to stderr with a timestamp and level on every line."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,  # replace handlers preinstalled by notebooks
    )
