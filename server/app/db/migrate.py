"""单独执行迁移。应用重启与镜像回退均不修改数据库结构。"""

import asyncio

from alembic import command
from alembic.config import Config

from app.core.config import ROOT
from app.db.checkpoints import _open_pool


async def setup_memory():
    async with _open_pool(migrate=True):
        pass


def main():
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    asyncio.run(setup_memory())


if __name__ == "__main__":
    main()
