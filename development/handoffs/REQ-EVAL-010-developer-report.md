# REQ-EVAL-010 Agent Eval 包内收拢

分支 feature/REQ-EVAL-010，Commit SHA 82afc43e5b018b547bd17d269e104de457f92eb3。

## 实现与文件
agent_eval/ 新增 api、reference、judge、memory 模块与 cases/ 基准快照，移动专属测试，更新命令行、适配器和 README。scripts/eval_cases/ 五个旧入口改为引用新包内的共用函数。旧数据路径保留。无数据库变更，服务边界不变。

## 验证
python -m pytest -q agent_eval 通过 17 项，联合 REQ-EVAL-009 报告列出的 15 个回归模块共 276 项通过。使用 -p no:cacheprovider 和独立 --basetemp 避免本机默认临时目录权限问题。旧 Memory 入口 --help 正常。仅复制包及历史输入至临时目录，python -I 重放 Answer 2 题和 Memory 45 例，与迁移前报告 cases 逐项一致。

## 风险与后续
未再调用真实在线模型。在线 --judge 仍依赖项目模型客户端。在线采集仍需本地服务、只读库与父目录 .env。包内 v1 用例为固定快照，后续用例在包内维护。旧命令仍需新包提供共用函数。

## 追加交付 9006e166127dcc94437bdc1fb515234fb3fa2cfe

按用户最新指令移除旧脚本，取代上文的入口兼容方案。删除旧 Answer、Memory、L4、LongMemEval、30 题及两组历史测试结果目录内的评测代码，保留报告和非重复数据。旧入口专属测试随实现退出，仍适用的 API、基准和裁判回归迁入 agent_eval。基准追问在前置上下文失败时跳过并记录原因。无数据库变更。

python -m pytest -q agent_eval 通过 57 项，联合 test_memory_l4 及 009 报告中的 11 个非旧版评测业务测试模块共 234 项通过。2 个 Answer 和 45 个 Memory 历史样本重放逐项一致，未重新调用在线模型。git grep 检查受跟踪的 Python、Shell、PowerShell 和 YAML 无旧入口引用。历史报告中命令仅供追溯。需复现已移除的旧流程可查阅 922d6a7。
