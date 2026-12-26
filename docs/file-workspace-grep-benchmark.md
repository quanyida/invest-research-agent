# File Workspace grep 对照（REQ-AGENT-021）

**结论：默认保留 Python。** Linux x86_64、GNU grep 3.11，4 个样本 × 4 类查询（3 个命中、1 个未命中）× 40 轮，交替执行两种后端。测端到端 Workspace.grep，包括锁、元数据、定位映射及片段，不含文件下载或首次文档解析。640 次完整响应比较全部一致；四个手工定位锚点均命中。PPTX 指的是一份真实公开演示文稿，不是生成的单页样本。

| 文件 / 手工定位锚点 | 主要关键词命中数 | Python 热 P50/P95，ms | GNU 热 P50/P95，ms | 原生首次建索引+查询，ms | Python 侧峰值分配（Python / GNU），KiB |
|---|---:|---:|---:|---:|---:|
| [先惠技术 2022 年报](https://static.cninfo.com.cn/finalpage/2023-04-28/1216670440.PDF)，4.72 MB，PDF 231 页 | 1 | 4.450 / 9.027 | 4.853 / 10.068 | 52.240 | 2532.8 / 567.7 |
| [公开课程演示文稿](https://raw.githubusercontent.com/apache/poi/trunk/test-data/slideshow/ececapstonespring2012.pptx)，第 1 张幻灯片 | 2 | 0.389 / 1.016 | 2.029 / 5.829 | 3.615 | 29.5 / 526.7 |
| [美国人口普查局工作簿](https://www2.census.gov/programs-surveys/popest/tables/2020-2024/state/totals/NST-EST2024-POP.xlsx)，NST-EST2024-POP!A10:AJ10 | 1 | 0.437 / 0.928 | 1.964 / 5.297 | 4.524 | 42.1 / 531.4 |
| [OpenAI Python README](https://raw.githubusercontent.com/openai/openai-python/main/README.md)，首行标题 | 1 | 1.036 / 2.273 | 3.150 / 7.204 | 7.941 | 129.9 / 531.0 |

内存为预热后对首个关键词运行一次的 tracemalloc Python 分配峰值，**不含原生子进程 RSS**，不能据此断言系统总内存下降。原生索引及映射额外占用依次为 580,497、3,657、5,431、42,192 字节。以上是此语料与环境的实测，不代表所有文档。

## 复现

使用表中公开文件，按脚本指定的文件名放到同一目录。执行 python scripts/bench_file_workspace_grep.py <语料目录>。脚本输出原始文件 SHA-256、耗时、定位和每个样本的比较次数。默认生产模式不建索引；设置 FILE_WORKSPACE_GREP_BACKEND=system 才建。

## 验收边界

仓库两份 Agent Dockerfile 都显式安装 GNU grep，并在镜像构建步骤中执行版本断言。本次 Linux 开发环境没有 Docker/Podman，未实际构建镜像；Windows 的缺失/超时降级路径有单测，不等于已在本机运行 Git for Windows grep。真实 PDF 以公开字节进入工作区做解析、匹配和页码核对；现有测试同时覆盖官方公告 URL 接入、读取与生成引用，不能将测试传输模拟写成真实 AKTools 调用。

- Linux 全量回归（原生选项开启）：941 通过，3 跳过。
- 实际官方链接的云端直连下载返回 FILE_DOWNLOAD_FAILED；用独立下载的同一份正式年报作为传输夹具，验证了 download_file → grep → read_file → EvidenceCollector 在 PDF 第 231 页的金额 18,216,907.71 元及页级引用。未将该测项计作云端直连下载或实时 AKTools 通过。
