FROM python:3.13-slim
WORKDIR /app
COPY investigator/requirements.txt investigator/
RUN pip install --no-cache-dir -r investigator/requirements.txt
COPY investigator/*.py investigator/
COPY orchestrator/*.py orchestrator/
COPY decision-reviewer/reviewer.py decision-reviewer/
COPY llm-judge/judge.py llm-judge/
WORKDIR /app/investigator
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SHIELD_WORKER_HEARTBEAT=/tmp/shield-worker-heartbeat
CMD ["python", "agent.py", "--database", "/data/enterprise-shield.sqlite3", "--provider", "groq", "worker"]
