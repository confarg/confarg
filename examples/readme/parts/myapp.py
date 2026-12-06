from dataclasses import dataclass, field
from pprint import pprint

from db import DBConfig

import confarg


@dataclass
class Server:
    name: str
    host: str
    url: str


@dataclass
class Config:
    deploy_env: str
    db: DBConfig
    servers: list[Server] = field(default_factory=list)


def main() -> None:
    pprint(confarg.load(Config, env_prefix="MYAPP_"))


if __name__ == "__main__":
    main()
