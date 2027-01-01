#!/usr/bin/env bash
set -o errexit

# Install pinned runtime dependencies only.
# Do NOT run database migrations during the build phase; follow the controlled
# migration procedure in backend/README.md (Render Pre-Deploy Command or manual
# release step before promoting a new build).
pip install -r requirements.txt
