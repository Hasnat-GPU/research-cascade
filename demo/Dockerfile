FROM python:3.12-slim
WORKDIR /repo
COPY requirements.txt /tmp/research-requirements.txt
RUN pip install --no-cache-dir -r /tmp/research-requirements.txt
ENV PYTHONDONTWRITEBYTECODE=1
CMD ["python", "-m", "demo.record"]
