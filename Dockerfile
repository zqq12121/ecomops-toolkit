# 靶场镜像（工具箱本身建议本机运行，Selenium 需要本机 Chrome）
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY mock_site ./mock_site
EXPOSE 8000
CMD ["uvicorn", "mock_site.app:app", "--host", "0.0.0.0", "--port", "8000"]
