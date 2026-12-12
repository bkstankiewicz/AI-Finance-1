FROM python:3.10-slim

WORKDIR /home/app

COPY services/market-data-service-v2/requirements.txt services/market-data-service-v2/requirements.txt
RUN pip install --no-cache-dir -r services/market-data-service-v2/requirements.txt

COPY shared shared
COPY services/market-data-service-v2/app services/market-data-service-v2/app

WORKDIR /home/app/services/market-data-service-v2/app

EXPOSE 8001

ENV LOG_DIR=/var/log/trading

CMD ["python", "main.py"]
