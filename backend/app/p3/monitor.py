"""Poll accepted remote jobs only; never create or retry a paid submission."""
import asyncio
from .repository import connect
from .service import GenerationTaskService
from .connection import credential_id
from .ningke import credential
from ..p2.repository import json_load


async def monitor_tasks():
    service = GenerationTaskService()
    while True:
        await asyncio.sleep(5)
        if not credential():
            continue
        with connect() as db:
            rows = db.execute("SELECT * FROM generation_tasks WHERE mode='real' AND status IN ('submitted','running') AND provider_job_id IS NOT NULL ORDER BY updated_at LIMIT 10").fetchall()
        for row in rows:
            if json_load(row['parameters_json'], {}).get('_credential_id') != credential_id():
                continue
            try:
                await service.refresh(row['project_id'], row['id'])
            except Exception:
                # No logging of raw provider payloads or signed URLs. A later poll recovers.
                continue
