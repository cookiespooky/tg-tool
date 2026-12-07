from setuptools import find_packages, setup

setup(
    name="tg-tool",
    version="0.1.0",
    description="Safe Telegram intake bot and read-only personal account tool",
    packages=find_packages(),
    python_requires=">=3.10",
    install_requires=["telethon>=1.36,<2"],
    entry_points={"console_scripts": ["tg-tool=tg_tool.__main__:main"]},
)
