"""Probe: does the arq worker task block the event loop?"""

import asyncio
import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace")

from arq.worker import Worker  # noqa: E402

from backend.app.tasks.worker import WorkerSettings  # noqa: E402


async def main():
    worker = Worker(
        functions=list(WorkerSettings.functions),
        cron_jobs=list(WorkerSettings.cron_jobs),
        redis_settings=WorkerSettings.redis_settings,
        keep_result=WorkerSettings.keep_result,
        keep_result_forever=WorkerSettings.keep_result_forever,
        on_startup=WorkerSettings.on_startup,
        on_shutdown=WorkerSettings.on_shutdown,
    )
    task = asyncio.create_task(worker.async_run())
    print("task created", flush=True)

    for i in range(6):
        t0 = time.time()
        await asyncio.sleep(0.5)
        print(f"heartbeat {i}: loop advanced in {time.time() - t0:.3f}s", flush=True)

    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        print("cancelled", flush=True)


asyncio.run(main())
