FROM registry.access.redhat.com/ubi9/python-312

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .

EXPOSE 8080
# 1 seul processus (plusieurs threads) : les compteurs Prometheus restent cohérents
CMD ["gunicorn", "-b", "0.0.0.0:8080", "-w", "1", "--threads", "4", "app:app"]
