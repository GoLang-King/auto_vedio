"""Process-wide crawler job manager (novels, movie downloads, clip indexing)."""
from .jobs import JobManager

jobs = JobManager(max_workers=3, prefix="c")
