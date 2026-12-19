# 红中麻将 DQN 训练镜像（CPU）
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# 依赖（torch CPU 走官方源）
COPY requirements.txt .
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch \
 && pip install -r requirements.txt

# 代码
COPY . /app

# 默认训练（可被 command 覆盖为推理：python infer_server.py ...）
# 模型按 schema 分子目录保存到 /app/models/v2，与推理服务加载路径对齐。
ENTRYPOINT ["python"]
CMD ["train_dqn.py", "--algo", "nfsp", "--episodes", "100000", "--save_dir", "/app/models/v2", "--log_dir", "/app/logs/v2"]
