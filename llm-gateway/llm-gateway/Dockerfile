FROM python:3.12-slim

# 国内网络构建加速：默认使用清华 PyPI 镜像，可覆盖为官方源
#   docker build --build-arg PIP_INDEX_URL=https://pypi.org/simple .
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

WORKDIR /app

COPY pyproject.toml ./
COPY app ./app

RUN pip install --no-cache-dir --index-url ${PIP_INDEX_URL} .

ENV LLM_GATEWAY_MODELS_YAML=/app/gateway.example.yaml

COPY gateway.example.yaml ./

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
