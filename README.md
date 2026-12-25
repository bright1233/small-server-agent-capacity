# small-server-agent-capacity

**研究问题**：一台 2C4G 小服务器跑 Agent 应用栈（FastAPI + SSE 流式输出），到底能扛多少并发？瓶颈在 CPU、内存，还是写法？

学生机、轻量云服务器普遍是 2C4G。Agent 应用的特点是单请求长连接流式输出、大部分时间在等模型——这种负载对小服务器其实友好还是致命，压测了才知道。

## 方法

- 服务（`server.py`）：FastAPI 模拟 Agent 请求链路——每请求流式输出 20 个 token、token 间隔 50ms（mock 模型生成），每 token 附带一小段 CPU 计算（200 轮 SHA256，模拟分词/上下文组装/JSON 处理）和会话状态写入（内存 dict）。
- 三种写法同负载对照：
  - `async`：`async def` + `asyncio.sleep`（正确异步）
  - `sync`：普通 `def` + `time.sleep`（Starlette 线程池）
  - `blocking`：`async def` + `time.sleep`（反模式：阻塞事件循环）
- 2C 约束：服务进程用 `taskset -c 0,1` 绑 2 个 CPU 核。4G 内存未做硬限制（实验环境无 cgroup 权限），改为实测峰值 RSS 与 4G 对比。
- 压测（`bench.py` / `run_all.py`）：并发 1/5/10/20/50，每档请求数 = 并发 × 2，测吞吐、首 token 延迟（TTFT）P50/P95、总时长 P50/P95、错误数、服务 RSS。async 另测 1 worker vs 2 workers。

```bash
pip install -r requirements.txt
python run_all.py   # 约 5 分钟，blocking 高并发档最慢
```

## 结果

1 worker，2 CPU：

| 写法 | 并发 | 吞吐 req/s | TTFT P50 | TTFT P95 | 总时长 P95 | 错误 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| async | 1 | 0.94 | 138ms | 138ms | 1104ms | 0 |
| async | 5 | 4.53 | 77ms | 142ms | 1129ms | 0 |
| async | 10 | 8.81 | 80ms | 166ms | 1161ms | 0 |
| async | 20 | 14.34 | 124ms | 228ms | 1421ms | 0 |
| async | 50 | 27.30 | 157ms | 981ms | 2310ms | 0 |
| sync（线程池） | 10 | 6.52 | 170ms | 264ms | 1589ms | 0 |
| sync（线程池） | 20 | 13.23 | 267ms | 278ms | 1526ms | 0 |
| sync（线程池） | 50 | 30.72 | 146ms | 476ms | 1636ms | 0 |
| blocking（反模式） | 5 | 0.98 | 4081ms | 4141ms | 5098ms | 0 |
| blocking（反模式） | 10 | 0.64 | 11074ms | 17401ms | 19305ms | 0 |
| blocking（反模式） | 20 | 0.51 | 36990ms | 37795ms | 39700ms | 0 |
| blocking（反模式） | 50 | 0.26 | 30962ms | 58189ms | 60091ms | **68/100** |

async，2 workers vs 1 worker：

| 并发 | 1 worker 吞吐 | 2 workers 吞吐 | 1w TTFT P95 | 2w TTFT P95 | 1w 总时长 P95 | 2w 总时长 P95 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | 8.81 | 9.24 | 166ms | 116ms | 1161ms | 1089ms |
| 20 | 14.34 | 18.33 | 228ms | 85ms | 1421ms | 1062ms |
| 50 | 27.30 | 41.17 | 981ms | 239ms | 2310ms | 1205ms |

内存：1 worker 空闲 RSS 44MB，50 并发峰值 48MB；2 workers 空闲 126MB，峰值 131MB。距 4G 上限差两个数量级。

## 结论

1. **2C4G 扛 50 并发流式 Agent 请求没问题，前提是写法对**。async 1 worker 50 并发吞吐 27 req/s、零错误；瓶颈先出现在 TTFT P95（981ms）——CPU 饱和后排队，而不是内存或连接数。
2. **内存根本不是瓶颈**：峰值 RSS 不到 50MB（1 worker）。4G 的真正压力来自同机部署的数据库、向量库、embedding 模型等组件，不是 Agent 服务本身。选型纠结内存不如纠结同机组件清单。
3. **一个 blocking 调用毁掉整台机器**：`async def` 里混入同步阻塞，并发 5 时 TTFT 就从 77ms 涨到 4 秒，并发 50 时 68% 请求超时。容量问题十有八九是写法问题，不是规格问题——加钱升配救不了阻塞事件循环。
4. **sync 线程池不差**：50 并发吞吐甚至略高于 async（30.7 vs 27.3，线程池把 CPU 计算摊到多核），但 TTFT P50 更高。纯等模型 IO 的负载 async 更稳；带 CPU 计算时线程池/多进程能吃满 2 核。
5. **2 workers 收益明确**：50 并发吞吐 +51%（27→41 req/s），TTFT P95 从 981ms 降到 239ms，代价是多 ~85MB 内存。2C 机器开 2 workers 是免费午餐。
6. 实用配置：2C4G 上 `uvicorn --workers 2` + 全 async 链路（模型调用、DB、Redis 都用异步客户端），个人项目/小团队内部工具的并发量级（≤50）完全够用；先监控 TTFT P95，它比 CPU 使用率更早报警。

## 局限

- 2C 为 taskset 绑核模拟，宿主机单核性能与真实轻量云服务器不同，绝对数值需在目标机器复验；4G 未硬限制，仅测 RSS（结论是内存远未触顶，硬限制不影响结论方向）。
- mock 模型延迟固定 50ms/token、每请求 20 token，真实模型 TTFT 和生成速度波动大得多；未测真实 LLM API 的连接池、限流与重试放大效应。
- CPU 计算为合成负载（哈希链），真实链路的上下文组装、向量检索 CPU 占比不同。
- 压测客户端与服务同机，客户端 CPU 与服务抢资源（已绑核隔离服务侧，客户端未绑），高并发档数值偏保守。
- 未测长会话状态膨胀、WebSocket、HTTPS/TLS 开销与反向代理（Nginx）层。

## License

MIT
