"""Delete voicemail recordings and call logs older than the configured retention."""
from __future__ import annotations

import logging
import time
from pathlib import Path

from .config import load_config

logger = logging.getLogger("clinic-ivr.retention")


def _prune(root: Path, days: int, patterns: tuple[str, ...]) -> int:
    if not root.exists() or days <= 0:
        return 0
    cutoff = time.time() - days * 86400
    removed = 0
    for pattern in patterns:
        for path in root.rglob(pattern):
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError as exc:
                logger.warning("could not delete %s: %s", path, exc)
    for path in sorted((p for p in root.rglob("*") if p.is_dir()), reverse=True):
        try:
            path.rmdir()
        except OSError:
            pass
    return removed


def run_once() -> tuple[int, int]:
    config = load_config()
    recordings = _prune(config.recordings_dir, config.retention.get("recordings_days", 90),
                        ("*.wav",))
    logs = _prune(config.log_dir, config.retention.get("call_log_days", 365),
                  ("calls-*.jsonl",))
    logger.info("retention removed %d recordings and %d call log files", recordings, logs)
    return recordings, logs


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    run_once()
