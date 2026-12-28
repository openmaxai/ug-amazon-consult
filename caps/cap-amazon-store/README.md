# 亚马逊店铺后台（amazon-store）

只读一个亚马逊站点的卖家后台：商品和库存、订单、每件的费用、搜索词的点击和购买份额，交给岗位用。只给事实，不判断：该补货、该降价、该投多少由岗位定。

## 安装

本包发布在 GitHub `zylos-ug/cap-amazon-store`。先装全机跑者 `agent-flow`，再装本包：

```sh
zylos add zylos-ug/cap-amazon-store --upstream-config direct --yes
```

要配的，在安装目录里设：`python3 scripts/host.py connections set <名字> --stdin`，值从标准输入给，不写在命令行上。

| 设置 | 必须 | 是什么 |
| --- | --- | --- |
| `AMAZONSTORE_APP` | 否 | 平台上亚马逊卖家后台应用的 slug，不填用 `amazon_spapi` |
| `AMAZONSTORE_CLIENT_ID` | 否 | 备用：亚马逊卖家后台接口（SP-API）应用的 client id |
| `AMAZONSTORE_CLIENT_SECRET` | 否 | 备用：同一个应用的 client secret |
| `AMAZONSTORE_REFRESH_TOKEN` | 否 | 备用：客户授权后得到的 refresh token，只用来读 |
| `AMAZONSTORE_MARKET` | 是 | 要读的站点，两位国家码，如 `US`、`DE`、`JP`；一次一个站点 |

两条路，本包自己选：

- **平台连接器（默认）**：三个密钥都不设。店主在 OpenMax 平台的「连接」页面连上亚马逊卖家后台，授权给这个 Agent，只留一条。主机上要有 openmax 组件和 `node`；`conn.js` 不在默认位置时设环境变量 `OPENMAX_CONN_JS`。密钥只在平台上，本包拿不到。连接的区域要包含 `AMAZONSTORE_MARKET` 那个站点。
- **主机密钥（备用）**：三个密钥一起设，就直接读亚马逊，不走平台。只设一两个会报缺哪个。

平台如果开了「连接器写操作要确认」，要把这条连接排除在外：订一份报表在平台看来是写操作，会等人点确认。本包不改店铺里的任何东西。

装完怎么验：`openmax-amazon-store doctor --account --json` 的 `ok` 是 `true`，并且说出的站点和币种是要接的那个。

## 被哪些岗位用

| 岗位 | 用它做什么 |
| --- | --- |
| [amazon-consult](https://github.com/openmaxai/ug-amazon-consult) | 读商品、订单、费用和库存；读搜索词的品牌占比 |

## 怎么用

平时由岗位调用，人只在查连接时直接用。

| 命令 | 读什么 | 交出 |
| --- | --- | --- |
| `pull catalog` | 在售商品、促销前标价、可售和在途库存、父商品、主图 | `export catalog/1` |
| `pull orders [--days N]` | 订单（最多 90 天，到昨天），扣掉已入账的退款 | `export shop.orders/1` |
| `pull fees` | 亚马逊估算的每件佣金和配送费（一天一次） | `export amazon.fees/1` |
| `pull terms [--terms FILE]` | 上一整周的搜索词：每个词点击前三的商品、点击和购买份额 | `export amazon.search_terms/1` |
| `doctor [--account]` | 自检；`--account` 核对连接 | |

口径：

- 没标价的商品、已下架的商品、还没给金额的订单不出行，`pull` 的 `warnings` 里报数；不当成 0。
- 订单的净额 = 商品价 − 促销 − 税（美国、加拿大以外的站点标价含税）− 已入账退款，不含运费。含税站点报表没给税额的订单会报数：这些订单的净额偏高。
- 退款读不到就整份不出，不交一份没扣退款的。
- 在途件数（`inbound`）= 亚马逊库存报表里已建货件、已发出、入仓中三列之和；自发货的商品没有这个数，不写。
- 搜索词只留两种：前三里有自家商品的（所以要先 `pull catalog`），和 `--terms` 文件里点名的（一行一个）。一周的原文件约 0.5 GB，边下边读，读完就删。份额没给就缺省，不当成 0；刻度不是 0 到 1 就拒绝。卖家要有亚马逊品牌备案才读得到。
- 买家的城市、邮编等不留。

含税口径和退款口径还没有和真实店铺的结算对过。

Agent 的做法见 [SKILL.md](SKILL.md)，每版改了什么见 [CHANGELOG.md](CHANGELOG.md)。

## 开发

在源仓里做，先读源仓的 `AGENTS.md`。`make install-tools` 装工具，`make ci` 跑全部检查。CI 里不在 `make ci` 的作业：`mr-title` 要读合并请求的标题。

发版：`VERSION`、`host.json`、`CHANGELOG.md` 一起升版本，合进 `main` 后打 `vX.Y.Z` tag，流水线发到 GitHub `zylos-ug/cap-amazon-store`。
