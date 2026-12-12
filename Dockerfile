FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY medgraph_agent ./medgraph_agent
COPY src ./src
RUN python -m pip install --no-cache-dir --index-url https://mirrors.aliyun.com/pypi/simple/ .
COPY benchmarks ./benchmarks
EXPOSE 8000
CMD ["medgraph", "serve", "--host", "0.0.0.0", "--port", "8000"]
