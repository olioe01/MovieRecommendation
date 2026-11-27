# Filmajánló weboldal (pl. Hugging Face Spaces, Docker SDK). Bejelentkezés kötelező (AUTH_REQUIRED=1).
# Titkos környezeti változók (a tárhely beállításaiban): DATABASE_URL, TMDB_READ_TOKEN,
# BREVO_API_KEY, MAIL_FROM, opcionálisan PROFILE_CLAIMS („profilnév:email”).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/app/.cache/huggingface AUTH_REQUIRED=1 DATA_DIR=/app/data

RUN useradd -m -u 1000 user
WORKDIR /app

COPY requirements.txt .
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu && pip install -r requirements.txt
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2', device='cpu')"

COPY . .
RUN mkdir -p /app/data && chown -R user:user /app
USER user

EXPOSE 7860
CMD ["python", "-m", "streamlit", "run", "app.py", "--server.port=7860", "--server.address=0.0.0.0", \
     "--server.headless=true"]
