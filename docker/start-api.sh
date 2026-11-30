#!/bin/sh
set -eu

# An empty AWS_PROFILE makes botocore look for a profile named "".
if [ -z "${AWS_PROFILE:-}" ]; then
    unset AWS_PROFILE
fi

alembic upgrade head
exec uvicorn my_agent.api:app --host 0.0.0.0 --port 8000
