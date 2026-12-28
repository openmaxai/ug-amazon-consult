# 亚马逊广告顾问（amazon-consult）

给在亚马逊上开店、已经在投广告的客户当顾问：每天看库存、预算和广告，告诉客户该改哪几处、改成多少、为什么；每周总结一次；每月看一次竞品靠哪些词出单、该怎么投。只读：它不改广告账户，也不改店铺，客户自己去后台改。

本岗位只有流程和判断；读亚马逊和竞品数据由下面三个能力包做，本包不存任何授权。

## 安装

本包只发布在 GitHub `openmaxai/ug-amazon-consult`。主机上只跑这一条，跑者和下面三个能力包随它一起装：

```sh
zylos add openmaxai/ug-amazon-consult --upstream-config direct --yes
```

主机要有 zylos-core 1.0.0 或更新版本。

要配的：

| 设置 | 必须 | 是什么 |
| --- | --- | --- |
| `TO_OPERATOR` | 是 | 出了问题通知谁（装包、看着它跑的人） |
| `TO_CLIENT` | 是 | 客户在哪个会话里收提醒和建议、答问题 |
| `UG_MCP_KEY_AMAZON_CONSULT` | 是 | 计算服务给这台安装的钥匙，向给你装包的人要，不要从别的机器拷。在本包的文件夹里跑 `python3 scripts/host.py connections set UG_MCP_KEY_AMAZON_CONSULT --stdin` |
| `AMAZON_CONSULT_COMPETITOR_CALLS` | 否 | 每个站点每月最多向第三方查多少次竞品；默认 110，填 0 不查，其余照常。要调高先问付费的人。新装先设成 21，跑一个链接，和第三方账单上扣的额度对上，再放开 |

出价、预算、库存这些数由我们的计算服务算：算的时候，要用到的店铺和广告读数会发到这个服务。没有钥匙，流程到第一次计算就停着等，并通知 `TO_OPERATOR`；服务一时连不上，会自己过一会儿再试。

### 给客户部署：先通连接器，再开站点

连接器没通，本岗位什么都读不到，客户收到的第一条消息就会是报错。按这个顺序做，前一步没过不做下一步：

1. **主机**：装好 openmax 组件和 `node`，再跑上面那一条。
2. **授权**：请客户在 OpenMax 平台的「连接」页面连上下表的账号，授权给这个 Agent，每种只留一条。平台如果开了「连接器写操作要确认」，把这三条排除在外：读报表和查询在平台看来也是写操作，会停下来等人点。
3. **核对**：逐个跑下表的命令，看到的站点和币种要是客户要接的那个。
4. **试读**：每个能力真读一次，都成功才算通。只看 `doctor` 不够：它不试每一种读取。
5. **开站点**：对 Agent 说「开始看 <站点>」。

| 连什么 | 谁去连 | 能力包里先设 | 核对 | 试读 |
| --- | --- | --- | --- | --- |
| 亚马逊卖家后台 | 店主 | `AMAZONSTORE_MARKET` | `openmax-amazon-store doctor --account --json` | `openmax-amazon-store pull catalog --json`、`pull orders --json` |
| Amazon Ads | 管广告账户的人 | `AMAZONAPI_PROFILE` | `openmax-amazon-api doctor --account --json` | `openmax-amazon-api pull account --json` |
| SellerSprite | 付费的人 | 无 | `openmax-amazon-market doctor --json` | 读一个商品：`openmax-amazon-market pull sellersprite --tool asin_competitor --market <站点> --asins <自家商品> --cap 1 --apply`，用掉一次额度 |

报表要等亚马逊生成：回 `reports_not_ready` 就过一会儿再跑同一条，不算没通。

- **前两种必须通**才开站点。SellerSprite 可以后补：先把 `AMAZON_CONSULT_COMPETITOR_CALLS` 设成 0，竞品流程不跑，其余照常。
- **Amazon Ads 回 `connector_no_action`**：平台的应用还缺这种读取，客户重新授权也没用。先由运维按该能力包的说明在主机上设密钥，平台补齐后再删掉、改走连接器。
- 密钥只由运维在主机上设，不在聊天里要，也不发到聊天里。

装完怎么验：`openmax-amazon-consult doctor --json` 的 `ok` 是 `true`（其中 `core` 一项会真的问一次计算服务，不通时写明缺什么）；在安装目录跑 `python3 scripts/host.py status`，没有还缺的收件人。

## 依赖的能力

| 能力 | 用它做什么（都只读） | 哪几条流程用 | 怎么来 |
| --- | --- | --- | --- |
| amazon-api | 读广告账户和改动历史 | 1、2、3 | 随包带 `cap-amazon-api` |
| amazon-store | 读店铺的商品、订单、费用和品牌分析报告 | 1、2、3、5 | 随包带 `cap-amazon-store` |
| amazon-market | 查竞品卖什么、靠哪些词卖（第三方，按次用额度） | 4、5 | 随包带 `cap-amazon-market` |

版本锁在 `skill-pack.toml` 的 `[bundle]`。流程 4（周总结）用当天已经读到的数据。引擎、协议是底座，不算能力。

## 交给别的岗位

写进主机的交换目录，写好就不再改；当天又有新的，另写一份。

| 合约 | 是什么 | 什么时候写 |
| --- | --- | --- |
| `amazon.advice/1` | 当天发给客户的建议清单：编号和文字与客户看到的一样，后台能直接改的附上改法 | 清单发出之后；没发出去的不写 |
| `client.facts/1` | 客户确认过的事实，比如每月上限、不要动的活动；只说某一条链接的不交 | 有变化时 |

## 怎么用

对 Agent 说「开始看 <站点>」，它会问客户成本、每月上限和备货天数，再给一页让客户确认；确认后每天自己跑。客户收到清单后去后台改，改了哪几条它从账户里认得出来，不用回报；不想做的由客户自己单发一条 `#不做 <清单日期> <编号>`（开了多个站点时日期前加站点），以后不再提。同一台主机上装了执行岗位 amazon-execute 时，清单末尾会多一句：要我改就单发一条 `#执行 <清单日期> <编号>`；改广告的是那个岗位，按它自己的规则改。客户随时可以说「停」，要恢复由客户自己写 `#恢复 <站点>`。

全部命令看 `openmax-amazon-consult --help`，Agent 的做法见 [SKILL.md](SKILL.md)，每版改了什么见 [CHANGELOG.md](CHANGELOG.md)。

## 开发

在源仓里做，先读源仓的 `AGENTS.md`。`make install-tools` 装工具，`make ci` 跑全部检查。CI 里不在 `make ci` 的作业：`mr-title` 要读合并请求的标题；`host manifest` 是引擎带来的，只提示。

发版：`VERSION`、`host.json`、`CHANGELOG.md` 一起升版本，合进 `main` 后打 `vX.Y.Z` tag，流水线只发到 GitHub `openmaxai/ug-amazon-consult`。发出去的只有基础文件、`scripts/` 和 `skill-pack.toml` 里 `[release] ship` 列的路径；新加了运行时要读的文件，就写进 `ship`。

## 文件地图

| 路径 | 是什么 | 谁写 |
| --- | --- | --- |
| `processes/<n>-*.bpmn` | 流程（源头），每条和每步写「结果／指标」 | 手写 |
| `machine/*.scxml` | 状态机（账户、链接阶段） | 手写 |
| `facts.yaml` | 向客户问的事实 | 手写 |
| `params/` | 本岗位自己的参数：只有各流程多久跑一次 | 手写 |
| `scripts/flow_<n>_<名>/` | 每一步的接线；`steps.yaml` 写每一步由哪个入口、哪支核心工具做 | 手写 |
| `scripts/run.py` | 命令入口：每小时醒来开当天的流程、叫停和恢复、改接入确认页、记下客户不做的建议 | 手写 |
| `scripts/advice.py` | 提过的每条建议：客户照做了没、要不要再提 | 手写 |
| `scripts/desk.py`、`account.py`、`answers.py`、`hub.py`、`words.py` | 一天的底稿、把读数换成核心的入参、认客户的回答、调能力的命令、给客户看的话 | 手写 |
| `scripts/hand_over.py` | 把发出的清单和客户确认的事实写成合约文件，交给别的岗位 | 手写 |
| `scripts/glue.py` | 问计算服务的唯一入口 | 手写 |
| `host.json`、`skill-pack.toml` | 装机清单、包的声明 | 手写 |
| `bin/`、`hooks/`、`scripts/host.py`、`SKILL.md` 的主机键和文末的块 | 主机文件 | 由 `host.json` 生成，勿改 |
