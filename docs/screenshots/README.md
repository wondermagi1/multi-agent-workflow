# 前端效果图（对应作业三 §12 图 8–11）

四张截图从**同一个运行**的四个视图截取，数据由 `scripts/serve_demo.py` 真实跑出（演示模型，19 次模型调用，16107 tokens，六道门禁全过）。

## 怎么复现

```bash
# 1. 起服务并自动跑出一条走到 DEV 阶段的运行
python scripts/serve_demo.py
#    终端会打印 PORT 和一个 run 编号，以及 READY

# 2. 浏览器打开（把 <PORT> 换成终端里的端口）
http://127.0.0.1:<PORT>/#workflow
http://127.0.0.1:<PORT>/#discussion
http://127.0.0.1:<PORT>/#trace
http://127.0.0.1:<PORT>/#delivery
```

## 四张图

| 文件 | 视图 | hash | 对应文档 | 这张图证明什么 |
| --- | --- | --- | --- | --- |
| `fig8-workflow.png` | Workflow 总览 | `#workflow` | 图 8 | 六阶段 + 实现交付在同一张轨迹图上，各阶段状态与节点数可见；右侧同步显示用量与尝试 |
| `fig9-discussion.png` | 群体讨论 | `#discussion` | 图 9 | 四轮导航、四席并行提案、观点及其来源、异议与分流、**G1 六项检查逐条带证据**、立场矩阵 |
| `fig10-trace.png` | 运行记录与回放 | `#trace` | 图 10 | 74 条事件可按 流程/Agent/门禁/人工/实现 筛选；点开事件看 before/after 与「回放至此」 |
| `fig11-delivery.png` | 需求与交付 | `#delivery` | 图 11 | 需求规格与验收条件、编码/测试/评审产物、签收与交付验收记录、判定明细 |

## 关键验收点（看图时重点核对）

1. **图 9 右侧 G1 面板**：每项检查都有 `检查项编号 + 类型 + 通过/未通过 + 证据`。例如
   `G1.support 有效赞同达到 80% support=4/4=1.00 ≥ 0.8（conditional=0 absent=0 oppose=0）`。
   这说明**赞同率是真算出来的**，不是写死的绿灯。
2. **图 10 事件详情**：显示 `before` / `after` 两个快照片段，说明状态变化可追溯到具体版本。
3. **图 8 阶段轨迹**：`S0–S5` 全部「已通过」，`DEV` 处于「待推进」，与事件流一致。
4. **图 11 判定明细**：六道门禁逐项展开，与图 9 的 G1 面板同源。

## 截图怎么生成的

用 Edge 无头模式截的，命令如下（注意 `--screenshot` 必须给**绝对路径**，给相对路径会静默失败）：

```bash
"/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe" \
  --headless=new --disable-gpu --no-sandbox --hide-scrollbars \
  --window-size=1440,2600 --virtual-time-budget=9000 \
  --screenshot="C:\...\docs\screenshots\fig9-discussion.png" \
  "http://127.0.0.1:<PORT>/#discussion"
```

## 演示模式说明

- 顶部「模拟模式」标记表示用的是本地演示模型，不联网、不计费。
- 用量卡片区分「模型调用次数 / 总 Token / 输入输出 / 费用估算」，演示模式下费用恒为 `$0.0000` 并标注来源为 `demo`。
- 接入 DeepSeek 后（`python app.py --provider deepseek`）费用为**估算值**，与真实账单分开记录。
