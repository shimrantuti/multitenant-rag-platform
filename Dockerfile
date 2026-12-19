FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

# Install CPU-only PyTorch 2.15.0 (already CACHED - 0 seconds!)
RUN pip install --no-cache-dir torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu \
    && grep -v "^torch==" requirements.txt > /tmp/req.txt \
    && pip install --no-cache-dir -r /tmp/req.txt

# Single-line Python decoder to cleanly install remaining packages (handles UTF-16/BOM from Windows)
RUN python -c "raw=open('requirements.txt','rb').read(); txt=raw.decode('utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig', errors='ignore'); lines=[l.strip() for l in txt.splitlines() if l.strip() and not l.strip().startswith('#') and not l.strip().lower().startswith('torch==')]; open('/tmp/clean_req.txt','w',encoding='utf-8').write('\n'.join(lines)+'\n'); print(f'Installing {len(lines)} packages...')" \
    && pip install --no-cache-dir -r /tmp/clean_req.txt

COPY . .

EXPOSE 8000

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
