FROM python:3.11-slim

WORKDIR /app

# Install dependensi backend MathAI (tanpa ChromaDB, murni OpenSearch + Ollama)
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
RUN pip install --no-cache-dir --timeout 120 --retries 10 redis==5.0.8 rq==1.16.2

COPY app ./app
COPY backend ./backend
RUN mkdir -p /app/data

ENV PYTHONPATH=/app:/app/backend \
    DATABASE_URL=sqlite:////app/data/smartai.db \
    OLLAMA_BASE_URL=http://ollama:11434 \
    OPENSEARCH_BASE_URL=http://opensearch:9200 \
    KNOWLEDGE_BASE_PATH=/app/backend/knowledge_base

EXPOSE 8000

CMD ["uvicorn", "api.index:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000"]
