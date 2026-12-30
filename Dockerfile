FROM python:3.15-slim
WORKDIR /app
# Older names of time zones, such as Asia/Calcutta and US/Eastern, which browsers and calendars still use.
RUN apt-get update && apt-get install -y --no-install-recommends tzdata-legacy && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN pip install --no-cache-dir --no-deps --require-hashes --only-binary :all: -r requirements.txt
COPY LICENSE UNICODE-LICENSE.txt alerts.py app.py artfeeds.py auth.py backup.py caldav.py ics.py maps.py net.py push.py tv.py typed.py webcal.py zones.py index.html leave.mjs tv.mjs qr.mjs sw.js themes.json ./
COPY fonts ./fonts
COPY art ./art
COPY icons ./icons
# A new volume takes over this owner, so the board can write without admin rights.
RUN mkdir data && chown 1000:1000 data
USER 1000:1000
HEALTHCHECK --start-period=10s CMD ["python", "-c", "import os, urllib.request as u; u.urlopen(f\"http://127.0.0.1:{os.environ.get('PORT') or 8020}/api/session\", timeout=5)"]
CMD ["python", "-u", "app.py"]
