# AKShare 股票接口真实调用验收

- 官方固定版本：`1.21.1`；提交 `ab8af016925ab9aa0b02f366ac706e775cfa61b2`。
- 目录：10 个文件，392 个接口；392/392 有真实验收进程记录，共 394 次执行记录。未运行不计作真实通过。
- 非空且通过 Envelope、实际接口、缓存绕过与分页结构校验：284/392（72.4%）。
- 通过通用 Envelope 的接口：291（包含空结果）。
- 实际类型对照：match 291。
- 文档字段对照：dynamic 12，empty_without_schema 4，match 268，mismatch 7。
- 类型和明确字段均匹配：268；有类型或字段契约警告：7。动态字段、未声明类型和无列空结果不推断匹配。
- 每个不匹配项的已声明字段数、命中数和缺失数见脱敏证据。这些是结构变化提示，不代表财务数字错误。
- 首轮结果（保留原始状态）：非空响应 284，空结果 7，失败 69，受阻 0，超时 32，未运行 0。
- UTC 开始时间范围：2026-12-29T09:36:33.149587+00:00 至 2026-12-29T09:48:48.447650+00:00。
- 执行阶段：`initial` 392，`rerun_1` 2。
- 使用 AKShare 固定源码和项目实际 DataService，官方示例或源码默认参数，绕过缓存，仅验证一行预览。 空返回、上游异常、环境受阻和绝对超时分别统计，不冒充成功。
- 本报告只记录接口名、状态、类型、行列数量、耗时、错误分类。 [逐接口证据](live-interface-contract-results.jsonl) 不包含真实响应、查询参数、账户资料或密钥。
- [本地覆盖台账](akshare-stock-api-inventory.md) 的 392 个独立离线合约用例用于签名和路由核验；离线通过不计入真实通过率。

## 按官方文档汇总

| 官方文档 | 接口数 | 非空响应 | 空结果 | 失败 | 受阻 | 超时 | 未运行 |
|---|---:|---:|---:|---:|---:|---:|---:|
| stock.md | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| stock_board.md | 46 | 26 | 0 | 17 | 0 | 3 | 0 |
| stock_finance.md | 49 | 45 | 0 | 3 | 0 | 1 | 0 |
| stock_flow.md | 64 | 50 | 0 | 12 | 0 | 2 | 0 |
| stock_holder.md | 36 | 22 | 0 | 1 | 0 | 13 | 0 |
| stock_issue.md | 43 | 42 | 0 | 0 | 0 | 1 | 0 |
| stock_other.md | 15 | 12 | 0 | 0 | 0 | 3 | 0 |
| stock_quote.md | 81 | 35 | 5 | 34 | 0 | 7 | 0 |
| stock_research.md | 38 | 32 | 2 | 2 | 0 | 2 | 0 |
| stock_valuation.md | 20 | 20 | 0 | 0 | 0 | 0 | 0 |
| **汇总** | **392** | **284** | **7** | **69** | **0** | **32** | **0** |

## 失败与受阻分类

| 结果 | 错误代码 | 异常类型 | 数量 |
|---|---|---|---:|
| 失败 | `UPSTREAM_FAILURE` | `Push2RateLimitError` | 49 |
| 超时 | `PROCESS_TIMEOUT` | `—` | 32 |
| 失败 | `UPSTREAM_FAILURE` | `NetworkError` | 4 |
| 失败 | `UPSTREAM_FAILURE` | `APIError` | 4 |
| 失败 | `UPSTREAM_FAILURE` | `JSONDecodeError` | 3 |
| 失败 | `UPSTREAM_FAILURE` | `AttributeError` | 3 |
| 失败 | `UPSTREAM_FAILURE` | `KeyError` | 2 |
| 失败 | `UPSTREAM_FAILURE` | `ValueError` | 2 |
| 失败 | `UPSTREAM_FAILURE` | `SSLError` | 2 |

上游限流、不返回数据和本机权限需要分别处理。不能由一个异常类型推定 HTTP 状态，也不能用重试抹去先前失败；重跑只改变该接口汇总的最终状态，所有执行记录保留。

## 复现

```powershell
python scripts/run_live_inventory.py --source <解压后的固定官方源码> --workers 3 --timeout 22 --report <结果JSONL>
python scripts/summarize_live_inventory.py --results <结果JSONL> --report <新报告.md> --evidence <新脱敏记录.jsonl>
```

续跑加 `--resume`；只对本机环境受阻的接口再次验收时，使用独立结果文件及 `--retry-blocked-from`，不反复请求明确限流的接口。最终报告可用多个 `--results` 合并，原始冷启动阶段可用 `--legacy-results` 证实未覆盖原结果。
静态元数据改善而可调用映射、源码、案例不变时，用 `--equivalent-catalog` 传入此前目录；工具拒绝混用不同固定提交、接口集或案例。列数量与字段重合度以各次执行记录的目录哈希为准。

已参与真实运行的目录 SHA-256：

- `9ba57b5195c28ae8b805739119c3aadc91b853ecf7994d173655361c188e89cc`
- `b97c65a83b5cb6719fc1c5bcf4caa5a566f9989b8e98356ab1572ae0f91ed60b`
