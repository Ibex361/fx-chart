FROM python:3.7-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
ENV PORT=8080
# one worker on purpose: all requests share a single ForexConnect session and the alert watcher
CMD gunicorn -b 0.0.0.0:$PORT -w 1 --threads 4 --timeout 60 app:app
