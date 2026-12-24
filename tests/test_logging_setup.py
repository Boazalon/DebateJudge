import logging
import re

from debatejudge.logging_setup import setup_logging


def test_log_lines_carry_timestamp_and_level(capsys):
    setup_logging()
    logging.getLogger("debatejudge.test").warning("hello")
    line = capsys.readouterr().err.strip()
    assert re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} WARNING debatejudge\.test: hello$", line)
