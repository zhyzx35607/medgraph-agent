FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir fastapi httpx jsonschema uvicorn -i https://mirrors.aliyun.com/pypi/simple/
ENV PYTHONPATH=/app
COPY medgraph_agent ./medgraph_agent
COPY benchmarks ./benchmarks
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "medgraph_agent.web.app:app", "--host", "0.0.0.0", "--port", "8000"]
