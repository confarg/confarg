from dataclasses import dataclass


@dataclass
class DBConfig:
    pass


@dataclass
class DBServerConfig(DBConfig):
    host: str
    port: int
    name: str
    url: str
