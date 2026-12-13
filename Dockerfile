# The weekly job, with the MCP server inside the same container.
# Railway builds this file and starts it on the schedule in .railway/railway.ts.

# --- MCP server, at the commit that was reviewed ---
FROM node:24-trixie-slim AS mcp
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates
WORKDIR /srv/mcp-server-4
ARG MCP_COMMIT=203fa75354fe7bd253534ca4703d8c0998414a7b
RUN git init -q . \
 && git fetch -q --depth=1 https://github.com/saksham20189575/mcp-server-4 "$MCP_COMMIT" \
 && git checkout -q FETCH_HEAD
RUN npm ci && npm run build && npm prune --omit=dev && rm -rf .git

# --- Pulse ---
FROM python:3.15-slim-trixie
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY --from=mcp /usr/local/bin/node /usr/local/bin/node
COPY --from=mcp /srv/mcp-server-4 /srv/mcp-server-4
WORKDIR /srv/pulse
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Stop the build here if either half cannot start.
RUN node --version && node --check /srv/mcp-server-4/dist/index.js && python -m pulse --help > /dev/null

# The database, reviews, notes and logs are in /srv/pulse/data, where the volume is mounted.
CMD ["python", "-m", "pulse", "run"]
