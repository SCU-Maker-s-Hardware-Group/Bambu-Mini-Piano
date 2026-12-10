"""控制台入口（把 keys.Console 单独暴露出来，便于 main.py 导入）。

历史原因：早期 Console 写在 piano.py 里，后来挪到 keys.py 统一管理
绘制细节。这里保留一个薄封装，避免外部脚本 import 路径到处变。
"""

from .keys import Console

__all__ = ["Console"]
