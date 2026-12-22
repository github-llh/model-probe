# Model Probe · 上游切换监控、链路透视与模型智力检测台

基于 **FastAPI + React / Vite / Tailwind CSS** 构建的本地单端口大模型检测控制台，集**通用多协议上游切换监控**、**底层链路与网关指纹透视**、**模型智力与防降智验真评测**与**多渠道横向矩阵**于一体。

## 核心能力

1. **通用多协议上游切换监控（不写死特定厂商）**
   - 任意绑定渠道 + 模型 + 多协议组合（`Chat Completions` / `Responses` / `Anthropic Messages` / `Gemini Native`），支持定时自动巡检与一键全协议采样。
   - **可配置的上游归属特征规则引擎**：内置 DeepSeek 官方、火山方舟、OpenAI 官方、Anthropic 官方、AWS Bedrock、Google Gemini/Vertex、Azure OpenAI、OpenRouter、阿里云百炼、硅基流动、vLLM/SGLang 等预置规则，并支持在 UI 中自由增删改正则表达式（响应体 `id` 形态、响应头、域名/证书 SAN、响应体特殊字段、`system_fingerprint`）。
   - **Sticky 失败保护**：单次探测失败（503 / 超时等）只标注失败提醒，不改判上次有效上游归属，不产生伪切换记录。
   - **切换记录 Changelog & 近 24 小时 144 格多协议归属热力条**：直观对比各协议的归属持续时长、24h 切换轨迹与透明判定依据，支持 `state.json` / `history.json` 一键导出。
2. **模型智力检测与防降智验真套件**
   - 动态防背诵 6 大客观判分维度：数学与逻辑推理（小数比较 + 动态算术 + 高频字符计数）、严格指令遵循（IFEval 多约束裸 JSON + 禁词格式）、代码追踪与除错（Python 隐蔽陷阱 + 二分死循环）、抗幻觉与忠实度、**长上下文大海捞针（4K~32K 动态验证码检测中转截断上下文）**、多步约束链式推理。
   - 逐题 SSE 实时流式推送得分，同步追踪每题返回的模型名与算力上游，自动输出降智 / 混池 / 上下文截断风险诊断，并支持**任意两次评测双渠道横向 PK**。
3. **底层链路透视与多路压测**
   - DNS / CNAME / IP / TCP / TLS 证书 CN & SAN / HTTP 重定向链 + 网关与算力上游双重指纹 + 13 种细粒度状态归因 + 阶段耗时瀑布图与假流式识别。
   - 支持自定义 HTTP / SOCKS5 代理，内置**直连 vs 代理双路对比**、**并发压测 / 混池轮询检测**与**多渠道 × 多模型横向跑分矩阵**（导出 JSON/CSV）。

## 快速启动

```bash
cd model-probe
./run.sh
```

默认监听 `http://127.0.0.1:8790`（单端口前后端托管，API 文档在 `/docs`）。

### 测试与构建

```bash
./.venv/bin/pytest -v
cd web && pnpm typecheck && pnpm build
```
