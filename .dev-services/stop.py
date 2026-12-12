"""Stop only the matching managed GUI instance via authenticated loopback request."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.managed_service import stop

if __name__ == '__main__':
    stop()
