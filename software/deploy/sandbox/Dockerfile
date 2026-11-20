# Image for lyrad's `run` tool and `execute` jobs. Built by the lyra user's rootless Docker:
#   docker build -t lyra-sandbox:latest software/deploy/sandbox
# CPU only: ROCm no longer supports the MI25, so no GPU frameworks here.
FROM python:3.12-slim

RUN pip install --no-cache-dir \
        numpy pandas pyarrow scipy scikit-learn matplotlib sympy statsmodels \
    && pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu

WORKDIR /work
CMD ["python", "main.py"]
