# 亚马逊广告账户（amazon-api）

读一个亚马逊广告账户的结构、每天的数据和改动历史，交给岗位用。只给事实，不判断：该不该动、动多少钱由岗位定。

**只读**：本包没有能改广告的命令。改广告归 `cap-amazon-ads-write`。

## 安装

本包发布在 GitHub `zylos-ug/cap-amazon-api`。先装全机跑者 `agent-flow`，再装本包：

```sh
zylos add zylos-ug/cap-amazon-api --upstream-config direct --yes
```

要配的，在安装目录里设：`python3 scripts/host.py connections set <名字> --stdin`，值从标准输入给，不写在命令行上。

| 设置 | 必须 | 是什么 |
| --- | --- | --- |
| `AMAZONAPI_PROFILE` | 是 | 要读的广告账户（profile）的编号，一个站点一个 |
| `AMAZONAPI_APP` | 否 | 平台上 Amazon Ads 应用的 slug，不填用 `amazon_ads` |
| `AMAZONAPI_CLIENT_ID` | 否 | 备用：亚马逊广告 API 应用的 client id |
| `AMAZONAPI_CLIENT_SECRET` | 否 | 备用：同一个应用的 client secret |
| `AMAZONAPI_REFRESH_TOKEN` | 否 | 备用：客户授权后得到的 refresh token，只用来读广告账户 |
| `AMAZONAPI_REGION` | 否 | 用三个密钥时账户所在的区：`na`（美洲，默认）、`eu`（欧洲、中东、印度）、`fe`（日本、澳洲、新加坡） |

两条路，本包自己选：

- **平台连接器**：三个密钥都不设。客户在 OpenMax 平台的「连接」页面连上 Amazon Ads，授权给这个 Agent，只留一条。主机上要有 openmax 组件和 `node`；`conn.js` 不在默认位置时设环境变量 `OPENMAX_CONN_JS`。
- **主机密钥**：三个密钥一起设，就直接读亚马逊。只设一两个会报缺哪个。请客户尽量用只有查看权限的亚马逊用户来授权：亚马逊的广告授权不分只读和可写，用能改广告的用户授权，这几个密钥拿到别处就能改广告。做不到也能装，本包自己只读。

平台的 Amazon Ads 应用还缺 [connector/actions.json](connector/actions.json) 里的六个读取。补齐之前，走连接器的 `doctor --account` 能通过，`pull account` 会报 `connector_no_action`，先用三个密钥。补的时候动作叫什么名字不要紧，本包按方法和路径认；广告账户编号由参数 `profile_id` 给。连接的区要和账户一致。平台如果开了「连接器写操作要确认」，要把这条连接排除在外：列结构、订报表都是 POST，平台会当成写操作、等人点确认。

装完怎么验：`openmax-amazon-api doctor --account --json` 的 `ok` 是 `true`，并且说出的站点和币种是要接的那个。它只读，不改账户。

## 被哪些岗位用

| 岗位 | 用它做什么 |
| --- | --- |
| amazon-consult | 每天读广告账户，出建议和周总结 |
| amazon-execute | 改广告之前看账户现在是什么样 |

## 怎么用

平时由岗位调用，人只在查连接时直接用。

| 命令 | 做什么 |
| --- | --- |
| `pull account [--days N]` | 读结构、按天报表（最多 58 天，到前天）、89 天内的改动历史 |
| `export amazon.ads/1 [--out FILE]` | 交出上次读到的 |
| `doctor [--account]` | 自检；`--account` 核对连接 |

Agent 的做法见 [SKILL.md](SKILL.md)，每版改了什么见 [CHANGELOG.md](CHANGELOG.md)。

## 开发

在源仓里做，先读源仓的 `AGENTS.md`。`make install-tools` 装工具，`make ci` 跑全部检查。CI 里不在 `make ci` 的作业：`mr-title` 要读合并请求的标题。

发版：`VERSION`、`host.json`、`CHANGELOG.md` 一起升版本，合进 `main` 后打 `vX.Y.Z` tag，流水线发到 GitHub `zylos-ug/cap-amazon-api`。
