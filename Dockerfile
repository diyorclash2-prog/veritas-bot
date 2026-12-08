FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-uzb tesseract-ocr-uzb-cyrl tesseract-ocr-eng tesseract-ocr-rus fonts-dejavu-core libglib2.0-0 && rm -rf /var/lib/apt/lists/*
COPY kitobskan_requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY kitobskan_bot.py bot.py
COPY kitobskan_scanner.py scanner.py
COPY kitobskan_scenes.py scenes.py
COPY kitobskan_booklayout.py booklayout.py
COPY kitobskan_ocr_quality.py ocr_quality.py
ENV DATA_DIR=/data TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata
CMD ["sh", "-c", "if [ -z \"$BOT_TOKEN\" ]; then echo 'Waiting for BOT_TOKEN'; exec sleep infinity; fi; exec python -u bot.py"]
