# JDReader

[![Release](https://img.shields.io/github/v/release/ZhiJiu-An/JDReader)](https://github.com/ZhiJiu-An/JDReader/releases)
[![License](https://img.shields.io/github/license/ZhiJiu-An/JDReader)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Windows%20%7C%20Linux-lightgrey)]()

把 BOSS 直聘上的岗位 JD、HR 会话状态和面试安排收拢到一个本地工作台：粘贴链接即可归档 JD，一键同步会话找出该跟进的人，面试安排与结果有据可查。所有数据只存在本机。

## 状态

本地可用的 MVP：JD 采集、会话同步、跟进阈值配置、批量已跟进、JD 公司 / 城市 / 薪资筛选均已实现。仅使用 Python 标准库，无第三方依赖；服务只监听 `127.0.0.1`，数据不出本机。

版本变更记录见 [CHANGELOG.md](CHANGELOG.md)。

## 功能

- **JD 采集与归档**：粘贴一个或多个岗位链接，结构化展示职位、薪资、公司、HR、关键词、福利与 JD 原文，并自动写入本地库。
- **JD 历史**：按采集时间倒序浏览，支持按公司 / 职位 / 内容搜索；可叠加公司、城市与薪资区间筛选（10K 以下 / 10-20K / 20-30K / 30K 以上 / 面议，按薪资下限归类），一键重置，无结果时给出清空筛选的提示。
- **信息追踪**：同步聊天列表，分为五个页签「待跟进 / 送达未看 / 已投递 / 已读未回 / 已回复」，统计行同步展示各项数量，按逾期天数排序并标出告警。跟进阈值可在界面调整并即时生效：已读未回逾期天数、告警天数、已投递无回复天数，默认值分别为 1 / 3 / 3 天（可设 1–60）。支持勾选一条或多条会话批量「标记已跟进 / 取消标记」，标记后不再进入待跟进；HR 发来新消息（最后消息时间晚于标记日期）时标记自动失效。全量同步先滚屏抓全部会话，再读 BOSS 自己的「有交换」筛选接口拿到投过简历的会话，统一标为「已投递」并归入该页签（不再重复出现在「已回复」）。滚动三重退出保护：连续 3 屏无新 key → 提前停；scroll 位置不变 → 兜底；硬上限 60 屏。
  说明：会话时间只有 `YYYY-MM-DD` 粒度，「已跟进」按天判定——同一天内的新消息不会立即解除标记，下次同步（次日）后才会恢复。
- **投递档案**：把 JD、会话与面试串成一条线，阶段从「已投递」到「已关闭」。
- **面试记录**：记录公司、岗位、轮次、时间与备注，支持「待确认 / 已面 / 已挂」。
- **自动同步与提醒**：可配置间隔的增量同步；HR 已读或新回复时留下提醒；连续失败 3 次自动停止并记录原因。
- **导出 Excel**：把待跟进与面试记录导出为 `jdreader-tracking.xlsx`。

## 环境要求

- Python 3.9+（只用标准库，无需 `pip install`）
- Google Chrome 或 Chromium
- macOS / Windows / Linux
- 一个已登录 BOSS 直聘的账号（登录在专用 Chrome 窗口里完成）

## 快速开始

```bash
cd JDReader
python3 run.py
```

默认监听 `127.0.0.1:8790` 并自动打开浏览器。换端口或不自动打开：

```bash
python3 run.py --port 8791 --no-open
```

首次使用：

1. 工具会启动一个**专用 Chrome 实例**（独立配置目录，不影响日常 Chrome），并打开 BOSS 会话页。
2. 在这个窗口里登录 BOSS 直聘。工作台右上角的状态会显示「未连接 / 未登录 / 已就绪」，可点击重新检测。
3. 在「JD 抓取」粘贴岗位链接开始采集；在「信息追踪」执行增量或全量同步。
   想看到「已投递」页签有数据，需要先跑一次**全量同步**（增量同步只读首屏，不查询投递状态）。
4. 需要定时同步时，在设置中开启自动同步并选择间隔（5–120 分钟）。

## 数据与隐私

- 服务只监听回环地址 `127.0.0.1`，局域网内其他设备无法访问。
- 不设账号体系，不上传数据，不发送遥测；除访问 BOSS 页面外不需要外网。
- 登录凭据保存在专用 Chrome 配置中，不经过 JDReader，也不会写进日志或数据库。
- 所有业务数据位于当前用户的数据目录：

| 平台 | 默认位置 |
|---|---|
| macOS | `~/Library/Application Support/JDReader` |
| Windows | `%APPDATA%\JDReader` |
| Linux | `${XDG_DATA_HOME:-~/.local/share}/JDReader` |

- 数据库文件为 `jdreader.db`；专用 Chrome 配置优先沿用仓库内的 `.chrome-profile/`，不存在时放在数据目录下的 `chrome-profile/`。
- 首次启动时，如果仓库里存在旧库 `data/jdreader.db`，会复制一份到数据目录（原文件保留）。
- 删除数据目录（以及用到的 `.chrome-profile/`）即可彻底清除本地数据。

## 配置

| 环境变量 | 作用 |
|---|---|
| `JDREADER_HOME` | 覆盖数据目录，便于测试或多份数据并存 |
| `JDREADER_CHROME` | 指定 Chrome / Chromium 可执行文件路径（自动探测失败时使用） |

示例：

```bash
JDREADER_HOME=/tmp/jdreader-test python3 run.py --port 8799
JDREADER_CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" python3 run.py
```

## 开发与测试

页面选择器集中在 `jdreader/selectors.py`，BOSS 改版时优先改这里。

```bash
python3 -m py_compile run.py jdreader/*.py tests/*.py
node --check web/app.js
python3 -m unittest discover -s tests -v
```

测试覆盖时间解析、数据库迁移、跟进阈值边界、已跟进失效、薪资区间归类、多维筛选与字段抽取等场景，使用临时数据目录与离线 fixture，不会访问网络，也不会触发真实 Chrome。

`jdreader/sync.py` 同步流程：① 打开聊天页 → `COLLECT_JS` 滚屏抓全部会话与消息状态（硬上限 `FULL_SCREENS=60`，连续 `NO_NEW_THRESHOLD=3` 屏无新 key 提前停）；② 全量模式再读 BOSS 的筛选接口（`APPLIED_API_JS`：`geekFilterByLabel?labelId=0` 全量 + `labelId=1` 投过简历的 friendId），取交集得到投过简历的会话，标为 `status-applied`；③ 合并入库。增量模式（`full=False`）只跑①的首屏。

不建议用模拟点击页面上的「更多 → 有交换」来实现：实测点击后筛选栏文字会变，但列表不刷新、也不发请求，数据不会更新。直接读接口是唯一可靠路径。

主要模块：

```
run.py                 启动入口
jdreader/server.py     HTTP 服务与路由（仅 127.0.0.1）
jdreader/service.py    采集编排
jdreader/chrome.py     专用 Chrome 启动与跨平台路径探测
jdreader/cdp.py        极简 CDP WebSocket 客户端
jdreader/extract.py    字段抽取与 Markdown 渲染
jdreader/selectors.py  页面选择器
jdreader/sync.py       会话同步与变更提醒
jdreader/db.py         SQLite 存储与迁移
jdreader/paths.py      数据目录
web/                   工作台前端（原生 HTML/CSS/JS）
tests/                 unittest 与 fixture
```

## 常见问题

**端口被占用**

换一个端口：`python3 run.py --port 8791`。

**提示「没找到 Chrome/Chromium」**

安装 Chrome 后重试；如果装在非默认位置，用 `JDREADER_CHROME` 指定可执行文件。Windows 可在「设置 → 应用」中确认安装位置，Linux 可尝试 `which google-chrome`。

**状态一直是「未登录」**

在工具打开的专用 Chrome 窗口里完成登录，然后点击工作台右上角状态重新检测，无需重启工具。

**采集时提示「触发了平台安全验证」**

在专用 Chrome 中手动完成验证后重试。工具不会绕过验证。

**提示「没解析到职位描述」**

岗位可能已下线，或页面结构发生变化。可先确认链接能在浏览器正常打开；若是改版，更新 `jdreader/selectors.py` 与 `tests/fixtures/job_page.html`。

**同步总是失败并被自动关闭**

自动同步连续失败 3 次会自行停止，原因记录在设置的 `auto_error` 中。处理完（例如重新登录）后手动同步一次，再重新开启自动同步。

**会干扰我日常使用的 Chrome 吗**

不会。JDReader 使用独立的 `--user-data-dir`，书签、扩展与登录状态都与日常浏览器隔离。

## 免责声明

JDReader 仅在本机读取用户已登录页面的内容，不提供自动投递、自动打招呼、批量私信或任何绕过平台风控的能力。使用本工具时请遵守 BOSS 直聘的用户协议与相关法律法规；因使用产生的账号风险与后果由使用者自行承担。本项目与 BOSS 直聘无任何关联。

## 许可证

[MIT](LICENSE)
