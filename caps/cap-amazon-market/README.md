# cap-amazon-market

亚马逊前台的市场数据能力：读竞品候选商品、搜索词、每日价格和排名，交出 `competitor.asins/1`。给亚马逊投放岗位用。数据源现在是第三方估算 SellerSprite，只读，不登录卖家后台。

## 安装

本包发布在 GitHub `zylos-ug/cap-amazon-market`：

```
zylos add zylos-ug/cap-amazon-market --upstream-config direct --yes
```

装完验一下：`openmax-amazon-market doctor --json`，每项都过、`ok` 为 true。

SellerSprite 有两条路，本包自己选；都没有时只能导出已经读过的数据：

| 设置 | 是什么 |
| --- | --- |
| `AMAZON_MARKET_SELLERSPRITE_KEY` | 主机上的 SellerSprite secret key，配了就先用它。用 `python3 scripts/host.py connections` 配，key 从标准输入进 |
| `AMAZON_MARKET_SELLERSPRITE_APP` | 没配 key 时用的平台连接器应用的 slug，不填用 `sellersprite`。先在 OpenMax 平台的「连接」页面建好连接、填 key、授权给这个 Agent，只留一条 |

连接器要主机上有 openmax 组件和 `node`；`conn.js` 不在默认位置时设环境变量 `OPENMAX_CONN_JS`。平台如果开了「连接器写操作要确认」，要把这条连接排除在外：SellerSprite 的查询多数是 POST，平台会当成写操作、等人点确认。

连接器应用要有这六个动作（都在 `sellersprite/` 下）：`asin_competitor`、`competitor_lookup`、`keyword_reverse_lookup`、`keyword_miner`、`keyword_order`、`keepa_info`。

## 依赖的能力

无。

## 怎么用

先看要调用几次，再给上限真读，最后导出（细节看 [SKILL.md](SKILL.md)）：

```
openmax-amazon-market pull sellersprite --tool asin_competitor --market US --asins <自家商品>
openmax-amazon-market pull sellersprite --tool asin_competitor --market US --asins <自家商品> --cap 1 --apply
openmax-amazon-market export competitor.asins/1 --market US
```

## 开发

- 开发在源仓里做，先读源仓的 `AGENTS.md`（它不随包发出去）。`make install-tools` 装好环境，`make ci` 跑全部检查。
- 发版：`VERSION`、`host.json`、`CHANGELOG.md` 写好新版本，合进 main 后打 tag `vX.Y.Z`，流水线把包发到 GitHub `zylos-ug/cap-amazon-market`。
- CI 里不在 `make ci` 的作业：`mr-title`（只在 MR 流水线跑，要读 MR 的标题）、发版作业（只在 tag 流水线跑）。

## 文件地图

| 路径 | 是什么 |
| --- | --- |
| `skill-pack.toml` | 包的声明：收 / 交的合约 |
| `host.json` | 装机清单：命令、动词、数据目录、要配的设置 |
| `SKILL.md` | 主机 Agent 读的说明 |
| `scripts/amazon-market.py`、`scripts/amazonmarket/` | 命令和代码。一个数据源一个文件（`sellersprite.py`：连接、`pull`、读已存答复）；`connector.py`（经平台连接器调用）；`store.py`（数据目录）、`exchange.py`（交换目录）、`asins.py`（`competitor.asins/1` 的导出）不认具体数据源；`markets.py`（亚马逊的市场和商品号） |
| `params/amazon-market.params-1.schema.json` | 生意参数定义（现在没有） |
| `tests/` | 自造的供应商答复；不联网、不用 key。`fixtures/` 是旧代码对同一批自造答复的存档和导出，用来证明搬得一样 |

数据目录：`raw/sellersprite/`（答复的行原样存）、`raw/sellersprite-unread/`（读不懂的答复整份存）。

接新数据源：加一个文件，给 `asins.export` 需要的 `NAME`、`SOURCE`、`FIRST_PULL`、`read`，在 `cli.py` 加它的 `pull`。两个数据源的结果怎么合并现在没有做。
