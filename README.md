# 共享金工坊台钳回位巡检

北梭共享金工坊维护组，定期记录不同规格台钳在回位巡检中的读数。 按台钳族与巡检时段归档的无标签参考、校准和待测回位数据。

- 不同规格共用一个距离阈值造成误报
- 只看全局均值漏掉局部异常
- 测试记录进入阈值校准会扭曲分诊概率

维护员收到局部异常分数、独立校准阈值、近邻归属和复测建议。

## 模型与模块

算法为 局部离群因子（`lof`）与隔离森林（`iforest`）两套回位模型，共用稳健缩放与独立校准，可做同批盲测对比。主要业务模块为维护读数、局部基线、复测工单、盲测批次与拆检结论。样本只覆盖演示设备，异常得分用于安排巡检。

## 启动与接口

业务入口为 FastAPI JSON 与 CSV。`/api/openapi.json` 提供接口契约，`/api/spec` 提供本项目列名、参数范围和请求示例参数。

| 服务 | 作用 | 本机映射 |
|---|---|---|
| gateway | Nginx API 反向代理 | `127.0.0.1:18468` |
| backend | FastAPI 认证、台账、运行和审计 | `127.0.0.1:19468` |
| worker | 顺序处理分析任务并提交结果 | 容器网络 |
| db | PostgreSQL 持久化 | `127.0.0.1:17968` |
| redis | 唤醒计算 worker | 容器网络 |

`Docker Compose` 中 API 和 worker 使用同一本地 Python 3.11 镜像。数据库负责保存任务，Redis 用于唤醒，worker 同时轮询待办。演示模式启动时初始化一次，也可手工运行 `docker compose exec -T backend python -m scripts.seed_demo`。修改 JWT 密钥可在 `.env` 设置 `JWT_SECRET`。数据库演示配置和绑定均面向本机；`SEED_DEMO=false` 时不会自动创建演示账号或台账。此版本每栈运行一个 worker。

| 账号 | 权限 |
|---|---|
| `analyst@demo.local` | 导入、查看原始台账、提交分析、建立盲测批次、查看结果 |
| `admin@demo.local` | 分析员权限，以及批准或退回结果、揭晓盲测、查审计 |
| `inspector@demo.local` | 录入盲测台钳拆检结论、查看揭晓前的非盲测判定和揭晓后的对比 |
| `viewer@demo.local` | 看台账摘要、获批结果、正式导出及盲测批次元数据 |

三个演示账号的口令均为 `Demo-2611!`。

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:18468/api/health
```

可用下面的脚本验证三个登录，取原始 CSV 并重新导入。重复导入同名台账会返回 409。

```bash
#!/usr/bin/env bash
set -euo pipefail
base=http://127.0.0.1:18468/api
login() {
  curl -fsS "$base/auth/login" -H 'Content-Type: application/json'     --data "{\"email\":\"$1@demo.local\",\"password\":\"Demo-2611!\"}" |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}
analyst=$(login analyst)
admin=$(login admin)
viewer=$(login viewer)
curl -fsS "$base/spec"
curl -fsS "$base/datasets/demo.csv" -H "Authorization: Bearer $analyst" -o /tmp/yangyang-vise-return-demo.csv
python3 -c 'import json,sys; print(json.dumps({"name":"验收回导台账","csv":open(sys.argv[1],encoding="utf-8-sig").read()}))'   /tmp/yangyang-vise-return-demo.csv | curl -fsS "$base/datasets" -H "Authorization: Bearer $analyst"   -H 'Content-Type: application/json' --data-binary @-
```

## 一班的验收流程

1. 08:20，分析员导入 `yangyang-vise-return-demo.csv` 的演示副本，记录 `POST /api/datasets` 返回的 `id` 和校验值。
2. 08:25，核对 `GET /api/datasets/{id}?limit=3` 的读数和 `/api/spec` 的参数。
3. 08:30，调用 `POST /api/runs`，发送 `{"dataset_id": 2, "label": "交班试算", "settings": {}}`，替换为实际导入 ID。空设置使用项目默认参数。
4. 08:31，轮询 `GET /api/runs/{run_id}` 至 `completed` 或 `failed`，核对 `metrics`、`items`、`details`。
5. 08:40，负责人调用 `POST /api/runs/{run_id}/review`，发送 `{"decision":"approved","note":"已核对输入、计算和业务建议"}`。
6. 08:45，使用查阅账号下载 `GET /api/runs/{run_id}/export/items` 与 `/export/metrics`。写入请求和私有读取需要 `Authorization: Bearer <access_token>`。
7. 08:50，负责人在 `GET /api/audit` 核对导入、排队、执行、完成及复核状态。

状态和角色集中在 `backend/src/constants/workflow.py`，由 API schema、服务和数据表引用。项目模型在 `backend/src/domain`，依次包含数据契约、演示采样、行校验、拟合、评估和业务决策。项目首次在容器数据库运行时由 `backend/migrations/bootstrap.py` 建表。用 `docker compose down` 停止，演示验收完成后可用 `docker compose down -v --remove-orphans` 移除演示卷。

## 双模型盲测对比

目标是用真机拆检结论比较 `lof` 与 `iforest` 两套回位模型谁漏报少，全程先锁预测、后揭晓结论：

1. 分析员 `POST /api/trials` 建盲测批次，指定 `blind_vises`（须是台账里的 candidate 台钳）与可选 `model_settings`。盲测台钳的历史 baseline/calibration 读数会从拟合和校准中剔除，其 candidate 仍评分但标记为盲测。
2. 分析员 `POST /api/trials/{id}/runs` 一次为两套模型入队同批运行，worker 完成后把每条盲测预测写入 `locked_predictions`；两套模型覆盖同一批 `reading_id` 时批次转为 `locked`。唯一约束和加锁逻辑保证失败重试不会覆盖已锁好的预测，失败运行用 `POST /api/trials/runs/{run_id}/retry` 重排。
3. 揭晓前，拆检员 `GET /api/trials/{id}` 只能看到非盲测台钳的判定；运行详情和获批导出同样剥离 `blind_items`/`blind_metrics`，报告异常数只按非盲测台钳计算。拆检员用 `POST /api/trials/{id}/teardown` 对盲测读数录入 `fault`/`normal` 结论。
4. 每个盲测读数都有拆检结论且批次已锁定后，负责人 `POST /api/trials/{id}/reveal` 揭晓，系统按锁定预测计算两套模型的漏报数、误报数、漏报率并给出少漏报推荐，快照存入批次，之后 `GET /api/trials/{id}/comparison` 可随时回读。
5. 交班时若一套模型还没跑完，另一套已获批的运行仍可通过 `GET /api/runs/{run_id}/export/items` 与 `/export/metrics` 正常下载。
6. 模型或关键参数调整会改变 `model_fingerprints`；调过模型再复用已揭晓批次的盲测台钳会被拒绝，必须另选盲测台钳，避免同一台设备的结论泄漏到新模型。

普通 `POST /api/runs` 也支持 `settings.model`（默认 `lof`），非法模型在入队前按 422 拒绝。
