FROM python:3.10-slim

RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1000 user

WORKDIR /ruka
COPY --chown=user:user . .

RUN pip install --no-cache-dir -r requirements.txt

USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH PORT=7860
EXPOSE 7860

CMD ["python3", "server.py"]