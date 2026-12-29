# AKShare 股票接口真实调用验收

- 官方固定版本：`1.21.1`；提交 `ab8af016925ab9aa0b02f366ac706e775cfa61b2`。
- 目录：10 个文件，392 个接口；392/392 有真实验收进程记录，共 420 次执行记录。未运行不计作真实通过。
- 非空且通过 Envelope、实际接口、缓存绕过与分页结构校验：278/392（70.9%）。
- 首轮结果（保留原始状态）：非空通过 264，空结果 7，失败 64，受阻 26，超时 31，未运行 0。
- UTC 开始时间范围：2026-12-29T09:00:52.670960+00:00 至 2026-12-29T09:17:46.798180+00:00。
- 执行阶段：`isolated_process` 96，`rerun_1` 26，`rerun_2` 2，`warm_process` 296。
- 首轮前段单独启动 Python；后段使用不超过 3 个复用进程、每接口 22 秒上限。首次 Windows 临时目录阻塞保留原样，只在后续单独复核，不纳入运行速度对比。
- 使用 AKShare 固定源码和项目实际 DataService，官方示例或源码默认参数，绕过缓存，仅验证一行预览。 空返回、上游异常、环境受阻和绝对超时分别统计，不冒充成功。
- 本报告只记录接口名、状态、类型、行列数量、耗时、错误分类。 [逐接口证据](live-interface-test-results.jsonl) 不包含真实响应、查询参数、账户资料或密钥。
- [本地覆盖台账](akshare-stock-api-inventory.md) 的 392 个独立离线合约用例用于签名和路由核验；离线通过不计入真实通过率。

## 按官方文档汇总

| 官方文档 | 接口数 | 非空通过 | 空结果 | 失败 | 受阻 | 超时 | 未运行 |
|---|---:|---:|---:|---:|---:|---:|---:|
| stock.md | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| stock_board.md | 46 | 29 | 0 | 15 | 0 | 2 | 0 |
| stock_finance.md | 49 | 43 | 0 | 6 | 0 | 0 | 0 |
| stock_flow.md | 64 | 50 | 0 | 12 | 0 | 2 | 0 |
| stock_holder.md | 36 | 22 | 0 | 1 | 0 | 13 | 0 |
| stock_issue.md | 43 | 41 | 0 | 1 | 0 | 1 | 0 |
| stock_other.md | 15 | 11 | 0 | 0 | 0 | 4 | 0 |
| stock_quote.md | 81 | 34 | 5 | 36 | 0 | 6 | 0 |
| stock_research.md | 38 | 28 | 2 | 3 | 0 | 5 | 0 |
| stock_valuation.md | 20 | 20 | 0 | 0 | 0 | 0 | 0 |
| **汇总** | **392** | **278** | **7** | **74** | **0** | **33** | **0** |

## 失败与受阻分类

| 结果 | 错误代码 | 异常类型 | 数量 |
|---|---|---|---:|
| 失败 | `UPSTREAM_FAILURE` | `Push2RateLimitError` | 49 |
| 超时 | `PROCESS_TIMEOUT` | `—` | 33 |
| 失败 | `UPSTREAM_FAILURE` | `SSLError` | 7 |
| 失败 | `UPSTREAM_FAILURE` | `NetworkError` | 4 |
| 失败 | `UPSTREAM_FAILURE` | `APIError` | 4 |
| 失败 | `UPSTREAM_FAILURE` | `JSONDecodeError` | 3 |
| 失败 | `UPSTREAM_FAILURE` | `AttributeError` | 3 |
| 失败 | `UPSTREAM_FAILURE` | `KeyError` | 2 |
| 失败 | `UPSTREAM_FAILURE` | `ValueError` | 2 |

上游限流、不返回数据和本机权限需要分别处理。不能由一个异常类型推定 HTTP 状态，也不能用重试抹去先前失败；重跑只改变该接口汇总的最终状态，所有执行记录保留。

## 复现

```powershell
python scripts/run_live_inventory.py --source <解压后的固定官方源码> --workers 3 --timeout 22 --report <结果JSONL>
python scripts/summarize_live_inventory.py --results <结果JSONL>
```

续跑加 `--resume`；只对本机环境受阻的接口再次验收时，使用独立结果文件及 `--retry-blocked-from`，不反复请求明确限流的接口。最终报告可用多个 `--results` 合并，原始冷启动阶段可用 `--legacy-results` 证实未覆盖原结果。
静态元数据改善而可调用映射、源码、案例不变时，用 `--equivalent-catalog` 传入此前目录；工具拒绝混用不同固定提交、接口集或案例。列数量与字段重合度以各次执行记录的目录哈希为准。

已参与真实运行的目录 SHA-256：

- `ecc3eb1f6e41fd0455c10799a781137b28af24ad3756625d0ce4e93dac43a8ee`
