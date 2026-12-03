"""python -m mrc.api: serve the API (and the built frontend, if frontend/dist exists), by default on http://127.0.0.1:8000.

MRC_HOST and MRC_PORT override the address; a container needs MRC_HOST=0.0.0.0. The app has no login, so keep the default
on a normal machine.
"""

import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run("mrc.api.app:app", host=os.environ.get("MRC_HOST", "127.0.0.1"), port=int(os.environ.get("MRC_PORT", "8000")))
