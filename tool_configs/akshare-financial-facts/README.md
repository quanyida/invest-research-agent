# AKShare 财务数据工具（本地研究）

只支持沪深 A 股合并报表三个字段。默认不接入，使用项目已有的 `SKILL_SERVICES_JSON` 显式注册。此处只能作为研究原型；上游数据授权、接口可用性及并发预算尚不构成商用承诺。

1. 在单独 Python 环境或目录安装本目录 requirements.txt 和项目已有的 FastAPI、uvicorn、jsonschema 依赖。
2. 在项目根目录执行 `python -m uvicorn service:app --app-dir tool_configs/akshare-financial-facts/scripts --host 127.0.0.1 --port 8778`。
3. 为 API 与 Agent 进程设置 `SKILL_SERVICES_JSON={"akshare":{"url":"http://127.0.0.1:8778","allow":["POST /v1/facts"]}}`；不要把 sidecar 公开到公网。

真实预检采用[宁德时代 2026 年第三季度报告](https://disc.static.szse.cn/disc/disk03/finalpage/2026-10-21/0b788700-eb1b-45d1-a7a9-c6e5646b386b.PDF#page=1)的期初至报告期末经营现金流净额，原表为千元，工具统一返回元。
