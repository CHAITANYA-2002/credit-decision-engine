"""Development entry point.

    python run.py           # http://localhost:7860

Production uses gunicorn (see Dockerfile):
    gunicorn -w 2 -b 0.0.0.0:7860 'app:create_app()'
"""

from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=7860, debug=False)
