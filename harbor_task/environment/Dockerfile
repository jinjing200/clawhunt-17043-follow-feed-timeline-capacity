FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LC_ALL=C.UTF-8 \
    LANG=C.UTF-8

WORKDIR /app

# 纯标准库任务：构建期与运行期都不装包、不联网。
COPY app/ /app/

# 自检：解释器可用，起始工程（legacy，故意又慢又错）能在可见 dev 数据上跑完。
RUN python3 --version \
 && python3 -m feed.cli run --input /app/data/dev --out /tmp/smoke_legacy \
 && ls /tmp/smoke_legacy/timelines | head -3 \
 && rm -rf /tmp/smoke_legacy
