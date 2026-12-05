"""在 PyCharm 里右键运行这个文件，用来确认解释器和依赖是否正确。"""
import sys
from importlib.metadata import version


def main() -> int:
    print("Python 版本 :", sys.version.split()[0])
    print("当前解释器 :", sys.executable)
    print("项目根目录 :", __file__)

    try:
        import flask  # noqa: F401
        import requests  # noqa: F401
    except Exception as exc:
        print()
        print("依赖检查失败：", exc)
        print("说明当前解释器不是项目 .venv，或者 .venv 里没装 Flask。")
        print(r"请选择：radar-backend\.venv\Scripts\python.exe")
        return 1

    print("Flask      :", version("flask"))
    print("requests   :", version("requests"))
    if ".venv" in sys.executable.lower():
        print()
        print("OK：当前使用的是项目 .venv。")
    else:
        print()
        print("警告：当前不是项目 .venv，虽然能运行，但建议切换到 .venv。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
