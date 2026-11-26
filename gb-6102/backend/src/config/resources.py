from redis import Redis
from sqlalchemy import create_engine

from .settings import DATABASE_URL, READ_REPLICA_URL, REDIS_URL

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
# 没有显式配置备库时，replica_engine 指向主引擎；路由层仍按版本水位决定
# 响应里声明的来源，配置真实备库后即把读连接切到独立引擎。
replica_engine = create_engine(READ_REPLICA_URL, pool_pre_ping=True) if READ_REPLICA_URL else engine
cache = Redis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=3)
