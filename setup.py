from pathlib import Path

from setuptools import find_packages, setup

README = Path(__file__).with_name("README.md")

setup(
    name="tg-tool",
    version="0.1.0",
    description="Safe Telegram intake bot and read-only personal account tool",
    long_description=README.read_text(encoding="utf-8") if README.is_file() else "",
    long_description_content_type="text/markdown",
    author="Anton Lozhkin",
    license="MIT",
    url="https://github.com/cookiespooky/tg-tool",
    classifiers=[
        "License :: OSI Approved :: MIT License",
        "Programming Language :: Python :: 3",
        "Operating System :: OS Independent",
    ],
    packages=find_packages(include=["tg_tool", "tg_tool.*"]),
    package_data={"tg_tool.bot": ["strings.json"],
                  "tg_tool": ["page/*.html", "page/*.css", "page/*.js", "page/vendor/*"]},
    include_package_data=True,
    python_requires=">=3.10",
    # The intake bot and its client use the standard library only; a server needs nothing else.
    install_requires=[],
    extras_require={
        "account": ["telethon>=1.36,<2"],
        "proxy": ["telethon>=1.36,<2", "python-socks[asyncio]"],
    },
    entry_points={"console_scripts": ["tg-tool=tg_tool.__main__:main"]},
)
