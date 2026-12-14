"""Allow `python -m linkedin_job_alert` execution."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
