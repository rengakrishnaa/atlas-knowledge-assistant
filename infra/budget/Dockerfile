FROM python:3.12-slim
WORKDIR /app
COPY guard.py .
USER 65534
CMD ["python", "-u", "guard.py"]
