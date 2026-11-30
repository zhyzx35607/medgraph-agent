FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir fastapi httpx jsonschema uvicorn
ENV PYTHONPATH=/app
COPY medgraph_agent ./medgraph_agent
COPY benchmarks ./benchmarks
RUN printf '%s\n' '#!/usr/local/bin/python' 'from medgraph_agent.cli import main' 'raise SystemExit(main())' > /usr/local/bin/medgraph \
    && chmod +x /usr/local/bin/medgraph
EXPOSE 8000
CMD ["medgraph", "serve", "--host", "0.0.0.0", "--port", "8000"]
