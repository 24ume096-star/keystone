# Keystone: fully offline by default (no model calls, no network needed at runtime)
FROM python:3.12-slim
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir -e ".[api]"
ENV KEYSTONE_HOME=/app KEYSTONE_LLM_PROVIDER=none PYTHONUNBUFFERED=1
EXPOSE 8000 8765
CMD ["keystone", "api", "--host", "0.0.0.0", "--port", "8000"]
