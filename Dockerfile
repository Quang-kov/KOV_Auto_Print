FROM python:3.11-slim

WORKDIR /app
COPY requirements-cloud.txt .
RUN pip install --no-cache-dir -r requirements-cloud.txt

COPY printer_support ./printer_support
COPY deploy/ubuntu/run_ubuntu_broker.py ./deploy/ubuntu/run_ubuntu_broker.py

ENV KOV_MULTI_CLIENT=1
ENV KOV_DATA_DIR=/tmp/kov-autoprint-data
ENV PORT=8790

EXPOSE 8790
CMD ["python", "deploy/ubuntu/run_ubuntu_broker.py"]
