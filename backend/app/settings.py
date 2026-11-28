"""Backend configuration only. Never exposed through the customer API."""
import os
from pathlib import Path


def load_server_config():
    from dotenv import load_dotenv
    path = Path(os.environ.get('FRAMEFORGE_CONFIG_FILE', str(Path(__file__).resolve().parents[2] / '.env')))
    load_dotenv(path, override=False, interpolate=False)
    # An explicitly empty environment value disables the model, including QA.
    if 'FRAMEFORGE_MINIMAX_API_KEY' not in os.environ:
        from .secret_store import read_minimax_key
        key = read_minimax_key()
        if key:
            os.environ['FRAMEFORGE_MINIMAX_API_KEY'] = key
