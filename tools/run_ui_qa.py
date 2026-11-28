"""Disposable QA server: never opens or changes the user's workspace database."""
import os
import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='frameforge-ui-qa-') as directory:
        os.environ['FRAMEFORGE_DATA'] = directory
        os.environ['FRAMEFORGE_ENABLE_EXTERNAL_MODELS'] = 'false'
        os.environ['FRAMEFORGE_ALLOW_PAID_EXTERNAL_CALLS'] = 'false'
        # Empty values override any project .env. QA must never inherit a
        # production credential or load an operator configuration file.
        os.environ['FRAMEFORGE_MINIMAX_API_KEY'] = ''
        os.environ['FRAMEFORGE_LLM_API_KEY'] = ''
        os.environ['FRAMEFORGE_LLM_MODE'] = 'mock'
        os.environ['FRAMEFORGE_CONFIG_FILE'] = str(Path(directory) / 'absent.env')
        import uvicorn
        uvicorn.run('backend.app.main:app', host='127.0.0.1', port=8766, log_level='warning')
