"""python -m mrc.api: serve the API (and the built frontend, if frontend/dist exists) on http://127.0.0.1:8000."""

import uvicorn

if __name__ == "__main__":
    uvicorn.run("mrc.api.app:app", host="127.0.0.1", port=8000)
