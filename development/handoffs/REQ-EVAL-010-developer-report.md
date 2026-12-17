# REQ-EVAL-010 Agent Eval 包内收拢

分支 feature/REQ-EVAL-010，Commit SHA 82afc43e5b018b547bd17d269e104de457f92eb3。

## 实现与文件
agent_eval/ 新增 api、reference、judge、memory 模块与 cases/ 基准快照，移动专属测试，更新命令行、适配器和 README。scripts/eval_cases/ 五个旧入口改为引用新包内的共用函数。旧数据路径保留。无数据库变更，服务边界不变。

## 验证
python -m pytest -q agent_eval 通过 17 项，联合 REQ-EVAL-009 报告列出的 15 个回归模块共 276 项通过。使用 -p no:cacheprovider 和独立 --basetemp 避免本机默认临时目录权限问题。旧 Memory 入口 --help 正常。仅复制包及历史输入至临时目录，python -I 重放 Answer 2 题和 Memory 45 例，与迁移前报告 cases 逐项一致。

## 风险与后续
未再调用真实在线模型。在线 --judge 仍依赖项目模型客户端。在线采集仍需本地服务、只读库与父目录 .env。包内 v1 用例为固定快照，后续用例在包内维护。旧命令仍需新包提供共用函数。
