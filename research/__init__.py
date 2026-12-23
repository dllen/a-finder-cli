"""策略研究内核：纯函数，无 IO、无 Flask 依赖。

唯一有 IO 的模块是 research/loader.py（只负责把 SQLite 读成普通数据结构）。
其余模块全部可以脱离数据库单测。
"""
