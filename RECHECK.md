# 中文实页复检交样

展务先确认双语稿，再沿原入口实排。中文台已登记的实页样件可独立核回。复检交样只办一份启用的修订、同一个中文渲染原号和一次撤交后的再交。基础刊发、原页和闭展接口仍按 README.md 使用。

## 办理字段

- 刊务端在首笔刊发申请前接受 `POST /confirm` 的可选布尔值 `recheck_zh`。填写 `true` 启用复检交样。缺省或填写 `false` 沿原确认行为。启用后该稿适用复检条件，稿文和原段序仍按原规则冻结。已受理首笔刊发申请的普通修订再请求启用返回 409。已启用的同参确认可复领。
- 中文台收到 `POST /handoffs` 的 `request_id`、`render_id` 和 `action`。首交的 `action` 为 `offer`，须已有同展项、同修订的中文样件。撤交的 `action` 为 `withdraw`，另带所撤的 `handoff_id`。复交也用 `offer`，另带已撤的 `handoff_id`，沿用该实页原渲染号。换实页、第二次复交或串用他任次返回 409。
- 办成返回 200，`status` 为 `offered` 或 `withdrawn`。`handoff_id` 为当次交样的可引用标识，撤交返回所撤标识，复交返回新标识。待核返回 202 和 `status: pending`。中文台的 `GET /handoffs/{request_id}` 查该号的已知结果，查询不推进。已办首交、撤交和复交的原结果可分别复领。旧首交的历史结果继续可查，其复领不恢复资格。
- 刊务沿原 `POST /publications` 受理和续办。英文实页沿用原同修订资格及选页规则。待核响应仍为 202，`issue` 和 `receipt` 均为 `null`。两端可达、有效交样和英文原页已齐且无欠核时，原号须能办成。正式响应保留原刊的 `zh_page_id` 和 `en_page_id`，并在 `receipt` 中给出实际采用的 `zh_handoff_id`。`GET /publications/{request_id}` 和办成后的同参复投返回同一正式结果。新旧刊的打开、换语和归档沿原入口办理。
- 已受理的原号同参续办或复领，改参返回 409。未知引用返回 404。无效字段返回 400。原有接口的其他错误照 README.md 办理。

## 台端样件和联调

刊务仍可用 README.md 的入口启动。中文样件台可用以下命令单独启动。

```sh
python3 -B -m render.review_station --db review.sqlite3 --source-url http://127.0.0.1:8765 --port 8766
```

连通时可在中文台用 `POST /render-samples` 送入 `{"render_id":"Z2"}`，从其配置的刊务服务核取已存在的中文原页与渲染回执。随后 `GET /render-samples/Z2` 可在刊务停机时读取当时的完整样件。刊务发起的站间 HTTP 可使用 `RECHECK_STATION_URL` 配置中文台地址，默认 `http://127.0.0.1:8766`。中文台的 `--source-url` 指定刊务地址。两个入口使用不同的数据库文件。

`python3 -B -m recheck_lab check` 实际走普通双语刊发、样件台领原页及两端停启。联调时也可用 `recheck_lab.Wire` 在任一方向按请求路径暂留一次请求或回包。它只作用于经过该链路的 HTTP 消息。复检交样的联动核验须通过两端 HTTP 检查业务结果，断言失败返回非零。原回归和演示仍可沿运行清单执行。

## 现场复演

先用普通 R1 正式刊保留一位访客的中文会话。可以向 `POST /confirm` 提交以下 R2。

```json
{"exhibit":"wind-tunnel","revision":"R2","recheck_zh":true,"segments":[{"name":"wind","zh":"新翼型","en":"New wing"},{"name":"air","zh":"气流通过观察段。","en":"Air passes the test section."}]}
```

实排中文 Z2 并在中文台登记样件。首交 `{"request_id":"O1","render_id":"Z2","action":"offer"}` 得到交样号，以下用 H1 表示。英文 E2 未实排时受理 P2，仍为 202。暂留首次交样回报或重投旧办理号，先断开刊务并撤交 H1。撤交请求使用 `request_id=W1`、`render_id=Z2`、`action=withdraw`，`handoff_id` 填 H1 的实际值。随后实排 E2 并送到旧回报，P2 仍为 202，新访客仍看 R1。复交请求用 `request_id=O2`、`render_id=Z2`、`action=offer`，`handoff_id` 仍填 H1 的实际值，办成取得与 H1 不同的 H2。原 P2 成功时的首执须引用 H2，正式刊的两份原页为 Z2 和 E2。重开后仍能取回各号原结果，旧访客在有效期内换语仍读 R1 的英文页。

另一次办理让采用已经成立但相关回包未到，随后请求撤交。可查明后该撤交返回 409。重投原刊发号只得到这次采用对应的正式刊和原首执。
