"""Foreground Portkeeper entry. Do not invoke through CMD/BAT."""
import sys
from pathlib import Path
# Portkeeper canonicalizes executable/cwd to extended Windows paths. .NET Framework
# cannot load Python.Runtime.dll from that form; normalize before third-party imports.
import os
if sys.platform == 'win32':
    def normal(path):
        if path.startswith('\\\\?\\UNC\\'):
            return '\\\\' + path[8:]
        return path[4:] if path.startswith('\\\\?\\') else path
    sys.path[:] = [normal(path) for path in sys.path]
    for attribute in ('prefix', 'exec_prefix', 'base_prefix', 'base_exec_prefix', 'executable'):
        setattr(sys, attribute, normal(getattr(sys, attribute)))
    os.chdir(normal(os.getcwd()))
sys.path.insert(0, normal(str(Path(__file__).resolve().parents[1])) if sys.platform == 'win32' else str(Path(__file__).resolve().parents[1]))
from core.managed_service import start

if __name__ == '__main__':
    start()
