import os
from pathlib import Path
from typing import Any, Dict
from connectors.base import BaseConnector
from utils.logger import get_logger

logger = get_logger("connectors.local_file")

# Agents may read documents and their own results, and may only write results.
# Policies, code, .env and the indexed documents stay out of reach.
READ_DIRS = ("docs", "output")
WRITE_DIRS = ("output",)

class LocalFileConnector(BaseConnector):
    """
    Reads files in ./docs and ./output, and writes files in ./output.
    """
    def __init__(self, name: str = "local_file", config: Dict[str, Any] = None):
        super().__init__(name, config)
        self.root = Path(self.config.get("root") or ".").resolve()

    def _resolve(self, filepath: str, allowed: tuple) -> Path:
        """Follows '..' and symlinks first, then checks where the path really ends up."""
        path = (self.root / filepath).resolve()
        for name in allowed:
            base = self.root / name
            if path != base and path.is_relative_to(base):
                return path
        folders = ", ".join(f"./{d}" for d in allowed)
        raise PermissionError(f"'{filepath}' is outside the allowed folders: {folders}")

    def read_file(self, filepath: str) -> str:
        """
        Reads a text file from the ./docs or ./output folder.
        """
        path = self._resolve(filepath, READ_DIRS)
        logger.info(f"Reading local file: {path}")
        if not path.is_file():
            return f"Error: File '{filepath}' does not exist."
        return path.read_text(encoding="utf-8")

    def write_file(self, filepath: str, content: str) -> str:
        """
        Writes/overwrites a text file in the ./output folder. Needs human approval.
        """
        path = self._resolve(filepath, WRITE_DIRS)
        logger.info(f"Writing content to local file: {path}")
        os.makedirs(path.parent, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return f"Successfully wrote {len(content)} characters to '{filepath}'."
