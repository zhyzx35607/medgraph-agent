FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY medgraph_agent ./medgraph_agent
COPY benchmarks ./benchmarks
RUN pip install --no-cache-dir .
EXPOSE 8000
CMD ["medgraph", "serve", "--host", "0.0.0.0", "--port", "8000"]
