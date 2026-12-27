FROM mcr.microsoft.com/playwright/python:v1.56.0-noble
LABEL io.hass.name="NOEL – bufor (tylko odczyt)" \
      io.hass.description="Read-only NOEL monitor" \
      io.hass.type="addon" \
      io.hass.version="0.1.0"
RUN pip install --no-cache-dir playwright==1.56.0 paho-mqtt==2.1.0
WORKDIR /app
COPY bridge.py /app/bridge.py
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/bridge.py"]
