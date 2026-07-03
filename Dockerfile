FROM python:3.11-slim

WORKDIR /home/app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Artifacts are committed, so this normally skips. It only retrains when the
# image is built from a tree without ml/artifacts (e.g. a fork that gitignored
# them).
RUN if [ ! -f ml/artifacts/model.joblib ]; then \
        python data/generate_data.py --n 20000 --seed 42 --out data/borrowers.csv && \
        python ml/train.py --data data/borrowers.csv --seed 42; \
    fi

# Hugging Face Spaces runs the container as a non-root user; /tmp is the
# reliably writable path for the SQLite file.
ENV DATABASE_PATH=/tmp/creditlens.db

EXPOSE 7860

CMD ["gunicorn", "-w", "2", "-b", "0.0.0.0:7860", "app:create_app()"]
