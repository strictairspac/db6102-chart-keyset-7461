import os

DATABASE_URL = os.environ["DATABASE_URL"]
REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")
JWT_SECRET = os.environ["JWT_SECRET"]
DEMO_PASSWORD = os.environ["DEMO_PASSWORD"]
SEED_DEMO = os.environ.get("SEED_DEMO", "true").lower() == "true"
# 可选的只读备库。未配置时读取路由仍完整工作在路由/版本层，
# 数据连接回落到主库（验收用单 SQLite/MySQL 即此模式）。
READ_REPLICA_URL = (
    os.environ.get("READ_REPLICA_URL")
    or os.environ.get("REPLICA_DATABASE_URL")
    or os.environ.get("DATABASE_READ_REPLICA_URL")
)
