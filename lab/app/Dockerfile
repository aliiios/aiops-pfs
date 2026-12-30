FROM python:3.12.16-slim-trixie

WORKDIR /app
COPY app.py fault.py ./

USER 65534:65534

EXPOSE 8080

CMD ["python", "-u", "app.py"]

